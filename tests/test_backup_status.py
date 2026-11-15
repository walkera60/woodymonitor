from datetime import datetime, timedelta, timezone
import errno
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from maintenance_status import OWNER, get_backup_status, record_backup_started, record_backup_finished


class BackupStatusTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.directory = self.root / 'backups/managed'
        self.directory.mkdir(parents=True)
        self.now = datetime.now(timezone.utc)

    def add_archive(self, age=timedelta(), kind='daily', token='12345678'):
        stamp = self.now - age
        name = f'woody-{kind}-{stamp:%Y%m%dT%H%M%SZ}-{token}.tar.gz'
        path = self.directory / name
        path.write_bytes(b'test archive metadata')
        metadata = dict(owner=OWNER, archive=name, kind=kind, created_at=stamp.isoformat(), bytes=path.stat().st_size)
        (self.directory / (name + '.json')).write_text(json.dumps(metadata))
        return path

    def test_no_backups_and_read_only_status(self):
        before = list(self.root.rglob('*'))
        self.assertEqual(get_backup_status(self.root, self.now)['state'], 'not_run')
        self.assertEqual(before, list(self.root.rglob('*')))

    def test_healthy_daily_and_newer_pinned_dates(self):
        self.add_archive(timedelta(hours=2))
        self.add_archive(timedelta(hours=1), kind='prechange', token='87654321')
        result = get_backup_status(self.root, self.now)
        self.assertEqual(result['state'], 'healthy')
        self.assertGreater(result['last_success_at'], result['last_daily_success_at'])

    def test_pinned_backup_does_not_hide_overdue_daily(self):
        self.add_archive(timedelta(hours=37))
        self.add_archive(kind='prechange', token='87654321')
        self.assertEqual(get_backup_status(self.root, self.now)['state'], 'overdue')

    def test_error_retains_success_and_does_not_expose_private_paths(self):
        self.add_archive(timedelta(hours=1))
        record_backup_started(self.root, 'daily')
        record_backup_finished(self.root, 'daily', error=OSError(errno.ENOSPC, '/private/secret-config'))
        result = get_backup_status(self.root)
        self.assertEqual(result['state'], 'error')
        self.assertIn('free space', result['error'])
        self.assertNotIn('secret', json.dumps(result))
        self.assertIsNotNone(result['last_success_at'])
        record_backup_started(self.root, 'prechange')
        record_backup_finished(self.root, 'prechange', archive='prechange.tar.gz')
        self.assertEqual(get_backup_status(self.root)['state'], 'error')

    def test_running_and_interrupted_states(self):
        record_backup_started(self.root, 'daily')
        self.assertEqual(get_backup_status(self.root)['state'], 'running')
        self.assertEqual(get_backup_status(self.root, self.now + timedelta(hours=3))['state'], 'error')

    def test_corrupt_status_returns_unavailable_without_rewriting(self):
        data = self.root / 'data'
        data.mkdir()
        status = data / 'backup_status.json'
        status.write_text('{broken')
        self.assertEqual(get_backup_status(self.root)['state'], 'unavailable')
        self.assertEqual(status.read_text(), '{broken')

    def test_missing_changed_or_foreign_archives_are_not_reported(self):
        archive = self.add_archive()
        archive.write_bytes(b'changed')
        self.assertEqual(get_backup_status(self.root, self.now)['state'], 'not_run')
        for path in self.directory.iterdir():
            path.unlink()
        (self.directory / 'woody-invalid.tar.gz.json').write_text('[]')
        self.assertEqual(get_backup_status(self.root, self.now)['state'], 'not_run')


if __name__ == '__main__':
    unittest.main()
