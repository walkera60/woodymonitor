# Installation, upgrade, export and recovery

## Fresh installation

1. Install a supported 64-bit Debian/Raspberry Pi OS image on the new device and
   connect it to the network.
2. Install Git and sudo, then clone this repository as the account that will own
   the service:
   ```sh
   sudo apt-get update
   sudo apt-get install -y git sudo
   git clone https://github.com/walkera60/woodymonitor.git
   cd woodymonitor
   bash install.sh
   ```
3. Review the private `.env` created from `.env.example`. Set the serial device,
   timezone, and any MQTT options you use. Never publish this file.
4. Attach the documented serial adapter. Check `/dev/serial/by-id/` and verify
   the correct controller model and wiring against its manual.
5. Start and inspect the service:
   ```sh
   sudo systemctl start woody-monitor
   systemctl status woody-monitor --no-pager
   journalctl -u woody-monitor -n 100 --no-pager
   ```
6. Open `http://<device-address>:8080`. Set local silo capacity, pellet price,
   and other preferences in Settings.

The installer creates/enables the Woody Monitor systemd service and daily backup timer.
It does not start the application until you explicitly run the start command above.
The scheduled job stores restricted archives in `backups/managed/`, retains seven daily
and four weekly restore points plus pinned pre-change archives, and validates the
archive stream and SQLite quick check before recording success. On existing devices,
inspect `crontab -l` and `systemctl list-timers` because schedules can differ; the
inspected production installation runs the rotation script daily at 03:17 local time.

## Upgrade

Back up first (see below), then update source in the cloned directory:

```sh
sudo systemctl stop woody-monitor
git fetch --tags origin
git checkout <release-tag>
.venv/bin/pip install -r requirements.txt
python3 tools/build_frontend.py
sudo systemctl start woody-monitor
```

For a Git-based installation tracking `main`, use `git pull --ff-only origin main`
instead of checking out a tag. Review release notes before upgrading. Existing
`.env` and `data/` are separate from source and must be retained.

## Export and restore local state

Create a private backup:

```sh
python3 tools/backup_rotation.py --daily
```

The backup archive is stored under the local backup directory with restrictive
permissions. It includes local configuration and database state; do not upload
it to a public issue or repository.

For a new device, install the same or newer compatible release, stop the service,
and restore the private `.env` and `data/` contents from the backup. Preserve
file ownership for the service account and keep the archive private. Then start
the service and check logs. This restores the SQLite history, learned/runtime
state, and user settings present in that archive. The USB adapter path and
network address may need adjustment for new hardware.

The repository contains source, installation logic, dependencies and generic defaults.
SQLite history, learned values, credentials, calibration, silo settings, and other local
preferences come from the separate private backup. The Home Assistant integration's
forecast model and Recorder history live in Home Assistant and require a separate HA
backup; they are not included in Woody Monitor archives.
