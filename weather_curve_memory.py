"""Persistent last-valid Weather Compensation selection."""

import json
import math
from pathlib import Path

from timer_plans import atomic_json


def validate_selection(value):
    if not isinstance(value, dict):
        return None

    if value.get("version") != 1:
        return None

    if not isinstance(value.get("configuration"), str):
        return None

    if not value["configuration"]:
        return None

    if type(value.get("summer_stop_active")) is not bool:
        return None

    if type(value.get("full_day")) is not bool:
        return None

    curve = value.get("active_curve")
    summer = value["summer_stop_active"]

    if summer:
        if curve is not None:
            return None
    elif type(curve) is not int or not 1 <= curve <= 6:
        return None

    for key in ("active_before_minutes", "active_after_minutes"):
        number = value.get(key)

        if type(number) is not int or not 0 <= number <= 1440:
            return None

    if not isinstance(value.get("saved_at"), str):
        return None

    return value


def load_selection(path, configuration):
    try:
        value = json.loads(Path(path).read_text())
    except (OSError, ValueError, TypeError):
        return None

    value = validate_selection(value)

    if value is None or value["configuration"] != configuration:
        return None

    return value


def save_selection(path, selection):
    value = validate_selection(selection)

    if value is None:
        raise ValueError("Invalid weather selection")

    path = Path(path)
    previous = load_selection(path, value["configuration"])

    control_fields = (
        "active_curve",
        "active_before_minutes",
        "active_after_minutes",
        "full_day",
        "summer_stop_active",
    )

    if previous is not None and all(
        previous[field] == value[field]
        for field in control_fields
    ):
        return False

    atomic_json(path, value)
    return True
