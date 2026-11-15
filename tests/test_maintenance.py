"""Build and backup tests use temporary checkouts, never application data."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_frontend import render
from backup_rotation import OWNER, create_backup, inventory, retention, rotate


class BuildTests(unittest.TestCase):
    def test_roundtrip_and_source_order(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'web/src'
            source.mkdir(parents=True)
            (source / 'a.css').write_bytes(b'\r\n.a {color:red}\r\n')
            (source / 'b.js').write_bytes(b'let x=1;')
            (source / 'index.html').write_text('<style id="a" data-source="a.css"></style><script data-source="b.js"></script>')
            self.assertEqual(render(root), b'<style id="a">\r\n.a {color:red}\r\n</style><script>let x=1;</script>')

    def test_rejects_source_outside_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'web/src'
            source.mkdir(parents=True)
            (root / 'secret').write_text('private')
            (source / 'index.html').write_text('<script data-source="../../secret"></script>')
            with self.assertRaises(ValueError):
                render(root)

    def test_ordered_parts_keep_one_script_and_exact_whitespace(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'web/src'
            source.mkdir(parents=True)
            (source / 'index.html').write_text('<script data-source="application.json"></script>')
            (source / 'application.json').write_text(json.dumps({'format': 1, 'parts': ['a.js', 'b.js']}))
            (source / 'a.js').write_bytes(b'callLater();\r\n')
            (source / 'b.js').write_bytes(b'function callLater(){}')
            self.assertEqual(render(root), b'<script>callLater();\r\nfunction callLater(){}</script>')

    def test_rejects_cyclic_or_escaping_parts(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'web/src'
            source.mkdir(parents=True)
            (source / 'index.html').write_text('<script data-source="application.json"></script>')
            for parts in [['application.json'], ['../../private.js']]:
                (source / 'application.json').write_text(json.dumps({'format': 1, 'parts': parts}))
                with self.assertRaises(ValueError):
                    render(root)


class RetentionTests(unittest.TestCase):
    def test_keeps_daily_weekly_pinned_and_newest(self):
        now = datetime(2026, 10, 25, 12, tzinfo=timezone.utc)
        entries = [dict(archive=str(i), _date=now-timedelta(days=i), kind='daily', pinned=False) for i in range(60)]
        entries.append(dict(archive='pinned', _date=now-timedelta(days=90), kind='prechange', pinned=True))
        deleted = {e['archive'] for e in retention(entries)}
        self.assertTrue(deleted)
        self.assertNotIn('pinned', deleted)
        self.assertTrue(set(map(str, range(7))).isdisjoint(deleted))
        weeks = {e['_date'].isocalendar()[:2] for e in entries if e['archive'] not in deleted and not e['pinned']}
        self.assertEqual(len(weeks), 4)

    def test_keeps_only_latest_per_day(self):
        now = datetime(2026, 10, 25, 12, tzinfo=timezone.utc)
        entries = [dict(archive=str(i), _date=now-timedelta(minutes=i), kind='daily', pinned=False) for i in range(3)]
        self.assertEqual({e['archive'] for e in retention(entries)}, {'1', '2'})

    def test_unknown_metadata_and_manual_archives_are_ignored(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / 'manual.tar.gz').write_bytes(b'keep')
            (directory / 'woody-daily-invalid.tar.gz.json').write_text('{}')
            self.assertEqual(inventory(directory), [])
            self.assertTrue((directory / 'manual.tar.gz').exists())


@unittest.skipIf(sys.platform == 'win32', 'Linux flock used by production backup tool')
class BackupIntegrationTests(unittest.TestCase):
    def test_snapshot_restores_sqlite_and_rotation_preserves_manual_backup(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'web').mkdir()
            (root / 'data').mkdir()
            (root / 'woody_monitor.py').write_text('# temporary test checkout')
            (root / 'web/index.html').write_text('<html>test</html>')
            (root / '.gitignore').write_text('data/\nbackups/\n.env\n')
            (root / '.env').write_text('TEST_ONLY=true')
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            with sqlite3.connect(root / 'data/woody.db') as db:
                db.execute('CREATE TABLE values_for_test (n INTEGER)')
                db.execute('INSERT INTO values_for_test VALUES (42)')
            pinned = create_backup(root, pinned=True)
            archive = create_backup(root, kind='daily', pinned=False)
            self.assertEqual(archive.stat().st_mode & 0o777, 0o600)
            with tarfile.open(archive) as tar:
                self.assertIn('.env', tar.getnames())
                restored = root / 'restored.db'
                restored.write_bytes(tar.extractfile('data/woody.db').read())
                with sqlite3.connect(restored) as db:
                    self.assertEqual(db.execute('SELECT n FROM values_for_test').fetchone(), (42,))
            directory = archive.parent
            manual = directory / 'manual.tar.gz'
            manual.write_bytes(b'keep')
            # Two daily snapshots on the same day; only newest should survive.
            newer = create_backup(root, kind='daily', pinned=False)
            delete = rotate(root, apply=False)
            self.assertIn(archive.name, delete)
            self.assertTrue(archive.exists())
            rotate(root, apply=True)
            self.assertFalse(archive.exists())
            self.assertTrue(newer.exists() and pinned.exists() and manual.exists())


if __name__ == '__main__':
    unittest.main()
