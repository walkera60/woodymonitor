#!/usr/bin/env python3
"""Build the existing inline page from separate, ordered source files."""
import argparse
import json
import os
import re
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOCK = re.compile(r'<(style|script)\b([^>]*\bdata-source="([^"]+)"[^>]*)></\1>', re.I)


def render(root=ROOT):
    source = (root / 'web/src').resolve()
    template = (source / 'index.html').read_bytes().decode('utf-8')
    def load(path, stack=()):
        path = path.resolve()
        if not path.is_relative_to(source) or not path.is_file():
            raise ValueError('Invalid frontend source: ' + str(path))
        if path in stack:
            raise ValueError('Cyclic frontend source manifest')
        if path.suffix == '.json':
            manifest = json.loads(path.read_text(encoding='utf-8'))
            if manifest.get('format') != 1 or not isinstance(manifest.get('parts'), list) or not manifest['parts']:
                raise ValueError('Invalid frontend source manifest')
            if not all(isinstance(part, str) for part in manifest['parts']):
                raise ValueError('Invalid frontend source part')
            return ''.join(load(path.parent / part, stack + (path,)) for part in manifest['parts'])
        return path.read_bytes().decode('utf-8')
    def include(match):
        attributes = re.sub(r'\s+data-source="[^"]+"', '', match[2])
        return '<' + match[1] + attributes + '>' + load(source / match[3]) + '</' + match[1] + '>'
    output = BLOCK.sub(include, template)
    if 'data-source=' in output:
        raise ValueError('Unresolved frontend include')
    return output.encode('utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true', help='Back up and atomically replace the generated page')
    parser.add_argument('--check', action='store_true', help='Check that the generated page is current')
    args = parser.parse_args()
    output = ROOT / 'web/index.html'
    built = render()
    if output.exists() and output.read_bytes() == built:
        print('Frontend is current; no files changed.')
        return
    if not args.write:
        raise SystemExit('Frontend needs building: run python tools/build_frontend.py --write')
    backup = None
    if (ROOT / 'data/woody.db').is_file():
        from backup_rotation import create_backup
        backup = create_backup(ROOT, kind='prechange', pinned=False)
    mode = output.stat().st_mode & 0o777 if output.exists() else 0o644
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as temporary:
        temporary.write(built)
        temporary_path = Path(temporary.name)
    try:
        os.chmod(temporary_path, mode)
        os.replace(temporary_path, output)
    finally:
        temporary_path.unlink(missing_ok=True)
    print('Built frontend.' + (' Pre-change backup: ' + str(backup) if backup else ''))


if __name__ == '__main__':
    main()
