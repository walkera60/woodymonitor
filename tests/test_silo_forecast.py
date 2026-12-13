import threading
import time
import unittest
from datetime import datetime, timezone, timedelta

from silo_forecast import SnapshotCache, average_per_day, build_forecast_snapshot, downsample_history, normalize_history, stabilize_history, suppress_undocumented_increases, detect_verified_refill, verified_refill_level


class SiloForecastTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 21, 23, 55, tzinfo=timezone.utc)

    def build(self, **overrides):
        values = dict(generated_at=self.now, timezone_name="Europe/Copenhagen", current_kg=68,
                      current_timestamp=self.now, current_fresh=True, history=[], daily_consumption=10,
                      consumption_total_kg=70, consumption_period_start=self.now-timedelta(days=7),
                      consumption_source="seven_day_feeder_runtime")
        values.update(overrides)
        return build_forecast_snapshot(**values)

    def test_refill_is_confirmed_only_when_controller_readback_matches(self):
        self.assertEqual(verified_refill_level("212", "212.0"), 212.0)
        self.assertEqual(verified_refill_level("212", "211.7"), 211.7)
        self.assertIsNone(verified_refill_level("212", "180"))
        self.assertIsNone(verified_refill_level("212", None))
        self.assertIsNone(verified_refill_level("NaN", "212"))

    def test_full_refill_request_waits_for_two_stable_controller_readings(self):
        attempt = {"timestamp":"2026-11-29T08:57:47Z", "old_kg":21,
                   "requested_kg":215, "intent":"refill"}
        readings = [
            {"timestamp":"2026-11-29T08:57:15Z", "value":21},
            {"timestamp":"2026-11-29T08:58:15Z", "value":215},
            {"timestamp":"2026-11-29T08:59:15Z", "value":215},
        ]
        refill = detect_verified_refill(readings, [attempt])
        self.assertEqual(refill["timestamp"], "2026-11-29T08:58:15+00:00")
        self.assertEqual(refill["level_kg"], 215)
        self.assertEqual(refill["increase_kg"], 194)
        self.assertEqual(refill["source"], "controller_history_confirmed")

    def test_partial_refill_is_detected_from_verified_increase(self):
        attempt = {"timestamp":"2026-11-29T08:00:00Z", "old_kg":50,
                   "requested_kg":103, "intent":"refill"}
        readings = [
            {"timestamp":"2026-11-29T07:59:00Z", "value":50},
            {"timestamp":"2026-11-29T08:01:00Z", "value":102.5},
            {"timestamp":"2026-11-29T08:02:00Z", "value":103},
        ]
        refill = detect_verified_refill(readings, [attempt])
        self.assertEqual(refill["level_kg"], 102.5)
        self.assertEqual(refill["increase_kg"], 52.5)

    def test_manual_inventory_correction_is_not_a_refill(self):
        attempt = {"timestamp":"2026-11-29T08:00:00Z", "old_kg":50,
                   "requested_kg":103, "intent":"correction"}
        readings = [
            {"timestamp":"2026-11-29T07:59:00Z", "value":50},
            {"timestamp":"2026-11-29T08:01:00Z", "value":103},
            {"timestamp":"2026-11-29T08:02:00Z", "value":103},
        ]
        self.assertIsNone(detect_verified_refill(readings, [attempt]))

    def test_one_transient_controller_spike_does_not_confirm_refill(self):
        attempt = {"timestamp":"2026-11-29T08:00:00Z", "old_kg":50,
                   "requested_kg":103, "intent":"refill"}
        readings = [
            {"timestamp":"2026-11-29T07:59:00Z", "value":50},
            {"timestamp":"2026-11-29T08:01:00Z", "value":103},
            {"timestamp":"2026-11-29T08:02:00Z", "value":50},
            {"timestamp":"2026-11-29T08:03:00Z", "value":103},
        ]
        self.assertIsNone(detect_verified_refill(readings, [attempt]))

    def test_temporary_connection_outage_before_readback_confirmation_is_recovered(self):
        attempt = {"timestamp":"2026-11-29T08:00:00Z", "old_kg":50,
                   "requested_kg":103, "intent":"refill"}
        readings = [
            {"timestamp":"2026-11-29T07:59:00Z", "value":50},
            # No controller history for over two hours during the outage.
            {"timestamp":"2026-11-29T10:15:00Z", "value":103},
            {"timestamp":"2026-11-29T10:16:00Z", "value":103},
        ]
        refill = detect_verified_refill(readings, [attempt])
        self.assertEqual(refill["timestamp"], "2026-11-29T10:15:00+00:00")

    def test_gap_during_confirmation_does_not_confirm_refill(self):
        attempt = {"timestamp":"2026-11-29T08:00:00Z", "old_kg":50,
                   "requested_kg":103, "intent":"refill"}
        readings = [
            {"timestamp":"2026-11-29T07:59:00Z", "value":50},
            {"timestamp":"2026-11-29T08:01:00Z", "value":103},
            {"timestamp":"2026-11-29T08:08:00Z", "value":103},
        ]
        self.assertIsNone(detect_verified_refill(readings, [attempt]))

    def test_downward_correction_and_consumption_are_not_refills(self):
        attempt = {"timestamp":"2026-11-29T08:00:00Z", "old_kg":103,
                   "requested_kg":50, "intent":"refill"}
        readings = [
            {"timestamp":"2026-11-29T07:59:00Z", "value":103},
            {"timestamp":"2026-11-29T08:01:00Z", "value":50},
            {"timestamp":"2026-11-29T08:02:00Z", "value":50},
        ]
        self.assertIsNone(detect_verified_refill(readings, [attempt]))

    def test_refill_must_be_newer_than_persisted_refill(self):
        attempt = {"timestamp":"2026-11-20T08:00:00Z", "old_kg":50,
                   "requested_kg":103, "intent":"refill"}
        readings = [
            {"timestamp":"2026-11-20T07:59:00Z", "value":50},
            {"timestamp":"2026-11-20T08:01:00Z", "value":103},
            {"timestamp":"2026-11-20T08:02:00Z", "value":103},
        ]
        self.assertIsNone(detect_verified_refill(
            readings, [attempt], last_refill_at="2026-11-21T00:00:00Z"))

    def test_positive_content_never_has_past_empty_time(self):
        result = self.build(current_kg=68, daily_consumption=10)
        empty = datetime.fromisoformat(result["estimated_empty_at"])
        self.assertGreaterEqual(empty, self.now)
        self.assertAlmostEqual(result["days_remaining"], 6.8)
        self.assertEqual(result["current_kg"], 68)

    def test_midnight_and_timezone_are_absolute_and_stable(self):
        result = self.build()
        self.assertEqual(result["timezone"], "Europe/Copenhagen")
        self.assertEqual(result["estimated_empty_at"], "2026-11-28T19:07:00+00:00")

    def test_only_documented_refill_is_exposed(self):
        inferred = self.build(last_refill_at="2026-11-19T18:30:02+00:00",
                              last_refill_level_kg=212, refill_documented=False)
        self.assertIsNone(inferred["last_refill_at"])
        self.assertFalse(inferred["refill_documented"])
        documented = self.build(last_refill_at="2026-11-19T18:30:02+00:00",
                                last_refill_level_kg=212, refill_documented=True)
        self.assertEqual(documented["last_refill_level_kg"], 212)
        self.assertTrue(documented["refill_documented"])

    def test_empty_history_still_uses_live_level_and_feeder_rate(self):
        result = self.build(history=[], current_kg=68, daily_consumption=12)
        self.assertEqual(result["history"], [])
        self.assertEqual(result["current_kg"], 68)
        self.assertEqual(result["status"], "ready")

    def test_missing_consumption_does_not_invent_empty_date(self):
        result = self.build(daily_consumption=None)
        self.assertIsNone(result["estimated_empty_at"])
        self.assertIsNone(result["days_remaining"])
        self.assertEqual(result["status"], "consumption_unavailable")

    def test_stale_current_data_does_not_publish_forecast(self):
        result = self.build(current_fresh=False)
        self.assertEqual(result["current_kg"], 68)
        self.assertIsNone(result["estimated_empty_at"])
        self.assertEqual(result["status"], "current_stale")

    def test_history_sorted_and_manual_edits_filtered(self):
        rows = [{"timestamp":"2026-11-19T18:32:00+00:00","value":180},
                {"timestamp":"2026-11-19T18:26:54+00:00","value":212},
                {"timestamp":"2026-11-19T18:25:54+00:00","value":8},
                {"timestamp":"bad","value":900},
                {"timestamp":"2026-11-19T18:30:02+00:00","value":212}]
        edits = ["2026-11-19T18:26:45+00:00","2026-11-19T18:28:35+00:00",
                 "2026-11-19T18:29:45+00:00"]
        normalized = normalize_history(rows, edits)
        times = [datetime.fromisoformat(row["timestamp"]) for row in normalized]
        self.assertEqual(times, sorted(times))
        self.assertEqual([row["value"] for row in normalized], [8, 180])

    def test_unconfirmed_single_spike_is_not_plotted(self):
        rows = [
            {"timestamp":"2026-11-20T00:00:00Z","value":180},
            {"timestamp":"2026-11-20T01:00:00Z","value":35},
            {"timestamp":"2026-11-20T02:00:00Z","value":179},
            {"timestamp":"2026-11-20T03:00:00Z","value":178},
        ]
        stable = stabilize_history(rows, threshold_kg=25, confirmations=2)
        self.assertEqual([row["value"] for row in stable], [180, 179, 178])

    def test_sustained_level_change_is_kept(self):
        rows = [
            {"timestamp":"2026-11-20T00:00:00Z","value":180},
            {"timestamp":"2026-11-20T01:00:00Z","value":150},
            {"timestamp":"2026-11-20T02:00:00Z","value":149},
        ]
        stable = stabilize_history(rows, threshold_kg=25, confirmations=2)
        self.assertEqual([row["value"] for row in stable], [180, 150, 149])

    def test_edit_excludes_its_hourly_aggregate_bucket(self):
        rows = [
            {"timestamp":"2026-11-19T18:00:00Z","value":195},
            {"timestamp":"2026-11-19T19:00:00Z","value":190},
            {"timestamp":"2026-11-19T20:00:00Z","value":185},
        ]
        kept = normalize_history(rows, ["2026-11-19T18:29:45Z"], edit_bucket_seconds=3600)
        self.assertEqual([r["timestamp"] for r in kept], ["2026-11-19T19:00:00+00:00", "2026-11-19T20:00:00+00:00"])

    def test_undocumented_refill_jump_is_hidden_until_level_returns(self):
        rows = [
            {"timestamp":"2026-11-18T00:00:00Z","value":30},
            {"timestamp":"2026-11-18T06:00:00Z","value":20},
            {"timestamp":"2026-11-18T12:00:00Z","value":10},
            {"timestamp":"2026-11-19T00:00:00Z","value":205},
            {"timestamp":"2026-11-19T06:00:00Z","value":198},
            {"timestamp":"2026-11-19T12:00:00Z","value":190},
            {"timestamp":"2026-11-20T00:00:00Z","value":8},
        ]
        kept = suppress_undocumented_increases(rows)
        self.assertEqual([r["value"] for r in kept], [30, 20, 10, 8])

    def test_documented_refill_allows_new_level(self):
        rows = [
            {"timestamp":"2026-11-18T00:00:00Z","value":20},
            {"timestamp":"2026-11-19T00:00:00Z","value":205},
            {"timestamp":"2026-11-19T06:00:00Z","value":198},
        ]
        kept = suppress_undocumented_increases(rows, refill_at="2026-11-18T18:00:00Z", refill_level_kg=210)
        self.assertEqual([r["value"] for r in kept], [20, 205, 198])

    def test_current_value_is_separate_from_history(self):
        result = self.build(history=[{"timestamp":"2026-11-21T22:00:00Z","value":10}], current_kg=68)
        self.assertEqual(result["history"], [{"timestamp":"2026-11-21T22:00:00+00:00","value":10.0}])
        self.assertEqual(result["current_kg"], 68)

    def test_raw_history_input_is_not_mutated(self):
        rows = [{"timestamp":"2026-11-21T23:00:00Z","value":5}]
        original = [dict(row) for row in rows]
        normalize_history(rows)
        self.assertEqual(rows, original)

    def test_downsample_preserves_first_last_and_order(self):
        rows = [{"timestamp":f"2026-01-{i:02d}T00:00:00+00:00","value":i} for i in range(1,21)]
        sampled = downsample_history(rows, 5)
        self.assertEqual(len(sampled), 5)
        self.assertEqual(sampled[0], rows[0])
        self.assertEqual(sampled[-1], rows[-1])
        self.assertEqual(sampled, sorted(sampled, key=lambda row: row["timestamp"]))

    def test_average_per_day_uses_utc_elapsed_time_across_midnight(self):
        start = datetime(2026,11,21,23,0,tzinfo=timezone.utc)
        end = datetime(2026,11,22,1,0,tzinfo=timezone.utc)
        self.assertEqual(average_per_day(4,start,end),48)

    def test_cache_collapses_concurrent_refreshes(self):
        cache=SnapshotCache(ttl_seconds=60)
        calls=[]; barrier=threading.Barrier(8); results=[]
        def factory():
            calls.append(1); time.sleep(.03); return {"value":68,"history":[1,2,3]}
        def worker():
            barrier.wait(); results.append(cache.get(factory))
        threads=[threading.Thread(target=worker) for _ in range(8)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual(len(calls),1)
        self.assertEqual(len(results),8)
        self.assertTrue(all(item==results[0] for item in results))

    def test_cached_snapshots_are_isolated_from_mutation(self):
        cache=SnapshotCache(ttl_seconds=60)
        first=cache.get(lambda:{"history":[1,2]})
        first["history"].append(3)
        second=cache.get(lambda:self.fail("cache miss"))
        self.assertEqual(second,{"history":[1,2]})


if __name__=="__main__":
    unittest.main()
