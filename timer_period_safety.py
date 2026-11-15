"""Persistent Advanced Timer period state.

This module performs no burner commands.
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path


def normalize_period(period):
    if not isinstance(period, (list, tuple)) or len(period) != 2:
        raise ValueError("Invalid timer period")

    start = datetime.fromisoformat(period[0])
    end = datetime.fromisoformat(period[1])

    if (start.tzinfo is None) != (end.tzinfo is None):
        raise ValueError("Mixed naive and aware timer period")
    if start.tzinfo is not None:
        start = start.astimezone(timezone.utc)
        end = end.astimezone(timezone.utc)

    if start >= end:
        raise ValueError("Invalid timer period order")

    return [start.isoformat(), end.isoformat()]


def empty_state():
    return {
        "version": 1,
        "active_period": None,
        "stop_pending": None,
        "finished_periods": [],
    }


def load_state(path):
    path = Path(path)

    if not path.exists():
        return None

    data = json.loads(path.read_text())

    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("Unsupported timer state")

    active = data.get("active_period")
    finished = data.get("finished_periods")

    if not isinstance(finished, list):
        raise ValueError("Invalid finished periods")

    return {
        "version": 1,
        "active_period": (
            normalize_period(active)
            if active is not None
            else None
        ),
        "stop_pending": (
            normalize_period(data.get("stop_pending"))
            if data.get("stop_pending") is not None
            else None
        ),
        "finished_periods": [
            normalize_period(p) for p in finished
        ],
    }


def save_state(path, state):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    validated = {
        "version": 1,
        "active_period": (
            normalize_period(state["active_period"])
            if state["active_period"] is not None
            else None
        ),
        "stop_pending": (
            normalize_period(state.get("stop_pending"))
            if state.get("stop_pending") is not None
            else None
        ),
        "finished_periods": [
            normalize_period(p)
            for p in state["finished_periods"]
        ],
    }

    temporary = path.with_name(path.name + ".tmp")

    with temporary.open("w") as f:
        json.dump(validated, f, indent=2)
        f.flush()
        os.fsync(f.fileno())

    os.replace(temporary, path)

    # Make the rename durable on the Pi as well as the JSON contents.
    if hasattr(os, "O_DIRECTORY"):
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    return validated


def period_start_allowed(
    period,
    moment,
    state,
):
    """Determine whether a scheduled weather period may run.

    No I/O and no burner commands.
    """

    if period is None:
        return False

    period_id = normalize_period(period)
    normal_start = datetime.fromisoformat(period_id[0])
    normal_end = datetime.fromisoformat(period_id[1])

    if state is None:
        state = empty_state()

    finished = state["finished_periods"]
    active = state["active_period"]

    # A finished period must never reopen.
    if period_id in finished:
        return False

    if state.get("stop_pending") == period_id:
        return False

    # The normal scheduled period is always eligible.
    if normal_start <= moment < normal_end:
        return True

    # Before the normal start, this is a new period.
    if moment < normal_start:
        return True

    # After the normal end, only a previously registered
    # active period is eligible to continue.
    if moment >= normal_end:
        return active == period_id

    return False


def finish_period(state, period):
    """Return state with the specified period marked finished."""

    period_id = normalize_period(period)

    updated = {
        "version": 1,
        "active_period": state["active_period"],
        "stop_pending": state.get("stop_pending"),
        "finished_periods": [
            list(p) for p in state["finished_periods"]
        ],
    }

    if period_id not in updated["finished_periods"]:
        updated["finished_periods"].append(period_id)

    if updated["active_period"] == period_id:
        updated["active_period"] = None

    if updated["stop_pending"] == period_id:
        updated["stop_pending"] = None

    return updated


def activate_period(state, period):
    """Return state with the specified period marked active."""

    period_id = normalize_period(period)

    if period_id in state["finished_periods"]:
        raise ValueError("Cannot reactivate finished period")

    if state.get("stop_pending") == period_id:
        raise ValueError("Cannot reactivate stop-pending period")

    return {
        "version": 1,
        "active_period": period_id,
        "stop_pending": state.get("stop_pending"),
        "finished_periods": [
            list(p) for p in state["finished_periods"]
        ],
    }


def mark_stop_pending(state, period):
    """Block restarting a period before issuing its STOP."""

    period_id = normalize_period(period)

    updated = {
        "version": 1,
        "active_period": state["active_period"],
        "stop_pending": period_id,
        "finished_periods": [
            list(p) for p in state["finished_periods"]
        ],
    }

    return updated


def automatic_start_allowed(
    period,
    moment,
    state,
    running,
    recovered_after_restart=False,
):
    """Fail-safe permission for automatic period START."""

    if not period_start_allowed(period, moment, state):
        return False

    period_id = normalize_period(period)
    normal_end = datetime.fromisoformat(period_id[1])

    # During an after-extension, never restart a stopped
    # burner based only on a recovered active-period record.
    if (
        recovered_after_restart
        and moment >= normal_end
        and not running
    ):
        return False

    return True


def load_state_safe(path):
    """Load state without granting permission on read failure."""

    try:
        state = load_state(path)

        if state is None:
            return empty_state(), False

        return state, True

    except (OSError, ValueError, TypeError, KeyError):
        # Unknown/corrupt state must not authorize
        # a recovered after-extension.
        return empty_state(), False
