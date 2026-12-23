# Frontend performance

The browser now prioritizes live controller data, connection status and silo
forecast before other reads. History starts after a short delay, and settings
that are only needed on the Settings page are fetched when that page is first
opened. The Activity Log polls only while visible; silo forecast polling is
limited to the visible dashboard, and neither live nor activity-log reads may
overlap. The controller service and control/automation logic are unchanged.

The frontend snapshot combines static head CSS in original cascade order when
there are no references to individual style IDs, falling back to independent
styles otherwise. HTML, JS and CSS use ETag-variant-aware precompressed gzip
where supported. Excel's pinned library is loaded only on first export; the
two burner images remain the original PNGs with lazy loading/async decoding.

## Optional local browser libraries

From the repository folder on the Raspberry Pi, as the same user as the Woody
Monitor service, run:

    .venv/bin/python tools/cache_frontend_vendor.py

This fetches only the six already-pinned public jsDelivr libraries and writes
them atomically to the web directory. Successful downloads are reused across
runs. Missing downloads retain the original CDN URL; retry when online. The
local files are content-addressed in the browser snapshot, and may be removed
to revert to the CDN. Do not copy untrusted JS into the vendor cache. No tokens,
settings or operating history are accessed by this command.

The initial installation/update of this backend requires the normal service
restart. Subsequent vendor caching is detected automatically by the existing
frontend-version mechanism. Restarting changes the backend, so do not update
while actively using the burner controls; use the existing private backup and
recovery procedure.

## Verification

Run the normal hardware-free test suite before deploying. Record cold and
repeat page load times and mobile navigation on the Raspberry Pi before and
after; confirm commands, charts, Excel export, settings, log and alarm status.
An isolated browser test or compressed-byte count is not a measurement of the
production Raspberry Pi or the real phone.
