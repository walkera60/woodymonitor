"""Heating decisions and durable period guards; never accesses the controller."""

import copy
import json
import math
import os
import threading
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from timer_period_safety import (
    empty_state, activate_period, finish_period, mark_stop_pending,
    automatic_start_allowed,
)

UTC = timezone.utc
DAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')
HEAT_DEFAULTS = {
    'heat_call_stable_seconds': 30,
    'heat_call_min_on_seconds': 600,
    'heat_call_min_off_seconds': 300,
}


def utc_stamp(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError('An aware timestamp is required')
    return value.astimezone(UTC)


def time_weighted_temperature(samples, now, window_seconds=21600, max_gap_seconds=900):
    """Return a duration-weighted average, covered seconds and sample count."""
    now = utc_stamp(now)
    window_start = now - timedelta(seconds=float(window_seconds))
    cleaned = []
    for stamp, raw_value in samples:
        try:
            stamp = utc_stamp(stamp)
            value = finite_temperature(raw_value)
        except (TypeError, ValueError):
            continue
        if value is not None and window_start <= stamp <= now + timedelta(seconds=5):
            cleaned.append((min(stamp, now), value))
    cleaned.sort(key=lambda row: row[0])
    unique = {}
    for stamp, value in cleaned:
        unique[stamp] = value
    ordered = list(unique.items())
    weighted_sum = covered = 0.0
    for index, (stamp, value) in enumerate(ordered):
        following = ordered[index + 1][0] if index + 1 < len(ordered) else now
        end = min(following, stamp + timedelta(seconds=float(max_gap_seconds)), now)
        seconds = max(0.0, (end - max(stamp, window_start)).total_seconds())
        weighted_sum += value * seconds
        covered += seconds
    return (weighted_sum / covered if covered else None, covered, len(ordered))


def finite_temperature(value, low=-60, high=80):
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and low <= value <= high else None


def fresh_snapshot(snapshot, now, max_age=120):
    if not snapshot.get('connected'):
        return False
    try:
        age = (utc_stamp(now) - utc_stamp(snapshot.get('timestamp'))).total_seconds()
        return -5 <= age <= max_age
    except (TypeError, ValueError, OverflowError):
        return False


def heat_signal(status, now):
    """last_updated is not freshness: an unchanged binary state may be old."""
    active = None
    state = str(status.get('state') or '').strip().lower()
    if state in ('on', 'true', '1', 'yes', 'heating'):
        active = True
    elif state in ('off', 'false', '0', 'no', 'idle'):
        active = False
    # HA's last_reported describes repeated reports, unlike last_changed.
    stamp = status.get('last_reported') or status.get('checked_at')
    valid = fresh_snapshot({
        'connected': status.get('connected') and active is not None,
        'timestamp': stamp,
    }, now)
    return {
        'connected': valid,
        'active': active if valid else None,
        'updated': utc_stamp(now).isoformat(),
        'source_timestamp': stamp,
        'error': None if valid else (status.get('error') or 'Heat call unavailable or stale'),
    }


from timer_plans import normalize_plans


def validate_timer_config(data):
    """Return one validated configuration; never partly activate corrupt input."""
    if not isinstance(data, dict):
        raise ValueError('Timer configuration must be an object')
    result = copy.deepcopy(data)
    schedule = result.get('schedule')
    if not isinstance(schedule, dict) or set(schedule) != set(DAYS):
        raise ValueError('Timer must contain all seven weekdays')
    for values in schedule.values():
        if not isinstance(values, list) or len(values) != 24 or any(type(v) is not bool for v in values):
            raise ValueError('Every timer hour must be true or false')
    for key, default in (
        ('enabled', False), ('test_mode', True), ('heat_indicator_enabled', True),
        ('auto_timer_enabled', False),
    ):
        value = result.setdefault(key, default)
        if type(value) is not bool:
            raise ValueError('Invalid boolean: ' + key)
    mode = result.setdefault('auto_timer_mode', 'live')
    if mode not in ('history', 'live'):
        raise ValueError('Invalid Auto timer mode')
    minutes = result.setdefault('heat_demand_minutes', 30)
    if type(minutes) is not int or not 0 <= minutes <= 59:
        raise ValueError('Invalid heat demand threshold')
    for key, default in HEAT_DEFAULTS.items():
        value = result.setdefault(key, default)
        if type(value) is not int or not 0 <= value <= 7200:
            raise ValueError('Invalid Heat Call duration: ' + key)
    if result['heat_call_stable_seconds'] < 5:
        raise ValueError('Heat Call stabilization must be at least five seconds')
    return normalize_plans(result)


@lru_cache(maxsize=32)
def _normal_periods(day, zone_name, week):
    """Build real UTC intervals from local hours, including both DST folds.

    Nonexistent spring hours have no UTC interval. Repeated autumn hours
    inherit the same weekly setting, but remain distinct real hours.
    Adjacent ON hours are merged across midnight and week boundaries.
    """
    zone = ZoneInfo(zone_name)
    base = datetime.fromisoformat(day)
    boundaries = set()
    for offset in range(-8, 9):
        date = base + timedelta(days=offset)
        for hour in range(24):
            wall = date.replace(hour=hour)
            for fold in (0, 1):
                candidate = wall.replace(tzinfo=zone, fold=fold).astimezone(UTC)
                if candidate.astimezone(zone).replace(tzinfo=None) == wall:
                    boundaries.add(candidate)
    # Include transition instants that do not fall on a whole local hour
    # (for example Lord Howe's 30-minute DST change).
    bounds = sorted(boundaries)
    for start, end in zip(bounds, bounds[1:]):
        if start.astimezone(zone).utcoffset() != (end - timedelta(microseconds=1)).astimezone(zone).utcoffset():
            lo, hi = int(start.timestamp()), int(end.timestamp())
            offset = start.astimezone(zone).utcoffset()
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if datetime.fromtimestamp(mid, UTC).astimezone(zone).utcoffset() == offset:
                    lo = mid
                else:
                    hi = mid
            boundaries.add(datetime.fromtimestamp(hi, UTC))
    bounds = sorted(boundaries)
    periods = []
    for start, end in zip(bounds, bounds[1:]):
        local = start.astimezone(zone)
        if not week[local.weekday()][local.hour]:
            continue
        if periods and periods[-1][1] == start:
            periods[-1] = (periods[-1][0], end)
        else:
            periods.append((start, end))
    return tuple(periods)


def schedule_window(moment, schedule, zone_name, before=0, after=0, full_day=False):
    now = utc_stamp(moment)
    if full_day or all(all(schedule[d]) for d in DAYS):
        return True, None
    week = tuple(tuple(schedule[d]) for d in DAYS)
    day = now.astimezone(ZoneInfo(zone_name)).date().isoformat()
    before = timedelta(minutes=max(0, min(720, int(before))))
    after = timedelta(minutes=max(0, min(720, int(after))))
    candidates = [p for p in _normal_periods(day, zone_name, week)
                  if p[0] - before <= now < p[1] + after]
    if not candidates:
        return False, None
    # Prefer the actual normal period, then the approaching period. An old
    # after-extension must not conceal a genuinely new before-extension.
    current = [p for p in candidates if p[0] <= now < p[1]]
    future = [p for p in candidates if now < p[0]]
    period = (current or future or candidates)[0]
    return True, tuple(t.isoformat() for t in period)


def next_transition(moment, schedule, zone_name, before=0, after=0, full_day=False, excluded=()):
    """Next transition under the current curve, calculated on the real timeline."""
    now = utc_stamp(moment)
    if full_day or all(all(schedule[d]) for d in DAYS):
        return None
    day = now.astimezone(ZoneInfo(zone_name)).date().isoformat()
    week = tuple(tuple(schedule[d]) for d in DAYS)
    windows = []
    for start, end in _normal_periods(day, zone_name, week):
        if [start.isoformat(), end.isoformat()] in excluded:
            continue
        window = (start - timedelta(minutes=before), end + timedelta(minutes=after))
        if windows and windows[-1][1] >= window[0]:
            windows[-1] = (windows[-1][0], max(windows[-1][1], window[1]))
        else:
            windows.append(window)
    for start, end in windows:
        if start > now:
            return {'at': start.isoformat(), 'on': True,
                    'label': start.astimezone(ZoneInfo(zone_name)).strftime('%a %H:%M %Z')}
        if start <= now < end:
            return {'at': end.isoformat(), 'on': False,
                    'label': end.astimezone(ZoneInfo(zone_name)).strftime('%a %H:%M %Z')}
    return None


def base_decision(timer, weather, signal, now, zone_name, controller):
    """The shared, hardware-free decision used by engine, API and log."""
    now = utc_stamp(now)
    local = now.astimezone(ZoneInfo(zone_name))
    scheduled, _ = schedule_window(now, timer['schedule'], zone_name)
    decision = {
        'day': DAYS[local.weekday()], 'hour': local.hour, 'minute': local.minute,
        'local_time': local.isoformat(), 'evaluated_at': now.isoformat(),
        'utc_offset_seconds': int(local.utcoffset().total_seconds()), 'fold': local.fold,
        'timer_on': scheduled, 'weather_enabled': bool(weather.get('enabled')),
        'weather_available': weather.get('available'),
        'using_last_valid_curve': bool(weather.get('using_last_valid_curve')),
        'weather_preview': weather.get('preview_mode'),
        'weather_on': weather.get('weather_desired_on_now'),
        'weather_curve': weather.get('active_curve'),
        'weather_before_minutes': weather.get('active_before_minutes', 0),
        'weather_after_minutes': weather.get('active_after_minutes', 0),
        'weather_extension_minutes': weather.get('active_extension_minutes', 0),
        'weather_full_day': weather.get('full_day', False),
        'weather_temperature': weather.get('weather_temperature'),
        'summer_stop_temp': weather.get('summer_stop_temp'),
        'summer_stop_active': weather.get('summer_stop_active', False),
        'weather_configured_enabled': bool(weather.get('enabled')),
        'period': None, 'source': 'timer', 'reason': 'Advanced Timer schedule',
        'requested_on': scheduled, 'final_on': scheduled,
        'blocked_reason': None, 'wait_seconds': 0,
        'enabled': timer['enabled'], 'test_mode': timer['test_mode'],
        'running': controller, 'controller_fresh': controller is not None,
    }
    if timer.get('auto_timer_enabled') and timer.get('auto_timer_mode') == 'live':
        decision.update(
            source='auto-live', weather_enabled=False, weather_on=None,
            summer_stop_active=False, auto_live_status=signal,
            requested_on=signal.get('active') if signal.get('connected') else None,
        )
        decision['reason'] = 'Heat Call Auto: Home Assistant heat demand'
        if not signal.get('connected'):
            decision.update(source='auto-live-unavailable', blocked_reason='Heat call unavailable or stale; holding controller state')
    elif weather.get('enabled'):
        if weather.get('preview_mode', True):
            decision.update(
                source='weather-preview',
                reason='Weather preview; Advanced Timer controls the burner'
            )
        elif not weather.get('available') and not weather.get('using_last_valid_curve'):
            decision.update(
                source='weather-unavailable-hold',
                reason='Outdoor data unavailable; no valid saved weather curve',
                requested_on=None,
                final_on=None,
                blocked_reason='Outdoor temperature unavailable; automatic commands held',
            )
        else:
            summer = bool(weather.get('summer_stop_active'))
            requested, period = schedule_window(
                now, timer['schedule'], zone_name,
                weather.get('active_before_minutes', 0), weather.get('active_after_minutes', 0),
                weather.get('full_day', False),
            )
            decision.update(
                source=('summer-stop' if summer else 'weather-last-valid' if weather.get('using_last_valid_curve') else 'weather'),
                reason=('Summer Stop' if summer else 'Weather Compensation curve %s' % weather.get('active_curve')),
                requested_on=False if summer else requested,
                period=None if summer else period,
            )
    decision['final_on'] = decision['requested_on']
    if not timer['enabled']:
        decision.update(final_on=None, blocked_reason='Automatic control disabled')
    elif controller is None:
        decision.update(final_on=None, blocked_reason='Controller data unavailable or stale')
    return decision


class HeatingRuntime:
    """Durable period guards plus Heat Call debounce/minimum cycle times.

    No controller access: the caller explicitly acknowledges command outcomes.
    The lock is also used by the API when reading the last evaluated decision.
    """

    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.state = empty_state()
        self.storage_error = None
        self.recovered = True
        self.last_decision = None
        self.candidate = None
        self.candidate_since = None
        self.observed_running = None
        self.transition_at = None
        self.last_request = None
        self.last_context = None
        try:
            if self.path.exists():
                data = json.loads(self.path.read_text())
                # Reuse the helper's strict validation, including UTC IDs.
                from timer_period_safety import normalize_period
                if not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('finished_periods'), list):
                    raise ValueError('Invalid period state')
                def checked_period(period):
                    for stamp in period:
                        utc_stamp(stamp)
                    return normalize_period(period)
                self.state = {
                    'version': 1,
                    'active_period': checked_period(data['active_period']) if data.get('active_period') else None,
                    'stop_pending': checked_period(data['stop_pending']) if data.get('stop_pending') else None,
                    'finished_periods': [checked_period(p) for p in data['finished_periods']],
                }
        except (OSError, ValueError, TypeError, KeyError) as exc:
            # A corrupt record grants no recovered after-extension permission.
            self.storage_error = 'Invalid saved period state: ' + str(exc)

    def persist(self, state):
        from timer_period_safety import save_state
        # Retain recent periods only; period endpoints are always UTC.
        state = copy.deepcopy(state)
        state['finished_periods'] = state['finished_periods'][-64:]
        if state == self.state and self.path.exists() and not self.storage_error:
            return True
        try:
            save_state(self.path, state)
            self.state = state
            self.storage_error = None
            return True
        except (OSError, ValueError, TypeError) as exc:
            self.storage_error = 'Cannot persist period state: ' + str(exc)
            return False

    def evaluate(self, decision, settings, now, monotonic):
        with self.lock:
            d = copy.deepcopy(decision)
            running = d['running']
            if running is not None and running != self.observed_running:
                self.observed_running = running
                self.transition_at = monotonic
            context = (settings['enabled'], settings['test_mode'], settings.get('auto_timer_enabled'), settings.get('auto_timer_mode'), settings.get('selected_plan_id'))
            if context != self.last_context:
                self.candidate = None
                self.candidate_since = None
                self.last_request = None
                self.last_context = context
            desired = d['final_on']
            if d['source'] == 'auto-live-unavailable':
                self.candidate = None
                self.candidate_since = None
            if desired is not None and d['source'] == 'auto-live':
                if self.candidate is not desired:
                    self.candidate = desired
                    self.candidate_since = monotonic
                stable = max(0, settings['heat_call_stable_seconds'] - (monotonic - self.candidate_since))
                minimum = settings['heat_call_min_on_seconds'] if running else settings['heat_call_min_off_seconds']
                remaining = max(0, minimum - (monotonic - self.transition_at)) if self.transition_at is not None else minimum
                wait = max(stable, remaining if desired != running else 0)
                if wait > 0 and desired != running:
                    d.update(final_on=None, wait_seconds=math.ceil(wait), blocked_reason='Heat Call stabilization / minimum cycle time')
            period = d.get('period')
            pending = self.state.get('stop_pending')
            if settings['enabled'] and not settings['test_mode'] and pending and running is not None:
                # Complete an interrupted STOP before accepting a new request.
                d.update(final_on=False, reason='Complete pending period STOP', blocked_reason=None)
            elif d['final_on'] is True and period and not automatic_start_allowed(
                period, utc_stamp(now), self.state, running, self.recovered,
            ):
                d.update(final_on=False, source='weather-finished-period-lock', reason='Period ended or no recovered permission for after-extension')
            d['period_state_error'] = self.storage_error
            self.last_decision = d
            return copy.deepcopy(d)

    def before_command(self, decision, now):
        """Persist permission/STOP intent before any physical command."""
        with self.lock:
            if decision['test_mode']:
                return True
            desired = decision['final_on']
            if desired is True and decision.get('period'):
                return self.persist(activate_period(self.state, decision['period']))
            if desired is False and self.state.get('active_period'):
                return self.persist(mark_stop_pending(self.state, self.state['active_period']))
            return True

    def acknowledge(self, decision, success, now, command_sent=False):
        with self.lock:
            desired = decision['final_on']
            if not success:
                if desired is True and decision.get('running') is False:
                    # A prewritten permission is not evidence that START ran.
                    self.recovered = True
                return
            if desired is None:
                return
            if not decision['test_mode']:
                if desired is False:
                    period = self.state.get('stop_pending') or self.state.get('active_period')
                    if period:
                        self.persist(finish_period(self.state, period))
                elif decision.get('period'):
                    self.persist(activate_period(self.state, decision['period']))
                self.recovered = False
            self.last_request = desired

