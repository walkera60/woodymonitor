"""Migration of Weather Compensation from 5 to 6 curves."""

def migrate_curves(curves):
    if not isinstance(curves, list):
        raise ValueError("Invalid curves")

    if len(curves) == 6:
        return [dict(c) for c in curves]

    if len(curves) != 5:
        raise ValueError("Expected 5 or 6 curves")

    old = [dict(c) for c in curves]

    if not old[4].get("full_day"):
        raise ValueError("Last existing curve is not Non-stop")

    curve4_limit = float(old[3]["to_temp"])
    nonstop_limit = float(old[4]["to_temp"])

    if not nonstop_limit < 5.5 < curve4_limit:
        raise ValueError(
            "5.5 C must be between Curve 4 and Non-stop"
        )

    new_curve5 = {
        "to_temp": 5.5,
        "before_minutes": 0,
        "after_minutes": 120,
        "full_day": False
    }

    return old[:4] + [new_curve5, old[4]]
