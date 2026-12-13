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
import time
import logging
from logging.handlers import RotatingFileHandler
from contextlib import ExitStack

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from maintenance_status import record_backup_started, record_backup_finished
from maintenance_status import disk_status, read_maintenance, write_maintenance
from backup_support import backup_lock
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
    with backup_lock(root, blocking=True):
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


def create_backup(root=ROOT, kind='prechange', pinned=False):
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
            (temporary / '.owner.json').write_text(json.dumps(dict(owner=OWNER, archive=name)))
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
                        source = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=30)
                        destination = sqlite3.connect(snapshot)
                        try:
                            source.backup(destination, pages=128, sleep=0.05)
                            if destination.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                                raise RuntimeError('Database snapshot validation failed')
                        finally:
                            destination.close()
                            source.close()
                        tar.add(snapshot, arcname='data/' + path.name)
                    else:
                        tar.add(path, arcname='data/' + path.name, recursive=False)
                for relative in ['.git/index', '.git/HEAD']:
                    path = root / relative
                    if path.is_file():
                        tar.add(path, arcname=relative, recursive=False)
            names = set()
            # Sequential mode reads through the gzip stream to EOF without
            # loading members into RAM or repeatedly seeking the SD card.
            with tarfile.open(pending, 'r|gz') as tar:
                for member in tar:
                    names.add(member.name)
            if not {'woody_monitor.py', 'web/index.html', 'data/woody.db'} <= names:
                raise RuntimeError('Incomplete or damaged source/database backup')
            os.chmod(pending, 0o600)
            metadata = dict(owner=OWNER, created_at=stamp.isoformat(), kind=kind, pinned=pinned,
                            archive=name, bytes=pending.stat().st_size, sha256=digest(pending),
                            integrity_verified_at=datetime.now(timezone.utc).isoformat(),
                            integrity_check='gzip stream, required members, and SQLite quick_check')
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


def _rotate_locked(root, apply=False):
    directory = root / 'backups/managed'
    entries = inventory(directory)
    delete = retention(entries)
    if apply and delete:
        keep = [e for e in entries if e not in delete and e['kind'] == 'daily']
        if not keep:
            raise RuntimeError('No retained daily backup available')
        latest = max(keep, key=lambda e: e['_date'])
        if digest(directory / latest['archive']) != latest['sha256']:
            raise RuntimeError('Newest retained daily backup failed verification')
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


def rotate(root=ROOT, apply=False):
    root = root.resolve()
    with locked(root):
        return _rotate_locked(root, apply)


# Explicitly approved on 2026-11-27. Never broaden this to a home or data scan.
ARTIFACT_TYPES = {'.log', '.png', '.jpg', '.jpeg', '.webm', '.zip'}
CONTROL_FILES = {'state.json', 'report.json', 'last-failure.json', 'cron.log', '.lock'}
# Approved for marked, expired interrupted backups during disk cleanup 2026-11-28.
PENDING_CLEANUP_APPROVED = True


def pending_candidates(root, now=None):
    """Only tool-marked, flat interrupted snapshots; manual backups never qualify."""
    now = time.time() if now is None else now
    result = []
    directory = root / 'backups/managed'
    for path in directory.glob('.pending-*'):
        if path.is_symlink() or not path.is_dir():
            continue
        try:
            marker = path / '.owner.json'
            if marker.is_symlink() or not marker.is_file():
                continue
            owner = json.loads(marker.read_text())
            name = owner.get('archive', '')
            if owner.get('owner') != OWNER or not NAME.fullmatch(name):
                continue
            files = list(path.iterdir())
            if all(p.is_file() and not p.is_symlink() and p.stat().st_mtime < now-2*86400 and (
                    p.name in {'.owner.json', name, name+'.json'} or p.suffix in {'.db', '.sqlite', '.sqlite3'}) for p in files):
                result.append((path, files))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return result


def artifact_candidates(root, now=None):
    now = time.time() if now is None else now
    result = subprocess.run(['git', 'ls-files', '-c', '-o', '--exclude-standard', '-z'],
                            cwd=root, capture_output=True, check=True)
    protected = set(result.stdout.decode().split('\0'))
    candidates = []
    for relative in ['test-results', 'tmp']:
        directory = root / relative
        if directory.is_symlink():
            raise ValueError('Cleanup directory must not be a symlink')
        if not directory.exists():
            continue
        for base, dirs, files in os.walk(directory, followlinks=False):
            dirs[:] = [d for d in dirs if not (Path(base) / d).is_symlink()]
            for name in files:
                path = Path(base) / name
                rel = path.relative_to(root).as_posix()
                if path.is_symlink() or name in CONTROL_FILES or rel in protected:
                    continue
                # git ls-files may collapse an untracked directory to a single name.
                if any(rel.startswith(p.rstrip('/') + '/') for p in protected if p):
                    continue
                age = 2 if path.suffix in {'.tmp', '.temp'} else 7 if relative == 'test-results' and (
                    path.suffix in ARTIFACT_TYPES or path.suffix == '.json' and (
                        name.endswith(('-browser.json', '-result.json')))) else None
                if age is None:
                    continue
                info = path.lstat()
                if info.st_mtime < now - age * 86400 and path.is_file():
                    candidates.append((path, info))
    return candidates


@contextmanager
def maintenance_locks(root, wait_seconds=0, include_maintenance=True, include_jobs=True):
    """Hold all existing job locks; nonblocking, so tests/backup take precedence."""
    import fcntl
    paths = (['data/.maintenance.lock'] if include_maintenance else []) + (
        ['test-results/automation/.lock', 'backups/managed/.lock'] if include_jobs else [])
    with ExitStack() as stack:
        acquired = True
        deadline = time.monotonic() + wait_seconds
        for relative in paths:
            path = root / relative
            if path.is_symlink() or path.parent.is_symlink() or not path.resolve().is_relative_to(root):
                raise ValueError('Invalid maintenance lock')
            path.parent.mkdir(parents=True, exist_ok=True)
            stream = stack.enter_context(path.open('a'))
            while True:
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        acquired = False
                        break
                    time.sleep(1)
            if not acquired:
                break
        yield acquired


def maintenance_logger(root):
    directory = root / 'logs'
    if directory.is_symlink():
        raise ValueError('Invalid log directory')
    directory.mkdir(exist_ok=True, mode=0o700)
    path = directory / 'maintenance.log'
    if path.is_symlink():
        raise ValueError('Invalid maintenance log')
    logger = logging.getLogger('woody-maintenance')
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = RotatingFileHandler(path, maxBytes=256*1024, backupCount=3)
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logger.addHandler(handler)
    return logger, handler


def rotate_job_log(root):
    """Use logrotate as the owning user; backup lock prevents concurrent writes."""
    config = root / 'tools/woody-logrotate.conf'
    if config.is_file():
        subprocess.run(['/usr/sbin/logrotate', '--state', str(root / 'data/logrotate.state'), str(config)],
                       check=True, capture_output=True, text=True)


def application_size(root):
    """Refresh once in the daily job, never during an API request or pressure check."""
    total = 0
    for base, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if not (Path(base) / d).is_symlink()
                   and Path(base) / d != root / 'data']
        for name in files:
            path = Path(base) / name
            try:
                if not path.is_symlink():
                    total += path.stat().st_size
            except FileNotFoundError:
                pass
    return total


def run_maintenance(root=ROOT, apply=False, monitor=False):
    root = root.resolve()
    with maintenance_locks(root, wait_seconds=0 if monitor else 2700, include_jobs=False) as acquired:
        if not acquired:
            print('Maintenance skipped: backup, tests or maintenance already running.')
            return {'status': 'busy'}
        state = read_maintenance(root)
        now = datetime.now(timezone.utc)
        disk = disk_status(root)
        state.update(checked_at=now.isoformat(), disk=disk, policy_enabled=True)
        reason = 'pressure' if monitor else 'daily'
        last = state.get('last_pressure_attempt_at') or state.get('last_cleanup_at')
        try:
            due = not last or (now-datetime.fromisoformat(last)).total_seconds() >= 6*3600
        except (ValueError, TypeError):
            due = True
        cleanup = not monitor or disk['used_percent'] >= 70 and due
        logger, handler = maintenance_logger(root)
        job_stack = ExitStack()
        try:
            previous = state.get('alarm_level')
            if disk['level'] != previous:
                message = 'Disk usage %.2f%%; level=%s'
                getattr(logger, 'critical' if disk['level'] == 'critical' else 'warning' if disk['level'] == 'warning' else 'info')(
                    message, disk['used_percent'], disk['level'])
            state['alarm_level'] = disk['level']
            if not cleanup:
                write_maintenance(root, state)
                return {'status': 'checked', 'disk': disk}
            jobs_acquired = job_stack.enter_context(maintenance_locks(
                root, wait_seconds=0 if monitor else 2700, include_maintenance=False))
            if not jobs_acquired:
                state.update(last_attempt_at=now.isoformat(), last_attempt_result='busy')
                write_maintenance(root, state)
                return {'status': 'busy', 'disk': disk}
            state.update(last_attempt_at=now.isoformat(), last_attempt_result='running')
            if monitor:
                state['last_pressure_attempt_at'] = now.isoformat()
            write_maintenance(root, state)
            candidates = artifact_candidates(root)
            pending = pending_candidates(root) if PENDING_CLEANUP_APPROVED else []
            backups = _rotate_locked(root, apply=False)
            deleted, freed = 0, 0
            if apply:
                directory = root / 'backups/managed'
                backup_bytes = sum((directory / name).stat().st_size +
                                   (directory / (name + '.json')).stat().st_size for name in backups)
                _rotate_locked(root, apply=True)
                freed += backup_bytes
                deleted += 2*len(backups)
                for path, original in candidates:
                    current = path.lstat()
                    # Refuse changed files; don't follow newly introduced symlinks.
                    if (not path.is_symlink() and path.resolve().is_relative_to(root) and
                            (current.st_ino, current.st_mtime_ns, current.st_size) ==
                            (original.st_ino, original.st_mtime_ns, original.st_size)):
                        path.unlink()
                        freed += original.st_size
                        deleted += 1
                for directory, files in pending:
                    # The existing backup lock excludes live snapshot writers.
                    for path in files:
                        size = path.stat().st_size
                        path.unlink()
                        freed += size
                        deleted += 1
                    directory.rmdir()
                rotate_job_log(root)
                state.update(cleanup_status='success', last_cleanup_at=now.isoformat(),
                             last_cleanup_reason=reason, last_freed_bytes=freed, last_deleted_files=deleted,
                             last_error=None, last_attempt_result='success')
            else:
                state.update(last_attempt_result='preview')
            state['disk'] = disk_status(root)
            if not monitor:
                state['application_size_bytes'] = application_size(root)
                # One bounded daily baseline makes subsequent growth measurable.
                # Pressure/API checks must remain cheap and never scan the tree.
                day = now.date().isoformat()
                history = state.get('storage_history', [])
                if not isinstance(history, list):
                    history = []
                history = [entry for entry in history if isinstance(entry, dict)
                           and isinstance(entry.get('date'), str) and entry['date'] != day]
                database = root / 'data/woody.db'
                history.append(dict(date=day, used_bytes=state['disk']['used_bytes'],
                                    application_size_bytes=state['application_size_bytes'],
                                    database_bytes=database.stat().st_size if database.is_file() else 0))
                state['storage_history'] = sorted(history, key=lambda entry: entry['date'])[-31:]
            write_maintenance(root, state)
            logger.info('%s %s: artifacts=%s backups=%s removed_files=%s logical_bytes=%s',
                        reason, 'applied' if apply else 'preview', len(candidates), len(backups), deleted, freed)
            return dict(status='success' if apply else 'preview', artifacts=[str(p.relative_to(root)) for p, _ in candidates],
                        backups=backups, pending=[str(p.relative_to(root)) for p, _ in pending], freed_bytes=freed)
        except Exception:
            state.update(cleanup_status='error', last_attempt_result='error',
                         last_error='Maintenance failed; check maintenance.log.')
            write_maintenance(root, state)
            logger.exception('Maintenance failed')
            raise
        finally:
            job_stack.close()
            logger.removeHandler(handler)
            handler.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--daily', action='store_true', help='Create a daily backup, then rotate')
    group.add_argument('--prechange', action='store_true', help='Create an ordinary prechange backup; --pin protects permanently')
    group.add_argument('--rotate', action='store_true', help='Preview retention; add --apply to delete')
    group.add_argument('--maintenance', action='store_true', help='Daily bounded cleanup; preview unless --apply')
    group.add_argument('--monitor', action='store_true', help='Cheap disk check; pressure cleanup at most every 6 hours')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--pin', action='store_true', help='Permanently protect a --prechange backup')
    args = parser.parse_args()
    if args.pin and not args.prechange:
        parser.error('--pin requires --prechange')
    if args.maintenance or args.monitor:
        print(json.dumps(run_maintenance(apply=args.apply, monitor=args.monitor), indent=2))
        return
    if args.daily or args.prechange:
        archive = create_backup(kind='daily' if args.daily else 'prechange', pinned=args.pin)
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
