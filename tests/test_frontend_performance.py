import gzip
import io
import re
import sys
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi import FastAPI
import socket
import threading
import time
from urllib.request import urlopen, Request as HttpRequest
from urllib.error import HTTPError
import uvicorn
from starlette.requests import Request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools'))
from frontend_cache import Frontend, install_frontend, vendor_filename, VENDOR_URL, accepts_gzip
from cache_frontend_vendor import cache

class PerformanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.web = Path(self.temp.name)
        for name in ('index.html', 'manifest.webmanifest', 'frontend-update.js'):
            (self.web / name).write_bytes((ROOT / 'web' / name).read_bytes())
        self.original = (self.web / 'index.html').read_text()

    def tearDown(self):
        self.temp.cleanup()

    def test_lazy_burner_images_reserve_intrinsic_geometry(self):
        for name in ('burner-card-image.png', 'burner-visual.png'):
            match = re.search(r'<img\b[^>]*src="/' + re.escape(name) + r'"[^>]*>', self.original)
            self.assertIsNotNone(match)
            markup = match.group()
            self.assertIn('loading="lazy"', markup)
            with (ROOT / 'web' / name).open('rb') as image:
                expected = struct.unpack('>II', image.read(24)[16:24])
            self.assertEqual(tuple(int(re.search(attr + r'="(\d+)"', markup).group(1))
                                   for attr in ('width', 'height')), expected)

    def test_head_css_bundled_preserving_order(self):
        snapshot = Frontend(self.web)
        head = snapshot.html.decode().partition('</head>')[0]
        urls = set(re.findall(r'/frontend-assets/[a-f0-9]+\.css', head))
        self.assertEqual(len(urls), 1)
        source = self.original.partition('</head>')[0]
        original_styles = re.findall(r'<style[^>]*>(.*?)</style>', source, re.S)
        bundled = (self.web / next(iter(urls)).lstrip('/')).read_text()
        self.assertEqual(bundled, '\n'.join(original_styles))
        self.assertIn('id="woody-mobile-menu"', head)
        self.assertLess(len(snapshot.html_gzip), len(snapshot.html) // 2)
        self.assertEqual(gzip.decompress(snapshot.html_gzip), snapshot.html)

    def test_dynamic_style_keeps_separate_assets(self):
        html = self.original.replace('</head>', '<script>document.getElementById("woody-mobile-menu")</script></head>')
        (self.web / 'index.html').write_text(html)
        head = Frontend(self.web).html.decode().partition('</head>')[0]
        self.assertGreater(len(set(re.findall(r'/frontend-assets/[a-f0-9]+\.css', head))), 10)

    def test_gzip_and_variant_etag(self):
        app = FastAPI()
        frontend = install_frontend(app, self.web)
        @app.get('/')
        def page(request: Request):
            return frontend.page(request)
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        base = 'http://127.0.0.1:' + str(sock.getsockname()[1])
        server = uvicorn.Server(uvicorn.Config(app, log_level='error'))
        thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            self.assertTrue(server.started)
            def get(path, headers):
                try:
                    return urlopen(HttpRequest(base + path, headers=headers), timeout=5)
                except HTTPError as error:
                    return error
            identity = get('/', {'Accept-Encoding':'identity'})
            compressed = get('/', {'Accept-Encoding':'gzip'})
            plain = identity.read()
            self.assertEqual(plain, gzip.decompress(compressed.read()))
            self.assertEqual(compressed.headers['Content-Encoding'], 'gzip')
            self.assertNotEqual(identity.headers['ETag'], compressed.headers['ETag'])
            self.assertEqual(get('/', {'Accept-Encoding':'gzip','If-None-Match':compressed.headers['ETag']}).code,304)
            self.assertEqual(get('/', {'Accept-Encoding':'gzip;q=0'}).read(), plain)
            url = re.search(r'/frontend-assets/[a-f0-9]+\.css', plain.decode()).group()
            a = get(url, {'Accept-Encoding':'identity'})
            b = get(url, {'Accept-Encoding':'gzip'})
            self.assertEqual(a.read(),gzip.decompress(b.read()))
            self.assertEqual(b.headers['Content-Encoding'],'gzip')
            self.assertNotEqual(a.headers['ETag'],b.headers['ETag'])
        finally:
            server.should_exit = True
            thread.join(5)

    def test_vendor_optional_and_hashed(self):
        urls = VENDOR_URL.findall(self.original)
        self.assertEqual(len(urls),6)
        url = urls[0]
        self.assertIn(url, Frontend(self.web).html.decode())
        content = b'/* pinned test fixture */'
        (self.web / vendor_filename(url)).write_bytes(content)
        page = Frontend(self.web).html.decode()
        self.assertNotIn(url,page)
        self.assertTrue(any(p.read_bytes()==content for p in (self.web/'frontend-assets').glob('*.js')))

    def test_vendor_downloader_keeps_fallback_on_failure(self):
        class Fixture(io.BytesIO):
            def geturl(self):
                return 'https://cdn.jsdelivr.net/pinned.js'
        with patch('builtins.print'):
            self.assertEqual(cache(self.web, lambda *a, **k: Fixture(b'/* fixture */')), [])
            self.assertEqual(len(list(self.web.glob('vendor-*.js'))), 6)
            self.assertEqual(cache(self.web, lambda *a, **k: self.fail('unexpected download')), [])
            for p in self.web.glob('vendor-*.js'):
                p.unlink()
            self.assertEqual(len(cache(self.web, lambda *a, **k: Fixture(b'<html>error</html>'))),6)

if __name__ == '__main__':
    unittest.main()
