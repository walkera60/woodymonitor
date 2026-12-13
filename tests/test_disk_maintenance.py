"""Destructive-path tests use disposable Git checkouts only."""
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from unittest.mock import Mock
import ast

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.backup_rotation import artifact_candidates, maintenance_locks, run_maintenance, retention
from maintenance_status import get_maintenance_status, read_maintenance, write_maintenance


class DiskMaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)
        (self.root / '.gitignore').write_text('test-results/\ntmp/\ndata/\nbackups/\nlogs/\n')
        (self.root / 'data').mkdir()

    def old_file(self, name, age=10):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('preserve unless explicitly eligible')
        stamp = time.time()-age*86400
        os.utime(path, (stamp, stamp))
        return path

    def test_allowlist_ages_git_and_symlink_protection(self):
        eligible = self.old_file('test-results/old.log')
        self.old_file('test-results/recent.log', age=1)
        tracked = self.old_file('test-results/tracked.png')
        subprocess.run(['git', 'add', '-f', str(tracked)], cwd=self.root, check=True)
        for name in ['test-results/state.json', 'test-results/report.json',
                     'test-results/last-failure.json', 'test-results/cron.log',
                     'test-results/unknown.json', 'test-results/source.py', 'tmp/keep.log',
                     'data/woody.db']:
            self.old_file(name)
        transient = self.old_file('tmp/old.tmp', age=3)
        target = self.old_file('outside.log')
        (self.root / 'test-results/link.log').symlink_to(target)
        (self.root / 'test-results/linked-dir').symlink_to(self.root / 'data')
        self.assertEqual({p for p, _ in artifact_candidates(self.root)}, {eligible, transient})

    def test_directory_symlink_is_rejected(self):
        (self.root / 'test-results').symlink_to(self.root / 'data')
        with self.assertRaises(ValueError):
            artifact_candidates(self.root)

    def test_cleanup_never_overlaps_test_or_backup_lock(self):
        for relative in ['test-results/automation/.lock', 'backups/managed/.lock']:
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('a') as stream:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with maintenance_locks(self.root) as acquired:
                    self.assertFalse(acquired)

    def test_preview_then_apply_and_read_only_api(self):
        candidate = self.old_file('test-results/old.log')
        self.assertEqual(run_maintenance(self.root)['status'], 'preview')
        self.assertTrue(candidate.exists())
        result = run_maintenance(self.root, apply=True)
        self.assertFalse(candidate.exists())
        self.assertGreater(result['freed_bytes'], 0)
        before = (self.root / 'data/maintenance_status.json').read_bytes()
        status = get_maintenance_status(self.root)
        self.assertEqual(status['cleanup_status'], 'success')
        self.assertEqual(before, (self.root / 'data/maintenance_status.json').read_bytes())

    def test_pressure_is_rate_limited_even_after_failed_attempt(self):
        disk = dict(used_percent=75, level='cleanup')
        with patch('tools.backup_rotation.disk_status', return_value=disk):
            self.assertEqual(run_maintenance(self.root, apply=True, monitor=True)['status'], 'success')
            self.assertEqual(run_maintenance(self.root, apply=True, monitor=True)['status'], 'checked')
            state = read_maintenance(self.root)
            state['last_pressure_attempt_at'] = (datetime.now(timezone.utc)-timedelta(hours=7)).isoformat()
            write_maintenance(self.root, state)
            with patch('tools.backup_rotation.artifact_candidates', side_effect=RuntimeError('test')):
                with self.assertRaises(RuntimeError):
                    run_maintenance(self.root, apply=True, monitor=True)
            self.assertEqual(run_maintenance(self.root, apply=True, monitor=True)['status'], 'checked')

    def test_thresholds_match_df_and_show_critical(self):
        from maintenance_status import disk_status
        for used, level in [(69, 'normal'), (70, 'cleanup'), (80, 'warning'), (90, 'critical')]:
            fake = type('Disk', (), dict(f_blocks=105, f_bfree=105-used, f_bavail=100-used, f_frsize=4096))()
            with patch('maintenance_status.os.statvfs', return_value=fake):
                self.assertEqual(disk_status(self.root)['level'], level)

    def test_five_regular_prechange_and_pinned_always_survive(self):
        now = datetime.now(timezone.utc)
        entries = [dict(archive=str(i), kind='prechange', pinned=False, _date=now-timedelta(days=i)) for i in range(12)]
        entries.append(dict(archive='pinned', kind='prechange', pinned=True, _date=now-timedelta(days=100)))
        self.assertEqual({e['archive'] for e in retention(entries)}, {str(i) for i in range(5,12)})

    def test_api_adds_critical_alarm_without_directory_scan(self):
        root = Path(__file__).resolve().parents[1]
        module = ast.parse((root / 'woody_monitor.py').read_bytes())
        node = next(n for n in module.body if isinstance(n, ast.FunctionDef) and n.name == 'get_system_info')
        node.decorator_list = []
        tree = ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[]))
        namespace = dict(datetime=datetime, timezone=timezone, timedelta=timedelta, BASE_DIR=self.root,
                         SD_STORAGE_WARNING_PERCENT=80, storage_warning_state={'active': False}, db=Mock(),
                         logger=Mock(), _format_duration=str, _format_bytes=str,
                         _wifi_uptime_seconds=lambda *_: None,
                         get_backup_status=lambda *_: {},
                         get_maintenance_status=lambda *_: {'application_size_bytes': 123},
                         disk_status=lambda *_: dict(total_bytes=100, free_bytes=9, used_bytes=91, used_percent=91),
                         _directory_size=Mock(side_effect=AssertionError('API must not scan')))
        exec(compile(tree, '<system-api-test>', 'exec'), namespace)
        with patch('subprocess.run', return_value=Mock(stdout='test-wifi')):
            status = namespace['get_system_info']()
        self.assertTrue(status['storage_critical'])
        self.assertEqual(status['storage_level'], 'critical')
        self.assertEqual(status['application_size_bytes'], 123)
        namespace['_directory_size'].assert_not_called()

    def test_only_marked_expired_flat_pending_backups_qualify(self):
        from tools.backup_rotation import pending_candidates, OWNER
        name = 'woody-prechange-20261101T120000Z-12345678.tar.gz'
        marked = self.root / 'backups/managed/.pending-owned'
        marker = self.old_file('backups/managed/.pending-owned/.owner.json')
        marker.write_text(json.dumps(dict(owner=OWNER, archive=name)))
        old = time.time()-3*86400
        os.utime(marker, (old, old))
        self.old_file('backups/managed/.pending-owned/woody.db', age=3)
        self.old_file('backups/managed/.pending-unmarked/woody.db', age=3)
        self.assertEqual([p for p,_ in pending_candidates(self.root)], [marked])
        self.old_file('backups/managed/.pending-owned/source.py')
        self.assertEqual(pending_candidates(self.root), [])



    def test_frontend_build_creates_rotating_backup_and_preserves_previous_page(self):
        from tools import backup_rotation as rotation
        from tools import build_frontend as builder
        import tarfile
        (self.root / 'web').mkdir()
        output = self.root / 'web/index.html'
        output.write_text('<html>old</html>')
        (self.root / 'woody_monitor.py').write_text('# isolated source')
        import sqlite3
        (self.root / 'data').mkdir(exist_ok=True)
        with sqlite3.connect(self.root / 'data/woody.db') as db:
            db.execute('CREATE TABLE test (id INTEGER)')
        with patch.object(builder, 'ROOT', self.root), \
             patch.object(builder, 'render', return_value=b'<html>new</html>'), \
             patch('sys.argv', ['build_frontend.py', '--write']), \
             patch.dict(sys.modules, {'backup_rotation': rotation}):
            builder.main()
        self.assertEqual(output.read_bytes(), b'<html>new</html>')
        entries = rotation.inventory(self.root / 'backups/managed')
        self.assertEqual(len(entries), 1)
        self.assertFalse(entries[0]['pinned'])
        with tarfile.open(self.root / 'backups/managed' / entries[0]['archive']) as archive:
            self.assertEqual(archive.extractfile('web/index.html').read(), b'<html>old</html>')

    def test_prechange_backups_rotate_by_default_and_explicit_pin_is_respected(self):
        from tools.backup_rotation import create_backup
        (self.root / 'web').mkdir()
        (self.root / 'web/index.html').write_text('<html>test</html>')
        (self.root / 'woody_monitor.py').write_text('# isolated test source')
        import sqlite3
        (self.root / 'data').mkdir(exist_ok=True)
        with sqlite3.connect(self.root / 'data/woody.db') as db:
            db.execute('CREATE TABLE test (id INTEGER)')
        ordinary = create_backup(self.root)
        pinned = create_backup(self.root, pinned=True)
        self.assertFalse(json.loads(ordinary.with_name(ordinary.name+'.json').read_text())['pinned'])
        self.assertTrue(json.loads(pinned.with_name(pinned.name+'.json').read_text())['pinned'])

    def test_maintenance_removes_expired_owned_pending_not_manual_snapshots(self):
        from tools.backup_rotation import OWNER
        name = 'woody-prechange-20261101T120000Z-12345678.tar.gz'
        marker = self.old_file('backups/managed/.pending-owned/.owner.json', age=3)
        marker.write_text(json.dumps(dict(owner=OWNER, archive=name)))
        old = time.time()-3*86400
        os.utime(marker, (old, old))
        owned = self.old_file('backups/managed/.pending-owned/woody.db', age=3)
        manual = self.old_file('backups/managed/.pending-manual/woody.db', age=3)
        self.assertEqual(run_maintenance(self.root)['status'], 'preview')
        self.assertTrue(owned.exists())
        self.assertEqual(run_maintenance(self.root, apply=True)['status'], 'success')
        self.assertFalse(owned.parent.exists())
        self.assertTrue(manual.exists())

    def test_daily_growth_baseline_is_bounded_and_monitor_does_not_rescan(self):
        from tools.backup_rotation import read_maintenance, write_maintenance
        database = self.root / 'data/woody.db'
        database.write_bytes(b'preserved database')
        now = datetime.now(timezone.utc)
        write_maintenance(self.root, dict(storage_history=[
            dict(date=(now-timedelta(days=i)).date().isoformat(), used_bytes=i)
            for i in range(1,70)]))
        run_maintenance(self.root, apply=True)
        run_maintenance(self.root, apply=True)
        history = read_maintenance(self.root)['storage_history']
        self.assertEqual(len(history), 31)
        self.assertEqual(len({entry['date'] for entry in history}), 31)
        self.assertEqual(history[-1]['database_bytes'], len(b'preserved database'))
        self.assertEqual(database.read_bytes(), b'preserved database')
        disk = dict(used_percent=50, level='normal')
        with patch('tools.backup_rotation.disk_status', return_value=disk), \
             patch('tools.backup_rotation.application_size', side_effect=AssertionError('monitor scan')):
            self.assertEqual(run_maintenance(self.root, apply=True, monitor=True)['status'], 'checked')

if __name__ == '__main__':
    unittest.main()
