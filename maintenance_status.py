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


def record_manual_backup_started(root):
    state = _read_state(Path(root))
    state.update(format=1, manual_status='running',
                 last_manual_attempt_at=datetime.now(timezone.utc).isoformat(),
                 last_manual_error=None)
    _write_state(Path(root), state)


def record_manual_backup_finished(root, size_bytes=None, error=None):
    root = Path(root)
    state = _read_state(root)
    now = datetime.now(timezone.utc).isoformat()
    state['last_manual_finished_at'] = now
    if error is None:
        state.update(manual_status='success', last_manual_success_at=now,
                     last_manual_error=None)
        if isinstance(size_bytes, int) and size_bytes >= 0:
            state['last_manual_size_bytes'] = size_bytes
    else:
        if isinstance(error, sqlite3.Error):
            message = 'SQLite could not create a consistent backup.'
        elif getattr(error, 'required_bytes', None) is not None:
            message = 'Not enough free space for the manual backup.'
        elif isinstance(error, PermissionError):
            message = 'The local backup area cannot be written.'
        elif getattr(error, 'errno', None) == errno.ENOSPC:
            message = 'Not enough free space for the manual backup.'
        else:
            message = 'Manual backup failed. Temporary files were removed.'
        state.update(manual_status='error', last_manual_error=message)
    _write_state(root, state)


def get_backup_status(root, now=None):
    """Read metadata and bounded directory entries; never hash archives on UI polls."""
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
                records.append((stamp, data.get('kind'), archive, path, data))
            except (ValueError, OSError, TypeError):
                continue
        operation = _read_state(root)
        stored = [p for p in directory.iterdir() if p.is_file() and not p.is_symlink()
                  and not p.name.startswith('.manual-pending-')]
        storage_bytes = sum(p.stat().st_size for p in stored)
    except (OSError, ValueError):
        return dict(state='unavailable', error='Backup status is unavailable.')
    latest_record = max(records, key=lambda record: record[0], default=None)
    latest_daily_record = max((record for record in records if record[1] == 'daily'),
                              key=lambda record: record[0], default=None)
    latest = latest_record[0] if latest_record else None
    latest_daily = latest_daily_record[0] if latest_daily_record else None
    for name, current in [('last_success_at', latest), ('last_daily_success_at', latest_daily)]:
        completion = _timestamp(operation.get(name))
        if current and completion and current <= completion <= min(now + timedelta(minutes=5), current + timedelta(hours=2)):
            if name == 'last_success_at':
                latest = completion
            else:
                latest_daily = completion
    manual_success = _timestamp(operation.get('last_manual_success_at'))
    if manual_success and manual_success <= now + timedelta(minutes=5):
        if latest is None or manual_success > latest:
            latest = manual_success
    auto_error = operation.get('error') if operation.get('status') == 'error' else None
    auto_error = auto_error or operation.get('last_daily_error')
    manual_error = operation.get('last_manual_error') if operation.get('manual_status') == 'error' else None
    allowed_errors = [
        'Not enough free space for the backup.',
        'Not enough free space for the manual backup.',
        'The backup folder cannot be written.',
        'The local backup area cannot be written.',
        'The database snapshot could not be created.',
        'SQLite could not create a consistent backup.',
        'Backup rotation failed. Check the rotation log.',
        'Backup failed. Check the rotation log.',
        'Manual backup failed. Temporary files were removed.',
    ]
    error = manual_error or auto_error
    if error and error not in allowed_errors:
        error = 'Backup failed. Check the rotation log.'
    if operation.get('status') == 'running':
        started = _timestamp(operation.get('last_attempt_at'))
        state = 'error' if started and now - started > timedelta(hours=2) else 'running'
        if state == 'error':
            error = 'The last automatic backup did not finish. Check the rotation log.'
    elif latest_daily is None:
        state = 'not_run'
    elif now - latest_daily > timedelta(hours=36):
        state = 'overdue'
    elif auto_error:
        state = 'error'
    else:
        state = 'healthy'
    local_now = now.astimezone()
    next_backup = local_now.replace(hour=3, minute=17, second=0, microsecond=0)
    if next_backup <= local_now:
        next_backup += timedelta(days=1)
    integrity = 'No completed local archive is available.'
    integrity_at = None
    if latest_daily_record:
        meta = latest_daily_record[4]
        integrity_at = _timestamp(meta.get('integrity_verified_at'))
        if integrity_at:
            integrity = 'Verified at backup creation (gzip stream, SQLite, and archive digest).'
        elif meta.get('sha256'):
            integrity = 'Archive checksum is recorded; no integrity verification timestamp is available.'
        else:
            integrity = 'Not verified.'
    return dict(
        state=state,
        last_success_at=latest.isoformat() if latest else None,
        last_daily_success_at=latest_daily.isoformat() if latest_daily else None,
        last_manual_success_at=manual_success.isoformat() if manual_success else None,
        last_manual_attempt_at=operation.get('last_manual_attempt_at') if _timestamp(operation.get('last_manual_attempt_at')) else None,
        last_manual_size_bytes=operation.get('last_manual_size_bytes'),
        manual_status=operation.get('manual_status'),
        manual_error=manual_error,
        last_attempt_at=operation.get('last_attempt_at') if _timestamp(operation.get('last_attempt_at')) else None,
        next_daily_at=next_backup.isoformat(),
        backup_location=str(directory),
        backup_count=len(records),
        backup_bytes=storage_bytes,
        latest_backup_size_bytes=latest_record[2].stat().st_size if latest_record else None,
        integrity_status=integrity,
        integrity_verified_at=integrity_at.isoformat() if integrity_at else None,
        last_external_success_at=operation.get('last_external_success_at'),
        external_location=operation.get('external_location'),
        external_status='Not configured' if not operation.get('external_location') else operation.get('external_status'),
        error=error,
    )
