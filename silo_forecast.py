"""Pure, deterministic helpers for the shared silo forecast API."""
from __future__ import annotations

import copy
import math
import threading
import time
from datetime import datetime, timezone, timedelta


def as_utc(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    else:
        raise ValueError("timestamp is missing")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _number(value):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def verified_refill_level(requested, readback, tolerance_kg=0.5):
    """Return the controller-confirmed content when it matches the update."""
    requested_value = _number(requested)
    readback_value = _number(readback)
    tolerance = _number(tolerance_kg)
    if (
        requested_value is None or readback_value is None or tolerance is None
        or requested_value < 0 or readback_value < 0
        or requested_value >= 10000 or readback_value >= 10000
        or tolerance < 0
        or abs(requested_value - readback_value) > tolerance
    ):
        return None
    return readback_value


def normalize_history(rows, manual_edits=(), edit_window_seconds=120, edit_bucket_seconds=0):
    """Sort display rows and omit explicit manual content edits, never source data."""
    edits = sorted(as_utc(item) for item in manual_edits)
    normalized = []
    for row in rows or ():
        try:
            stamp = as_utc(row.get("timestamp"))
            value = _number(row.get("value", row.get("kg")))
        except (ValueError, TypeError, AttributeError):
            continue
        if value is None or value < 0 or value >= 10000:
            continue
        excluded = False
        for edit in edits:
            if edit_bucket_seconds > 0:
                bucket_start = edit.replace(
                    minute=(edit.minute // edit_bucket_seconds) * edit_bucket_seconds,
                    second=0,
                    microsecond=0,
                )
                edit_window_end = edit + timedelta(seconds=edit_window_seconds)
                stamp_bucket = stamp.replace(
                    minute=(stamp.minute // edit_bucket_seconds) * edit_bucket_seconds,
                    second=0,
                    microsecond=0,
                )
                end_bucket = edit_window_end.replace(
                    minute=(edit_window_end.minute // edit_bucket_seconds) * edit_bucket_seconds,
                    second=0,
                    microsecond=0,
                )
                if stamp_bucket in {bucket_start, end_bucket}:
                    excluded = True
                    break
            elif edit <= stamp <= edit + timedelta(seconds=edit_window_seconds):
                excluded = True
                break
        if excluded:
            continue
        normalized.append((stamp, value))
    normalized.sort(key=lambda item: item[0])
    deduplicated = []
    for stamp, value in normalized:
        if deduplicated and deduplicated[-1][0] == stamp:
            deduplicated[-1] = (stamp, value)
        else:
            deduplicated.append((stamp, value))
    return [{"timestamp": stamp.isoformat(), "value": value} for stamp, value in deduplicated]


def stabilize_history(rows, threshold_kg=25.0, confirmations=2):
    """Suppress isolated silo jumps unless a later reading confirms the level."""
    points = []
    for row in rows or ():
        try:
            stamp = as_utc(row.get("timestamp"))
            value = _number(row.get("value", row.get("kg")))
        except (ValueError, TypeError, AttributeError):
            continue
        if value is not None and value >= 0:
            points.append((stamp, value, row))
    points.sort(key=lambda item: item[0])
    if confirmations <= 1 or threshold_kg <= 0:
        return [dict(item[2]) for item in points]

    accepted = []
    index = 0
    while index < len(points):
        stamp, value, original = points[index]
        baseline = accepted[-1][1] if accepted else value
        if abs(value - baseline) < threshold_kg:
            accepted.append((stamp, value, original))
            index += 1
            continue

        end = index + 1
        while end < len(points) and abs(points[end][1] - value) < threshold_kg:
            end += 1
        if end - index >= confirmations:
            for candidate in points[index:end]:
                accepted.append(candidate)
        index = end

    return [dict(item[2]) for item in accepted]


def suppress_undocumented_increases(rows, *, refill_at=None, refill_level_kg=None, threshold_kg=25.0):
    """Hide upward jumps unless an operator documented a refill at that time."""
    points = []
    for row in rows or ():
        try:
            stamp = as_utc(row.get("timestamp"))
            value = _number(row.get("value", row.get("kg")))
        except (ValueError, TypeError, AttributeError):
            continue
        if value is not None and value >= 0:
            points.append((stamp, value, dict(row)))
    points.sort(key=lambda item: item[0])

    refill_stamp = None
    refill_level = _number(refill_level_kg)
    if refill_at and refill_level is not None:
        try:
            refill_stamp = as_utc(refill_at)
        except (ValueError, TypeError):
            pass

    result = []
    baseline = None
    refill_applied = False
    for stamp, value, original in points:
        if refill_stamp and not refill_applied and stamp >= refill_stamp:
            baseline = refill_level
            refill_applied = True
        if baseline is None:
            baseline = value
            result.append(original)
            continue
        if value > baseline + threshold_kg:
            continue
        result.append(original)
        # Pellet consumption can lower content; small sensor/readback drift is
        # tolerated, but the baseline never ratchets upward without refill.
        baseline = min(baseline, value)

    return result


def detect_verified_refill(readings, attempts, *, last_refill_at=None,
                           minimum_increase_kg=25.0, confirmations=2,
                           target_tolerance_kg=2.0, previous_tolerance_kg=5.0,
                           max_delay_seconds=86400, max_gap_seconds=300):
    """Match an explicit refill request to persistent controller measurements.

    Corrections and ordinary setting writes are excluded unless their caller
    marked them as a refill. Legacy unmatched refill writes may be marked
    legacy_refill during a one-time historical reconciliation.
    """
    last_refill = None
    if last_refill_at:
        try:
            last_refill = as_utc(last_refill_at)
        except (TypeError, ValueError):
            pass

    samples = []
    for row in readings or ():
        try:
            stamp = as_utc(row.get("timestamp"))
            value = _number(row.get("value", row.get("kg")))
        except (TypeError, ValueError, AttributeError):
            continue
        if value is not None and 0 <= value < 10000:
            samples.append((stamp, value))
    samples.sort(key=lambda item: item[0])

    candidates = []
    for attempt in attempts or ():
        if attempt.get("intent") not in {"refill", "legacy_refill"}:
            continue
        try:
            requested_at = as_utc(attempt.get("timestamp"))
            old_value = _number(attempt.get("old_kg"))
            target = _number(attempt.get("requested_kg"))
        except (TypeError, ValueError, AttributeError):
            continue
        if (old_value is None or target is None or
                target - old_value < float(minimum_increase_kg) or
                (last_refill is not None and requested_at <= last_refill)):
            continue

        previous = next(((stamp, value) for stamp, value in reversed(samples)
                         if stamp <= requested_at), None)
        if previous is None or abs(previous[1] - old_value) > previous_tolerance_kg:
            continue

        run = []
        for stamp, value in samples:
            if stamp <= requested_at:
                continue
            if stamp > requested_at + timedelta(seconds=max_delay_seconds):
                break
            if (abs(value - target) <= target_tolerance_kg and
                    value - previous[1] >= minimum_increase_kg):
                if run and (stamp - run[-1][0]).total_seconds() > max_gap_seconds:
                    run = []
                run.append((stamp, value))
                if len(run) >= confirmations:
                    candidates.append({
                        "timestamp": run[0][0].isoformat(),
                        "level_kg": run[0][1],
                        "increase_kg": round(run[0][1] - previous[1], 3),
                        "requested_kg": target,
                        "request_timestamp": requested_at.isoformat(),
                        "source": "controller_history_confirmed",
                    })
                    break
            else:
                run = []


    return max(candidates, key=lambda item: item["timestamp"], default=None)


def downsample_history(rows, max_points=120):
    rows = list(rows or ())
    if max_points < 2 or len(rows) <= max_points:
        return copy.deepcopy(rows)
    last = len(rows) - 1
    indices = sorted({round(i * last / (max_points - 1)) for i in range(max_points)})
    return [copy.deepcopy(rows[index]) for index in indices]


def average_per_day(total_kg, start, end):
    total = _number(total_kg)
    if total is None or total <= 0:
        return None
    try:
        start_utc, end_utc = as_utc(start), as_utc(end)
    except (ValueError, TypeError):
        return None
    seconds = (end_utc - start_utc).total_seconds()
    if seconds <= 0:
        return None
    return total / max(seconds / 86400.0, 1 / 24)


def build_forecast_snapshot(*, generated_at, timezone_name, current_kg, current_timestamp,
                            current_fresh, history, daily_consumption, consumption_total_kg,
                            consumption_period_start, consumption_source, last_refill_at=None,
                            last_refill_level_kg=None, refill_documented=False):
    now = as_utc(generated_at)
    current = _number(current_kg)
    if current is not None and (current < 0 or current >= 10000):
        current = None
    daily = _number(daily_consumption)
    if daily is not None and daily <= 0:
        daily = None

    points = []
    for row in history or ():
        try:
            stamp, value = as_utc(row["timestamp"]), _number(row["value"])
        except (KeyError, ValueError, TypeError):
            continue
        if value is not None and 0 <= value < 10000:
            points.append((stamp, value))

    refill_at = None
    refill_level = None
    if refill_documented and last_refill_at:
        try:
            refill_dt = as_utc(last_refill_at)
            level = _number(last_refill_level_kg)
            if level is not None and 0 <= level < 10000 and refill_dt <= now:
                refill_at, refill_level = refill_dt.isoformat(), level
                points.append((refill_dt, level))
        except (ValueError, TypeError):
            pass
    points.sort(key=lambda item: item[0])
    dedup = {}
    for stamp, value in points:
        dedup[stamp] = value

    days_remaining = None
    estimated_empty_at = None
    status = "ready"
    if current is None:
        status = "current_unavailable"
    elif not current_fresh:
        status = "current_stale"
    elif daily is None:
        status = "consumption_unavailable"
    else:
        days_remaining = max(current, 0.0) / daily
        empty_dt = now + timedelta(days=days_remaining)
        if current > 0 and empty_dt < now:
            empty_dt = now
        estimated_empty_at = empty_dt.isoformat()
        if current == 0:
            status = "empty"

    return {
        "generated_at": now.isoformat(),
        "timezone": str(timezone_name or "UTC"),
        "current_kg": current,
        "current_timestamp": as_utc(current_timestamp).isoformat() if current_timestamp else None,
        "current_fresh": bool(current_fresh),
        "history": [{"timestamp": stamp.isoformat(), "value": value} for stamp, value in sorted(dedup.items())],
        "last_refill_at": refill_at,
        "last_refill_level_kg": refill_level,
        "refill_documented": bool(refill_at),
        "daily_consumption_kg": daily,
        "consumption_total_kg": _number(consumption_total_kg),
        "consumption_period_start": as_utc(consumption_period_start).isoformat() if consumption_period_start else None,
        "consumption_source": str(consumption_source or "unavailable"),
        "estimated_empty_at": estimated_empty_at,
        "days_remaining": days_remaining,
        "status": status,
    }


class SnapshotCache:
    """Serialize concurrent refreshes and share the same snapshot."""
    def __init__(self, ttl_seconds=10.0, clock=time.monotonic):
        self.ttl_seconds = float(ttl_seconds)
        self._clock = clock
        self._lock = threading.Lock()
        self._value = None
        self._created_at = None

    def get(self, factory):
        with self._lock:
            now = self._clock()
            if self._value is not None and self._created_at is not None and now - self._created_at < self.ttl_seconds:
                return copy.deepcopy(self._value)
            value = factory()
            self._value = copy.deepcopy(value)
            self._created_at = self._clock()
            return copy.deepcopy(self._value)

    def invalidate(self):
        with self._lock:
            self._value = None
            self._created_at = None
