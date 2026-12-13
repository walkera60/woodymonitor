"""Protocol timeouts, cancelled queued writes and persistent unknown outcomes."""
import importlib
import json
import queue
import sys
import tempfile
import threading
import time
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from command_safety import BurnerCommandGuard, CommandNotSent, CommandOutcomeUnknown, WriteTicket

UTC = timezone.utc


def snapshot(now, running=False):
    return {'connected': True, 'timestamp': now.isoformat(), 'values': {'mode': 'Running' if running else 'Shut off'}}


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'commands.json'
        self.guard = BurnerCommandGuard(self.path)
        self.now = datetime.now(UTC) - timedelta(seconds=120)
        self.calls = []

    def sender(self, result):
        def send(): self.calls.append(True); return result
        return send

    def test_unknown_is_durable_and_never_automatically_retried(self):
        response = self.guard.execute('start', self.sender(CommandOutcomeUnknown('timeout')), snapshot(self.now), self.now)
        self.assertIsInstance(response, CommandOutcomeUnknown)
        restarted = BurnerCommandGuard(self.path)
        later = self.now + timedelta(seconds=40)
        response = restarted.execute('start', self.sender('OK'), snapshot(later), later)
        self.assertIsInstance(response, CommandNotSent); self.assertEqual(len(self.calls), 1)
        self.assertTrue(restarted.status(snapshot(later), later)['can_review'])

    def test_fresh_matching_state_confirms_without_duplicate_write(self):
        self.guard.execute('start', self.sender(CommandOutcomeUnknown('no answer')), snapshot(self.now), self.now)
        self.assertTrue(self.guard.status(snapshot(self.now, True), self.now, reconcile=True)['blocked'])
        later = self.now + timedelta(seconds=20)
        self.assertFalse(self.guard.status(snapshot(later, True), later, reconcile=True)['blocked'])
        self.guard.execute('start', self.sender('OK'), snapshot(later, True), later)
        self.assertEqual(len(self.calls), 1)

    def test_review_requires_post_settle_fresh_state(self):
        self.guard.execute('start', self.sender(CommandOutcomeUnknown('timeout')), snapshot(self.now), self.now)
        with self.assertRaises(ValueError): self.guard.review(snapshot(self.now), self.now)
        later = self.now + timedelta(seconds=30)
        self.guard.review(snapshot(later), later)
        self.guard.execute('start', self.sender('OK'), snapshot(later), later)
        self.assertEqual(len(self.calls), 2)

    def test_ok_without_start_remains_durable_until_manual_review(self):
        self.guard.execute('start', self.sender('OK'), snapshot(self.now), self.now)
        later = self.now + timedelta(seconds=30)
        guard = BurnerCommandGuard(self.path)
        self.assertTrue(guard.status(snapshot(later), later, reconcile=True)['blocked'])
        self.assertIsInstance(guard.execute('start', self.sender('OK'), snapshot(later), later), CommandNotSent)
        guard.review(snapshot(later), later)
        self.assertIsNone(BurnerCommandGuard(self.path).pending)
        self.assertEqual(len(self.calls), 1)

    def test_delayed_start_confirms_without_resending(self):
        self.guard.execute('start', self.sender('OK'), snapshot(self.now), self.now)
        later = self.now + timedelta(seconds=30)
        self.assertTrue(self.guard.status(snapshot(later), later, reconcile=True)['blocked'])
        later += timedelta(seconds=30)
        self.assertFalse(self.guard.status(snapshot(later, True), later, reconcile=True)['blocked'])
        self.assertEqual(len(self.calls), 1)

    def test_error_unknown_and_stale_modes_cannot_release_guard(self):
        self.guard.execute('start', self.sender('OK'), snapshot(self.now), self.now)
        later = self.now + timedelta(seconds=30)
        for mode in ('Error - Ignition fail', 'Burner connector plug removed', '99', 'unknown'):
            value = snapshot(later); value['values']['mode'] = mode
            self.assertTrue(self.guard.status(value, later, reconcile=True)['blocked'])
            with self.assertRaises(ValueError): self.guard.review(value, later)
        with self.assertRaises(ValueError): self.guard.review(snapshot(self.now), later + timedelta(seconds=150))

    def test_no_send_if_intent_cannot_be_saved(self):
        with patch('command_safety.atomic_json', side_effect=OSError('disk full')):
            result = self.guard.execute('start', self.sender('OK'), snapshot(self.now), self.now)
        self.assertIsInstance(result, CommandNotSent); self.assertEqual(self.calls, [])

    def test_intent_is_durable_before_sender_runs(self):
        def sender():
            value = json.loads(self.path.read_text())
            self.assertEqual(value['pending']['stage'], 'prepared')
            self.assertEqual(value['pending']['action'], 'start')
            return 'OK'
        self.assertEqual(self.guard.execute('start', sender, snapshot(self.now), self.now), 'OK')

    def test_crash_after_prepared_intent_remains_blocked(self):
        self.guard._save({'action':'start','stage':'prepared','created_at':self.now.isoformat(),
                          'observe_after':(self.now+timedelta(seconds=15)).isoformat()})
        guard = BurnerCommandGuard(self.path); later = self.now + timedelta(seconds=60)
        self.assertIsInstance(guard.execute('start', self.sender('OK'), snapshot(later), later), CommandNotSent)

    def test_failed_manual_stop_preserves_previous_unknown_start(self):
        self.guard.execute('start', self.sender(CommandOutcomeUnknown('timeout')), snapshot(self.now), self.now)
        old = self.guard.pending.copy(); later = self.now + timedelta(seconds=30)
        response = self.guard.execute('stop', self.sender(CommandNotSent('queue full')), snapshot(later), later, manual_stop=True)
        self.assertIsInstance(response, CommandNotSent); self.assertEqual(self.guard.pending, old)

    def test_manual_stop_can_supersede_uncertain_start(self):
        self.guard.execute('start', self.sender(CommandOutcomeUnknown('timeout')), snapshot(self.now), self.now)
        later = self.now + timedelta(seconds=30)
        self.assertEqual(self.guard.execute('stop', self.sender('OK'), snapshot(later), later, manual_stop=True), 'OK')
        self.assertEqual(self.guard.pending['action'], 'stop'); self.assertEqual(len(self.calls), 2)

    def test_corrupt_saved_state_blocks_writes_until_fresh_review(self):
        self.path.write_text('{bad'); guard = BurnerCommandGuard(self.path)
        self.assertIsInstance(guard.execute('start', self.sender('OK'), snapshot(self.now), self.now), CommandNotSent)
        guard.review(snapshot(self.now), self.now)
        self.assertIsNone(guard.error)

    def test_response_persistence_failure_keeps_restart_guard(self):
        original = self.guard._save
        def save(pending):
            if pending and pending['stage'] != 'prepared': raise OSError('disk failed')
            original(pending)
        with patch.object(self.guard, '_save', side_effect=save):
            self.assertEqual(self.guard.execute('start', self.sender('OK'), snapshot(self.now), self.now), 'OK')
        self.assertTrue(BurnerCommandGuard(self.path).pending)


class TicketTests(unittest.TestCase):
    def test_expired_queued_ticket_never_begins(self):
        clock = [10.0]; ticket = WriteTicket(2, clock=lambda:clock[0]); clock[0] = 13
        self.assertIsInstance(ticket.expired_result(), CommandNotSent); self.assertFalse(ticket.begin())

    def test_started_timeout_is_unknown(self):
        ticket = WriteTicket(); self.assertTrue(ticket.begin())
        self.assertIsInstance(ticket.expired_result(), CommandOutcomeUnknown)


class ProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try: import serial
        except ImportError: sys.modules['serial'] = types.ModuleType('serial')
        cls.module = importlib.import_module('Scotteprotocol.protocol')

    def protocol(self):
        protocol = self.module.Protocol.__new__(self.module.Protocol)
        protocol.dummyDevice=False; protocol.write_lock=threading.Lock()
        protocol.dataBase={'burner_on':types.SimpleNamespace(address='V00', min=0,max=1,decimals=0)}
        protocol.checksum=False; protocol.frame_term_crlf=False; protocol.q=queue.Queue()
        writes=[]
        protocol.ser=types.SimpleNamespace(flushInput=lambda:None,write=lambda value:writes.append(value),read=lambda n:b'OK')
        return protocol,writes

    def run_one(self, protocol, message):
        class Finished(BaseException): pass
        messages=[message]
        def get():
            if messages: return messages.pop()
            raise Finished()
        protocol.q=types.SimpleNamespace(get=get)
        with self.assertRaises(Finished): protocol.run()

    def test_forced_status_read_bypasses_recent_frame_cache(self):
        protocol, writes = self.protocol()
        frame = types.SimpleNamespace(readtime=time.time(), indexWriteTime=[0], get=lambda index:'5')
        protocol.dataBase['mode'] = types.SimpleNamespace(frame=frame,index=0,decimals=0)
        messages=[]
        def put(message,timeout):
            messages.append(message[0]); message[2].put(True)
        protocol.q=types.SimpleNamespace(put=put)
        self.assertEqual(protocol.getItem('mode',force=True),'Running')
        self.assertEqual(messages,['FORCE_GET']); self.assertEqual(writes,[])

    def test_worker_skips_cancelled_write(self):
        protocol,writes=self.protocol(); ticket=WriteTicket(); ticket.expired_result()
        self.run_one(protocol,('PUT','V000000',ticket.responses,ticket))
        self.assertEqual(writes,[]); self.assertIsInstance(ticket.responses.get_nowait(),CommandNotSent)

    def test_worker_exception_returns_unknown_and_continues_loop(self):
        protocol,writes=self.protocol(); ticket=WriteTicket()
        protocol.ser.write=lambda value:(_ for _ in ()).throw(OSError('serial failure'))
        self.run_one(protocol,('PUT','V000000',ticket.responses,ticket))
        self.assertIsInstance(ticket.responses.get_nowait(),CommandOutcomeUnknown)

    def test_setitem_timeout_cancels_unstarted_write(self):
        protocol,writes=self.protocol()
        with patch.object(self.module,'WriteTicket',side_effect=lambda seconds:WriteTicket(.02)):
            started=time.monotonic(); response=protocol.setItem('burner_on','0')
        self.assertIsInstance(response,CommandNotSent)
        self.assertLess(time.monotonic()-started,1)
        self.run_one(protocol,protocol.q.get_nowait()); self.assertEqual(writes,[])

    def test_malformed_ack_is_unknown(self):
        protocol,writes=self.protocol(); ticket=WriteTicket(); protocol.ser.read=lambda n:b'??'
        self.run_one(protocol,('PUT','V000000',ticket.responses,ticket))
        self.assertIsInstance(ticket.responses.get_nowait(),CommandOutcomeUnknown)

    def test_valid_ack_returns_ok_through_setitem(self):
        protocol,writes=self.protocol()
        protocol.q=types.SimpleNamespace(put=lambda message,timeout:self.run_one(protocol,message))
        self.assertEqual(protocol.setItem('burner_on','0'),'OK')
        self.assertEqual(writes,[b'V000000'])


if __name__ == '__main__': unittest.main()
