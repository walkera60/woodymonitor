"""Hardware-free tests for independent named and automatic schedules."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from timer_plans import change_plan, edit_plan, empty_schedule, normalize_plans, atomic_json


def config():
    schedule = empty_schedule(); schedule['monday'][7] = True
    return dict(schedule=schedule, enabled=True, test_mode=False, auto_timer_enabled=False, auto_timer_mode='history')


class PlanTests(unittest.TestCase):
    def test_legacy_migration_preserves_current_operation_and_is_idempotent(self):
        original = config(); normalized = normalize_plans(original)
        self.assertEqual(normalized['schedule'], original['schedule'])
        self.assertEqual(normalized['plans'][0]['name'], 'Min tidsplan')
        self.assertEqual(normalize_plans(normalized), normalized)
        self.assertNotIn('plans', original)

    def test_auto_never_overwrites_named_plans_and_disabling_returns_selected(self):
        data = normalize_plans(config()); manual = copy.deepcopy(data['plans'])
        data['auto_timer_enabled'] = True
        data['auto_schedule'] = empty_schedule(); data['auto_schedule']['tuesday'][20] = True
        data = normalize_plans(data)
        self.assertTrue(data['schedule']['tuesday'][20]); self.assertFalse(data['schedule']['monday'][7])
        self.assertEqual(data['plans'], manual)
        data = edit_plan(data, 'default', 'wednesday', 8, True)
        self.assertTrue(data['plans'][0]['schedule']['wednesday'][8])
        self.assertFalse(data['auto_schedule']['wednesday'][8])
        data['auto_timer_enabled'] = False; data = normalize_plans(data)
        self.assertTrue(data['schedule']['monday'][7]); self.assertTrue(data['schedule']['wednesday'][8])

    def test_five_plan_limit_and_duplicate_names(self):
        data = config()
        for index in range(4): data = change_plan(data, 'create', name='Plan ' + str(index))
        self.assertEqual(len(data['plans']), 5)
        with self.assertRaises(ValueError): change_plan(data, 'create', name='Too many')
        with self.assertRaises(ValueError): change_plan(data, 'rename', 'default', name=' plan 0 ')

    def test_named_plan_selection_changes_control_without_modifying_auto(self):
        data = change_plan(config(), 'create', name='Weekend', copy_from='default')
        new_id = data['plans'][-1]['id']
        data = edit_plan(data, new_id, reset=False); data = edit_plan(data, new_id, 'sunday', 10, True)
        auto = copy.deepcopy(data['auto_schedule']); data['auto_timer_enabled'] = True
        data = change_plan(data, 'select', new_id)
        self.assertFalse(data['auto_timer_enabled']); self.assertTrue(data['enabled'])
        self.assertTrue(data['schedule']['sunday'][10]); self.assertFalse(data['schedule']['monday'][7])
        self.assertEqual(data['auto_schedule'], auto)

    def test_delete_active_requires_explicit_deactivation_but_all_plans_can_be_deleted(self):
        data = normalize_plans(config())
        with self.assertRaises(ValueError): change_plan(data, 'delete', 'default')
        data['enabled'] = False; data = change_plan(data, 'delete', 'default')
        self.assertEqual(data['plans'], []); self.assertIsNone(data['selected_plan_id'])
        self.assertEqual(data['schedule'], empty_schedule())

    def test_deleting_manual_plan_does_not_stop_auto_or_change_its_schedule(self):
        data = normalize_plans(config()); data['auto_timer_enabled'] = True
        before = copy.deepcopy(data['auto_schedule'])
        data = change_plan(data, 'delete', 'default')
        self.assertTrue(data['auto_timer_enabled']); self.assertEqual(data['schedule'], before)

    def test_copy_auto_and_names_are_data_not_markup(self):
        data = normalize_plans(config())
        data = change_plan(data, 'create', name='<b>Vinter</b>', copy_from='auto')
        self.assertEqual(data['plans'][-1]['schedule'], data['auto_schedule'])
        self.assertEqual(data['plans'][-1]['name'], '<b>Vinter</b>')
        for name in ('', ' ', 'x' * 61, 'bad\nname'):
            with self.assertRaises(ValueError): change_plan(data, 'create', name=name)

    def test_invalid_schedule_or_selection_rejected(self):
        for mutate in (lambda d: d.update(selected_plan_id='missing'),
                       lambda d: d['plans'][0]['schedule']['monday'].__setitem__(0, 1),
                       lambda d: d.update(auto_schedule={})):
            data = normalize_plans(config()); mutate(data)
            with self.assertRaises(ValueError): normalize_plans(data)

    def test_atomic_save_survives_replace_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'plans.json'; atomic_json(path, {'old': True})
            with patch('timer_plans.os.replace', side_effect=OSError('disk failure')):
                with self.assertRaises(OSError): atomic_json(path, {'new': True})
            self.assertEqual(json.loads(path.read_text()), {'old': True})
            self.assertEqual(len(list(Path(directory).iterdir())), 1)


if __name__ == '__main__': unittest.main()
