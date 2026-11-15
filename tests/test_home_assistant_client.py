"""Exercise real HTTP keep-alive against a local HA fixture, never the burner."""
import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import socket
import sys
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from home_assistant_client import HomeAssistantClient
from heating_control import heat_signal


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.status = 200
        self.payload = {'state': '21.5', 'attributes': {'unit_of_measurement': '°C'}}
        self.delay = 0
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def do_GET(self):
                owner.calls.append((self.path, self.client_address, self.headers['Authorization']))
                time.sleep(owner.delay)
                body = json.dumps(owner.payload).encode()
                self.send_response(owner.status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except ConnectionError:
                    pass

            def log_message(self, *args):
                pass

            def handle(self):
                try:
                    super().handle()
                except ConnectionError:
                    pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = 'http://127.0.0.1:' + str(self.server.server_port)
        self.now = 100.0
        self.client = HomeAssistantClient(timeout=1, clock=lambda: self.now)

    def tearDown(self):
        self.client.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def read(self, entity='sensor.temperature', **kwargs):
        return self.client.read(self.url, 'fixture-token', entity, **kwargs)

    def test_temperature_ttl_and_real_connection_reuse_across_entities(self):
        first = self.read(max_age=60)
        self.now += 59
        self.assertEqual(self.read(max_age=60), first)
        self.assertEqual(len(self.calls), 1)
        self.now += 1
        self.assertTrue(self.read(max_age=60)['connected'])
        self.read('binary_sensor.call_for_heat')
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(len({call[1] for call in self.calls}), 1)

    def test_concurrent_requests_share_one_read_and_cannot_mutate_cache(self):
        self.delay = .03
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(lambda _: self.read(max_age=60), range(8)))
        self.assertEqual(len(self.calls), 1)
        results[0]['attributes']['unit_of_measurement'] = 'changed'
        self.assertEqual(self.read(max_age=60)['attributes']['unit_of_measurement'], '°C')

    def test_heat_signal_refreshes_at_five_seconds_without_renewing_checked_at(self):
        self.payload['state'] = 'on'
        first = self.read('binary_sensor.call_for_heat', max_age=5)
        self.now += 4.99
        self.assertEqual(self.read('binary_sensor.call_for_heat')['checked_at'], first['checked_at'])
        self.payload['state'] = 'off'
        self.now += .01
        self.assertEqual(self.read('binary_sensor.call_for_heat')['state'], 'off')
        self.assertEqual(len(self.calls), 2)

    def test_failed_refresh_discards_old_state_and_retries_after_five_seconds(self):
        self.read(max_age=60)
        self.now += 60
        self.status = 401
        failed = self.read(max_age=60)
        self.assertFalse(failed['connected'])
        self.assertIsNone(failed['state'])
        self.assertEqual(failed['error'], 'Authentication failed')
        self.now += 4
        self.assertEqual(self.read(max_age=60), failed)
        self.assertEqual(len(self.calls), 2)
        self.now += 1
        self.status = 200
        self.assertTrue(self.read(max_age=60)['connected'])
        self.assertEqual(len(self.calls), 3)

    def test_force_read_bypasses_cache_and_configuration_changes_invalidate_it(self):
        self.read(max_age=60)
        self.payload['state'] = '22'
        self.assertEqual(self.read(max_age=60, force=True)['state'], '22')
        self.client.read(self.url, 'different-token', 'sensor.temperature', max_age=60)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.calls[-1][2], 'Bearer different-token')
        self.assertNotEqual(self.calls[-1][1], self.calls[0][1])
        self.assertFalse(self.client.read('', '', 'sensor.temperature')['configured'])

    def test_closed_idle_connection_is_replaced(self):
        self.read(max_age=60)
        # Simulate HA closing a previously healthy idle keep-alive socket.
        connection = self.client._connection
        connection.sock.shutdown(socket.SHUT_RDWR)
        connection.sock.close()
        self.assertTrue(self.read('sensor.second')['connected'])
        self.assertEqual(len(self.calls), 2)

    def test_timeout_does_not_return_stale_data_or_retry(self):
        self.read(max_age=60)
        self.client.timeout = .03
        self.client._close()
        self.delay = .15
        self.now += 60
        result = self.read(max_age=60)
        self.assertFalse(result['connected'])
        self.assertIsNone(result['state'])
        self.assertEqual(len(self.calls), 2)

    def test_malformed_payload_is_unavailable(self):
        self.payload = {'unexpected': 'response'}
        result = self.read()
        self.assertFalse(result['connected'])
        self.assertIsNone(result['state'])

    def backend_functions(self):
        # Load only pure integration functions, without importing the app,
        # serial hardware, database, startup threads or production settings.
        source = Path(__file__).resolve().parents[1] / 'woody_monitor.py'
        tree = ast.parse(source.read_text(encoding='utf-8'))
        names = {'get_home_assistant_temperature', 'get_home_assistant_entity_state', 'get_auto_timer_call', 'test_home_assistant_api'}
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        for node in functions:
            node.decorator_list = []
        namespace = dict(home_assistant_lock=threading.Lock(), home_assistant_client=self.client,
                         home_assistant_settings=dict(url=self.url, token='fixture-token',
                             indoor_temperature_entity='sensor.temperature',
                             call_for_heat_entity='binary_sensor.call_for_heat'),
                         math=math, heat_signal=heat_signal, datetime=datetime, timezone=timezone)
        exec(compile(ast.Module(body=functions, type_ignores=[]), str(source), 'exec'), namespace)
        return namespace

    def test_backend_shares_temperature_and_preserves_immediate_connection_test(self):
        ns = self.backend_functions()
        self.assertEqual(ns['get_home_assistant_temperature']()['temperature'], 21.5)
        ns['get_home_assistant_entity_state']('sensor.temperature')
        self.assertEqual(len(self.calls), 1)
        ns['test_home_assistant_api']()
        self.assertEqual(len(self.calls), 2)
        self.payload['state'] = 'unavailable'
        self.assertFalse(ns['get_home_assistant_temperature'](force=True)['connected'])

    def test_auto_timer_and_dashboard_share_one_five_second_cache(self):
        ns = self.backend_functions()
        self.payload['state'] = 'on'
        ns['get_home_assistant_entity_state']('binary_sensor.call_for_heat')
        self.now += 4
        self.assertTrue(ns['get_auto_timer_call']()['active'])
        self.assertEqual(len(self.calls), 1)
        self.now += 1
        self.payload['state'] = 'off'
        self.assertFalse(ns['get_auto_timer_call']()['active'])
        self.assertEqual(len(self.calls), 2)
        ns['get_auto_timer_call'](force=True)
        self.assertEqual(len(self.calls), 3)

    def test_heat_freshness_is_not_extended_by_cache(self):
        ns = self.backend_functions()
        self.payload.update(state='on', last_reported='2020-01-01T00:00:00Z')
        self.assertFalse(ns['get_auto_timer_call']()['connected'])
        self.assertIsNone(ns['get_auto_timer_call']()['active'])


if __name__ == '__main__':
    unittest.main()
