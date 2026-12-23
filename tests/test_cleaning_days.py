"""Cleaning elapsed days and persistence regressions; no live writes."""
import copy
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cleaning_indicator import cleaning_days, cleaning_snapshot, normalize_settings, record_cleaning
from test_cleaning_indicator import ApiTests

UTC = timezone.utc
CLEAN = datetime(2026, 11, 21, 10, 56, 16, 774493, tzinfo=UTC)

class DaysTests(unittest.TestCase):
    def test_calendar_days_at_local_midnight(self):
        for elapsed, expected in [(0,0),(12,0),(14,1),(24,1),(44,2),(48,2)]:
            self.assertEqual(cleaning_days(CLEAN.isoformat(), CLEAN+timedelta(hours=elapsed)), expected)
        midnight=datetime(2026,11,22,tzinfo=UTC)
        self.assertEqual(cleaning_days(CLEAN.isoformat(),midnight-timedelta(microseconds=1)),0)
        self.assertEqual(cleaning_days(CLEAN.isoformat(),midnight),1)
        self.assertEqual(cleaning_days(None,CLEAN),None)
        self.assertEqual(cleaning_days('invalid',CLEAN),None)
        self.assertEqual(cleaning_days(CLEAN.isoformat(),CLEAN-timedelta(days=1)),0)

    def test_timezone_offsets_and_dst_use_calendar_days(self):
        now = CLEAN+timedelta(hours=48)
        for zone in [UTC,ZoneInfo('Europe/Copenhagen'),ZoneInfo('America/New_York')]:
            self.assertEqual(cleaning_days(CLEAN.astimezone(zone).isoformat(),now.astimezone(zone)),2)
        for start,end,expected in [('2026-03-28T12:00:00+01:00','2026-03-29T12:00:00+02:00',1),
                                   ('2026-10-24T12:00:00+02:00','2026-10-25T12:00:00+01:00',1)]:
            self.assertEqual(cleaning_days(start,datetime.fromisoformat(end)),expected)

    def test_separate_resets_and_calibration_do_not_change_other_date(self):
        settings=record_cleaning({'last_cleaning':None},'both',CLEAN)
        settings=record_cleaning(settings,'grate',CLEAN+timedelta(days=1))
        original=copy.deepcopy(settings)
        now=CLEAN+timedelta(days=2)
        for reference in [None,{'learned_at':now.isoformat(),'temperature_c':100}]:
            settings['components']['boiler']['reference']=reference
            result=cleaning_snapshot(settings,now)
            self.assertEqual(result['components']['boiler']['cleaning_days'],2)
            self.assertEqual(result['components']['grate']['cleaning_days'],1)
            self.assertEqual(result['history'],original['history'])
            self.assertEqual(result['components']['boiler']['last_cleaning'],CLEAN.isoformat())
        self.assertNotIn('cleaning_days',settings['components']['boiler'])

class PersistenceTests(ApiTests):
    def test_settings_api_and_cached_analysis_cross_boundary_without_reset(self):
        from test_heating_control import monitor_functions
        from types import SimpleNamespace
        settings=record_cleaning({'last_cleaning':None,'interval_days':10},'both',CLEAN)
        self.ns['cleaning_settings']=settings
        cached={'references':{},'components':copy.deepcopy(settings['components'])}
        self.ns['cleaning_analyzer'].evaluate=lambda *args:copy.deepcopy(cached)
        clock={'now':datetime(2026,11,23,tzinfo=UTC)-timedelta(microseconds=1)}
        fake=SimpleNamespace(now=lambda zone:clock['now'])
        self.ns['datetime']=fake
        api=monitor_functions('get_cleaning_settings_api',get_cleaning_settings=self.ns['get_cleaning_settings'],
                              cleaning_snapshot=cleaning_snapshot,datetime=fake,get_timezone=lambda:UTC)
        for expected in [1,2]:
            self.assertEqual(api['get_cleaning_settings_api']()['components']['boiler']['cleaning_days'],expected)
            self.assertEqual(self.ns['get_cleaning_analysis_api']()['components']['boiler']['cleaning_days'],expected)
            clock['now']+=timedelta(microseconds=1)
        self.assertEqual(self.ns['get_cleaning_settings'](),settings)
        self.assertNotIn('cleaning_days',cached['components']['boiler'])

    def test_restart_and_reference_learning_preserve_dates_and_history(self):
        settings=record_cleaning({'last_cleaning':None,'interval_days':10},'both',CLEAN)
        settings=record_cleaning(settings,'grate',CLEAN+timedelta(days=1))
        self.ns['cleaning_settings']=copy.deepcopy(settings)
        self.ns['save_cleaning_settings']()
        before=self.path.read_bytes()
        self.ns['cleaning_settings']=normalize_settings({'last_cleaning':None,'interval_days':30})
        self.ns['load_cleaning_settings']()
        self.assertEqual(self.ns['get_cleaning_settings'](),settings)
        self.assertEqual(self.path.read_bytes(),before)
        def evaluate(snapshot,now):
            return {'references':{'boiler':{'learned_at':now.isoformat()}},
                    'components':copy.deepcopy(snapshot['components'])}
        self.ns['cleaning_analyzer'].evaluate=evaluate
        self.ns['get_cleaning_analysis_api']()
        saved=json.loads(self.path.read_text())
        self.assertEqual(saved['history'],settings['history'])
        for name in ('boiler','grate'):
            self.assertEqual(saved['components'][name]['last_cleaning'],settings['components'][name]['last_cleaning'])
            self.assertNotIn('cleaning_days',saved['components'][name])
        self.ns['load_cleaning_settings']()
        result=cleaning_snapshot(self.ns['get_cleaning_settings'](),CLEAN+timedelta(hours=48))
        self.assertEqual([result['components'][n]['cleaning_days'] for n in ('boiler','grate')],[2,1])

if __name__=='__main__': unittest.main()
