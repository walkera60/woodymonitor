# Frontend caching

The existing `tools/build_frontend.py` and `web/src` remain the source/build
workflow. `web/index.html` remains generated and is not hand-edited.

`frontend_cache.py` converts that page into a content-addressed snapshot when
the server starts. Inline JS becomes ordered external scripts; styles retain
their IDs and import content-addressed CSS. Local images and the manifest,
including image references inside JavaScript/CSS, receive SHA-256 URLs.
Third-party libraries already use pinned package versions. There are currently
no dynamic JS imports or service workers, and no offline cache to migrate.

HTML and legacy image/manifest URLs use `no-cache, must-revalidate` and ETags.
Only `/frontend-assets/<sha256>.<extension>` uses one-year `immutable` caching.
Old content-addressed files are retained for older open documents. Never
overwrite or delete them during deployment. No cookies, local storage, login
state or unrelated browser caches are cleared.

The root page and `/api/v1/frontend-version` check frontend file metadata and
rebuild the snapshot when needed. Version requests do not read SQLite or
contact the controller. Publish the generated page atomically after completing
the build. Future frontend-only deployments need no service restart; backend
changes still require the existing normal deployment procedure.

`web/frontend-update.js` runs before application scripts. Visible tabs check
the tiny version endpoint at most once per five minutes, including when brought
back to the foreground. Local safety checks do not send network requests.
An unchanged version never triggers reload. Fetch/XHR writes, controller busy
flags/status, focused form fields, edits, dialogs and recent interaction defer
reload. A per-tab sessionStorage marker prevents repeat reloads to the same
target and limits reload frequency. Storage failure disables automatic reload
rather than risking a loop.

Edit tracking is deliberately conservative: an arbitrary successful settings
request cannot prove every edited field was saved. A tab with edited fields can
remain deferred after saving until the fields are reverted or the user performs
a normal navigation/reload. This protects unrelated unsaved edits. No forced
reload or browser-cache clearing is required.

Tabs opened before this updater existed must navigate or reload once to receive
it. Server headers cannot inject new JavaScript into a previously loaded page.

Regression command (no controller access):

```
WOODY_TEST_CHROMIUM=chromium .venv/bin/python tests/test_frontend_cache.py
```

The test uses a temporary FastAPI server, copied assets, mock API responses and
Chromium with a controlled clock. It covers HTTP headers/304s, content hashes,
changed and unchanged assets, dynamic image references, frontend-only deployment,
the polling limit, unchanged versions, dirty forms, in-flight fetch/XHR writes,
safe reload and reload-loop protection. Its mobile viewport is not a real
Android Chrome test.
