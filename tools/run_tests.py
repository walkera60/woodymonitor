#!/usr/bin/env python3
"""Run the hardware-free checks; optionally run once per source change."""
import argparse
import errno
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
OWNER = 'woody-monitor-test-runner-v1'


def source_fingerprint(root):
    files = set(root.glob('*.py')) | set(root.glob('requirements*.txt'))
    for directory in ['Scotteprotocol', 'tools', 'tests', 'web/src', '.github/workflows']:
        parent = root / directory
        if parent.is_dir() and not parent.is_symlink():
            files.update(p for p in parent.rglob('*') if p.suffix in ['.py', '.js', '.css', '.html', '.json', '.yml', '.yaml'])
    files.update(p for p in (root / 'web').glob('*') if p.suffix in ['.html', '.png', '.svg', '.webmanifest'])
    digest = hashlib.sha256()
    for path in sorted(files):
        if (not path.is_file() or path.is_symlink() or '__pycache__' in path.parts
                or not path.resolve().is_relative_to(root.resolve())):
            continue
        digest.update(path.relative_to(root).as_posix().encode('utf-8') + b'\0')
        digest.update(path.read_bytes() + b'\0')
    return digest.hexdigest()


@contextmanager
def test_lock(directory):
    directory.mkdir(parents=True, exist_ok=True)
    if directory.is_symlink():
        raise ValueError('Test output directory must not be a symlink')
    with (directory / '.lock').open('a+b') as stream:
        acquired = False
        try:
            if os.name == 'nt':
                import msvcrt
                stream.seek(0, os.SEEK_END)
                if stream.tell() == 0:
                    stream.write(b'0'); stream.flush()
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except OSError as error:
            if error.errno not in [errno.EACCES, errno.EAGAIN, errno.EBUSY]:
                raise
        try:
            yield acquired
        finally:
            if acquired and os.name == 'nt':
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def write_json(path, value):
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as stream:
        json.dump(value, stream, indent=2)
        stream.write('\n')
        pending = Path(stream.name)
    try:
        os.chmod(pending, 0o600)
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def commands_for(root):
    python = [sys.executable, '-B']
    return [
        ('frontend-build', python + ['tools/build_frontend.py', '--check']),
        ('controller-safety', python + ['-m', 'unittest', 'test_heating_control', 'test_timer_plans', 'test_command_safety', 'test_timer_period_safety']),
        ('maintenance', python + ['-m', 'unittest', 'discover', '-s', 'tests', '-p', 'test_*.py']),
    ] + [(path.stem, python + [str(path.relative_to(root))]) for path in sorted((root / 'tests').glob('browser_*.py')) if path.name != 'browser_support.py']


def run_command(args, root, timeout):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONUNBUFFERED='1', PYTHONIOENCODING='utf-8')
    process = subprocess.Popen(args, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               env=env, text=True, encoding='utf-8', errors='replace',
                               start_new_session=os.name != 'nt')
    try:
        output, _ = process.communicate(timeout=timeout)
        return process.returncode, output
    except subprocess.TimeoutExpired:
        if os.name == 'nt':
            process.kill()
        else:
            os.killpg(process.pid, signal.SIGTERM)
        try:
            output, _ = process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            if os.name == 'nt':
                process.kill()
            else:
                os.killpg(process.pid, signal.SIGKILL)
            output, _ = process.communicate()
        return 124, output + '\nTest step timed out.\n'


def run_suite(root=ROOT, if_changed=False, timeout=180):
    root = root.resolve()
    directory = root / 'test-results/automation'
    if not directory.resolve().is_relative_to(root):
        raise ValueError('Test output directory escapes the checkout')
    with test_lock(directory) as acquired:
        if not acquired:
            print('Tests already running; skipped.')
            return 0
        fingerprint = source_fingerprint(root)
        try:
            state = json.loads((directory / 'state.json').read_text())
        except (OSError, ValueError):
            state = {}
        if if_changed and state.get('owner') == OWNER and state.get('last_attempt_hash') == fingerprint:
            print('Source unchanged; no tests started. Previous result: ' + state.get('result', 'unknown'))
            return 0
        report = dict(owner=OWNER, source_hash=fingerprint, started_at=datetime.now(timezone.utc).isoformat(), steps=[])
        exit_code = 0
        for index, (name, args) in enumerate(commands_for(root), 1):
            print('Running: ' + name, flush=True)
            started = time.monotonic()
            try:
                result, output = run_command(args, root, timeout)
            except OSError as error:
                result, output = 127, str(error)
            log = f'{index:02d}-{name}.log'
            (directory / log).write_text(output, encoding='utf-8')
            os.chmod(directory / log, 0o600)
            step = dict(name=name, command=args, exit_code=result, duration_seconds=round(time.monotonic()-started, 2), log=log)
            report['steps'].append(step)
            print(f'{name}: ' + ('PASS' if result == 0 else f'FAIL ({result})'), flush=True)
            if result:
                report['failure_output'] = output[-12000:]
                exit_code = 1
                break
        report['finished_at'] = datetime.now(timezone.utc).isoformat()
        report['source_changed_during_run'] = source_fingerprint(root) != fingerprint
        report['result'] = 'failed' if exit_code else 'superseded' if report['source_changed_during_run'] else 'passed'
        write_json(directory / 'report.json', report)
        if exit_code:
            write_json(directory / 'last-failure.json', report)
        write_json(directory / 'state.json', dict(owner=OWNER, last_attempt_hash=fingerprint,
            result=report['result'], finished_at=report['finished_at']))
        print('Test report: ' + str(directory / 'report.json'), flush=True)
        return exit_code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--if-changed', action='store_true', help='Skip a source version already attempted, including failed versions')
    parser.add_argument('--timeout', type=int, default=180, help='Maximum seconds per step')
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error('--timeout must be positive')
    raise SystemExit(run_suite(if_changed=args.if_changed, timeout=args.timeout))


if __name__ == '__main__':
    main()
