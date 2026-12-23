"""Advisory cleaning estimates from existing history; never controls equipment.

Matched operating conditions and robust medians deliberately trade coverage for
explainability. Percentages are a temperature-drift index, not measured soot.
Only the Python standard library is used. See docs/cleaning-indicator.md.
"""
import copy
from contextlib import closing
from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
import sqlite3
from statistics import median
import threading
import time

UTC = timezone.utc
VERSION = 1
COMPONENTS = {'boiler': ('smoke_temp', 20.0), 'grate': ('chute_temp', 8.0)}
PARAMETERS = ('power', 'boiler_temp', 'outside_temp', 'boiler_return_temp',
              'oxygen', 'smoke_temp', 'chute_temp', 'alarm')
TOLERANCES = {'power': 10.0, 'boiler_temp': 5.0, 'outside_temp': 5.0,
              'runtime_minutes': 60.0, 'boiler_return_temp': 5.0, 'oxygen': 2.0}
REQUIRED = ('power', 'boiler_temp', 'outside_temp', 'runtime_minutes')


def stamp(value):
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return result.astimezone(UTC) if result.tzinfo else None
    except (AttributeError, TypeError, ValueError):
        return None


def cleaning_days(value, now):
    """Calendar days in the configured local timezone, independent of calibration."""
    cleaned = stamp(value)
    if cleaned is None:
        return None
    if now.tzinfo is None:
        raise ValueError('Current time must include a timezone')
    return max(0, (now.date() - cleaned.astimezone(now.tzinfo).date()).days)


def cleaning_snapshot(settings, now):
    """Derived API fields only: never persist counters or alter historical dates."""
    result = copy.deepcopy(settings)
    result['as_of'] = now.astimezone(UTC).isoformat()
    result['timezone'] = getattr(now.tzinfo, 'key', 'UTC')
    result['cleaning_days'] = cleaning_days(result.get('last_cleaning'), now)
    for component in result.get('components', {}).values():
        component['cleaning_days'] = cleaning_days(component.get('last_cleaning'), now)
    return result


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def number(value):
    # Scotteprotocol returns formatted numeric strings for live temperatures.
    try:
        result = float(value) if not isinstance(value, bool) else None
        return result if finite(result) else None
    except (ValueError, TypeError):
        return None


def normalize_settings(settings):
    """Keep legacy reminders, without guessing what an unclassified clean meant."""
    result = copy.deepcopy(settings)
    components = result.setdefault('components', {})
    for name in COMPONENTS:
        item = components.setdefault(name, {'last_cleaning': None, 'reference': None})
        if not isinstance(item, dict):
            raise ValueError('Invalid cleaning component')
        if item.get('last_cleaning') is not None and stamp(item['last_cleaning']) is None:
            raise ValueError('Invalid cleaning date')
    history = result.setdefault('history', [])
    if not isinstance(history, list):
        raise ValueError('Invalid cleaning history')
    if result.get('last_cleaning') and not history:
        history.append({'at': result['last_cleaning'], 'target': 'legacy',
                        'note': 'Previous burner cleaning; component not specified'})
    return result


def record_cleaning(settings, target, now):
    if target not in (*COMPONENTS, 'both'):
        raise ValueError('Unknown cleaning target')
    result = normalize_settings(settings)
    at = now.astimezone(UTC).isoformat()
    for name in COMPONENTS if target == 'both' else (target,):
        result['components'][name] = {'last_cleaning': at, 'reference': None}
    # The existing burner reminder continues to track burner/grate cleaning.
    if target in ('grate', 'both'):
        result['last_cleaning'] = at
    result['history'].append({'at': at, 'target': target})
    return result


def read_history(path, start, end):
    """Read-only, indexed time window, streamed into compact ten-minute blocks."""
    path = Path(path).resolve()
    columns = ','.join("MAX(CASE WHEN parameter='" + p + "' THEN value END) AS " + p
                       for p in PARAMETERS)
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)) as conn:
        deadline = time.monotonic() + 15
        conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
        conn.execute('PRAGMA query_only=ON')
        conn.row_factory = sqlite3.Row
        def rows():
            # Finish each day's SELECT before starting the next. In rollback-
            # journal databases this avoids one long read lock on live history.
            current = start
            final = end + timedelta(microseconds=1)
            while current < final:
                following = min(current + timedelta(days=1), final)
                cursor = conn.execute(
                    'SELECT timestamp,' + columns + ' FROM measurements INDEXED BY idx_measurements_time '
                    'WHERE timestamp>=? AND timestamp<? AND parameter IN (' +
                    ','.join('?' for _ in PARAMETERS) + ') GROUP BY timestamp ORDER BY timestamp',
                    [current.isoformat(), following.isoformat(), *PARAMETERS])
                try:
                    yield from cursor
                finally:
                    cursor.close()
                current = following
        return stable_blocks(rows())


def stable_blocks(rows):
    """Reject warm-up, gaps, low/unstable output, invalid values and alarm periods.

    Runtime is a conservative power-continuity proxy because older history does
    not record operating mode. Cap it after two hours (thermal steady state).
    """
    groups = {}
    previous = started = None
    seen_minutes = set()
    for row in rows:
        at = stamp(row['timestamp'])
        power = row['power']
        if at is None:
            continue
        minute = int(at.timestamp() // 60)
        if minute in seen_minutes:
            continue
        seen_minutes.add(minute)
        if (not finite(power) or not 10 <= power <= 100 or
                (previous is not None and (at - previous).total_seconds() > 120)):
            started = None
        previous = at
        if not finite(power) or not 10 <= power <= 100:
            continue
        if started is None:
            started = at
        runtime = (at - started).total_seconds() / 60
        if runtime < 30:
            continue
        if row['alarm'] is not None and row['alarm'] != 0:
            started = None
            continue
        values = {key: row[key] for key in PARAMETERS if finite(row[key])}
        if not all(key in values for key in REQUIRED if key != 'runtime_minutes'):
            continue
        if not (20 <= values['boiler_temp'] <= 100 and -50 <= values['outside_temp'] <= 60):
            continue
        values.update(t=at.timestamp(), runtime_minutes=min(runtime, 120))
        groups.setdefault(minute // 10, []).append(values)
    result = []
    for samples in groups.values():
        if len(samples) < 8 or samples[-1]['t'] - samples[0]['t'] < 420:
            continue
        if max(s['power'] for s in samples) - min(s['power'] for s in samples) > 10:
            continue
        if max(s['boiler_temp'] for s in samples) - min(s['boiler_temp'] for s in samples) > 4:
            continue
        block = {'t': median(s['t'] for s in samples)}
        for key in (*PARAMETERS, 'runtime_minutes'):
            values = [s[key] for s in samples if key in s]
            if key in ('smoke_temp', 'chute_temp'):
                low, high = (20, 350) if key == 'smoke_temp' else (-10, 150)
                values = [v for v in values if low <= v <= high]
            if len(values) >= 8:
                block[key] = median(values)
        # Invalid sensor sentinels and implausible values never enter a model.
        for sensor, low, high in [('smoke_temp', 20, 350), ('chute_temp', -10, 150)]:
            if sensor in block and not low <= block[sensor] <= high:
                del block[sensor]
        result.append(block)
    return result


def correlation(rows, feature, sensor):
    pairs = [(r[feature], r[sensor]) for r in rows if feature in r and sensor in r]
    if len(pairs) < 24:
        return None
    x, y = zip(*pairs)
    mx, my = sum(x)/len(x), sum(y)/len(y)
    xx, yy = sum((v-mx)**2 for v in x), sum((v-my)**2 for v in y)
    return round(sum((a-mx)*(b-my) for a,b in pairs)/math.sqrt(xx*yy), 2) if xx*yy > 1e-8 else None


def learn_reference(blocks, sensor, cleaned, now):
    end = min(cleaned + timedelta(hours=72), now)
    rows = [r for r in blocks if cleaned.timestamp() <= r['t'] <= end.timestamp() and sensor in r]
    if len(rows) < 24 or rows[-1]['t'] - rows[0]['t'] < 6*3600:
        return None
    features = list(REQUIRED)
    features.extend(k for k in ('boiler_return_temp', 'oxygen') if
                    sum(k in r for r in rows) >= .9*len(rows))
    rows = [r for r in rows if all(k in r for k in features)]
    if len(rows) < 24 or rows[-1]['t'] - rows[0]['t'] < 6*3600:
        return None
    # Freeze the earliest adequate clean period, also when learning from old data.
    end_index = next(i for i in range(23, len(rows)) if rows[i]['t']-rows[0]['t'] >= 6*3600)
    rows = rows[:end_index+1]
    return {'version': VERSION, 'cleaned_at': cleaned.isoformat(),
            'learned_at': now.isoformat(), 'temperature_c': median(r[sensor] for r in rows),
            'features': features, 'samples': [
                {k:r[k] for k in ('t', sensor, *features)} for r in rows]}


def matched_delta(row, reference, sensor):
    features = reference['features']
    if not all(k in row for k in features) or sensor not in row:
        return None
    matches = []
    for sample in reference['samples']:
        distances = [abs(row[k]-sample[k])/TOLERANCES[k] for k in features]
        # Warm-up and fully warmed operation must not be compared.
        same_runtime = (row['runtime_minutes'] >= 120) == (sample['runtime_minutes'] >= 120)
        if same_runtime and max(distances) <= 1:
            matches.append((sum(d*d for d in distances), sample[sensor]))
    if len(matches) < 3:
        return None
    matches.sort()
    return row[sensor] - median(v for _,v in matches[:7])


def forecast(daily, current, threshold):
    """Theil-Sen daily drift; suppress weak, short, flat or distant forecasts."""
    days = sorted(daily)
    if len(days) < 7 or days[-1] - days[0] < 7:
        return None, None
    points = [(d, median(daily[d])) for d in days if len(daily[d]) >= 6]
    slopes = sorted((b[1]-a[1])/(b[0]-a[0]) for i,a in enumerate(points)
                    for b in points[i+1:] if b[0]-a[0] >= 3)
    if len(points) < 7 or len(slopes) < 10 or points[-1][0]-points[0][0] < 7:
        return None, None
    low, mid, high = slopes[len(slopes)//4], median(slopes), slopes[3*len(slopes)//4]
    trend = round(mid, 2)
    if low <= .05 or mid <= .05 or high/low > 3 or current >= threshold:
        return trend, None
    remaining = threshold - current
    soon, late = remaining/high, remaining/low
    if late > 90:
        return trend, None
    return trend, {'earliest_days': max(0, math.floor(soon/7)*7),
                   'latest_days': max(7, math.ceil(late/7)*7)}


def calibration_progress(blocks, sensor, cleaned, now):
    """Summarize eligible post-clean blocks without treating partial data as a baseline."""
    deadline = min(cleaned + timedelta(hours=72), now)
    rows = [row for row in blocks
            if cleaned.timestamp() <= row['t'] <= deadline.timestamp()
            and sensor in row and all(key in row for key in REQUIRED)]
    features = list(REQUIRED)
    features.extend(key for key in ('boiler_return_temp', 'oxygen')
                    if rows and sum(key in row for row in rows) >= .9 * len(rows))
    rows = [row for row in rows if all(key in row for key in features)]
    elapsed = ((rows[-1]['t'] - rows[0]['t']) / 3600) if len(rows) >= 2 else 0.0
    block_progress = min(1.0, len(rows) / 24)
    time_progress = min(1.0, elapsed / 6)
    percent = round(100 * min(block_progress, time_progress))
    return {'stable_blocks': len(rows), 'required_blocks': 24,
            'elapsed_hours': round(elapsed, 1), 'required_hours': 6,
            'progress_percent': percent, 'window_hours': 72,
            'sensor': sensor,
            'complete': len(rows) >= 24 and elapsed >= 6,
            'expired': now >= cleaned + timedelta(hours=72)}


def analyze_component(name, component, blocks, now):
    sensor, threshold = COMPONENTS[name]
    result = dict(status='learning', percent=None, reference_c=None, corrected_current_c=None,
                  drift_c=None, trend_c_per_day=None, forecast=None, reason='Register a documented cleaning first.',
                  last_cleaning=component.get('last_cleaning'), comparable_blocks=0, influences={},
                  sensor=sensor, calibration=None)
    cleaned = stamp(component.get('last_cleaning'))
    if cleaned is None or cleaned > now:
        return result, None
    reference = component.get('reference')
    if not (isinstance(reference, dict) and reference.get('version') == VERSION and
            reference.get('cleaned_at') == cleaned.isoformat()):
        reference = learn_reference(blocks, sensor, cleaned, now)
    if reference is None:
        progress = calibration_progress(blocks, sensor, cleaned, now)
        result['calibration'] = progress
        result['reason'] = (
            f"Calibrating clean baseline: {progress['stable_blocks']}/{progress['required_blocks']} stable blocks; "
            f"{progress['elapsed_hours']:.1f}/{progress['required_hours']} stable hours within 72 hours after cleaning."
        )
        if progress['expired']:
            result['reason'] = 'Insufficient stable data within the first 72 hours after cleaning; no reliable clean reference. Inspect available history; do not reset unless actually cleaned.'
        return result, None
    result.update(reference_c=round(reference['temperature_c'], 1),
                  normalized_for=reference['features'], reference_blocks=len(reference['samples']))
    matched = []
    reference_end = max(s['t'] for s in reference['samples'])
    for row in blocks:
        if row['t'] <= reference_end or row['t'] < (now-timedelta(days=21)).timestamp():
            continue
        delta = matched_delta(row, reference, sensor)
        if delta is not None:
            matched.append((row['t'], delta))
    result['comparable_blocks'] = len(matched)
    result['influences'] = {k: correlation(blocks, k, sensor) for k in TOLERANCES}
    recent = [(t,d) for t,d in matched if t >= (now-timedelta(hours=6)).timestamp()]
    if len(recent) < 6 or recent[-1][0] - recent[0][0] < 50*60 or (now.timestamp()-recent[-1][0]) > 2*3600:
        result['status'] = 'waiting'
        result['reason'] = 'Need an hour of recent, stable operation matching the clean reference.'
        return result, reference
    drift = median(d for _,d in recent)
    percent = max(0, min(100, 5*round(100*drift/threshold/5)))
    daily = {}
    for t,d in matched:
        daily.setdefault(int(t//86400), []).append(d)
    trend, prediction = forecast(daily, drift, threshold)
    result.update(status='recommended' if percent >= 100 else 'approaching' if percent >= 50 else 'normal',
                  percent=percent, corrected_current_c=round(reference['temperature_c']+drift, 1),
                  drift_c=round(drift, 1), trend_c_per_day=trend, forecast=prediction,
                  latest_sample_at=datetime.fromtimestamp(recent[-1][0], UTC).isoformat(),
                  reason='Matched-condition temperature drift; advisory index, not measured soot.',
                  advisory_rise_c=threshold)
    return result, reference


def retain_cycle_index(component, result, blocked=False):
    """Hold advisory peak for this documented cycle; raw drift stays independent.

    Call while holding the settings lock with current cycle state. Only valid
    matched-temperature estimates can raise the peak, never a safety warning.
    A documented cleaning replaces the component and removes its previous peak.
    """
    if not stamp(component.get('last_cleaning')) or blocked:
        return False
    peak = component.get('peak_percent')
    if not finite(peak) or not 0 <= peak <= 100:
        peak = None
    raw = result.get('percent')
    valid = (finite(raw) and 0 <= raw <= 100
             and result.get('status') in ('normal', 'approaching', 'recommended'))
    changed = False
    result['measurement_percent'] = raw if valid else None
    if valid and (peak is None or raw > peak):
        peak = raw
        component['peak_percent'] = peak
        changed = True
    if peak is None:
        return changed
    result['retained'] = not valid or raw < peak
    result['percent'] = peak
    result['status'] = ('recommended' if peak >= 100 else
                        'approaching' if peak >= 50 else 'normal')
    if result['retained']:
        result['forecast'] = None
        reason = result.get('reason') or ''
        result['reason'] = (reason + ' Holding the highest validated advisory index since the last documented cleaning; '
                            'a lower or unavailable temperature estimate does not reset the index.').strip()
    return changed


def chute_safety(live, reference=None, now=None):
    """Surface possible hazards separately; controller alarms remain authoritative."""
    if not live.get('connected'):
        return None
    if 'timestamp' in live:
        at = stamp(live['timestamp'])
        age = ((now or datetime.now(UTC))-at).total_seconds() if at else None
        if age is None or not -5 <= age <= 60:
            return None
    values = live.get('values', {})
    chute, limit = number(values.get('chute_temp')), number(values.get('chute_temp_max'))
    if not finite(chute):
        return None
    if chute < -10 or chute == 999:
        return {'kind': 'sensor', 'message': 'Invalid Chute temperature; check sensor and controller alarms.'}
    if chute > 150:
        return {'kind': 'safety', 'message': 'Extreme Chute reading; possible safety event or sensor fault. Check controller alarms immediately.'}
    if finite(limit) and 0 < limit <= 150 and chute >= limit:
        return {'kind': 'safety', 'message': 'Chute temperature reached the controller limit; check controller alarms immediately.'}
    if reference and chute - reference.get('temperature_c', chute) >= 16:
        return {'kind': 'safety', 'message': 'Unusually high Chute temperature; possible safety event, not a cleaning diagnosis.'}
    return None


class CleaningAnalyzer:
    """At most one history calculation per five minutes, per cleaning cycle."""
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.cache = None

    def evaluate(self, settings, now):
        key = tuple(settings['components'][n].get('last_cleaning') for n in COMPONENTS)
        with self.lock:
            if self.cache and self.cache[0] == key and 0 <= time.monotonic()-self.cache[1] < 300:
                return copy.deepcopy(self.cache[2])
            recorded = [stamp(value) for value in key if value]
            recent_cycle = bool(recorded) and all(value >= now-timedelta(days=21) for value in recorded)
            # A new clean cycle has no usable pre-clean baseline. Avoid scanning
            # three weeks of SQLite history while its first six stable hours accrue.
            start = (min(recorded)-timedelta(minutes=40) if recent_cycle
                     else now-timedelta(days=21, minutes=40))
            blocks = read_history(self.path, start, now) if recorded else []
            extra = {}
            output = {'generated_at': now.isoformat(), 'components': {}, 'references': {},
                      'method': 'Matched operating conditions; ten-minute medians; daily Theil-Sen trend.',
                      'limitations': 'Runtime uses power continuity; historical mode/alarms may be unavailable. Percent is an advisory temperature-drift index, not soot mass.'}
            for name in COMPONENTS:
                component = settings['components'][name]
                cleaned = stamp(component.get('last_cleaning'))
                source = blocks
                if cleaned and cleaned < start and not component.get('reference') and cleaned >= now-timedelta(days=89):
                    period = cleaned.isoformat()
                    if period not in extra:
                        extra[period] = read_history(self.path, cleaned-timedelta(minutes=40), cleaned+timedelta(hours=72))
                    source = sorted({row['t']: row for row in extra[period] + blocks}.values(),
                                    key=lambda row: row['t'])
                analysis, reference = analyze_component(name, component, source, now)
                output['components'][name] = analysis
                if reference is not None:
                    output['references'][name] = reference
            self.cache = (key, time.monotonic(), copy.deepcopy(output))
            return output
