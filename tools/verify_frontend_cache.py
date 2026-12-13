"""Read-only production checks; never sends controller commands."""
import hashlib
import json
from pathlib import Path
import re
from urllib.request import Request, urlopen
from urllib.error import HTTPError

BASE = 'http://127.0.0.1:8080'
report = {}

def get(path, headers=None):
    try: response = urlopen(Request(BASE + path, headers=headers or {}), timeout=15)
    except HTTPError as error: response = error
    return response.code, dict(response.headers), response.read()

status, headers, html = get('/')
assert status == 200 and headers['cache-control'] == 'no-cache, must-revalidate'
assert get('/', {'If-None-Match':headers['etag']})[0] == 304
report['html'] = {key:headers[key] for key in ('cache-control', 'etag', 'content-length')}
status, version_headers, body = get('/api/v1/frontend-version')
version = json.loads(body)['version']
assert status == 200 and re.fullmatch('[a-f0-9]{64}', version)
assert version_headers['cache-control'] == 'no-cache, must-revalidate'
report['version'] = version
urls = list(dict.fromkeys(re.findall(r'/frontend-assets/[a-f0-9]{64}\.[a-z]+', html.decode())))
report['asset_count'] = len(urls)
report['assets'] = {}
for extension in ('.js', '.css', '.png', '.svg', '.webmanifest'):
    url = next(url for url in urls if url.endswith(extension))
    code, asset_headers, content = get(url)
    assert code == 200
    assert asset_headers['cache-control'] == 'public, max-age=31536000, immutable'
    assert hashlib.sha256(content).hexdigest() == url.split('/')[-1].split('.')[0]
    assert get(url, {'If-None-Match':asset_headers['etag']})[0] == 304
    if extension == '.js': assert version.encode() in content
    report['assets'][extension] = {'url':url, 'cache-control':asset_headers['cache-control'], 'conditional_status':304}
code, legacy_headers, _ = get('/burner-visual.png')
assert code == 200 and legacy_headers['cache-control'] == 'no-cache, must-revalidate'
assert get('/burner-visual.png', {'If-None-Match':legacy_headers['etag']})[0] == 304
report['legacy_image'] = {'conditional_status':304, 'cache-control':legacy_headers['cache-control']}
for endpoint in ('live', 'settings/home-assistant', 'settings/advanced-timer', 'settings/ui', 'controller/command-status'):
    code, _, body = get('/api/v1/' + endpoint)
    assert code == 200, (endpoint, code)
    data = json.loads(body)
    summary = {'http_status':code}
    if endpoint == 'live':
        summary['connected'] = data['connected']
        summary['timestamp'] = data['timestamp']
        assert data['connected']
    if endpoint == 'settings/home-assistant':
        summary['connected'] = data['status']['connected']
        summary['configured'] = data['status']['configured']
        assert summary['connected']
    if endpoint == 'controller/command-status':
        summary['blocked'] = data['blocked']
        summary['has_pending'] = data['pending'] is not None
    report[endpoint] = summary
target = Path(__file__).resolve().parents[1] / 'test-results/frontend-cache-production.json'
target.write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps(report, indent=2))
