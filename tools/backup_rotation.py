#!/usr/bin/env python3
"""Consistent backups; rotate only archives owned by this tool."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from maintenance_status import record_backup_started, record_backup_finished
OWNER = 'woody-monitor-managed-backup-v1'
NAME = re.compile(r'woody-(daily|prechange)-\d{8}T\d{6}Z-[0-9a-f]{8}\.tar\.gz$')


def digest(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


@contextmanager
def locked(root):
    # The application runs on Linux. The lock is automatically released on exit.
    import fcntl
    directory = root / 'backups/managed'
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if directory.is_symlink() or not directory.resolve().is_relative_to(root.resolve()):
        raise ValueError('Invalid managed backup directory')
    with (directory / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def source_files(root):
    result = subprocess.run(['git', 'ls-files', '-c', '-o', '--exclude-standard', '-z'], cwd=root, capture_output=True)
    if result.returncode:
        raise RuntimeError('Cannot inventory Git working tree')
    files = []
    for name in result.stdout.decode('utf-8').split('\0'):
        if not name:
            continue
        path = root / name
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
            continue
        if path.parts[len(root.parts)] in ['backups', 'data', '.git', '.venv', '.venv-tests', 'test-results']:
            continue
        files.append(path)
    # Secrets are included only in the private backup, never in Git or test fixtures.
    if (root / '.env').is_file() and not (root / '.env').is_symlink():
        files.append(root / '.env')
    return sorted(set(files))


def create_backup(root=ROOT, kind='prechange', pinned=True):
    root = root.resolve()
    if kind not in ['daily', 'prechange']:
        raise ValueError('Invalid backup kind')
    if not (root / 'web/index.html').is_file() or not (root / 'woody_monitor.py').is_file():
        raise ValueError('Not a Woody Monitor checkout')
    with locked(root):
        record_backup_started(root, kind)
        try:
            archive = _create_backup_locked(root, kind, pinned)
        except Exception as error:
            record_backup_finished(root, kind, error=error)
            raise
        record_backup_finished(root, kind, archive=archive)
        return archive


def _create_backup_locked(root, kind, pinned):
    directory = root / 'backups/managed'
    stamp = datetime.now(timezone.utc)
    name = f'woody-{kind}-{stamp:%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:8]}.tar.gz'
    archive = directory / name
    files = source_files(root)
    if not (root / 'web/index.html').is_file() or not (root / 'woody_monitor.py').is_file():
        raise ValueError('Not a Woody Monitor checkout')
    try:
        with tempfile.TemporaryDirectory(dir=directory, prefix='.pending-') as temporary:
            temporary = Path(temporary)
            pending = temporary / name
            with tarfile.open(pending, 'w:gz') as tar:
                for path in files:
                    tar.add(path, arcname=path.relative_to(root), recursive=False)
                data = root / 'data'
                if data.is_symlink():
                    raise ValueError('Data directory must not be a symlink')
                for path in sorted(data.iterdir()) if data.exists() else []:
                    if not path.is_file() or path.is_symlink() or path.name.endswith(('-wal', '-shm')):
                        continue
                    if path.suffix in ['.db', '.sqlite', '.sqlite3']:
                        snapshot = temporary / path.name
                        with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as source, sqlite3.connect(snapshot) as destination:
                            source.backup(destination)
                            if destination.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                                raise RuntimeError('Database snapshot validation failed')
                        tar.add(snapshot, arcname='data/' + path.name)
                    else:
                        tar.add(path, arcname='data/' + path.name, recursive=False)
                for relative in ['.git/index', '.git/HEAD']:
                    path = root / relative
                    if path.is_file():
                        tar.add(path, arcname=relative, recursive=False)
            with tarfile.open(pending) as tar:
                names = set(tar.getnames())
                if not {'woody_monitor.py', 'web/index.html'} <= names:
                    raise RuntimeError('Incomplete source backup')
            os.chmod(pending, 0o600)
            metadata = dict(owner=OWNER, created_at=stamp.isoformat(), kind=kind, pinned=pinned,
                            archive=name, bytes=pending.stat().st_size, sha256=digest(pending))
            metadata_path = temporary / (name + '.json')
            metadata_path.write_text(json.dumps(metadata, indent=2) + '\n')
            os.chmod(metadata_path, 0o600)
            os.replace(pending, archive)
            os.replace(metadata_path, directory / metadata_path.name)
    except Exception:
        # An archive without metadata is never considered eligible for rotation.
        raise
    return archive


def inventory(directory):
    entries = []
    for path in directory.glob('woody-*.tar.gz.json'):
        if path.is_symlink():
            continue
        try:
            entry = json.loads(path.read_text())
            name = entry['archive']
            archive = directory / name
            if (entry['owner'] != OWNER or not NAME.fullmatch(name) or path.name != name + '.json'
                    or not isinstance(entry['pinned'], bool) or entry['kind'] not in ['daily', 'prechange']
                    or not archive.is_file() or archive.is_symlink() or archive.stat().st_size != entry['bytes']):
                continue
            entry['_date'] = datetime.fromisoformat(entry['created_at'])
            if entry['_date'].utcoffset() is None:
                continue
            entries.append(entry)
        except (KeyError, ValueError, TypeError, OSError):
            continue
    return entries


def retention(entries, daily=7, weekly=4, prechange=5):
    """Keep daily/weekly, recent prechange and permanently pinned backups."""
    ordered = sorted(entries, key=lambda e: e['_date'], reverse=True)
    days, weeks, keep = set(), set(), set()
    prechange_count = 0

    for entry in ordered:
        if entry['pinned']:
            keep.add(entry['archive'])
            continue

        if entry['kind'] == 'prechange':
            if prechange_count < prechange:
                keep.add(entry['archive'])
                prechange_count += 1
            continue

        if entry['kind'] != 'daily':
            keep.add(entry['archive'])
            continue

        date = entry['_date'].date()
        week = entry['_date'].isocalendar()[:2]

        if date not in days and len(days) < daily:
            days.add(date)
            keep.add(entry['archive'])

        if week not in weeks and len(weeks) < weekly:
            weeks.add(week)
            keep.add(entry['archive'])

    if ordered:
        keep.add(ordered[0]['archive'])

    return [entry for entry in ordered if entry['archive'] not in keep]


def rotate(root=ROOT, apply=False):
    root = root.resolve()
    with locked(root):
        directory = root / 'backups/managed'
        delete = retention(inventory(directory))
        for entry in delete:
            archive = directory / entry['archive']
            if not archive.resolve().is_relative_to(directory.resolve()):
                raise ValueError('Backup path escapes managed directory')
            if apply:
                if digest(archive) != entry['sha256']:
                    raise RuntimeError('Refusing to rotate a damaged backup: ' + archive.name)
                archive.unlink()
                (directory / (archive.name + '.json')).unlink()
        return [entry['archive'] for entry in delete]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--daily', action='store_true', help='Create a daily backup, then rotate')
    group.add_argument('--prechange', action='store_true', help='Create a pinned backup before changes')
    group.add_argument('--rotate', action='store_true', help='Preview retention; add --apply to delete')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if args.daily or args.prechange:
        archive = create_backup(kind='daily' if args.daily else 'prechange', pinned=False)
        print('Created: ' + str(archive))
    if args.daily or args.rotate:
        try:
            for name in rotate(apply=args.daily or args.apply):
                print(('Deleted: ' if args.daily or args.apply else 'Would delete: ') + name)
        except Exception as error:
            record_backup_finished(ROOT, 'rotation', error=error)
            raise


if __name__ == '__main__':
    main()
