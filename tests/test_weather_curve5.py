"""Hardware-free Curve 5 API, persistence and selection regressions."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_heating_control import monitor_functions


class Curve5Tests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'weather.json'
        self.ns = monitor_functions(
            'default_weather_curves', 'validate_weather_curves',
            'load_weather_compensation_settings', 'save_weather_compensation_settings',
            'set_weather_compensation_config', 'get_weather_compensation_api',
            'weather_active_curve',
            WEATHER_COMPENSATION_FILE=str(self.path),
            weather_compensation_lock=threading.Lock(),
            weather_configuration_error=None,
            calculate_weather_compensation=lambda **kw: {},
            db=SimpleNamespace(add_activity=lambda *args: None),
            _weather_curve_state_lock=threading.Lock(),
            _weather_curve_runtime_selection=None,
            _weather_curve_pending=None, _weather_curve_pending_since=None,
            WEATHER_CURVE_FAST_CHANGE_C=1.0, WEATHER_CURVE_DELAY_SECONDS=600,
        )
        self.settings = dict(enabled=True, preview_mode=False, summer_stop_temp=18,
                             curves=self.ns['default_weather_curves']())
        self.ns['weather_compensation_settings'] = self.settings

    def assert_linked(self, curves, temperature):
        self.assertEqual(curves[4]['to_temp'], temperature)
        self.assertEqual(curves[5]['to_temp'], temperature)

    def api_update(self, nonstop, stale_curve5):
        params = dict(summer_stop_temp=18, curve6_to=nonstop)
        for i, curve in enumerate(self.settings['curves'][:5], 1):
            params.update({f'curve{i}_to': curve['to_temp'],
                           f'curve{i}_before': curve['before_minutes'],
                           f'curve{i}_after': curve['after_minutes']})
        params['curve5_to'] = stale_curve5
        return self.ns['set_weather_compensation_config'](**params)

    def test_defaults_and_legacy_file_normalize_without_changing_other_settings(self):
        self.assert_linked(self.settings['curves'], 5)
        self.settings['curves'][4]['to_temp'] = 5.5
        original = copy.deepcopy(self.settings)
        self.path.write_text(json.dumps(original))
        self.ns['load_weather_compensation_settings']()
        self.assertIsNone(self.ns['weather_configuration_error'])
        expected = copy.deepcopy(original['curves'])
        expected[4]['to_temp'] = 5
        self.assertEqual(self.settings['curves'], expected)
        self.assertTrue(self.settings['enabled'])
        self.assertFalse(self.settings['preview_mode'])

    def test_api_ignores_stale_curve5_and_survives_save_and_restart(self):
        for nonstop, stale in [(4.5, 79), (5.5, -50), (-2, -2)]:
            with self.subTest(nonstop=nonstop, stale=stale):
                before = copy.deepcopy(self.settings['curves'])
                result = self.api_update(nonstop, stale)
                self.assert_linked(result['settings']['curves'], nonstop)
                self.assertEqual(self.settings['curves'][:4], before[:4])
                self.assertEqual(self.settings['curves'][4]['after_minutes'], 120)
                self.assertTrue(self.settings['curves'][5]['full_day'])
                saved = json.loads(self.path.read_text())
                self.assert_linked(saved['curves'], nonstop)
                # Recreate startup defaults before loading the persisted settings.
                self.settings.update(enabled=False, preview_mode=True,
                                     curves=self.ns['default_weather_curves']())
                self.ns['load_weather_compensation_settings']()
                self.assertEqual(self.settings['curves'], saved['curves'])
                self.assertIsNone(self.ns['weather_configuration_error'])

    def test_save_also_repairs_stale_in_memory_value(self):
        self.settings['curves'][4]['to_temp'] = 5.5
        with self.ns['weather_compensation_lock']:
            self.ns['save_weather_compensation_settings']()
        self.assert_linked(self.settings['curves'], 5)
        self.assert_linked(json.loads(self.path.read_text())['curves'], 5)

    def test_api_rejects_nonstop_at_or_above_curve4_without_writing(self):
        original = copy.deepcopy(self.settings)
        for nonstop in [6, 7, float('nan'), float('inf'), -61, 81]:
            with self.subTest(nonstop=nonstop):
                with self.assertRaises(self.ns['HTTPException']):
                    self.api_update(nonstop, 5.5)
                self.assertEqual(self.settings, original)
                self.assertFalse(self.path.exists())

    def test_curve5_interval_and_nonstop_boundary_are_unchanged(self):
        curves = self.settings['curves']
        for temperature, expected in [(13, 1), (10, 2), (7.5, 3), (6.5, 4),
                                      (5.75, 5), (5.01, 5), (5, 6), (0, 6)]:
            self.ns['_weather_curve_runtime_selection'] = None
            self.assertEqual(self.ns['weather_active_curve'](temperature, curves), expected)

    def test_boundary_delay_and_fast_transition_are_preserved(self):
        curves = self.settings['curves']
        self.ns['_weather_curve_runtime_selection'] = 5
        with patch('time.monotonic', return_value=100):
            self.assertEqual(self.ns['weather_active_curve'](4.9, curves), 5)
        with patch('time.monotonic', return_value=699):
            self.assertEqual(self.ns['weather_active_curve'](4.9, curves), 5)
        with patch('time.monotonic', return_value=700):
            self.assertEqual(self.ns['weather_active_curve'](4.9, curves), 6)
        with patch('time.monotonic', return_value=701):
            self.assertEqual(self.ns['weather_active_curve'](6, curves), 5)


if __name__ == '__main__':
    unittest.main()
