"""Use bundled Chromium by default, or an explicitly selected system browser."""
import os
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
from urllib.parse import urlparse
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


def prepare_browser_assets(html, root=ROOT):
    """Cache pinned public libraries before navigation; tests never fetch app APIs."""
    assets = {}
    cache = root / 'test-results/browser-assets'
    if not cache.resolve().is_relative_to(root.resolve()):
        raise ValueError('Browser cache escapes the checkout')
    cache.mkdir(parents=True, exist_ok=True)
    urls = re.findall(r'<script\b[^>]*\bsrc="([^"]+)"', html, re.I)
    urls += re.findall(r'<meta name="woody-xlsx-url" content="([^"]+)">', html)
    for url in urls:
        parsed = urlparse(url)
        if parsed.scheme != 'https' or parsed.hostname != 'cdn.jsdelivr.net' or not re.search(r'@\d+\.\d+', parsed.path):
            raise ValueError('Unpinned or unexpected external test library: ' + url)
        key = hashlib.sha256(url.encode()).hexdigest()
        path, metadata = cache / (key + '.js'), cache / (key + '.json')
        valid = False
        if path.is_file() and metadata.is_file() and not path.is_symlink() and not metadata.is_symlink():
            try:
                saved = json.loads(metadata.read_text())
                valid = saved.get('url') == url and saved.get('sha256') == hashlib.sha256(path.read_bytes()).hexdigest()
            except (OSError, ValueError, AttributeError):
                pass
        if not valid:
            with urlopen(Request(url, headers={'User-Agent': 'WoodyMonitorTests/1', 'Accept-Encoding': 'identity'}), timeout=60) as response:
                if urlparse(response.geturl()).hostname != 'cdn.jsdelivr.net':
                    raise ValueError('Unexpected test library redirect')
                content = response.read(10 * 1024 * 1024 + 1)
            if not content or len(content) > 10 * 1024 * 1024 or content.lstrip().lower().startswith((b'<!doctype', b'<html')):
                raise ValueError('Invalid test library response')
            for target, body in [(path, content), (metadata, json.dumps({'url': url, 'sha256': hashlib.sha256(content).hexdigest()}).encode())]:
                with tempfile.NamedTemporaryFile(dir=cache, delete=False) as temporary:
                    temporary.write(body)
                    pending = Path(temporary.name)
                try:
                    os.replace(pending, target)
                finally:
                    pending.unlink(missing_ok=True)
        assets[url] = path
    return assets


def route_external_asset(route, assets):
    cached = assets.get(route.request.url)
    if cached:
        route.fulfill(path=str(cached), content_type='application/javascript')
    else:
        route.continue_()


def launch_browser(playwright):
    requested = os.environ.get('WOODY_TEST_CHROMIUM')
    if requested:
        executable = str(Path(requested).resolve()) if Path(requested).is_file() else shutil.which(requested)
        if not executable:
            raise RuntimeError('WOODY_TEST_CHROMIUM does not point to an installed browser')
        return playwright.chromium.launch(executable_path=executable)
    return playwright.chromium.launch()
