"""Isolated cleaning-model/API regressions; no controller or production writes."""
import copy
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cleaning_indicator import (CleaningAnalyzer, analyze_component, chute_safety, forecast,
    learn_reference, matched_delta, normalize_settings, record_cleaning, stable_blocks, read_history, calibration_progress, cleaning_days, cleaning_snapshot, retain_cycle_index)
from test_heating_control import monitor_functions

UTC = timezone.utc
START = datetime(2026, 1, 1, tzinfo=UTC)


def block(at, rise=0, power=50, **extra):
    return dict(t=at.timestamp(), power=power, boiler_temp=65, outside_temp=5,
                runtime_minutes=120, boiler_return_temp=50, oxygen=10,
                smoke_temp=100+.5*(power-50)+rise,
                chute_temp=30+.1*(power-50)+rise, **extra)


def series(days=12, rate=1):
    return [block(START+timedelta(days=day, minutes=10*i), rise=max(0,day)*rate)
            for day in range(days+1) for i in range(48)]


class ModelTests(unittest.TestCase):
    def test_legacy_date_is_retained_without_inventing_two_cleanings(self):
        original = {'last_cleaning':START.isoformat(), 'interval_days':30}
        result = normalize_settings(original)
        self.assertEqual(result['last_cleaning'], original['last_cleaning'])
        self.assertIsNone(result['components']['boiler']['last_cleaning'])
        self.assertIsNone(result['components']['grate']['last_cleaning'])
        self.assertEqual(result['history'][0]['target'], 'legacy')
        self.assertNotIn('components', original)

    def test_independent_and_both_registration(self):
        settings = normalize_settings({'last_cleaning':None, 'interval_days':30})
        settings = record_cleaning(settings, 'both', START)
        self.assertEqual(settings['components']['boiler'], settings['components']['grate'])
        settings['components']['boiler']['reference'] = {'example':True}
        settings = record_cleaning(settings, 'grate', START+timedelta(days=1))
        self.assertEqual(settings['components']['boiler']['reference'], {'example':True})
        self.assertIsNone(settings['components']['grate']['reference'])
        self.assertEqual(len(settings['history']), 2)
        with self.assertRaises(ValueError):
            record_cleaning(settings, 'unknown', START)

    def test_no_documented_cleaning_or_no_reference_means_learning(self):
        for component in [{}, {'last_cleaning': START.isoformat()}]:
            result, reference = analyze_component('boiler', component, [], START+timedelta(days=5))
            self.assertEqual(result['status'], 'learning')
            self.assertIsNone(result['percent'])
            self.assertIsNone(result['forecast'])

    def test_calibration_progress_requires_blocks_and_six_stable_hours(self):
        rows = [block(START + timedelta(minutes=10*i)) for i in range(19)]
        progress = calibration_progress(rows, 'smoke_temp', START, START + timedelta(hours=3))
        self.assertEqual(progress['stable_blocks'], 19)
        self.assertEqual(progress['elapsed_hours'], 3.0)
        self.assertEqual(progress['progress_percent'], 50)
        self.assertFalse(progress['complete'])
        grate = calibration_progress(rows, 'chute_temp', START, START + timedelta(hours=3))
        self.assertEqual(grate['sensor'], 'chute_temp')
        self.assertEqual(calibration_progress(rows, 'missing_sensor', START, START + timedelta(hours=3))['stable_blocks'], 0)

    def test_new_clean_cycle_uses_short_indexed_history_window(self):
        cleaned = START + timedelta(days=10)
        now = cleaned + timedelta(hours=1)
        settings = record_cleaning({'last_cleaning': None, 'interval_days': 30}, 'both', cleaned)
        analyzer = CleaningAnalyzer('not-opened-when-history-is-mocked.db')
        with patch('cleaning_indicator.read_history', return_value=[]) as read:
            analyzer.evaluate(settings, now)
        self.assertEqual(read.call_count, 1)
        self.assertEqual(read.call_args.args[1], cleaned - timedelta(minutes=40))
        self.assertEqual(read.call_args.args[2], now)

    def test_reference_uses_earliest_six_hours_and_freezes(self):
        rows = series()
        reference = learn_reference(rows, 'smoke_temp', START, START+timedelta(days=12))
        self.assertEqual(reference['temperature_c'], 100)
        self.assertEqual(len(reference['samples']), 37)
        component = {'last_cleaning':START.isoformat(), 'reference':reference}
        _, kept = analyze_component('boiler', component, rows, START+timedelta(days=12,hours=8))
        self.assertEqual(reference, kept)

    def test_power_is_corrected_and_different_conditions_are_rejected(self):
        baseline = [block(START+timedelta(minutes=i*10), power=power)
                    for i in range(40) for power in [40,50,60]]
        reference = learn_reference(baseline, 'smoke_temp', START, START+timedelta(days=1))
        # Same sensor increase caused entirely by power is not fouling.
        self.assertEqual(matched_delta(block(START+timedelta(days=2), power=60), reference, 'smoke_temp'), 0)
        for key, value in [('power',90), ('boiler_temp',80), ('outside_temp',25),
                           ('runtime_minutes',60), ('boiler_return_temp',70), ('oxygen',20)]:
            row = block(START+timedelta(days=2))
            row[key] = value
            self.assertIsNone(matched_delta(row, reference, 'smoke_temp'), key)

    def test_separate_indices_forecasts_and_rounded_percentages(self):
        rows = series(rate=.5)
        component = {'last_cleaning': START.isoformat()}
        now = START+timedelta(days=12,hours=8)
        boiler, _ = analyze_component('boiler', component, rows, now)
        grate, _ = analyze_component('grate', component, rows, now)
        self.assertEqual(boiler['percent'], 30)
        self.assertEqual(grate['percent'], 75)
        self.assertEqual(boiler['status'], 'normal')
        self.assertEqual(grate['status'], 'approaching')
        self.assertEqual(boiler['corrected_current_c'],106)
        self.assertEqual(grate['corrected_current_c'],36)
        self.assertEqual(boiler['trend_c_per_day'], .5)
        self.assertIsNotNone(boiler['forecast'])
        self.assertIsNotNone(grate['forecast'])

    def test_sustained_rise_recommends_cleaning(self):
        rows = series(rate=2)
        result, _ = analyze_component('boiler', {'last_cleaning':START.isoformat()}, rows,
                                      START+timedelta(days=12,hours=8))
        self.assertEqual(result['percent'], 100)
        self.assertEqual(result['status'], 'recommended')
        self.assertIsNone(result['forecast'])

    def test_short_spike_does_not_increase_index(self):
        rows = series(rate=0)
        rows[-1]['smoke_temp'] += 50
        result, _ = analyze_component('boiler', {'last_cleaning':START.isoformat()}, rows,
                                      START+timedelta(days=12,hours=8))
        self.assertEqual(result['percent'],0)
        self.assertIsNone(result['forecast'])

    def test_stale_or_sparse_current_data_does_not_predict(self):
        for now in [START+timedelta(days=14), START+timedelta(days=1,hours=8)]:
            rows = series(days=0)
            result, _ = analyze_component('grate', {'last_cleaning':START.isoformat()}, rows, now)
            self.assertIsNone(result['percent'])
            self.assertIsNone(result['forecast'])

    def test_flat_short_noisy_and_distant_trends_do_not_predict(self):
        for values in [[0]*14, list(range(5)), [0,5,-2,8,-3,1,0,9,-2,5], [i*.01 for i in range(14)]]:
            _, prediction = forecast({i:[v]*6 for i,v in enumerate(values)}, values[-1], 20)
            self.assertIsNone(prediction)

    def test_startup_gaps_instability_duplicate_samples_and_sentinels(self):
        rows = []
        for minute in range(120):
            row = dict(block(START+timedelta(minutes=minute)), timestamp=(START+timedelta(minutes=minute)).isoformat(), alarm=None)
            rows.extend([row,dict(row)])
        blocks = stable_blocks(rows)
        self.assertEqual(len(blocks),9)  # Warm-up removes first 30 minutes; duplicates don't improve confidence.
        self.assertTrue(all(b['t'] >= (START+timedelta(minutes=30)).timestamp() for b in blocks))
        invalid = [dict(r,chute_temp=999) for r in rows]
        self.assertTrue(all('chute_temp' not in b for b in stable_blocks(invalid)))
        alarm = [dict(r,alarm=1) for r in rows]
        self.assertEqual(stable_blocks(alarm), [])
        unstable = [dict(r,power=10 if i%2 else 100) for i,r in enumerate(rows[::2])]
        self.assertEqual(stable_blocks(unstable), [])
        gapped = rows[:80] + rows[160:]
        self.assertLess(len(stable_blocks(gapped)),len(blocks))

    def test_safety_and_sensor_fault_are_distinct_from_cleaning(self):
        original = {'connected':True,'values':{'chute_temp':75,'chute_temp_max':70,'alarm':'Controller alarm'}}
        snapshot = copy.deepcopy(original)
        self.assertEqual(chute_safety(original)['kind'],'safety')
        self.assertEqual(chute_safety({'connected':True,'values':{'chute_temp':'75.0','chute_temp_max':'70'}})['kind'],'safety')
        self.assertEqual(original,snapshot)
        original['values']['chute_temp']=999
        self.assertEqual(chute_safety(original)['kind'],'sensor')
        original['values']['chute_temp']=160
        self.assertEqual(chute_safety(original)['kind'],'safety')
        original['values']['chute_temp']=50
        self.assertEqual(chute_safety(original,{'temperature_c':30})['kind'],'safety')
        original['connected']=False
        self.assertIsNone(chute_safety(original))
        original.update(connected=True,timestamp=START.isoformat())
        self.assertIsNone(chute_safety(original, now=START+timedelta(hours=1)))

    def test_read_only_history_and_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'history.db'
            with closing(sqlite3.connect(path)) as conn, conn:
                conn.execute('CREATE TABLE measurements(timestamp TEXT,parameter TEXT,value REAL)')
                conn.execute('CREATE INDEX idx_measurements_time ON measurements(timestamp)')
                for minute in range(90):
                    at=(START+timedelta(minutes=minute)).isoformat()
                    conn.executemany('INSERT INTO measurements VALUES(?,?,?)',
                        [(at,k,v) for k,v in block(START).items() if k != 't' and k != 'runtime_minutes'])
            self.assertEqual(len(read_history(path, START, START+timedelta(days=1))),6)
            settings=record_cleaning({'last_cleaning':None}, 'both', START)
            analyzer=CleaningAnalyzer(path)
            with patch('cleaning_indicator.read_history',return_value=series()) as read:
                analyzer.evaluate(settings,START+timedelta(days=12,hours=8))
                analyzer.evaluate(settings,START+timedelta(days=12,hours=8))
                self.assertEqual(read.call_count,1)
                settings=record_cleaning(settings,'grate',START+timedelta(days=13))
                analyzer.evaluate(settings,START+timedelta(days=13,hours=8))
                self.assertEqual(read.call_count,2)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/'cleaning.json'
        self.settings = normalize_settings({'last_cleaning':None,'interval_days':30})
        self.ns = monitor_functions('register_cleaning','save_cleaning_settings','get_cleaning_settings',
            'load_cleaning_settings','get_cleaning_analysis_api',
            cleaning_settings=self.settings, cleaning_settings_lock=threading.Lock(),
            CLEANING_SETTINGS_FILE=str(self.path), DEFAULT_CLEANING_INTERVAL_DAYS=30,
            normalize_settings=normalize_settings, record_cleaning=record_cleaning,
            chute_safety=chute_safety, cleaning_snapshot=cleaning_snapshot, retain_cycle_index=retain_cycle_index, get_timezone=lambda: UTC, sqlite3=sqlite3, state_lock=threading.Lock(),
            live_data={'connected':True,'values':{'chute_temp':75,'chute_temp_max':70}},
            cleaning_analyzer=SimpleNamespace(evaluate=lambda *a: {
                'references':{}, 'components':{'grate':{'percent':80,'forecast':{'latest_days':7}}}}))

    def test_registration_persistence_and_legacy_migration(self):
        self.path.write_text('{"last_cleaning":"2026-01-01T00:00:00+00:00","interval_days":10}')
        self.ns['load_cleaning_settings']()
        result=self.ns['register_cleaning']('both')
        self.assertEqual(result['components']['boiler']['last_cleaning'],result['components']['grate']['last_cleaning'])
        self.assertEqual(result['history'][0]['target'],'legacy')
        self.ns['cleaning_settings']=normalize_settings({'last_cleaning':None})
        self.ns['load_cleaning_settings']()
        self.assertEqual(self.ns['get_cleaning_settings'](),result)

    def test_failed_registration_is_rolled_back(self):
        self.ns['save_cleaning_settings']=lambda: (_ for _ in ()).throw(OSError('simulated write failure'))
        with self.assertRaises(OSError):
            self.ns['register_cleaning']('both')
        self.assertEqual(self.ns['get_cleaning_settings'](),self.settings)

    def test_safety_suppresses_percentage_forecast_and_preserves_controller_alarm(self):
        self.ns['live_data']['values']['alarm']='Real controller alarm'
        result=self.ns['get_cleaning_analysis_api']()
        self.assertEqual(result['components']['grate']['status'],'check')
        self.assertIsNone(result['components']['grate']['percent'])
        self.assertIsNone(result['components']['grate']['forecast'])
        self.assertEqual(self.ns['live_data']['values']['alarm'],'Real controller alarm')

    def test_cycle_peak_persists_across_restart_and_only_resets_target(self):
        self.ns['cleaning_settings']=record_cleaning(self.settings, 'both', START)
        self.ns['live_data']['connected']=False
        def evaluate(snapshot, now):
            return {'references': {}, 'components': {
                'boiler': {'status':'normal','percent':raw[0], 'forecast':{'latest_days':7}},
                'grate': {'status':'normal','percent':raw[1]}}}
        raw=[45,35]
        self.ns['cleaning_analyzer'].evaluate=evaluate
        self.ns['get_cleaning_analysis_api']()
        self.ns['load_cleaning_settings']()
        self.assertEqual(self.ns['cleaning_settings']['components']['boiler']['peak_percent'],45)
        raw[:]=[20,10]
        result=self.ns['get_cleaning_analysis_api']()['components']
        self.assertEqual(result['boiler']['percent'],45)
        self.assertEqual(result['boiler']['measurement_percent'],20)
        self.assertTrue(result['boiler']['retained'])
        self.assertIsNone(result['boiler']['forecast'])
        self.assertEqual(result['grate']['percent'],35)
        self.ns['register_cleaning']('grate')
        self.assertNotIn('peak_percent',self.ns['cleaning_settings']['components']['grate'])
        self.assertEqual(self.ns['cleaning_settings']['components']['boiler']['peak_percent'],45)

    def test_cycle_peak_does_not_increase_from_safety_or_missing_data(self):
        component={'last_cleaning':START.isoformat(),'peak_percent':60}
        result={'status':'recommended','percent':100}
        self.assertFalse(retain_cycle_index(component,result,blocked=True))
        self.assertEqual(component['peak_percent'],60)
        result={'status':'waiting','percent':None,'reason':'No comparable data'}
        self.assertFalse(retain_cycle_index(component,result))
        self.assertEqual(result['percent'],60)
        self.assertTrue(result['retained'])
        self.assertIsNone(result['measurement_percent'])
        result={'status':'approaching','percent':80}
        self.assertTrue(retain_cycle_index(component,result))
        self.assertEqual(component['peak_percent'],80)
        self.assertFalse(result['retained'])

    def test_reference_from_old_cycle_is_not_saved(self):
        def evaluate(snapshot, now):
            self.ns['register_cleaning']('grate')
            return {'references':{'grate':{'old':True}}, 'components':{'grate':{}}}
        self.ns['cleaning_analyzer'].evaluate=evaluate
        with self.assertRaises(Exception) as caught:
            self.ns['get_cleaning_analysis_api']()
        self.assertEqual(caught.exception.status_code, 409)
        self.assertIsNone(self.ns['get_cleaning_settings']()['components']['grate']['reference'])

    def test_reference_save_failure_rolls_back(self):
        def evaluate(snapshot, now):
            return {'references':{'grate':{'new':True}},'components':{'grate':{}}}
        self.ns['cleaning_analyzer'].evaluate=evaluate
        self.ns['save_cleaning_settings']=lambda: (_ for _ in ()).throw(OSError('simulated disk failure'))
        with self.assertRaises(Exception):
            self.ns['get_cleaning_analysis_api']()
        self.assertIsNone(self.ns['get_cleaning_settings']()['components']['grate']['reference'])


if __name__ == '__main__':
    unittest.main()
