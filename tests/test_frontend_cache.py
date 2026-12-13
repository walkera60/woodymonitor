"""Isolated HTTP and Chromium regressions; never imports the controller app."""
import json
from pathlib import Path
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
import hashlib
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import uvicorn
from fastapi import FastAPI, Request as APIRequest
from fastapi.responses import Response, FileResponse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from frontend_cache import Frontend, install_frontend, POLICY, IMMUTABLE


class CacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.web = Path(cls.temp.name)
        for path in (ROOT / 'web').iterdir():
            if path.is_file(): shutil.copy2(path, cls.web / path.name)
        cls.app = FastAPI()
        cls.frontend = install_frontend(cls.app, cls.web)
        @cls.app.get('/')
        def index(request: APIRequest): return cls.frontend.page(request)
        @cls.app.get('/burner-visual.png')
        def image(): return FileResponse(cls.web / 'burner-visual.png')
        cls.probe_version = 'a' * 64
        cls.probe_checks = 0
        @cls.app.get('/probe-version')
        def probe_version():
            cls.probe_checks += 1
            return {'version': cls.probe_version}
        @cls.app.get('/probe')
        def probe():
            agent = (cls.web / 'frontend-update.js').read_text().replace(
                "'/api/v1/frontend-version'", "'/probe-version'")
            return Response('<head><script>window.WOODY_FRONTEND_VERSION="' + 'a'*64 +
                            '";</script><script>' + agent + '</script></head>' +
                            '<body><input id="edit" value="original"><button id="blur">Done</button></body>',
                            media_type='text/html')
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        cls.base = 'http://127.0.0.1:' + str(sock.getsockname()[1])
        cls.server = uvicorn.Server(uvicorn.Config(cls.app, log_level='error'))
        cls.thread = threading.Thread(target=cls.server.run, kwargs={'sockets':[sock]}, daemon=True)
        cls.thread.start()
        for _ in range(100):
            if cls.server.started: break
            time.sleep(.05)
        assert cls.server.started

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(5)
        cls.temp.cleanup()

    def get(self, path, headers=None):
        try: return urlopen(Request(self.base + path, headers=headers or {}))
        except HTTPError as error: return error

    def test_headers_content_addresses_and_revalidation(self):
        response = self.get('/')
        self.assertEqual(response.headers['Cache-Control'], POLICY)
        self.assertEqual(self.get('/', {'If-None-Match':response.headers['ETag']}).code, 304)
        html = response.read().decode()
        urls = re.findall(r'/frontend-assets/[a-f0-9]{64}\.[a-z]+', html)
        self.assertTrue(any(url.endswith('.js') for url in urls))
        self.assertTrue(any(url.endswith('.css') for url in urls))
        self.assertTrue(any(url.endswith('.png') for url in urls))
        for url in set(urls):
            asset = self.get(url)
            self.assertEqual(hashlib.sha256(asset.read()).hexdigest(), url.split('/')[-1].split('.')[0])
            self.assertEqual(asset.headers['Cache-Control'], IMMUTABLE)
            self.assertEqual(self.get(url, {'If-None-Match':asset.headers['ETag']}).code, 304)
        image = self.get('/burner-visual.png')
        self.assertEqual(image.headers['Cache-Control'], POLICY)
        self.assertEqual(self.get('/burner-visual.png', {'If-None-Match':image.headers['ETag']}).code, 304)
        self.assertEqual(self.get('/frontend-assets/not-a-hash.js').code, 404)
        self.assertEqual(self.get('/api/v1/frontend-version').headers['Cache-Control'], POLICY)

    def test_live_deployment_without_restart(self):
        before = json.load(self.get('/api/v1/frontend-version'))['version']
        original = (self.web / 'index.html').read_bytes()
        try:
            (self.web / 'index.html').write_bytes(original.replace(b'</head>',
                b'<script>window.dynamicImage="/burner-visual.png";</script></head>', 1))
            after = json.load(self.get('/api/v1/frontend-version'))['version']
            self.assertNotEqual(before, after)
            page = self.get('/').read().decode()
            self.assertIn(after, self.frontend.current().version)
            scripts = re.findall(r'src="(/frontend-assets/[a-f0-9]+\.js)"', page)
            bodies = [self.get(url).read().decode() for url in scripts]
            dynamic = next(body for body in bodies if 'window.dynamicImage=' in body)
            self.assertNotIn('"/burner-visual.png"', dynamic)
            self.assertIn('/frontend-assets/', dynamic)
        finally:
            (self.web / 'index.html').write_bytes(original)
            self.frontend.current()

    def test_updates_and_unchanged_assets(self):
        first = Frontend(self.web)
        self.assertEqual(first.version, Frontend(self.web).version)
        original = (self.web / 'index.html').read_bytes()
        try:
            (self.web / 'index.html').write_bytes(original.replace(b'</head>',
                b'<style>.cache-test {color:red}</style><script>window.cacheTest=1</script></head>', 1))
            second = Frontend(self.web)
            self.assertNotEqual(first.version, second.version)
            self.assertEqual(first.urls, second.urls)
            old = (self.web / 'burner-visual.png').read_bytes()
            (self.web / 'burner-visual.png').write_bytes(old + b'changed')
            third = Frontend(self.web)
            self.assertNotEqual(second.urls['/burner-visual.png'], third.urls['/burner-visual.png'])
            self.assertTrue((self.web / first.urls['/burner-visual.png'].lstrip('/')).exists())
            (self.web / 'burner-visual.png').write_bytes(old)
        finally:
            (self.web / 'index.html').write_bytes(original)

    def test_browser_update_safety_and_full_page(self):
        from playwright.sync_api import sync_playwright
        sys.path.insert(0, str(ROOT / 'tests'))
        from browser_support import launch_browser, prepare_browser_assets, route_external_asset
        with sync_playwright() as pw:
            browser = launch_browser(pw)
            page = browser.new_page()
            page.clock.install()
            CacheTests.probe_version = 'a'*64
            CacheTests.probe_checks = 0
            page.goto(self.base + '/probe')
            page.clock.fast_forward(299999)
            self.assertEqual(self.probe_checks, 0)
            page.clock.fast_forward(1)
            page.wait_for_function('true')
            page.wait_for_timeout(200)
            self.assertEqual(self.probe_checks, 1)
            self.assertEqual(page.evaluate('sessionStorage.length'), 0)
            page.locator('#edit').fill('unsaved')
            page.locator('#blur').click()
            CacheTests.probe_version = 'b'*64
            page.clock.fast_forward(300000)
            page.wait_for_timeout(200)
            self.assertEqual(page.locator('#edit').input_value(), 'unsaved')
            self.assertEqual(page.evaluate('sessionStorage.length'), 0)
            # Reverting edits is safe, but an outstanding command must still block.
            page.evaluate('''() => {
                const xhr = new XMLHttpRequest();
                xhr.open('POST', '/held-command');
                window.heldXHR = xhr;
            }''')
            held = []
            page.route('**/held-command', lambda route: held.append(route))
            page.evaluate('heldXHR.send()')
            held_fetch = []
            page.route('**/held-fetch', lambda route: held_fetch.append(route))
            page.evaluate("() => { window.commandFetch = fetch('/held-fetch', {method:'POST'}); }")
            page.wait_for_timeout(100)
            page.locator('#edit').fill('original')
            page.locator('#blur').click()
            page.clock.fast_forward(12000)
            self.assertEqual(page.evaluate('sessionStorage.length'), 0)
            self.assertTrue(held)
            held[0].fulfill(status=200, body='{}')
            page.wait_for_timeout(100)
            page.clock.fast_forward(12000)
            self.assertEqual(page.evaluate('sessionStorage.length'), 0)
            self.assertTrue(held_fetch)
            held_fetch[0].fulfill(status=200, body='{}')
            page.wait_for_timeout(100)
            with page.expect_navigation(): page.clock.fast_forward(12000)
            self.assertEqual(json.loads(page.evaluate('sessionStorage.getItem("woody-frontend-reload")'))['version'], 'b'*64)
            # A stale document after reload cannot create a reload loop.
            page.clock.fast_forward(300000)
            page.wait_for_timeout(200)
            self.assertEqual(page.locator('#edit').input_value(), 'original')
            page.close()
            # Full generated page: mock APIs to avoid commands and registrations.
            assets = prepare_browser_assets((ROOT / 'web/index.html').read_text())
            page = browser.new_page(viewport={'width':390, 'height':844}, is_mobile=True, has_touch=True)
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.route('https://cdn.jsdelivr.net/**', lambda route: route_external_asset(route, assets))
            page.route('**/api/**', lambda route: route.fulfill(status=503, json={'detail':'Isolated test'}))
            page.goto(self.base, wait_until='networkidle')
            self.assertEqual(page.title(), 'Woody Monitor')
            self.assertTrue(page.evaluate('typeof loadLive === "function"'))
            self.assertTrue(page.evaluate('getComputedStyle(document.body).backgroundColor !== "rgba(0, 0, 0, 0)"'))
            self.assertFalse(errors, errors)
            browser.close()


if __name__ == '__main__': unittest.main(verbosity=2)
