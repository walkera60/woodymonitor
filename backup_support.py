"""Shared, low-memory backup primitives for Woody Monitor."""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import zipfile


class BackupBusyError(RuntimeError):
    """Another automatic or manual backup is already running."""


class BackupSpaceError(RuntimeError):
    def __init__(self, required_bytes, available_bytes):
        self.required_bytes = int(required_bytes)
        self.available_bytes = int(available_bytes)
        super().__init__("Insufficient free space on the backup filesystem")


MIN_FREE_RESERVE = 64 * 1024 * 1024
MAX_BROWSER_SETTINGS_BYTES = 256 * 1024
SKIP_DATA_FILES = {"woody.db", "woody.db-wal", "woody.db-shm", ".maintenance.lock"}
SAFE_DATA_NAME = re.compile(r"[A-Za-z0-9._-]{1,128}$")


@dataclass(frozen=True)
class ManualBackup:
    workspace: Path
    archive: Path
    database_bytes: int
    archive_bytes: int
    created_at: str
    credentials_included: bool


@contextmanager
def backup_lock(root, blocking=True):
    """Share one advisory lock between the cron backup and web downloads."""
    root = Path(root).resolve()
    directory = root / "backups" / "managed"
    if directory.is_symlink() or not directory.resolve().is_relative_to(root):
        raise ValueError("Invalid managed backup directory")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_path = directory / ".lock"
    if lock_path.is_symlink():
        raise ValueError("Invalid backup lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    os.fchmod(fd, 0o600)
    try:
        flags = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
        try:
            fcntl.flock(fd, flags)
        except BlockingIOError as exc:
            raise BackupBusyError("Another backup is already running") from exc
        yield directory
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def managed_backup_directory(root):
    root = Path(root).resolve()
    directory = root / "backups" / "managed"
    if directory.is_symlink() or not directory.resolve().is_relative_to(root):
        raise ValueError("Invalid managed backup directory")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(directory, 0o700)
    return directory


def estimated_database_bytes(database_path):
    """Estimate the online snapshot, including pages still represented by WAL."""
    database_path = Path(database_path)
    if not database_path.is_file() or database_path.is_symlink():
        raise FileNotFoundError("Woody Monitor database is unavailable")
    uri = database_path.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=30)
    try:
        page_count = connection.execute("PRAGMA page_count").fetchone()[0]
        page_size = connection.execute("PRAGMA page_size").fetchone()[0]
    finally:
        connection.close()
    return max(database_path.stat().st_size, int(page_count) * int(page_size))


def ensure_backup_space(directory, database_bytes, reserve_bytes=MIN_FREE_RESERVE):
    """Require room for snapshot and worst-case archive plus safety reserve."""
    directory = Path(directory)
    estimated = max(0, int(database_bytes))
    required = estimated * 2 + int(reserve_bytes)
    available = shutil.disk_usage(directory).free
    if available < required:
        raise BackupSpaceError(required, available)
    return required, available


def create_backup_workspace(root, prefix):
    directory = managed_backup_directory(root)
    path = Path(tempfile.mkdtemp(prefix=prefix, dir=directory))
    os.chmod(path, 0o700)
    return path


def cleanup_backup_workspace(path):
    if path is None:
        return
    path = Path(path)
    try:
        if path.is_symlink():
            path.unlink(missing_ok=True)
        else:
            shutil.rmtree(path, ignore_errors=True)
    except OSError:
        pass


def validate_browser_settings(value):
    """Accept only bounded woody-prefixed display preferences."""
    if not isinstance(value, dict) or len(value) > 256:
        raise ValueError("Invalid browser settings")
    safe = {}
    total = 0
    for key, item in value.items():
        if (not isinstance(key, str) or not re.fullmatch(r"woody[A-Za-z0-9:._-]{0,96}", key)
                or re.search(r"token|password|secret|auth|api.?key", key, re.I)
                or not isinstance(item, str) or len(item) > 8192):
            raise ValueError("Invalid browser settings")
        total += len(key.encode("utf-8")) + len(item.encode("utf-8"))
        if total > MAX_BROWSER_SETTINGS_BYTES:
            raise ValueError("Browser settings are too large")
        safe[key] = item
    return safe


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _data_files(data_dir):
    if data_dir.is_symlink() or not data_dir.is_dir():
        raise ValueError("Woody Monitor data directory is unavailable")
    result = []
    for path in sorted(data_dir.iterdir()):
        if path.name in SKIP_DATA_FILES or path.name.endswith(("-wal", "-shm")):
            continue
        if not SAFE_DATA_NAME.fullmatch(path.name):
            raise ValueError("Unsafe local data filename")
        if path.is_symlink():
            continue
        if path.is_file():
            result.append(path)
    return result


def _atomic_browser_settings(data_dir, settings):
    settings = validate_browser_settings(settings or {})
    path = data_dir / "browser_settings.json"
    fd, temporary = tempfile.mkstemp(prefix=".browser-settings-", dir=data_dir)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump({"generation": datetime.now(timezone.utc).isoformat(),
                       "values": settings}, output, separators=(",", ":"))
            output.write("\n")
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def validate_manual_backup(archive_path):
    """Validate a complete v2 private download archive."""
    manifest, names, database_info = validate_backup_archive(archive_path)
    if manifest.get("format_version") != 2:
        raise ValueError("Manual backup format version is invalid")
    return manifest


def validate_backup_archive(archive_path, max_database_bytes=1024 * 1024 * 1024):
    """Validate both legacy v1 archives and complete v2 private exports."""
    legacy = {
        "advanced_timer.json", "cleaning_settings.json", "feeder_settings.json",
        "silo_settings.json", "timezone_settings.json", "weather_compensation.json",
    }
    with zipfile.ZipFile(archive_path, "r") as archive:
        infos = archive.infolist()
        names = [entry.filename for entry in infos]
        if len(names) != len(set(names)):
            raise ValueError("Backup contains duplicate file names")
        if any(entry.is_dir() for entry in infos):
            raise ValueError("Backup contains unexpected directories")
        for entry in infos:
            name = entry.filename
            mode = entry.external_attr >> 16
            if mode & 0o170000 == 0o120000:
                raise ValueError("Backup contains a symbolic link")
            if name in {"woody.db", "backup_manifest.json", ".env"} or name in legacy:
                continue
            if (not name.startswith("data/") or "/" in name[5:]
                    or not SAFE_DATA_NAME.fullmatch(name[5:])
                    or name[5:] in SKIP_DATA_FILES):
                raise ValueError("Backup contains an unsafe file path")
        if "woody.db" not in names or "backup_manifest.json" not in names:
            raise ValueError("Backup is missing required files")
        if archive.getinfo("backup_manifest.json").file_size > 1024 * 1024:
            raise ValueError("Backup manifest is too large")
        manifest = json.loads(archive.read("backup_manifest.json"))
        if (manifest.get("format") != "woody-monitor-backup"
                or manifest.get("format_version") not in {1, 2}
                or manifest.get("database") != "woody.db"):
            raise ValueError("Unsupported backup format")
        expected = set(names) - {"backup_manifest.json"}
        if manifest.get("format_version") == 2:
            listed = manifest.get("files")
            if not isinstance(listed, list) or set(listed) != expected:
                raise ValueError("Backup manifest does not match archive contents")
        database_info = archive.getinfo("woody.db")
        if database_info.file_size <= 0 or database_info.file_size > max_database_bytes:
            raise ValueError("Backup database is empty or too large")
        total_uncompressed = 0
        for entry in infos:
            total_uncompressed += entry.file_size
            if entry.filename not in {"woody.db", "backup_manifest.json"} and entry.file_size > 8 * 1024 * 1024:
                raise ValueError("Backup configuration file is too large")
        if total_uncompressed > max_database_bytes + 64 * 1024 * 1024:
            raise ValueError("Backup contents exceed the size limit")
        if archive.testzip() is not None:
            raise ValueError("Backup ZIP integrity check failed")
        if manifest.get("format_version") == 2:
            database_entry = manifest.get("database_entry")
            digest = hashlib.sha256()
            with archive.open("woody.db") as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(chunk)
            if (not isinstance(database_entry, dict)
                    or database_entry.get("bytes") != database_info.file_size
                    or database_entry.get("sha256") != digest.hexdigest()):
                raise ValueError("Backup database checksum does not match")
        for name in names:
            if name.endswith(".json") and name != "backup_manifest.json":
                value = json.loads(archive.read(name))
                if name in {"data/browser_settings.json", "browser_settings.json"}:
                    values = value.get("values", value) if isinstance(value, dict) else None
                    validate_browser_settings(values)
        if ".env" in names:
            environment = archive.read(".env")
            if b"\0" in environment:
                raise ValueError("Environment settings are invalid")
            environment.decode("utf-8")
        return manifest, names, database_info


def read_restored_browser_settings(root):
    path = Path(root) / "data" / "browser_settings.json"
    if path.is_symlink() or not path.is_file():
        return None
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        values = validate_browser_settings(state.get("values"))
        generation = state.get("generation")
        if not isinstance(generation, str) or not generation:
            return None
        return {"generation": generation, "values": values}
    except (OSError, ValueError, TypeError):
        return None


def create_manual_backup(root, app_version, browser_settings=None):
    """Create a private, validated download archive without RAM-sized DB copies."""
    root = Path(root).resolve()
    database_path = root / "data" / "woody.db"
    if not database_path.is_file():
        raise FileNotFoundError("Woody Monitor database not found")
    workspace = None
    try:
        with backup_lock(root, blocking=False) as directory:
            database_bytes = estimated_database_bytes(database_path)
            ensure_backup_space(directory, database_bytes)
            data_dir = root / "data"
            if browser_settings is None:
                saved = read_restored_browser_settings(root)
                settings = validate_browser_settings(saved["values"] if saved else {})
            else:
                settings = validate_browser_settings(browser_settings)
                _atomic_browser_settings(data_dir, settings)
            data_files = _data_files(data_dir)
            env_path = root / ".env"
            if env_path.is_symlink():
                raise ValueError("Unsafe private environment file")
            if env_path.is_file():
                data_files.append(env_path)
            workspace = Path(tempfile.mkdtemp(prefix=".manual-pending-", dir=directory))
            os.chmod(workspace, 0o700)
            snapshot = workspace / "woody.db"
            source = sqlite3.connect(database_path.as_uri() + "?mode=ro", uri=True, timeout=30)
            destination = sqlite3.connect(snapshot)
            try:
                source.backup(destination, pages=128, sleep=0.05)
                destination.commit()
                check = destination.execute("PRAGMA quick_check").fetchone()
                if not check or check[0] != "ok":
                    raise sqlite3.DatabaseError("Snapshot quick integrity check failed")
            finally:
                destination.close()
                source.close()
            os.chmod(snapshot, 0o600)
            files = ["woody.db"]
            archive_path = workspace / ("woody-monitor-backup-" +
                datetime.now().strftime("%Y%m%d-%H%M%S") + ".zip")
            manifest_path = workspace / "backup_manifest.json"
            database_entry = {"bytes": snapshot.stat().st_size, "sha256": _sha256_file(snapshot)}
            created = datetime.now(timezone.utc).isoformat()
            for path in data_files:
                arcname = ".env" if path == env_path else "data/" + path.name
                files.append(arcname)
            manifest = {
                "format": "woody-monitor-backup",
                "format_version": 2,
                "application": "Woody Monitor",
                "application_version": app_version,
                "created": created,
                "database": "woody.db",
                "database_entry": database_entry,
                "files": sorted(files),
                "credentials_included": any(
                    name == ".env" or name in {
                        "data/home_assistant.json", "data/mqtt.json", "data/ai_settings.json"
                    } for name in files
                ),
                "browser_settings_included": "data/browser_settings.json" in files
            }
            manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
            os.chmod(manifest_path, 0o600)
            with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED,
                                 compresslevel=1, allowZip64=True) as archive:
                archive.write(snapshot, "woody.db")
                for path in data_files:
                    archive.write(path, ".env" if path == env_path else "data/" + path.name)
                archive.write(manifest_path, "backup_manifest.json")
            os.chmod(archive_path, 0o600)
            manifest = validate_manual_backup(archive_path)
            return ManualBackup(workspace, archive_path, snapshot.stat().st_size,
                                archive_path.stat().st_size, created,
                                bool(manifest["credentials_included"]))
    except Exception:
        cleanup_backup_workspace(workspace)
        raise
