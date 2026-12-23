#!/usr/bin/env python3
"""Download the already-pinned browser dependencies for LAN-only loading."""
import sys
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from frontend_cache import VENDOR_URL, vendor_filename

def cache(web, opener=urlopen):
    urls = sorted(set(VENDOR_URL.findall((web / 'index.html').read_text())))
    failures = []
    for url in urls:
        target = web / vendor_filename(url)
        if target.is_file() and target.stat().st_size:
            continue
        try:
            with opener(Request(url, headers={'User-Agent': 'WoodyMonitor/1', 'Accept-Encoding': 'identity'}), timeout=30) as response:
                if urlparse(response.geturl()).hostname != 'cdn.jsdelivr.net':
                    raise ValueError('Unexpected CDN redirect')
                body = response.read(10 * 1024 * 1024 + 1)
            if not body or len(body) > 10 * 1024 * 1024 or body.lstrip().lower().startswith((b'<html', b'<!doctype')):
                raise ValueError('Invalid JavaScript response')
            with tempfile.NamedTemporaryFile(dir=web, delete=False) as pending:
                pending.write(body)
                temp_path = Path(pending.name)
            try:
                temp_path.replace(target)
            finally:
                temp_path.unlink(missing_ok=True)
            print('Cached', url)
        except (OSError, ValueError) as error:
            print('CDN fallback retained:', url, error, file=sys.stderr)
            failures.append(url)
    return failures

if __name__ == '__main__':
    raise SystemExit(bool(cache(ROOT / 'web')))
