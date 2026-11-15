"""The automatic runner is exercised only against disposable fake checkouts."""
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from run_tests import run_suite, run_command, source_fingerprint, test_lock


class AutomationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / 'app.py').write_text('# disposable fixture')
        self.directory = self.root / 'test-results/automation'
        self.success = [('fixture', [sys.executable, '-c', 'print("isolated fixture")'])]

    def test_only_source_changes_trigger_a_run(self):
        before = source_fingerprint(self.root)
        for relative in ['data/private.json', 'backups/archive.py', 'test-results/output.py', '.env']:
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('must not affect source hash')
        self.assertEqual(before, source_fingerprint(self.root))
        with patch('run_tests.commands_for', return_value=self.success) as commands:
            self.assertEqual(run_suite(self.root, if_changed=True), 0)
            self.assertEqual(run_suite(self.root, if_changed=True), 0)
            self.assertEqual(commands.call_count, 1)
            (self.root / 'app.py').write_text('# changed source')
            self.assertEqual(run_suite(self.root, if_changed=True), 0)
            self.assertEqual(commands.call_count, 2)

    def test_failure_is_reported_and_stops_the_suite(self):
        failure = [('failure', [sys.executable, '-c', 'print("expected failure");raise SystemExit(3)'])] + self.success
        with patch('run_tests.commands_for', return_value=failure) as commands:
            self.assertEqual(run_suite(self.root, if_changed=True), 1)
            report = json.loads((self.directory / 'report.json').read_text())
            self.assertEqual(report['result'], 'failed')
            self.assertEqual(len(report['steps']), 1)
            self.assertIn('expected failure', report['failure_output'])
            self.assertTrue((self.directory / 'last-failure.json').is_file())
            self.assertEqual(run_suite(self.root, if_changed=True), 0)
            self.assertEqual(commands.call_count, 1)

    def test_force_reruns_an_unchanged_failed_source(self):
        with patch('run_tests.commands_for', return_value=[('failed', [sys.executable, '-c', 'raise SystemExit(2)'])]):
            self.assertEqual(run_suite(self.root), 1)
        with patch('run_tests.commands_for', return_value=self.success) as commands:
            self.assertEqual(run_suite(self.root), 0)
            self.assertEqual(commands.call_count, 1)

    def test_edit_during_run_is_not_mistaken_for_a_tested_new_version(self):
        change = [('edit', [sys.executable, '-c', 'from pathlib import Path;Path("app.py").write_text("# newer code")'])]
        with patch('run_tests.commands_for', return_value=change):
            self.assertEqual(run_suite(self.root, if_changed=True), 0)
        report = json.loads((self.directory / 'report.json').read_text())
        self.assertTrue(report['source_changed_during_run'])
        self.assertEqual(report['result'], 'superseded')
        with patch('run_tests.commands_for', return_value=self.success) as commands:
            run_suite(self.root, if_changed=True)
            self.assertEqual(commands.call_count, 1)

    def test_second_runner_skips_without_overwriting_results(self):
        with test_lock(self.directory) as acquired:
            self.assertTrue(acquired)
            with patch('run_tests.commands_for') as commands:
                self.assertEqual(run_suite(self.root), 0)
                commands.assert_not_called()
        self.assertFalse((self.directory / 'report.json').exists())

    def test_corrupt_state_does_not_disable_tests(self):
        self.directory.mkdir(parents=True)
        (self.directory / 'state.json').write_text('{broken')
        with patch('run_tests.commands_for', return_value=self.success) as commands:
            self.assertEqual(run_suite(self.root, if_changed=True), 0)
            self.assertEqual(commands.call_count, 1)

    def test_hung_step_is_terminated(self):
        start = time.monotonic()
        result, output = run_command([sys.executable, '-c', 'import time;time.sleep(30)'], self.root, 0.1)
        self.assertEqual(result, 124)
        self.assertIn('timed out', output)
        self.assertLess(time.monotonic()-start, 5)


if __name__ == '__main__':
    unittest.main()
