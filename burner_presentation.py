"""Conservative presentation only; never changes command safety or writes hardware."""
import math
from datetime import datetime, timezone
from command_safety import observed_state, utc


def classify(snapshot, command, control, now=None):
    now = utc(now or datetime.now(timezone.utc))
    values = snapshot.get('values', {})
    mode = str(values.get('mode', '')).strip().lower()
    running, stamp = observed_state(snapshot, now)
    result = dict(observed_at=snapshot.get('timestamp'), state='unknown', label='Ukendt status', mode=values.get('mode'),
                  temperature=None, start_threshold=None, blocked=command.get('blocked', True))
    if running is None:
        return result
    if mode.startswith('starting '):
        result.update(state='starting', label=values['mode']); return result
    if mode in ('running', 'making hotwater', 'running on battery'):
        result.update(state='active', label=values['mode']); return result
    if running:
        result.update(state='controller_waiting', label=values['mode']); return result
    result.update(state='stopped', label=values['mode'])
    pending = command.get('pending')
    if not pending or pending.get('action') != 'start':
        return result
    result.update(state='unconfirmed', label='START ikke bekræftet')
    if pending.get('stage') != 'accepted' or pending.get('detail') != 'OK':
        return result
    result.update(state='accepted', label='START accepteret · afventer status')
    try:
        keys = ('boiler_temp', 'boiler_temp_set', 'boiler_temp_diff_down')
        if any(k in snapshot.get('errors', {}) for k in (*keys, 'alarm')):
            return result
        temp, target, diff = [float(values[k]) for k in keys]
        if not all(math.isfinite(v) for v in (temp, target, diff)) or not (0 < diff < target <= 100 and 0 <= temp <= 110):
            return result
        threshold = target - diff
        result.update(temperature=temp, start_threshold=threshold)
        # A new, observed Shut off -> Stopped transition provides evidence of
        # enablement. ACK and temperature alone are insufficient. Old pending
        # records without before_mode remain unconfirmed after restart.
        timers_clear = all(values.get(k) == '00;00' for k in ('timer_heating_period', 'timer_hotwater_period'))
        allowed = (timers_clear and control.get('verified') is True and control.get('allows_heat') is True
                   and -5 <= (now - utc(control['timestamp'])).total_seconds() <= 30)
        if (allowed and mode == 'stopped' and str(values.get('alarm', '')).lower() == 'ok'
                and pending.get('before_mode', '').lower() == 'shut off'
                and stamp >= utc(pending['observe_after']) and temp > threshold):
            result.update(state='waiting_heat', label='Venter på varmebehov')
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    return result
