import json
import threading
from pathlib import Path

LOCK = threading.RLock()
FILE = Path(__file__).resolve().parent / "data" / "feeder_calibration_session.json"

def load():
    with LOCK:
        if not FILE.exists():
            return None
        return json.loads(FILE.read_text())


def save(data):
    """Atomically and durably persist a calibration session."""
    import os

    with LOCK:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".tmp")

        try:
            with tmp.open("w") as f:
                json.dump(data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())

            os.replace(tmp, FILE)

            # Persist the directory entry where supported.
            try:
                fd = os.open(str(FILE.parent), os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except OSError:
                pass
        finally:
            if tmp.exists():
                tmp.unlink()


def reset():
    """Remove a session only when explicitly requested or completed."""
    import os

    with LOCK:
        FILE.unlink(missing_ok=True)
        try:
            fd = os.open(str(FILE.parent), os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            pass

def valid_counter(connected, timestamp, values):
    from datetime import datetime, timezone
    import math

    try:
        t = datetime.fromisoformat(
            str(timestamp).replace("Z", "+00:00")
        )
        age = (datetime.now(timezone.utc) - t).total_seconds()
        counter = float(values["feeder_time"])
        if not connected or not 0 <= age <= 15:
            return None
        if not math.isfinite(counter) or counter < 0:
            return None
        return counter
    except (ValueError, TypeError, KeyError, AttributeError):
        return None

def calculate(session, counter):
    import math

    start = float(session["start_feeder_time"])
    grams = float(session["start_grams"])
    content = float(session["start_content_kg"])
    delta = counter - start

    if not all(map(math.isfinite, (delta, grams, content))):
        raise ValueError("Invalid calibration values")
    if delta < 0:
        raise ValueError("Feeder counter was reset")
    if grams <= 0 or content <= 0:
        raise ValueError("Invalid start values")

    used_kg = delta * grams / 360000
    return {
        "elapsed_feeder_seconds": delta,
        "calculated_content_kg": round(content - used_kg, 2)
    }


def start(content_kg, counter, grams):
    from datetime import datetime, timezone
    import math

    if not all(math.isfinite(x) for x in (content_kg, counter, grams)):
        raise ValueError("Invalid values")
    if not 0 < content_kg <= 5000:
        raise ValueError("Invalid silo content")
    if counter < 0 or not 1 <= grams <= 10000:
        raise ValueError("Invalid feeder values")

    data = {
        "start_content_kg": content_kg,
        "start_feeder_time": counter,
        "start_grams": grams,
        "started_at": datetime.now(timezone.utc).isoformat()
    }

    with LOCK:
        if FILE.exists():
            raise ValueError("Calibration already active")
        save(data)

    return data

def corrected_output(session, counter, actual_kg):
    import math

    delta = counter - float(session["start_feeder_time"])
    start = float(session["start_content_kg"])

    if not math.isfinite(actual_kg):
        raise ValueError("Invalid actual content")
    if delta <= 0:
        raise ValueError("No feeder consumption yet")
    if not 0 <= actual_kg < start:
        raise ValueError("Invalid remaining content")

    grams = (start - actual_kg) * 360000 / delta

    if not 1 <= grams <= 10000:
        raise ValueError("Calculated feeder output out of range")

    return round(grams, 1)

def validate_session(session, counter, current_grams):
    if session.get("invalid_reason"):
        raise ValueError(session["invalid_reason"])
    import math

    start_counter = float(session["start_feeder_time"])
    start_grams = float(session["start_grams"])

    if not all(map(math.isfinite, (
        counter, current_grams, start_counter, start_grams
    ))):
        raise ValueError("Invalid feeder data")

    if counter < start_counter:
        raise ValueError("Feeder counter was reset")

    if abs(current_grams - start_grams) > 0.01:
        raise ValueError(
            "Feeder output changed during calibration"
        )

    return True


def invalidate(reason):
    """Preserve the session and record why it cannot be applied."""
    with LOCK:
        if not FILE.exists():
            return False

        data = json.loads(FILE.read_text())
        data["invalid_reason"] = reason
        save(data)
        return True
