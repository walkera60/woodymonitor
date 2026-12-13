"""Bounded protocol write tickets and durable burner-command reconciliation."""
import copy
import json
import queue
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from timer_plans import atomic_json


class CommandNotSent(RuntimeError):
    """The request was cancelled before a physical write could start."""


class CommandOutcomeUnknown(RuntimeError):
    """A write may have reached the controller; do not automatically repeat it."""


class WriteTicket:
    def __init__(self, seconds=10, clock=time.monotonic):
        self.clock = clock
        self.deadline = clock() + seconds
        self.lock = threading.Lock()
        self.responses = queue.Queue(1)
        self.started = False
        self.cancelled = False

    def begin(self):
        with self.lock:
            if self.cancelled or self.clock() >= self.deadline:
                self.cancelled = True
                return False
            self.started = True
            return True

    def expired_result(self):
        with self.lock:
            if not self.started:
                self.cancelled = True
                return CommandNotSent('Controller write expired in the queue; no command was sent')
            return CommandOutcomeUnknown('Controller response timed out; the command may have been executed')

    def complete(self, response):
        try: self.responses.put_nowait(response)
        except queue.Full: pass


def utc(value):
    value = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if value.tzinfo is None:
        raise ValueError('An aware timestamp is required')
    return value.astimezone(timezone.utc)


def observed_state(snapshot, now):
    try:
        stamp = utc(snapshot.get('timestamp'))
        if not snapshot.get('connected') or not -5 <= (utc(now) - stamp).total_seconds() <= 120:
            return None, None
        mode = str(snapshot.get('values', {}).get('mode', '')).strip().lower()
        if not mode or mode in ('unknown', 'unavailable'):
            return None, None
        stopped = ('stopped', 'shut off', 'summer stop')
        active = ('waiting', 'waiting_', 'starting 1', 'starting 1_', 'starting 2',
                  'running', 'paused', 'making hotwater', 'running on battery')
        if snapshot.get('errors', {}).get('mode') or mode not in stopped + active:
            return None, None
        return mode in active, stamp
    except (ValueError, TypeError):
        return None, None


class BurnerCommandGuard:
    SETTLE_SECONDS = 15

    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.pending = None
        self.error = None
        try:
            if self.path.exists():
                value = json.loads(self.path.read_text())
                if not isinstance(value, dict) or value.get('version') != 1:
                    raise ValueError('Invalid command state')
                pending = value.get('pending')
                if pending is not None:
                    if pending.get('action') not in ('start', 'stop') or pending.get('stage') not in ('prepared', 'accepted', 'uncertain'):
                        raise ValueError('Invalid pending command')
                    utc(pending['created_at']); utc(pending['observe_after'])
                    if utc(pending['created_at']) > datetime.now(timezone.utc) + timedelta(seconds=5):
                        raise ValueError('Pending command timestamp is in the future')
                self.pending = pending
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            self.error = 'Saved command status needs review: ' + str(exc)

    def _save(self, pending):
        atomic_json(self.path, {'version': 1, 'pending': pending})
        self.pending = copy.deepcopy(pending)
        self.error = None

    def _status(self, snapshot, now):
        running, stamp = observed_state(snapshot, now)
        pending = copy.deepcopy(self.pending)
        eligible = bool(stamp and (not pending or stamp >= utc(pending['observe_after'])))
        reason = self.error
        if pending:
            reason = ('Waiting for fresh controller confirmation of ' + pending['action'].upper()
                      if not eligible else 'Previous ' + pending['action'].upper() + ' command is not confirmed; fresh controller mode: ' + str(snapshot.get('values', {}).get('mode', 'unknown')) + '. No new command was sent. Open Advanced Timer and use Review command status after checking the burner. Review may resume automatic control. Do not retry automatically.')
        return {'pending': pending, 'blocked': bool(pending or self.error), 'reason': reason,
                'running': running, 'can_review': running is not None and eligible,
                'storage_error': self.error}

    def status(self, snapshot, now=None, reconcile=False):
        now = utc(now or datetime.now(timezone.utc))
        with self.lock:
            running, stamp = observed_state(snapshot, now)
            if reconcile and self.pending and stamp and stamp >= utc(self.pending['observe_after']):
                if running is (self.pending['action'] == 'start'):
                    try: self._save(None)
                    except OSError as exc: self.error = 'Cannot save confirmed command status: ' + str(exc)
            return self._status(snapshot, now)

    def review(self, snapshot, now=None):
        now = utc(now or datetime.now(timezone.utc))
        with self.lock:
            status = self._status(snapshot, now)
            if not status['can_review']:
                raise ValueError('Wait for a fresh controller state before reviewing the command')
            self._save(None)
            return self._status(snapshot, now)

    def execute(self, action, sender, snapshot, now=None, manual_stop=False):
        explicit_now = now is not None
        now = utc(now or datetime.now(timezone.utc))
        if action not in ('start', 'stop'):
            return CommandNotSent('Invalid burner action')
        if not self.lock.acquire(timeout=1):
            return CommandNotSent('Another burner command is in progress')
        try:
            status = self.status(snapshot, now, reconcile=True)
            if status['blocked'] and not (manual_stop and action == 'stop' and not self.error):
                return CommandNotSent(status['reason'])
            previous = copy.deepcopy(self.pending)
            if not previous and status['running'] is (action == 'start'):
                return 'OK'
            pending = {'id': uuid.uuid4().hex, 'action': action, 'stage': 'prepared',
                       'before_mode': snapshot.get('values', {}).get('mode'),
                       'created_at': now.isoformat(),
                       'observe_after': (now + timedelta(seconds=self.SETTLE_SECONDS)).isoformat()}
            try: self._save(pending)
            except OSError as exc:
                self.error = 'Cannot save command intent: ' + str(exc)
                return CommandNotSent(self.error)
            try: response = sender()
            except Exception as exc: response = CommandOutcomeUnknown(str(exc))
            if isinstance(response, CommandNotSent):
                try: self._save(previous)
                except OSError as exc: self.error = 'Cannot save cancelled command: ' + str(exc)
                return response
            finished = now if explicit_now else max(now, datetime.now(timezone.utc))
            pending['observe_after'] = (finished + timedelta(seconds=self.SETTLE_SECONDS)).isoformat()
            pending['stage'] = 'accepted' if str(response) == 'OK' else 'uncertain'
            pending['detail'] = str(response)
            try: self._save(pending)
            except OSError as exc:
                # The durable pre-write intent remains a restart-safe block.
                self.pending = pending
                self.error = 'Cannot save command result: ' + str(exc)
            return 'OK' if str(response) == 'OK' else CommandOutcomeUnknown(str(response))
        finally:
            self.lock.release()
