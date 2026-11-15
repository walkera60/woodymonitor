#!/usr/bin/env python3
"""Read-only, hardware-free regression checks for Woody timer safety helpers."""
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from timer_period_safety import (
    empty_state, activate_period, finish_period, mark_stop_pending,
    period_start_allowed, automatic_start_allowed, load_state_safe, save_state,
)

p = ('2026-10-18T16:00:00', '2026-10-18T18:00:00')
before = datetime(2026, 10, 18, 15, 45)
during = datetime(2026, 10, 18, 17)
after = datetime(2026, 10, 18, 18, 20)
state = empty_state()
assert period_start_allowed(p, before, state)
assert period_start_allowed(p, during, state)
assert not period_start_allowed(p, after, state)
active = activate_period(state, p)
assert period_start_allowed(p, after, active)
assert not automatic_start_allowed(p, after, active, running=False, recovered_after_restart=True)
assert automatic_start_allowed(p, after, active, running=True, recovered_after_restart=True)
pending = mark_stop_pending(active, p)
assert not period_start_allowed(p, during, pending)
assert not period_start_allowed(p, after, pending)
finished = finish_period(pending, p)
assert not period_start_allowed(p, before, finished)
assert not period_start_allowed(p, during, finished)
assert not period_start_allowed(p, after, finished)
next_p = ('2026-10-19T16:00:00', '2026-10-19T18:00:00')
assert period_start_allowed(next_p, datetime(2026, 10, 19, 15, 45), finished)
with tempfile.TemporaryDirectory() as d:
    path = Path(d) / 'state.json'
    saved = save_state(path, pending)
    recovered, valid = load_state_safe(path)
    assert valid and recovered == saved
    path.write_text('{broken')
    recovered, valid = load_state_safe(path)
    assert not valid
    assert not period_start_allowed(p, after, recovered)
print('PASS: 13 safety helper assertions; no hardware or production files accessed')
