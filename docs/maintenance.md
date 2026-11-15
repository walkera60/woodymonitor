# Frontend, tests and backups

`web/src/index.html` is the editable page template. Its `data-source` attributes
refer to the ordered CSS files in `web/src/styles/` and JavaScript sources in
`web/src/scripts/`. The main application's 16 ordered parts live under
`web/src/scripts/application/`; `scripts/application.json` lists their order.
They are concatenated into the original single script element, preserving global
declarations, hoisting and execution order. They are source files, not ES modules.
The numbered stylesheet files preserve the cascade. The dedicated Burner header
stylesheet contains its control/status/alarm styles. Do not edit the generated
`web/index.html` directly.

The build inlines those sources into the existing production page. This preserves
the existing FastAPI routes and needs no application restart or new static route.
Source extraction initially reproduces the existing production page byte for byte.
Original script attributes, element IDs, handlers and third-party CDN URLs remain.

Before editing, create a pinned backup:

```sh
.venv/bin/python -B tools/backup_rotation.py --prechange
```

After editing, check or build the page:

```sh
.venv/bin/python -B tools/build_frontend.py --check
.venv/bin/python -B tools/build_frontend.py --write
```

`--write` creates another pinned backup before replacing a changed production
page atomically. A failed build leaves the current page intact. If the output
already matches, no files are changed. Keep template and generated page together
when reviewing changes. A service restart is unnecessary for frontend changes.

## Tests

Run the complete, hardware-free suite with one command:

```sh
.venv-tests/bin/python -B tools/run_tests.py
```

The admin user's crontab checks for source changes every five minutes. It runs the
same suite with `--if-changed`, using `.venv-tests/` and the existing system Chromium
selected by `WOODY_TEST_CHROMIUM=/usr/bin/chromium`. The process uses low CPU/I/O
priority and a user-systemd scope with `MemoryMax=450M` and `MemorySwapMax=0`.
This caps test memory separately from the running application. A test that exceeds
the limit fails rather than consuming more memory. The full backend suite targets
Linux (it includes directory-fsync durability checks); browser scripts also run on
development computers. It does not import/start the production application, rebuild the live
frontend, change settings, or restart services. Controller requests in browser
checks are intercepted. Pinned chart libraries are downloaded once into the ignored
`test-results/browser-assets/` cache and reused with checksum verification. Internet
access is needed for first use or a changed library URL, rather than every browser
navigation. The development environment is separate from the service's `.venv/`.

Only one runner can run at a time. Unchanged code is skipped, including a version
that already failed; the failure remains in the reports until a source change or
an explicit rerun. Each step has a timeout, and timed-out process groups are stopped.
Edits during a test run are detected and tested again on the next scheduled check.
Changing runtime data, creating backups, or writing test reports does not trigger
tests. Logs are bounded to the latest step files; `last-failure.json` retains the
latest failure output even after a later successful run.

Results are stored under `test-results/automation/`: `report.json`, `state.json`,
per-step `.log` files and `last-failure.json` if a run fails. Browser screenshots
remain under `test-results/`. These files are ignored by Git.

`.github/workflows/tests.yml` runs the same command on GitHub push, pull requests
and manual dispatch, with Python 3.13 and Playwright Chromium. Reports/screenshots
are retained as artifacts for 14 days. It uses read-only repository permissions,
does not deploy, and cancels superseded runs on the same ref. The workflow becomes
available on GitHub only after an approved commit/push; no commit or push is made
when installing local automation.

The CI browser setup follows the [official Playwright Python CI guide](https://playwright.dev/python/docs/ci).

Hardware-free backend and maintenance checks:

```sh
.venv/bin/python -B -m unittest test_heating_control test_timer_plans test_command_safety test_timer_period_safety
.venv/bin/python -B -m unittest discover -s tests -p 'test_maintenance.py'
.venv/bin/python -B -m unittest discover -s tests -p 'test_backup_status.py'
.venv/bin/python -B -m unittest discover -s tests -p 'test_automation.py'
```

For browser checks, use a separate development environment on a development
computer or this host; do not add browser dependencies to the running service:

```sh
python3 -m venv .venv-tests
.venv-tests/bin/python -m pip install -r requirements-dev.txt
.venv-tests/bin/python -m playwright install chromium
.venv-tests/bin/python tests/browser_burner.py
.venv-tests/bin/python tests/browser_timer_settings.py
.venv-tests/bin/python tests/browser_history.py
.venv-tests/bin/python tests/browser_reliability.py
```

The browser uses the reserved `woody.test` hostname and intercepts every API
request. Start, stop and cancelled confirmation are tested against mocked POST
responses; no controller commands or real settings updates are sent. Original
third-party chart libraries are served from the verified local test cache after
the first download from their configured CDNs.
Checks cover 360, 390, 768 and 1440px, equal field heights, alignment, wrapping,
plan/curve/extension values, next start/stop, period locks, active/inactive colours,
alarm truncation/full dialog, no-alarm display and JavaScript syntax.
Screenshots and the report are written under ignored `test-results/`.

History paging uses the API response's actual start/end timestamps. The arrows
move by the visible interval, including a zoomed interval; forward stops at the
current time. Presets or Clear return to a live relative range. The period label
shows dates, clock times and timezone abbreviations in the browser's timezone,
matching the graph's existing time axis. Tests cover paging, custom intervals,
daylight-saving changes, zoom/refresh and empty/error results.

The Live data field in Settings ? System is based on the controller timestamp returned by `/api/v1/live`,
not on the browser clock or the time a request completed. A 120-second freshness
window and five-second future tolerance match the existing backend snapshot check.
The System field distinguishes fresh, stale, disconnected, API failure and missing/invalid
timestamp states. Stored readings and controller command handlers are preserved;
the display does not change controller decisions. The topbar clock now shows the
last controller update, and that timestamp does not advance when requests fail.

The Burner header has one initializer (`scripts/13-burner-header.js`). Weather
settings call their explanation renderer explicitly. The persistent-design script
is the only owner of `setBurnerCardDesign`; opening a page no longer POSTs a saved
design again. Visual-card value mirroring is retained. The reliability browser
test checks these ownership rules, freshness recovery and backup status states.

## Automatic backups

The admin user's crontab runs `tools/backup_rotation.py --daily` at 03:17 in
the server's local timezone. Existing cron entries are preserved. Output goes to
`backups/managed/rotation.log`.

Backups include the current tracked/untracked non-ignored source files, root
`.env` if present, top-level runtime data files and a consistent SQLite snapshot
created with SQLite's backup API and checked with `PRAGMA quick_check`.
Database WAL/SHM files, virtual environments, generated test artifacts and nested
legacy restore directories are excluded. Source/configuration files are copied
while the service remains running; runtime JSON files may reflect slightly
different instants. Archives contain private configuration and are mode 0600.

Rotation only manages recognized archives with valid ownership metadata inside
`backups/managed/`. It keeps the newest backup for each of the latest seven dates
and latest four ISO weeks (these sets can overlap), plus every pinned pre-change
backup. Checksums are verified before removal. Manual/legacy backups and archives
without valid metadata are never removed. Pinning therefore requires occasional
manual review to avoid unlimited growth.

```sh
# Preview eligible deletions; no deletion by default.
.venv/bin/python -B tools/backup_rotation.py --rotate
# Create and rotate a daily backup now.
.venv/bin/python -B tools/backup_rotation.py --daily
```

The job uses a process lock. If backup creation or validation fails, retention does
not run. A full pre-maintenance archive and the original Git index/crontab were
also saved under `backups/maintenance-before-*` before installing these tools.

Backup jobs also write `data/backup_status.json` atomically with mode 0600. The
system information API reads this status and existing managed archive metadata;
reading the API never creates, deletes or validates full archive contents.
System settings show the last successful backup, last daily backup and health.
Daily backups older than 36 hours are marked overdue. Running jobs older than two
hours are marked interrupted. A successful pre-change backup does not hide a
failed/overdue daily backup. Public errors omit private configuration and paths;
the rotation log remains the detailed error source.

This monitoring adds a read-only `backup` field to `/api/v1/system/info`. The first
activation requires an approved service restart; until then the new frontend shows
`Awaiting service update`. Subsequent backup runs update the status without restart.

## Recovery

List an archive before extracting it. Extract to a separate directory for review:

```sh
mkdir -m 700 /tmp/woody-restore-review
tar -tzf /path/to/full-backup.tar.gz
tar -xzf /path/to/full-backup.tar.gz -C /tmp/woody-restore-review
```

For a frontend-only rollback, back up the current page and atomically replace
`web/index.html` with the reviewed copy. Restore the matching `web/src/` alongside
it if present; backups predating the source split contain only the original page.
Never overwrite a live database or period/command state JSON blindly. Restoring
backend/configuration/runtime state requires an explicitly approved maintenance
window, service stop/restart and review of controller state.

## Git

New active backend helpers, safety tests and these maintenance sources are added
to the Git index for review. No commit or push is created. Existing modifications
to `woody_monitor.py`, `Scotteprotocol/protocol.py` and `web/index.html` are left
unstaged for their own review. Backups, database/configuration files and test
artifacts are ignored. Old one-off installer/work-copy scripts remain untouched;
they are not production dependencies and are not newly staged.
