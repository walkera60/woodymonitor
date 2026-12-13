# Changelog

## 1.0.1

- Use one shared lock and SQLite Online Backup API for manual and scheduled backups.
- Create private manual archives on persistent local storage, preflight available space,
  validate the archive, and remove temporary files on success or failure.
- Include the complete database, local configuration, `.env`, and safe browser display
  preferences in private exports; validate and restore legacy and current archives.
- Stream browser downloads without buffering the archive in JavaScript memory and expose
  manual, daily, external, storage, integrity, and error status.
- Verify scheduled archive streams and SQLite snapshots before marking them successful.
- Add isolated manual-backup and staged-restore tests.


## 1.0.0

- Package the inspected active application, frontend, API, serial protocol and
  Silo Forecast changes.
- Document fresh installation, upgrades, hardware connection and private state
  export/restore.
- Configure serial device groups and a systemd daily backup timer in the installer.
- Exclude runtime frontend cache and all local data/secrets from release archives.
