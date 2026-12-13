"""Read-only backup health for the UI and atomic status updates for backup jobs."""
from datetime import datetime, timedelta, timezone
import errno
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile


def disk_status(root):
    """Cheap filesystem counters, using the same percentage as df."""
    disk = os.statvfs(root)
    used = disk.f_blocks - disk.f_bfree
    usable = used + disk.f_bavail
    percent = used / usable * 100 if usable else 0
    return dict(total_bytes=disk.f_blocks * disk.f_frsize,
                used_bytes=used * disk.f_frsize, free_bytes=disk.f_bavail * disk.f_frsize,
                used_percent=round(percent, 2),
                level='critical' if percent >= 90 else 'warning' if percent >= 80 else 'cleanup' if percent >= 70 else 'normal')


def read_maintenance(root):
    path = Path(root) / 'data/maintenance_status.json'
    if path.is_symlink():
        raise ValueError('Invalid maintenance status path')
    try:
        value = json.loads(path.read_text())
        if not isinstance(value, dict) or value.get('format') != 1:
            raise ValueError('Invalid maintenance status')
        return value
    except FileNotFoundError:
        return dict(format=1, cleanup_status='not_run')


def write_maintenance(root, value):
    directory = Path(root) / 'data'
    if directory.is_symlink():
        raise ValueError('Invalid data directory')
    directory.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory, delete=False) as stream:
        json.dump(dict(value, format=1), stream, indent=2)
        stream.write('\n')
        pending = Path(stream.name)
    try:
        os.chmod(pending, 0o600)
        os.replace(pending, directory / 'maintenance_status.json')
    finally:
        pending.unlink(missing_ok=True)


def get_maintenance_status(root, now=None):
    """No directory scans and no writes from an API request."""
    now = now or datetime.now(timezone.utc)
    try:
        state = read_maintenance(root)
        checked = _timestamp(state.get('checked_at'))
        return dict(disk=disk_status(root),
                    monitor_stale=checked is None or now - checked > timedelta(minutes=35),
                    **{k: state.get(k) for k in ['checked_at', 'cleanup_status', 'last_cleanup_at',
                        'last_cleanup_reason', 'last_freed_bytes', 'last_deleted_files', 'last_error',
                        'last_attempt_at', 'last_attempt_result', 'policy_enabled', 'application_size_bytes']})
    except (OSError, ValueError):
        return dict(cleanup_status='unavailable', monitor_stale=True)

OWNER = 'woody-monitor-managed-backup-v1'
ARCHIVE_NAME = re.compile(r'woody-(daily|prechange)-\d{8}T\d{6}Z-[0-9a-f]{8}\.tar\.gz$')


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return stamp.astimezone(timezone.utc) if stamp.utcoffset() is not None else None
    except ValueError:
        return None


def _read_state(root):
    path = root / 'data/backup_status.json'
    if not path.exists():
        return {}
    if path.is_symlink():
        raise ValueError('Invalid status file')
    state = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(state, dict) or state.get('format') != 1:
        raise ValueError('Invalid status format')
    return state


def _write_state(root, state):
    directory = root / 'data'
    directory.mkdir(parents=True, exist_ok=True)
    if directory.is_symlink():
        raise ValueError('Invalid data directory')
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory, delete=False) as temporary:
        json.dump(state, temporary, indent=2)
        temporary.write('\n')
        pending = Path(temporary.name)
    try:
        os.chmod(pending, 0o600)
        os.replace(pending, directory / 'backup_status.json')
    finally:
        pending.unlink(missing_ok=True)


def record_backup_started(root, kind):
    try:
        state = _read_state(root)
    except (OSError, ValueError):
        state = {}
    state.update(format=1, status='running', kind=kind,
                 last_attempt_at=datetime.now(timezone.utc).isoformat(), error=None)
    _write_state(root, state)


def record_backup_finished(root, kind, archive=None, error=None):
    try:
        state = _read_state(root)
    except (OSError, ValueError):
        state = {}
    now = datetime.now(timezone.utc).isoformat()
    state.update(format=1, kind=kind, last_finished_at=now)
    if error is None:
        state.update(status='success', last_success_at=now, error=None)
        if archive is not None:
            state['last_archive'] = Path(archive).name
        if kind == 'daily':
            state['last_daily_success_at'] = now
            state['last_daily_error'] = None
    else:
        # Public UI messages deliberately omit paths and private configuration.
        if isinstance(error, OSError) and error.errno == errno.ENOSPC:
            message = 'Not enough free space for the backup.'
        elif isinstance(error, PermissionError):
            message = 'The backup folder cannot be written.'
        elif isinstance(error, sqlite3.Error):
            message = 'The database snapshot could not be created.'
        elif kind == 'rotation':
            message = 'Backup rotation failed. Check the rotation log.'
        else:
            message = 'Backup failed. Check the rotation log.'
        state.update(status='error', error=message)
        if kind == 'daily':
            state['last_daily_error'] = message
    _write_state(root, state)


def get_backup_status(root, now=None):
    """Read metadata only; never create backups, rotate files or alter runtime state."""
    root = Path(root)
    now = now or datetime.now(timezone.utc)
    records = []
    directory = root / 'backups/managed'
    if directory.is_symlink():
        return dict(state='unavailable', error='Backup status is unavailable.')
    try:
        for path in directory.glob('woody-*.tar.gz.json'):
            if path.is_symlink():
                continue
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
                if not isinstance(data, dict):
                    continue
                name = data.get('archive', '')
                stamp = _timestamp(data.get('created_at'))
                archive = directory / name
                if (data.get('owner') != OWNER or not ARCHIVE_NAME.fullmatch(name)
                        or path.name != name + '.json' or stamp is None or stamp > now + timedelta(minutes=5)
                        or archive.is_symlink() or not archive.is_file() or archive.stat().st_size != data.get('bytes')):
                    continue
                records.append((stamp, data.get('kind')))
            except (ValueError, OSError, TypeError):
                continue
        operation = _read_state(root)
    except (OSError, ValueError):
        return dict(state='unavailable', error='Backup status is unavailable.')
    latest = max((stamp for stamp, _ in records), default=None)
    latest_daily = max((stamp for stamp, kind in records if kind == 'daily'), default=None)
    # Completion timestamps are more precise than archive creation timestamps.
    for name, current in [('last_success_at', latest), ('last_daily_success_at', latest_daily)]:
        completion = _timestamp(operation.get(name))
        if current and completion and current <= completion <= min(now + timedelta(minutes=5), current + timedelta(hours=2)):
            if name == 'last_success_at':
                latest = completion
            else:
                latest_daily = completion
    error = operation.get('error') if operation.get('status') == 'error' else None
    error = error or operation.get('last_daily_error')
    # Only accept messages emitted by our writer; don't expose arbitrary file content.
    allowed_errors = ['Not enough free space for the backup.', 'The backup folder cannot be written.',
                      'The database snapshot could not be created.', 'Backup rotation failed. Check the rotation log.',
                      'Backup failed. Check the rotation log.']
    if error and error not in allowed_errors:
        error = 'Backup failed. Check the rotation log.'
    if operation.get('status') == 'running':
        started = _timestamp(operation.get('last_attempt_at'))
        if started and now - started > timedelta(hours=2):
            state, error = 'error', 'The last backup did not finish. Check the rotation log.'
        else:
            state = 'running'
    elif error:
        state = 'error'
    elif latest_daily is None:
        state = 'not_run'
    elif now - latest_daily > timedelta(hours=36):
        state = 'overdue'
    else:
        state = 'healthy'
    return dict(state=state, last_success_at=latest.isoformat() if latest else None,
                last_daily_success_at=latest_daily.isoformat() if latest_daily else None,
                last_attempt_at=operation.get('last_attempt_at') if _timestamp(operation.get('last_attempt_at')) else None,
                error=error)
