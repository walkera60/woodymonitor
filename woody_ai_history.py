"""Read-only, compact long-term history for Woody Monitor AI reports."""

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

DB = Path(__file__).resolve().parent / "data" / "woody.db"
PARAMS = (
    "indoor_temp", "outside_temp", "boiler_temp", "boiler_return_temp",
    "hotwater_temp", "smoke_temp", "power", "power_kW",
    "call_for_heat", "heat_call_count",
)


def long_term_history(days=30):
    """Return compact statistics; never modify the SQLite database.

    days=None means all available history. The requested time window is
    distinct from actual coverage, which is reported for each parameter.
    """
    if days is not None:
        if isinstance(days, bool) or int(days) < 1:
            raise ValueError("days must be >= 1 or None")
        days = int(days)
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days) if days is not None else None
    result = {
        "requested_days": days,
        "generated_at": now.isoformat(),
        "parameters": {},
        "pellet_history": {"imported_monthly": [], "woody_monthly": []},
    }

    with sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=20) as db:
        db.row_factory = sqlite3.Row
        for parameter in PARAMS:
            sql = """
                SELECT MIN(hour_start) AS first_time,
                       MAX(hour_start) AS last_time,
                       COUNT(*) AS hours,
                       SUM(value_sum) / NULLIF(SUM(value_count), 0) AS average,
                       SUM(value_count) AS samples
                FROM history_hourly WHERE parameter = ?
            """
            args = [parameter]
            if cutoff is not None:
                sql += " AND hour_start >= ?"
                args.append(cutoff.isoformat())
            row = db.execute(sql, args).fetchone()
            result["parameters"][parameter] = {
                "first": row["first_time"], "last": row["last_time"],
                "hours": row["hours"], "samples": row["samples"],
                "average": row["average"],
            }

        sql = """
            SELECT substr(period, 1, 7) AS month,
                   SUM(pellet_kg) AS kg, COUNT(*) AS records
            FROM pellet_consumption_imported
            WHERE period_type = 'day'
        """
        args = []
        if cutoff is not None:
            sql += " AND period >= ?"
            args.append(cutoff.date().isoformat())
        sql += " GROUP BY substr(period, 1, 7) ORDER BY month"
        result["pellet_history"]["imported_monthly"] = [
            dict(row) for row in db.execute(sql, args)
        ]

        sql = """
            SELECT substr(hour_start, 1, 7) AS month,
                   SUM(kg) AS kg, COUNT(*) AS records
            FROM pellet_consumption_hourly WHERE 1 = 1
        """
        args = []
        if cutoff is not None:
            sql += " AND hour_start >= ?"
            args.append(cutoff.isoformat())
        sql += " GROUP BY substr(hour_start, 1, 7) ORDER BY month"
        result["pellet_history"]["woody_monthly"] = [
            dict(row) for row in db.execute(sql, args)
        ]

    return result


if __name__ == "__main__":
    for period in (30, None):
        data = long_term_history(period)
        print("\nPERIODE:", "alle data" if period is None else f"{period} dage")
        for name, item in data["parameters"].items():
            print(f"{name:22} timer={item['hours']:5} "
                  f"målinger={item['samples'] or 0:8} "
                  f"gennemsnit={item['average']}")
        for name, rows in data["pellet_history"].items():
            print(f"{name}: {len(rows)} måneder")
