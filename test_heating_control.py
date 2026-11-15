"""Hardware-free regressions. Production modules are never imported/executed.

Run: python -B -m unittest -v test_heating_control
Only a temporary directory is written; controller/network access is stubbed.
"""

import ast
import copy
import json
import logging
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from heating_control import (
    time_weighted_temperature,
    DAYS, HEAT_DEFAULTS, HeatingRuntime, base_decision, finite_temperature,
    fresh_snapshot, heat_signal, schedule_window, utc_stamp, validate_timer_config, next_transition,
)
from timer_period_safety import normalize_period, empty_state, activate_period, finish_period, save_state

UTC = timezone.utc
ZONE = 'Europe/Copenhagen'


def timer(**values):
    data = dict(enabled=True, test_mode=False, auto_timer_enabled=False,
                auto_timer_mode='live', heat_demand_minutes=35,
                schedule={d: [False] * 24 for d in DAYS}, **HEAT_DEFAULTS)
    data.update(values)
    return data


def weather(**values):
    data = dict(enabled=True, available=True, preview_mode=False, active_curve=2,
                active_before_minutes=0, active_after_minutes=60, full_day=False,
                summer_stop_active=False)
    data.update(values)
    return data


def monitor_functions(*names, **extras):
    """Compile selected production functions with no module startup or hardware."""
    tree = ast.parse(Path(__file__).with_name('woody_monitor.py').read_text(encoding='utf-8'))
    nodes = [copy.deepcopy(n) for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    if len(nodes) != len(names):
        raise AssertionError('Missing production function')
    for node in nodes:
        node.decorator_list = []
    class HTTPError(Exception):
        def __init__(self, status_code, detail):
            self.status_code, self.detail = status_code, detail
    namespace = dict(
        datetime=datetime, timezone=UTC, timedelta=timedelta, Path=Path,
        json=json, copy=copy, threading=threading, math=__import__('math'),
        HEAT_DEFAULTS=HEAT_DEFAULTS, finite_temperature=finite_temperature,
        fresh_snapshot=fresh_snapshot, utc_stamp=utc_stamp, heat_signal=heat_signal,
        time_weighted_temperature=time_weighted_temperature,
        validate_timer_config=validate_timer_config, schedule_window=schedule_window,
        ADVANCED_TIMER_DAYS=list(DAYS), logger=logging.getLogger('test'),
        Query=lambda default, **kwargs: default, HTTPException=HTTPError,
        timer_configuration_error=None,
    )
    namespace.update(extras)
    namespace.setdefault('send_controller_write', lambda parameter, value, **kwargs: namespace['burner'].setItem(parameter, value))
    exec(compile(ast.Module(body=nodes, type_ignores=[]), '<production functions>', 'exec'), namespace)
    return namespace


class ConfigTests(unittest.TestCase):
    def test_invalid_weather_file_never_enables_live_defaults(self):
        for content in ('[]','{bad',json.dumps({'enabled':True,'preview_mode':False,'curves':[]})):
            with tempfile.TemporaryDirectory() as directory:
                path=Path(directory)/'weather.json';path.write_text(content)
                ns=monitor_functions('load_weather_compensation_settings','validate_weather_curves',
                    WEATHER_COMPENSATION_FILE=str(path),weather_compensation_lock=threading.Lock(),
                    weather_compensation_settings={'enabled':True,'preview_mode':False})
                ns['load_weather_compensation_settings']()
                self.assertFalse(ns['weather_compensation_settings']['enabled'])
                self.assertTrue(ns['weather_compensation_settings']['preview_mode'])
                self.assertIsNotNone(ns['weather_configuration_error'])

    def test_nan_and_infinite_weather_thresholds_rejected(self):
        ns=monitor_functions('validate_weather_curves')
        curves=[dict(to_temp=t,before_minutes=0,after_minutes=0,full_day=False) for t in [12,8,7,6,5.5,5]]
        self.assertTrue(ns['validate_weather_curves'](curves))
        for value in (float('nan'),float('inf'),-61,81):
            invalid=copy.deepcopy(curves);invalid[0]['to_temp']=value
            self.assertFalse(ns['validate_weather_curves'](invalid))

    def test_existing_valid_config_migrates_protection_defaults(self):
        value = timer()
        for key in HEAT_DEFAULTS:
            del value[key]
        result = validate_timer_config(value)
        self.assertTrue(result['enabled'])
        self.assertFalse(result['test_mode'])
        self.assertEqual(result['heat_call_min_on_seconds'], 600)

    def test_invalid_configs_are_rejected_as_a_whole(self):
        for key, value in [('enabled', 'true'), ('test_mode', 0), ('schedule', {}),
                           ('auto_timer_mode', 'other'), ('heat_demand_minutes', True),
                           ('heat_call_stable_seconds', 0), ('heat_call_min_on_seconds', -1)]:
            with self.subTest(key=key):
                data = timer(); data[key] = value
                with self.assertRaises(ValueError): validate_timer_config(data)
        for value in (1, 'true', None):
            data = timer(); data['schedule']['monday'][2] = value
            with self.assertRaises(ValueError): validate_timer_config(data)

    def test_invalid_file_cannot_enable_default_all_day_schedule(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'timer.json'
            path.write_text(json.dumps(dict(enabled=True, test_mode=False, schedule={})))
            ns = monitor_functions('load_advanced_timer_settings',
                ADVANCED_TIMER_FILE=str(path), advanced_timer_lock=threading.Lock(),
                advanced_timer_settings=timer(), default_advanced_timer_schedule=lambda: timer()['schedule'])
            ns['load_advanced_timer_settings']()
            self.assertFalse(ns['advanced_timer_settings']['enabled'])
            self.assertTrue(ns['advanced_timer_settings']['test_mode'])
            self.assertIsNotNone(ns['timer_configuration_error'])

    def test_corrupt_json_and_string_boolean_block_activation(self):
        for content in ('{broken', json.dumps(timer(enabled='true'))):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'timer.json'; path.write_text(content)
                ns = monitor_functions('load_advanced_timer_settings',
                    ADVANCED_TIMER_FILE=str(path), advanced_timer_lock=threading.Lock(),
                    advanced_timer_settings=timer(), default_advanced_timer_schedule=lambda: timer()['schedule'])
                ns['load_advanced_timer_settings']()
                self.assertFalse(ns['advanced_timer_settings']['enabled'])


class DataTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 10, 25, 11, tzinfo=UTC)

    def test_temperature_validation(self):
        for value in (None, 'unknown', 'unavailable', float('nan'), float('inf'), -61, 81):
            self.assertIsNone(finite_temperature(value))
        self.assertEqual(finite_temperature('8.2'), 8.2)

    def test_freshness_disconnected_old_future_or_naive(self):
        self.assertTrue(fresh_snapshot(dict(connected=True, timestamp=self.now.isoformat()), self.now))
        for connected, stamp in ((False, self.now), (True, self.now-timedelta(seconds=121)),
                                 (True, self.now+timedelta(seconds=6)), (True, datetime(2026, 10, 25))):
            self.assertFalse(fresh_snapshot(dict(connected=connected, timestamp=stamp.isoformat()), self.now))

    def test_time_weighted_temperature_uses_durations_and_reports_coverage(self):
        now = self.now
        average, covered, count = time_weighted_temperature([
            (now - timedelta(seconds=600), 10),
            (now - timedelta(seconds=300), 20),
        ], now, window_seconds=3600, max_gap_seconds=900)
        self.assertEqual(covered, 600)
        self.assertEqual(count, 2)
        self.assertAlmostEqual(average, 15.0)
        average, covered, count = time_weighted_temperature([
            (now - timedelta(seconds=3600), 10),
        ], now, window_seconds=3600, max_gap_seconds=900)
        self.assertEqual((average, covered, count), (10, 900, 1))

    def test_heat_call_long_outage_is_persisted_and_logged_once(self):
        import os
        events = []
        class DB:
            def add_activity(self, *args, **kwargs):
                events.append((args, kwargs))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'health.json'
            now = self.now
            ns = monitor_functions(
                'update_heat_signal_health',
                HEAT_SIGNAL_HEALTH_FILE=path,
                _heat_signal_health_lock=threading.Lock(),
                _heat_signal_health_loaded=False,
                _heat_signal_health={'down_since': None, 'warned': False},
                HEAT_SIGNAL_WARNING_SECONDS=300,
                db=DB(), tempfile=tempfile, os=os,
                logger=logging.getLogger('test')
            )
            ns['update_heat_signal_health'](True, False, now)
            self.assertEqual(events, [])
            ns['update_heat_signal_health'](True, False, now + timedelta(seconds=301))
            ns['update_heat_signal_health'](True, False, now + timedelta(seconds=400))
            self.assertEqual(len(events), 1)
            ns['update_heat_signal_health'](True, True, now + timedelta(seconds=500))
            self.assertEqual(len(events), 2)
            self.assertIsNone(json.loads(path.read_text())['down_since'])

    def test_ha_stable_binary_state_is_not_mistaken_for_stale_data(self):
        status = dict(connected=True, state='on', last_updated='2020-01-01T00:00:00Z', checked_at=self.now.isoformat())
        self.assertTrue(heat_signal(status, self.now)['active'])
        status['last_reported'] = (self.now-timedelta(seconds=121)).isoformat()
        self.assertFalse(heat_signal(status, self.now)['connected'])

    def test_ha_unavailable_and_unknown_are_not_off(self):
        for state in ('unknown', 'unavailable', ''):
            status = heat_signal(dict(connected=True, state=state, checked_at=self.now.isoformat()), self.now)
            self.assertIsNone(status['active'])
            self.assertFalse(status['connected'])

    def test_stale_controller_does_not_report_running(self):
        ns = monitor_functions('advanced_timer_burner_is_running', state_lock=threading.Lock(),
            live_data=dict(connected=False, timestamp='2020-01-01T00:00:00Z', values={'mode':'Running'}))
        self.assertIsNone(ns['advanced_timer_burner_is_running']())

    def test_weather_never_uses_old_live_data_or_history_as_current(self):
        class DB:
            def get_history(self, *args, **kwargs):
                return [dict(value=8, timestamp=datetime.now(UTC).isoformat())]
        ns = monitor_functions('get_weather_temperature_data', state_lock=threading.Lock(), db=DB(),
            live_data=dict(connected=False, timestamp='2020-01-01T00:00:00Z', values={'outside_temp':8}))
        self.assertEqual(ns['get_weather_temperature_data']()[:2], (None, None))

    def test_live_valid_temperature_with_history(self):
        class DB:
            def get_history(self, *args, **kwargs):
                return [dict(value=10, timestamp=(datetime.now(UTC)-timedelta(seconds=60)).isoformat()),
                        dict(value=float('nan'), timestamp=datetime.now(UTC).isoformat())]
        ns = monitor_functions('get_weather_temperature_data','weather_control_temperature',
            state_lock=threading.Lock(), db=DB(), live_data=dict(connected=True,
            timestamp=datetime.now(UTC).isoformat(), values={'outside_temp':8}))
        current, average, count, coverage = ns['get_weather_temperature_data']()
        self.assertEqual((current, count), (8, 1))
        self.assertAlmostEqual(average, 10)
        self.assertGreaterEqual(coverage, 0)
        self.assertAlmostEqual(
            ns['weather_control_temperature'](current, average, coverage),
            8 + (coverage / 360.0), places=3
        )
        self.assertEqual(ns['weather_control_temperature'](8, 10, 360), 9)
        self.assertEqual(ns['weather_control_temperature'](8, 10, 0), 8)
        self.assertIsNone(ns['weather_control_temperature'](float('nan'), 8))


class TimezoneTests(unittest.TestCase):
    def test_next_transition_uses_dst_offset_and_real_elapsed_extension(self):
        settings = timer(); settings['schedule']['sunday'][3] = True
        now = datetime(2026,3,29,0,30,tzinfo=UTC)
        upcoming = next_transition(now,settings['schedule'],ZONE)
        self.assertEqual(upcoming['at'],'2026-03-29T01:00:00+00:00')
        self.assertIn('03:00 CEST',upcoming['label'])
        settings['schedule']['sunday'][2] = True
        now = datetime(2026,10,25,0,30,tzinfo=UTC)
        upcoming = next_transition(now,settings['schedule'],ZONE)
        self.assertFalse(upcoming['on']);self.assertEqual(upcoming['at'],'2026-10-25T03:00:00+00:00')
        self.assertIn('04:00 CET',upcoming['label'])

    def test_repeated_history_hour_normalizes_threshold_per_real_hour(self):
        ns = monitor_functions('timer_history_schedule')
        cells={d:[dict(available_seconds=0,demand_seconds=0) for _ in range(24)] for d in DAYS}
        cells['sunday'][2]=dict(available_seconds=7200,demand_seconds=2400)
        result,_,_=ns['timer_history_schedule'](cells,timer()['schedule'],30)
        self.assertFalse(result['sunday'][2])
        cells['sunday'][2]['demand_seconds']=4800
        result,_,_=ns['timer_history_schedule'](cells,timer()['schedule'],30)
        self.assertTrue(result['sunday'][2])

    def test_copenhagen_winter_repeat_has_one_stable_two_hour_period(self):
        settings = timer(); settings['schedule']['sunday'][2] = True
        first = datetime(2026, 10, 25, 0, 30, tzinfo=UTC)
        second = datetime(2026, 10, 25, 1, 30, tzinfo=UTC)
        a = schedule_window(first, settings['schedule'], ZONE)
        b = schedule_window(second, settings['schedule'], ZONE)
        self.assertTrue(a[0] and b[0]); self.assertEqual(a[1], b[1])
        self.assertEqual(utc_stamp(a[1][1])-utc_stamp(a[1][0]), timedelta(hours=2))
        self.assertEqual(first.astimezone(ZoneInfo(ZONE)).fold, 0)
        self.assertEqual(second.astimezone(ZoneInfo(ZONE)).fold, 1)
        self.assertFalse(schedule_window(datetime(2026,10,25,2,tzinfo=UTC), settings['schedule'], ZONE)[0])

    def test_copenhagen_spring_missing_hour_never_runs(self):
        settings = timer(); settings['schedule']['sunday'][2] = True
        for hour in range(5):
            self.assertFalse(schedule_window(datetime(2026,3,29,hour,tzinfo=UTC), settings['schedule'], ZONE)[0])

    def test_spring_contiguous_local_period_is_shorter_in_real_time(self):
        settings = timer(); settings['schedule']['sunday'][1:4] = [True]*3
        on, period = schedule_window(datetime(2026,3,29,1,30,tzinfo=UTC), settings['schedule'], ZONE)
        self.assertTrue(on)
        self.assertEqual(utc_stamp(period[1])-utc_stamp(period[0]), timedelta(hours=2))

    def test_extension_minutes_are_elapsed_minutes_across_dst(self):
        settings = timer(); settings['schedule']['sunday'][3] = True
        # 03:00 CEST is 01:00 UTC. A 60-minute lead starts at 00:00 UTC.
        self.assertTrue(schedule_window(datetime(2026,3,29,0,1,tzinfo=UTC), settings['schedule'], ZONE, 60)[0])
        self.assertFalse(schedule_window(datetime(2026,3,28,23,59,tzinfo=UTC), settings['schedule'], ZONE, 60)[0])

    def test_midnight_and_week_boundary_are_one_normal_period(self):
        settings = timer(); settings['schedule']['sunday'][23] = True; settings['schedule']['monday'][0] = True
        a = schedule_window(datetime(2026,10,25,22,30,tzinfo=UTC), settings['schedule'], ZONE)
        b = schedule_window(datetime(2026,10,25,23,30,tzinfo=UTC), settings['schedule'], ZONE)
        self.assertEqual(a[1], b[1]); self.assertTrue(a[0] and b[0])
        self.assertEqual(utc_stamp(a[1][1])-utc_stamp(a[1][0]), timedelta(hours=2))

    def test_other_timezone_is_respected(self):
        settings = timer(); settings['schedule']['monday'][8] = True
        now = datetime(2026,10,26,8,30,tzinfo=UTC)
        self.assertTrue(schedule_window(now,settings['schedule'],'UTC')[0])
        self.assertFalse(schedule_window(now,settings['schedule'],ZONE)[0])

    def test_half_hour_dst_transition(self):
        settings = timer(); settings['schedule']['sunday'][2] = True
        on, period = schedule_window(datetime(2026,10,3,15,45,tzinfo=UTC),settings['schedule'],'Australia/Lord_Howe')
        self.assertTrue(on)
        self.assertEqual(utc_stamp(period[1])-utc_stamp(period[0]),timedelta(minutes=30))

    def test_utc_period_normalization_does_not_confuse_dst_folds(self):
        zone = ZoneInfo(ZONE)
        start = datetime(2026,10,25,2,15,tzinfo=zone,fold=0)
        end = datetime(2026,10,25,2,15,tzinfo=zone,fold=1)
        result = normalize_period((start.isoformat(),end.isoformat()))
        self.assertEqual(utc_stamp(result[1])-utc_stamp(result[0]),timedelta(hours=1))


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026,10,25,16,tzinfo=UTC)
        self.settings = timer(); self.settings['schedule']['sunday'][17] = True

    def test_timer_weather_preview_and_summer_stop_priorities(self):
        for w, expected, source in (({},True,'timer'),(weather(preview_mode=True),True,'weather-preview'),
                                   (weather(summer_stop_active=True),False,'summer-stop'),
                                   (weather(available=False),None,'weather-unavailable-hold')):
            d=base_decision(self.settings,w,{},self.now,ZONE,False)
            self.assertEqual(d['final_on'],expected); self.assertEqual(d['source'],source)

    def test_live_explicitly_overrides_schedule_weather_and_summer_stop(self):
        settings=timer(auto_timer_enabled=True)
        d=base_decision(settings,weather(summer_stop_active=True),dict(connected=True,active=True),self.now,ZONE,False)
        self.assertTrue(d['final_on']); self.assertFalse(d['summer_stop_active']); self.assertEqual(d['source'],'auto-live')

    def test_unknown_call_holds_state(self):
        settings=timer(auto_timer_enabled=True)
        d=base_decision(settings,{},dict(connected=False,active=None),self.now,ZONE,True)
        self.assertIsNone(d['final_on']); self.assertIn('holding',d['blocked_reason'])

    def test_disabled_or_unknown_controller_never_requests_command(self):
        for enabled,running in ((False,False),(True,None)):
            settings=copy.deepcopy(self.settings);settings['enabled']=enabled
            self.assertIsNone(base_decision(settings,weather(),{},self.now,ZONE,running)['final_on'])

    def test_timezone_offset_and_fold_exposed_to_api(self):
        a=base_decision(self.settings,{}, {},datetime(2026,10,25,0,30,tzinfo=UTC),ZONE,False)
        b=base_decision(self.settings,{}, {},datetime(2026,10,25,1,30,tzinfo=UTC),ZONE,False)
        self.assertEqual((a['hour'],b['hour']),(2,2));self.assertEqual((a['fold'],b['fold']),(0,1))
        self.assertEqual((a['utc_offset_seconds'],b['utc_offset_seconds']),(7200,3600))


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'state.json'
        self.runtime=HeatingRuntime(self.path)
        self.settings=timer()
        self.settings['schedule']['sunday'][16:18]=[True,True]
        self.now=datetime(2026,10,25,15,30,tzinfo=UTC) # 16:30 CET, normal period.

    def decision(self,now=None,running=False,weather_settings=None,settings=None,signal=None,mono=0,runtime=None):
        settings=settings or self.settings;now=now or self.now
        d=base_decision(settings,weather() if weather_settings is None else weather_settings,
                        signal or {},now,ZONE,running)
        return (runtime or self.runtime).evaluate(d,settings,now,mono)

    def test_normal_period_persisted_before_start_and_survives_restart(self):
        d=self.decision();self.assertTrue(d['final_on'])
        self.assertTrue(self.runtime.before_command(d,self.now))
        self.assertIsNotNone(json.loads(self.path.read_text())['active_period'])
        self.runtime.acknowledge(d,True,self.now,True)
        restarted=HeatingRuntime(self.path)
        after=datetime(2026,10,25,17,20,tzinfo=UTC)
        blocked=self.decision(now=after,runtime=restarted)
        self.assertFalse(blocked['final_on'])
        continued=self.decision(now=after,running=True,runtime=restarted)
        self.assertTrue(continued['final_on'])

    def test_missing_and_corrupt_state_never_authorize_after_extension_start(self):
        after=datetime(2026,10,25,17,20,tzinfo=UTC)
        for content in (None,'{broken','[]','true',json.dumps({'version':1,'finished_periods':'invalid'}),
                        json.dumps({'version':1,'finished_periods':[], 'active_period':['2026-10-25T16:00:00','2026-10-25T18:00:00']})):
            self.path.unlink(missing_ok=True)
            if content is not None:self.path.write_text(content)
            r=HeatingRuntime(self.path)
            self.assertFalse(self.decision(now=after,runtime=r)['final_on'])

    def test_stop_pending_is_persisted_before_stop_and_retried_after_restart(self):
        on=self.decision();self.runtime.before_command(on,self.now);self.runtime.acknowledge(on,True,self.now)
        off=self.decision(running=True,weather_settings=weather(summer_stop_active=True),mono=10)
        self.assertTrue(self.runtime.before_command(off,self.now))
        self.assertIsNotNone(json.loads(self.path.read_text())['stop_pending'])
        r=HeatingRuntime(self.path)
        retry=self.decision(running=True,runtime=r)
        self.assertFalse(retry['final_on']);self.assertIn('pending',retry['reason'])
        r.acknowledge(retry,True,self.now,True)
        self.assertIsNone(r.state['stop_pending']);self.assertEqual(len(r.state['finished_periods']),1)
        self.assertFalse(self.decision(runtime=r)['final_on'])

    def test_finished_period_never_reopens_on_colder_curve_or_restart(self):
        on=self.decision();self.runtime.before_command(on,self.now);self.runtime.acknowledge(on,True,self.now)
        off=self.decision(running=True,weather_settings=weather(summer_stop_active=True))
        self.runtime.before_command(off,self.now);self.runtime.acknowledge(off,True,self.now)
        r=HeatingRuntime(self.path)
        self.assertFalse(self.decision(runtime=r,weather_settings=weather(active_after_minutes=120))['final_on'])

    def test_storage_write_failure_blocks_start(self):
        self.path.mkdir()
        d=self.decision()
        self.assertFalse(self.runtime.before_command(d,self.now))
        self.assertIsNotNone(self.runtime.storage_error)

    def test_failed_normal_start_does_not_authorize_late_after_extension_start(self):
        self.runtime.recovered=False
        d=self.decision();self.runtime.before_command(d,self.now)
        self.runtime.acknowledge(d,False,self.now,True)
        after=datetime(2026,10,25,17,20,tzinfo=UTC)
        self.assertFalse(self.decision(now=after)['final_on'])

    def test_test_mode_writes_no_period_state(self):
        self.settings['test_mode']=True
        d=self.decision();self.runtime.before_command(d,self.now);self.runtime.acknowledge(d,True,self.now)
        self.assertFalse(self.path.exists())
        self.assertIsNone(self.runtime.state['active_period'])

    def test_pending_stop_does_not_override_stale_controller_block(self):
        d=self.decision();self.runtime.before_command(d,self.now)
        off=self.decision(running=True,weather_settings=weather(summer_stop_active=True))
        self.runtime.before_command(off,self.now)
        self.assertIsNone(self.decision(running=None)['final_on'])

    def test_heat_call_stabilization_and_minimum_off_time(self):
        settings=timer(auto_timer_enabled=True)
        args=dict(settings=settings,signal=dict(connected=True,active=True),weather_settings={})
        a=self.decision(mono=0,**args);b=self.decision(mono=299,**args);c=self.decision(mono=300,**args)
        self.assertIsNone(a['final_on']);self.assertEqual(b['wait_seconds'],1);self.assertTrue(c['final_on'])

    def test_heat_call_minimum_on_time(self):
        settings=timer(auto_timer_enabled=True)
        args=dict(settings=settings,signal=dict(connected=True,active=False),weather_settings={},running=True)
        self.assertIsNone(self.decision(mono=0,**args)['final_on'])
        self.assertIsNone(self.decision(mono=599,**args)['final_on'])
        self.assertFalse(self.decision(mono=600,**args)['final_on'])

    def test_short_call_pulse_does_not_start(self):
        settings=timer(auto_timer_enabled=True,heat_call_min_off_seconds=0)
        args=dict(settings=settings,weather_settings={})
        self.assertIsNone(self.decision(mono=0,signal=dict(connected=True,active=True),**args)['final_on'])
        self.assertFalse(self.decision(mono=10,signal=dict(connected=True,active=False),**args)['final_on'])
        self.assertIsNone(self.decision(mono=20,signal=dict(connected=True,active=True),**args)['final_on'])
        self.assertTrue(self.decision(mono=50,signal=dict(connected=True,active=True),**args)['final_on'])

    def test_signal_loss_resets_stabilization(self):
        settings=timer(auto_timer_enabled=True,heat_call_min_off_seconds=0)
        args=dict(settings=settings,weather_settings={})
        self.decision(mono=0,signal=dict(connected=True,active=True),**args)
        self.decision(mono=25,signal=dict(connected=False,active=None),**args)
        self.assertIsNone(self.decision(mono=30,signal=dict(connected=True,active=True),**args)['final_on'])
        self.assertTrue(self.decision(mono=60,signal=dict(connected=True,active=True),**args)['final_on'])

    def test_monotonic_delay_is_independent_of_dst_wall_clock(self):
        settings=timer(auto_timer_enabled=True,heat_call_min_off_seconds=0)
        args=dict(settings=settings,weather_settings={},signal=dict(connected=True,active=True))
        self.decision(now=datetime(2026,10,25,0,59,50,tzinfo=UTC),mono=0,**args)
        self.assertTrue(self.decision(now=datetime(2026,10,25,1,0,20,tzinfo=UTC),mono=30,**args)['final_on'])


class IntegrationTests(unittest.TestCase):
    def test_invalid_configuration_blocks_both_timer_enabling_paths(self):
        ns=monitor_functions('set_advanced_timer_enabled','set_advanced_timer_test_mode',
            timer_configuration_error='bad file')
        for function in ('set_advanced_timer_enabled','set_advanced_timer_test_mode'):
            with self.assertRaises(ns['HTTPException']) as error:ns[function](True)
            self.assertEqual(error.exception.status_code,409)

    def run_engine_once(self, runtime, decision, commands, settings, fail_status=False):
        class StopLoop(BaseException): pass
        def sleep(_): raise StopLoop()
        def execute(action, **kwargs): commands.append((action,copy.deepcopy(kwargs['decision'])));return True
        def save():
            if fail_status: raise OSError('simulated status disk failure')
        ns=monitor_functions('advanced_timer_loop',advanced_timer_thread_started=False,
            time=SimpleNamespace(sleep=sleep),local_now=lambda:datetime.now(UTC),
            refresh_auto_timer_history=lambda now:None,heating_configuration_signature=lambda:'unchanged',
            compute_heating_decision=lambda now:copy.deepcopy(decision),
            heating_runtime=runtime,advanced_timer_lock=threading.Lock(),advanced_timer_settings=settings,
            execute_advanced_timer_action=execute,save_advanced_timer_settings=save)
        with self.assertRaises(StopLoop):ns['advanced_timer_loop']()

    def test_production_loop_persists_before_command_and_does_not_repeat_start(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime=HeatingRuntime(Path(directory)/'state.json')
            settings=timer();settings['schedule']['sunday'][16]=True
            now=datetime(2026,10,25,15,30,tzinfo=UTC)
            d=runtime.evaluate(base_decision(settings,weather(),{},now,ZONE,False),settings,now,0)
            commands=[]
            self.run_engine_once(runtime,d,commands,settings)
            self.assertEqual(len(commands),1);self.assertEqual(commands[0][0],'start')
            self.assertEqual(runtime.state['active_period'],list(d['period']))
            self.run_engine_once(runtime,d,commands,settings)
            self.assertEqual(len(commands),1)

    def test_production_loop_never_commands_when_data_or_signal_invalid(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime=HeatingRuntime(Path(directory)/'state.json');settings=timer()
            d=base_decision(settings,{}, {},datetime.now(UTC),ZONE,None)
            commands=[];self.run_engine_once(runtime,d,commands,settings)
            self.assertEqual(commands,[]);self.assertFalse(runtime.path.exists())

    def test_status_save_failure_does_not_repeat_an_accepted_start(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime=HeatingRuntime(Path(directory)/'state.json');settings=timer()
            settings['schedule']['sunday'][16]=True
            now=datetime(2026,10,25,15,30,tzinfo=UTC)
            d=runtime.evaluate(base_decision(settings,weather(),{},now,ZONE,False),settings,now,0)
            commands=[]
            self.run_engine_once(runtime,d,commands,settings,fail_status=True)
            self.run_engine_once(runtime,d,commands,settings,fail_status=True)
            self.assertEqual(len(commands),1)

    def test_activity_log_failure_does_not_report_command_failure(self):
        writes=[]
        class Burner:
            def getDataBase(self):return {'burner_on':object()}
            def setItem(self,*args):writes.append(args);return 'OK'
        class DB:
            def add_activity(self,*args,**kwargs):raise OSError('simulated log disk failure')
        ns=monitor_functions('execute_advanced_timer_action','advanced_timer_action_reason',
            advanced_timer_lock=threading.Lock(),advanced_timer_settings=timer(),
            heating_configuration_signature=lambda:'same',burner=Burner(),db=DB(),
            automatic_command_network_ready=lambda:(True,'ready'))
        self.assertTrue(ns['execute_advanced_timer_action']('start','same',dict(reason='Timer',final_on=True,source='timer')))
        self.assertEqual(len(writes),1)

    def test_repeated_state_observation_does_not_rewrite_disk(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime=HeatingRuntime(Path(directory)/'state.json');settings=timer()
            settings['schedule']['sunday'][16]=True
            now=datetime(2026,10,25,15,30,tzinfo=UTC)
            d=runtime.evaluate(base_decision(settings,weather(),{},now,ZONE,True),settings,now,0)
            self.assertTrue(runtime.before_command(d,now))
            modified=runtime.path.stat().st_mtime_ns
            runtime.acknowledge(d,True,now)
            self.assertTrue(runtime.before_command(d,now))
            self.assertEqual(runtime.path.stat().st_mtime_ns,modified)

    def test_command_log_uses_the_exact_engine_decision(self):
        ns=monitor_functions('advanced_timer_action_reason',get_heating_decision=lambda: {'reason':'wrong'})
        reason=ns['advanced_timer_action_reason']('stop',dict(reason='Summer Stop',final_on=False,source='summer-stop'))
        self.assertIn('Summer Stop',reason);self.assertIn('requested OFF',reason)

    def test_read_api_returns_engine_snapshot_without_advancing_state(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime=HeatingRuntime(Path(directory)/'state.json')
            d=dict(reason='Summer Stop',final_on=False,source='summer-stop',configuration_signature='same',evaluated_at=datetime.now(UTC).isoformat())
            runtime.last_decision=copy.deepcopy(d)
            ns=monitor_functions('get_heating_decision',heating_configuration_signature=lambda:'same',heating_runtime=runtime)
            result=ns['get_heating_decision']()
            self.assertEqual(result['reason'],d['reason']);self.assertFalse(result['final_on'])
            self.assertNotIn('configuration_signature',result);self.assertEqual(runtime.last_decision,d)
            self.assertFalse(runtime.path.exists())

    def test_configuration_signature_includes_schedule_weather_and_timezone(self):
        settings=timer();w=weather();zone=[ZONE]
        ns=monitor_functions('heating_configuration_signature',get_advanced_timer_settings=lambda:copy.deepcopy(settings),
                             weather_compensation_lock=threading.Lock(),weather_compensation_settings=w,get_timezone_name=lambda:zone[0])
        signature=ns['heating_configuration_signature']()
        settings['schedule']['monday'][2]=True
        self.assertNotEqual(signature,ns['heating_configuration_signature']())
        signature=ns['heating_configuration_signature']();w['active_after_minutes']=120
        self.assertNotEqual(signature,ns['heating_configuration_signature']())
        signature=ns['heating_configuration_signature']();zone[0]='UTC'
        self.assertNotEqual(signature,ns['heating_configuration_signature']())

    def test_changed_config_blocks_physical_write(self):
        class Burner:
            def setItem(self,*args):raise AssertionError('Must never access hardware')
        ns=monitor_functions('execute_advanced_timer_action',advanced_timer_lock=threading.Lock(),
            advanced_timer_settings=timer(),heating_configuration_signature=lambda:'changed',burner=Burner())
        self.assertFalse(ns['execute_advanced_timer_action']('start',expected_signature='old'))

    def test_weather_status_get_does_not_mutate_curve_or_summer_hysteresis(self):
        ns=monitor_functions('weather_active_curve','weather_summer_stop_active',
            time=SimpleNamespace(monotonic=lambda:100),_weather_curve_state_lock=threading.Lock(),
            _weather_curve_runtime_selection=2,_weather_curve_pending=None,_weather_curve_pending_since=None,
            _weather_summer_stop_runtime=False,WEATHER_CURVE_HYSTERESIS_C=0.3)
        curves=[dict(to_temp=t) for t in [12,8,7,6,5.5,5]]
        self.assertEqual(ns['weather_active_curve'](0,curves,update_state=False),2)
        self.assertEqual(ns['_weather_curve_runtime_selection'],2)
        ns['weather_summer_stop_active'](20,15,update_state=False)
        self.assertFalse(ns['_weather_summer_stop_runtime'])

    def test_all_modified_python_parses(self):
        for name in ('woody_monitor.py','heating_control.py','timer_period_safety.py'):
            ast.parse(Path(__file__).with_name(name).read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
