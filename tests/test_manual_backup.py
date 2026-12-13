from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backup_support import (
    BackupBusyError, BackupSpaceError, backup_lock, create_manual_backup,
    validate_backup_archive, validate_browser_settings,
)


class ManualBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root / "data"
        self.data.mkdir()
        (self.data / "woody.db").parent.mkdir(exist_ok=True)
        with sqlite3.connect(self.data / "woody.db") as db:
            db.execute("CREATE TABLE measurements (id INTEGER PRIMARY KEY, value REAL)")
            db.execute("INSERT INTO measurements(value) VALUES (12.5)")
            db.execute("CREATE TABLE pellet_consumption_hourly (id INTEGER PRIMARY KEY, kg REAL)")
            db.execute("INSERT INTO pellet_consumption_hourly(kg) VALUES (4.25)")
        (self.root / ".env").write_text("WOODY_SERIAL_DEVICE=/dev/serial/by-id/test\n")
        (self.data / "home_assistant.json").write_text(json.dumps({"url": "http://ha.test", "token": "private"}))
        (self.data / "mqtt.json").write_text(json.dumps({"broker": "mqtt.test", "password": "private"}))
        (self.data / "silo_settings.json").write_text(json.dumps({"capacity_kg": 215}))
        (self.data / "ai_settings.json").write_text(json.dumps({"gemini_api_key": "private"}))
        self.browser = {
            "woodyHistoryHours": "48",
            "woodyBurnerCardDesign": "visual",
            "woodyVisualPositionsV3:desktop": "{}",
        }

    def test_complete_private_archive_and_staged_restore(self):
        result = create_manual_backup(self.root, "1.0.1", self.browser)
        self.addCleanup(lambda: __import__("backup_support").cleanup_backup_workspace(result.workspace))
        self.assertEqual(result.workspace.stat().st_mode & 0o777, 0o700)
        self.assertEqual(result.archive.stat().st_mode & 0o777, 0o600)
        manifest, names, db_info = validate_backup_archive(result.archive)
        self.assertEqual(manifest["format_version"], 2)
        self.assertTrue(manifest["credentials_included"])
        self.assertTrue(manifest["browser_settings_included"])
        self.assertIn(".env", names)
        self.assertIn("data/home_assistant.json", names)
        self.assertIn("data/mqtt.json", names)
        self.assertIn("data/ai_settings.json", names)
        self.assertIn("data/silo_settings.json", names)
        self.assertEqual(db_info.file_size, result.database_bytes)
        target = self.root / "staged-restore"
        target.mkdir(mode=0o700)
        with zipfile.ZipFile(result.archive) as archive:
            archive.extractall(target)
        with sqlite3.connect(target / "woody.db") as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM measurements").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM pellet_consumption_hourly").fetchone()[0], 1)
        self.assertEqual(json.loads((target / "data/mqtt.json").read_text())["password"], "private")
        self.assertEqual(json.loads((target / "data/browser_settings.json").read_text())["values"], self.browser)

    def test_shared_nonblocking_lock_prevents_overlap(self):
        with backup_lock(self.root, blocking=True):
            with self.assertRaises(BackupBusyError):
                create_manual_backup(self.root, "1.0.1", self.browser)
        self.assertFalse(any((self.root / "backups/managed").glob(".manual-pending-*")))

    def test_low_space_fails_before_workspace_and_preserves_old_backup(self):
        archive_dir = self.root / "backups/managed"
        archive_dir.mkdir(parents=True)
        old = archive_dir / "woody-daily-20261213T021702Z-12345678.tar.gz"
        old.write_bytes(b"last valid archive")
        with patch("backup_support.ensure_backup_space", side_effect=BackupSpaceError(1000, 10)):
            with self.assertRaises(BackupSpaceError):
                create_manual_backup(self.root, "1.0.1", self.browser)
        self.assertEqual(old.read_bytes(), b"last valid archive")
        self.assertFalse(any(archive_dir.glob(".manual-pending-*")))

    def test_failed_validation_cleans_temporary_files(self):
        with patch("backup_support.validate_manual_backup", side_effect=ValueError("injected ZIP error")):
            with self.assertRaises(ValueError):
                create_manual_backup(self.root, "1.0.1", self.browser)
        self.assertFalse(any((self.root / "backups/managed").glob(".manual-pending-*")))

    def test_browser_settings_reject_credentials_or_unbounded_values(self):
        with self.assertRaises(ValueError):
            validate_browser_settings({"woody_password": "private"})
        with self.assertRaises(ValueError):
            validate_browser_settings({"otherAppSetting": "value"})


if __name__ == "__main__":
    unittest.main()
