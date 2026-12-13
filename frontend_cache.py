"""Content-addressed frontend snapshot. No database or controller dependencies.

Built once at process startup from the existing generated page. Old snapshots
are retained on disk so open tabs and cached CSS can finish loading safely.
"""
import hashlib
import json
import re
import threading
from pathlib import Path
from fastapi import HTTPException, Request
from fastapi.responses import Response

POLICY = 'no-cache, must-revalidate'
IMMUTABLE = 'public, max-age=31536000, immutable'


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Frontend:
    def __init__(self, web):
        self.web = Path(web)
        self.assets = self.web / 'frontend-assets'
        self.assets.mkdir(exist_ok=True)
        self.urls = {}
        # Images first: rewriting applies to HTML, CSS and dynamic JS literals.
        for path in sorted(self.web.iterdir()):
            if path.suffix in {'.png', '.svg', '.jpg', '.jpeg', '.webp', '.ico'}:
                self.urls['/' + path.name] = self.publish(path.read_bytes(), path.suffix)
        manifest = (self.web / 'manifest.webmanifest').read_text()
        self.urls['/manifest.webmanifest'] = self.publish(self.rewrite(manifest).encode(), '.webmanifest')
        html = self.rewrite((self.web / 'index.html').read_text())
        def external(match):
            tag, attrs, content = match.groups()
            if tag == 'script' and re.search(r'\bsrc\s*=', attrs):
                return match[0]
            if not content.strip():
                return match[0]
            url = self.publish(content.encode(), '.css' if tag == 'style' else '.js')
            if tag == 'style':
                # Keep style IDs and their existing runtime editing behavior.
                return f'<style{attrs}>@import url("{url}");</style>'
            return f'<script{attrs} src="{url}"></script>'
        html = re.sub(r'<(style|script)\b([^>]*)>(.*?)</\1>', external, html, flags=re.S)
        updater = (self.web / 'frontend-update.js').read_text()
        self.version = digest((html + updater).encode())
        agent = 'window.WOODY_FRONTEND_VERSION=' + json.dumps(self.version) + ';\n' + updater
        url = self.publish(agent.encode(), '.js')
        self.html = html.replace('<head>', f'<head>\n<script src="{url}"></script>', 1).encode()
        self.etag = '"' + digest(self.html) + '"'

    def rewrite(self, text):
        for old, new in self.urls.items():
            # Whole URLs only; also covers dynamically assigned image sources.
            text = re.sub(re.escape(old) + r'(?![\w.?/-])', lambda _: new, text)
        return text

    def publish(self, data, suffix):
        name = digest(data) + suffix
        target = self.assets / name
        if not target.exists():
            temporary = target.with_suffix(target.suffix + '.tmp')
            temporary.write_bytes(data)
            temporary.replace(target)
        return '/frontend-assets/' + name

    def page(self, request):
        headers = {'Cache-Control': POLICY, 'ETag': self.etag}
        if self.etag in request.headers.get('if-none-match', '').split(', '):
            return Response(status_code=304, headers=headers)
        return Response(self.html, media_type='text/html', headers=headers)


class LiveFrontend:
    """Notice atomic frontend deployments without restarting the service."""
    def __init__(self, web):
        self.web = Path(web)
        self.lock = threading.Lock()
        self.snapshot = Frontend(web)
        self.signature = self.fingerprint()

    def fingerprint(self):
        # Metadata only. In particular, no controller or SQLite access.
        return tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size)
                     for p in sorted(self.web.iterdir()) if p.is_file())

    def current(self):
        signature = self.fingerprint()
        if signature != self.signature:
            with self.lock:
                if signature != self.signature:
                    candidate = Frontend(self.web)
                    self.snapshot = candidate
                    self.signature = signature
        return self.snapshot

    def page(self, request):
        return self.current().page(request)


def install_frontend(app, web):
    from fastapi.responses import FileResponse
    live = LiveFrontend(web)
    frontend = live.snapshot

    @app.get('/api/v1/frontend-version', include_in_schema=False)
    def version():
        return Response(json.dumps({'version': live.current().version}), media_type='application/json',
                        headers={'Cache-Control': POLICY})

    @app.get('/frontend-assets/{name}', include_in_schema=False)
    def asset(name: str, request: Request):
        if not re.fullmatch(r'[a-f0-9]{64}\.(js|css|png|svg|jpg|jpeg|webp|ico|webmanifest)', name):
            raise HTTPException(404)
        path = frontend.assets / name
        if not path.is_file():
            raise HTTPException(404)
        headers = {'Cache-Control': IMMUTABLE, 'ETag': '"' + name.split('.')[0] + '"'}
        if headers['ETag'] in request.headers.get('if-none-match', '').split(', '):
            return Response(status_code=304, headers=headers)
        return FileResponse(path, headers=headers)

    @app.middleware('http')
    async def legacy_cache_policy(request: Request, call_next):
        response = await call_next(request)
        if (response.headers.get('content-type', '').startswith('text/html') or
                request.url.path in frontend.urls):
            response.headers['Cache-Control'] = POLICY
            if (request.method in {'GET', 'HEAD'} and response.status_code == 200 and
                    response.headers.get('etag') and response.headers['etag'] in
                    request.headers.get('if-none-match', '').split(', ')):
                return Response(status_code=304, headers={key: response.headers[key]
                    for key in ('cache-control', 'etag', 'last-modified') if key in response.headers})
        return response

    return live
