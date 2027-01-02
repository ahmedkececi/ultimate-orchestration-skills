"""Quota learning keeps its confidence per window and never above its evidence."""

from datetime import timedelta
import json
from pathlib import Path
import sys
import tempfile
import unittest

import _test_env  # noqa: F401

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_resolve_lanes import authorized_lane, fresh_state, profile_text, resolve_lanes as lanes  # noqa: E402

import codex_pool  # noqa: E402  (test_resolve_lanes adds the scripts folder)


NOW = lanes.parse_iso_utc("2026-12-20T12:00:00Z")
OPUS = "claude-opus-5-5"
LANE = f"claude/{OPUS}/medium"
# Cold start for this lane and size m: 6 points five-hour, 2.5 points weekly.


def stamp(days=0):
    return lanes.format_iso_utc(NOW + timedelta(days=days))


class CalibrationWindowTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.workspace = Path(root.name)
        self.path = self.workspace / lanes.WORKSPACE_STATE
        self.path.parent.mkdir()
        (self.workspace / lanes.WORKSPACE_PROFILE).write_text(
            profile_text(authorized_lane(OPUS, "medium", "claude")), encoding="utf-8")
        self.put({})

    def state(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def put(self, state):
        self.path.write_text(json.dumps(state), encoding="utf-8")

    def record(self, five_hour=None, weekly=None, *, days=0, size="m"):
        """Record one unit whose counters rose by the given points."""
        pairs = {}
        if five_hour is not None:
            pairs.update(before_5h=10, after_5h=10 + five_hour)
        if weekly is not None:
            pairs.update(before_weekly=10, after_weekly=10 + weekly)
        return lanes.record_burn(self.path, provider="claude", model=OPUS, effort="medium",
                                 unit_size=size, now=stamp(days), **pairs)

    def estimate(self, *, days=0, size="m", model=OPUS):
        return lanes.estimate_burn("claude", model, "medium", size,
                                   calibration=lanes.parse_calibration(self.state()), now=NOW + timedelta(days=days))

    def route(self, five_hour, weekly, *, unit=None, size="m"):
        state = self.state()
        state["claude"] = fresh_state(now_iso=stamp(), five_hour_pct=five_hour, weekly_pct=weekly)
        self.put(state)
        return lanes.resolve_from_paths(
            workspace=self.workspace, candidate=f"{OPUS}:medium", unit_size=size, unit=unit, now=NOW)

    def confirm(self, unit, minute=1, *, five_hour=None, weekly=None):
        """Confirm windows of a pending unit whose counters started at 10."""
        pairs = {}
        if five_hour is not None:
            pairs.update(before_5h=10, after_5h=five_hour)
        if weekly is not None:
            pairs.update(before_weekly=10, after_weekly=weekly)
        return lanes.record_burn(self.path, unit=unit, now=NOW + timedelta(minutes=minute), **pairs)

    def counts(self):
        """Shared sample counts of the lane and the pool."""
        calibration = self.state()["_calibration"]
        return calibration["lanes"][LANE]["samples"], calibration["pools"]["claude"]["samples"]

    def shared_calibration(self, *, updated_at=None, samples=4, **values):
        """A calibration as v3.1.0 wrote it: one count and one ratio for both windows."""
        rates = {"five_hour_per_m": None, "weekly_per_m": None, **values}
        shared = {"samples": samples, "max_ratio": 1.2, "updated_at": updated_at, **rates}
        return {"version": 1, "alpha": 0.35, "lanes": {LANE: {**shared, "by_size": {}}}, "pools": {"claude": shared}}

    def test_five_hour_samples_do_not_relax_the_weekly_projection(self):
        before = self.route(10, 86.9)["candidate"]
        self.assertEqual(before["projected_weekly_pct"], 90.4)
        self.assertTrue(before["deprioritized"])
        for _ in range(4):
            self.record(6)
        after = self.route(10, 86.9)["candidate"]
        self.assertEqual(after["projected_weekly_pct"], 90.4)
        self.assertTrue(after["deprioritized"])
        # The window that has samples still earns its smaller margin.
        self.assertEqual(after["projected_five_hour_pct"], 16.9)

    def test_a_hundred_five_hour_samples_leave_the_weekly_margin_at_its_start_value(self):
        for _ in range(100):
            self.record(6)
        for model in (OPUS, "claude-sonnet-5-5"):  # the lane itself, then the pool estimate
            with self.subTest(model=model):
                estimate = self.estimate(model=model)
                self.assertEqual(estimate["safety_margin_5h"], 1.15)
                self.assertEqual(estimate["safety_margin_weekly"], 1.4)
                self.assertEqual(estimate["safety_margin"], 1.4)
                self.assertEqual(estimate["samples"], 100)

    def test_each_window_keeps_its_own_max_ratio(self):
        for _ in range(3):
            self.record(6, 5)
        estimate = self.estimate()
        self.assertEqual((estimate["safety_margin_5h"], estimate["safety_margin_weekly"]), (1.15, 1.5))

    def test_a_missing_window_does_not_hold_back_the_supported_one(self):
        for _ in range(3):
            self.record(6)
        chosen = self.route(82, None)["candidate"]
        self.assertEqual(chosen["projected_five_hour_pct"], 88.9)
        self.assertIsNone(chosen["projected_weekly_pct"])
        self.assertFalse(chosen["deprioritized"])

    def test_reservations_use_the_margin_of_their_window(self):
        for _ in range(3):
            self.record(6)
        held = self.route(10, 10, unit="u1")["pending_unit"]["snapshot"]["reservations"]["claude"]
        self.assertEqual(held["five_hour"]["remaining"], 6.9)
        self.assertEqual(held["weekly"]["remaining"], 3.5)

    def test_an_override_applies_to_both_windows(self):
        estimate = lanes.estimate_burn("claude", OPUS, "medium", "m", safety_margin=2)
        self.assertEqual([estimate[field] for field in ("safety_margin", "safety_margin_5h", "safety_margin_weekly")],
                         [2.0] * 3)

    def test_zero_deltas_stop_at_half_a_counter_step(self):
        self.record(6)
        for _ in range(12):
            result = self.record(0)
        self.assertTrue(result["calibration_updated"])
        self.assertEqual(result["deltas"]["five_hour_pct"], 0.0)
        self.assertEqual(result["estimated_burn"]["five_hour_pct"], 0.5)
        self.assertEqual(result["estimated_burn"]["samples"], 1)
        self.assertEqual(result["estimated_burn"]["safety_margin_5h"], 1.25)
        for field in ("lane_calibration", "pool_calibration"):
            self.assertEqual(result[field]["samples"], 1)
            self.assertEqual(result[field]["five_hour_per_m"], 0.5)

    def test_the_zero_floor_follows_the_unit_size(self):
        self.record(6, size="xs")
        for _ in range(20):
            result = self.record(0, size="xs")
        self.assertEqual(result["estimated_burn"]["five_hour_pct"], 0.5)
        self.assertEqual(result["lane_calibration"]["five_hour_per_m"], 2.0)

    def test_a_zero_delta_keeps_a_smaller_estimate_and_a_small_reading_still_counts(self):
        self.record(0.2)
        self.assertEqual(self.record(0)["estimated_burn"]["five_hour_pct"], 0.2)
        small = self.record(0.1)
        self.assertEqual(small["lane_calibration"]["five_hour_per_m"], 0.165)
        self.assertEqual(small["lane_calibration"]["samples"], 2)

    def test_a_zero_delta_on_a_new_size_does_not_count_for_that_size(self):
        self.record(6)
        self.record(0, size="l")
        result = self.record(11, size="l")
        self.assertEqual(result["lane_calibration"]["by_size"]["l"]["samples"], 1)

    def test_a_late_window_is_used_after_an_earlier_zero_for_a_new_size(self):
        self.record(6)
        self.route(10, 10)  # stores a reading for both windows
        chosen = lanes.resolve_from_paths(
            workspace=self.workspace, candidate=f"{OPUS}:medium", unit_size="l", unit="u1", now=NOW)
        self.assertTrue(chosen["pending_unit"]["stored"])
        later = [lanes.format_iso_utc(NOW + timedelta(minutes=minute)) for minute in (1, 2)]
        lanes.record_burn(self.path, unit="u1", before_5h=10, after_5h=10, now=later[0])
        result = lanes.record_burn(self.path, unit="u1", before_weekly=10, after_weekly=14, now=later[1])
        self.assertEqual(result["lane_calibration"]["by_size"]["l"],
                         {"samples": 1, "five_hour_pct": None, "weekly_pct": 4.0})
        self.assertEqual(result["estimated_burn"]["weekly_pct"], 4.0)

    def test_old_estimates_return_to_the_cold_start_value(self):
        for _ in range(4):
            self.record(2)
        for days, value, margin in ((0, 2.0, 1.15), (30, 2.0, 1.15), (89, 3.98, 1.15), (90, 4.0, 1.25),
                                    (150, 5.0, 1.25), (365, 5.92, 1.25)):
            with self.subTest(days=days):
                estimate = self.estimate(days=days)
                self.assertEqual((estimate["five_hour_pct"], estimate["safety_margin_5h"]), (value, margin))

    def test_age_is_applied_when_routing(self):
        self.put({"_calibration": self.shared_calibration(five_hour_per_m=2.0, updated_at=stamp(-90))})
        self.assertEqual(self.route(10, 10)["candidate"]["projected_five_hour_pct"], 15.0)

    def test_the_codex_launch_check_uses_the_margin_and_age_of_each_window(self):
        for _ in range(4):
            lanes.record_burn(self.path, provider="codex", model="gpt-6.2-sol", effort="high", unit_size="m",
                              now=stamp(), before_5h=10, after_5h=16)
        thresholds = {"five_hour": 90, "weekly": 90}
        arguments = ("-m", "gpt-6.2-sol", "-c", "model_reasoning_effort=high")

        def reasons(now_days, usable):
            states = {"codex": {"five_hour_usable_pct": usable, "weekly_usable_pct": 10.0}}
            return codex_pool.projected_quota_reasons(
                self.workspace, thresholds, "codex", self.state(), states, arguments,
                unit_size="m", now=NOW + timedelta(days=now_days))[0]

        # 6 points at the learned margin of 1.15 fit below 90; at the cold weekly margin of 1.40 they would not.
        self.assertEqual(reasons(0, 82.5), [])
        self.assertTrue(reasons(0, 83.5))
        # A year later the learned value has faded, so the same launch is checked with the start values.
        cold = lanes.estimate_burn("codex", "gpt-6.2-sol", "high", "m")
        fits = 82.5 + cold["five_hour_pct"] * 1.25 < 90
        self.assertEqual(reasons(365, 82.5) == [], fits)

    def test_neither_the_other_window_nor_a_zero_makes_an_old_window_current(self):
        for _ in range(4):
            self.record(2)
        self.record(0, 2.5, days=365)
        estimate = self.estimate(days=365)
        self.assertEqual(estimate["five_hour_pct"], 5.9)
        self.assertEqual(estimate["safety_margin_5h"], 1.25)

    def test_a_new_sample_does_not_revive_an_old_calibration(self):
        for _ in range(4):
            self.record(2, size="s")
        result = self.record(6, days=365)
        self.assertGreater(result["estimated_burn"]["five_hour_pct"], 5.9)
        self.assertEqual(result["estimated_burn"]["safety_margin_5h"], 1.25)
        # The other size shares the lane's date, so its old value was aged as well.
        self.assertGreater(result["lane_calibration"]["by_size"]["s"]["five_hour_pct"], 3.2)

    def test_an_undated_calibration_is_old_only_when_nothing_dates_it(self):
        calibration = self.shared_calibration(five_hour_per_m=2.0)
        self.put({"_calibration": calibration})
        estimate = self.estimate()
        self.assertEqual((estimate["five_hour_pct"], estimate["safety_margin_5h"]), (4.0, 1.25))

        calibration["pools"]["claude"]["updated_at"] = stamp(-1)
        self.put({"_calibration": calibration})
        estimate = self.estimate()
        self.assertEqual((estimate["five_hour_pct"], estimate["safety_margin_5h"]), (2.0, 1.2))

    def test_shared_counters_of_older_files_go_to_the_learned_windows(self):
        shared = self.shared_calibration(five_hour_per_m=5.0, updated_at=stamp())
        self.put({"_calibration": shared})
        loaded = lanes.parse_calibration(self.state())
        for entry, old in ((loaded["lanes"][LANE], shared["lanes"][LANE]),
                           (loaded["pools"]["claude"], shared["pools"]["claude"])):
            self.assertEqual({key: entry[key] for key in old}, old)
            self.assertEqual(entry["windows"], {
                "five_hour": {"samples": 4, "max_ratio": 1.2, "updated_at": stamp()},
                "weekly": {"samples": 0, "max_ratio": 1.0, "updated_at": None},
            })
        self.assertEqual(lanes.parse_calibration({"_calibration": loaded}), loaded)

        self.record(5, 2)
        windows = self.state()["_calibration"]["lanes"][LANE]["windows"]
        self.assertEqual([windows[window]["samples"] for window in lanes.QUOTA_WINDOWS], [5, 1])

    def test_invalid_window_counters_are_rejected(self):
        for windows in ([], {"weekly": 3}, {"weekly": {"samples": -1}}, {"weekly": {"max_ratio": "x"}},
                        {"weekly": {"updated_at": "soon"}}):
            with self.subTest(windows=windows):
                calibration = self.shared_calibration(weekly_per_m=2.0)
                calibration["pools"]["claude"] = {**calibration["pools"]["claude"], "windows": windows}
                with self.assertRaisesRegex(ValueError, "windows"):
                    lanes.parse_calibration({"_calibration": calibration})

    def test_a_cancelled_peer_adds_its_sample_to_the_right_window(self):
        for five_hour, count in ((14, 1), (10, 0)):
            with self.subTest(five_hour=five_hour):
                self.put({})
                for unit in ("a", "b"):
                    self.assertTrue(self.route(10, 10, unit=unit)["pending_unit"]["stored"])
                later = [lanes.format_iso_utc(NOW + timedelta(minutes=minute)) for minute in (1, 2)]
                state = self.state()
                state["claude"] = fresh_state(now_iso=later[0], five_hour_pct=five_hour, weekly_pct=12)
                self.put(state)
                self.assertTrue(lanes.record_burn(self.path, unit="a", now=later[0])["pending_cleared"])
                lanes.cancel_unit(self.path, unit="b", now=later[1])
                pool = self.state()["_calibration"]["pools"]["claude"]
                self.assertEqual([pool["windows"][window]["samples"] for window in lanes.QUOTA_WINDOWS], [count, 1])

    def test_a_window_confirmed_as_zero_first_does_not_hide_the_later_sample(self):
        for name, calls in {
            "zero first": ({"five_hour": 10}, {"weekly": 14}),
            "zero last": ({"weekly": 14}, {"five_hour": 10}),
            "one call": ({"five_hour": 10, "weekly": 14},),
            "no zero": ({"five_hour": 12}, {"weekly": 14}),
        }.items():
            with self.subTest(name):
                self.put({})
                self.record(6)
                for unit in ("u1", "u2"):
                    self.assertTrue(self.route(10, 10, unit=unit, size="l")["pending_unit"]["stored"])
                    for minute, windows in enumerate(calls, 1):
                        result = self.confirm(unit, minute, **windows)
                    self.assertTrue(result["pending_cleared"])
                self.assertEqual(self.counts(), (3, 3))
                self.assertEqual(result["lane_calibration"]["by_size"]["l"]["samples"], 2)

    def test_a_pending_unit_of_an_older_version_is_not_counted_twice(self):
        # v3.1.0 counted every learned window, zeros too, and left no note about them.
        self.record(6)
        self.route(10, 10, unit="u1")
        self.confirm("u1", five_hour=10)
        state = self.state()
        self.assertEqual(state["_pending"]["u1"].pop("zero_windows", None), ["five_hour"])
        self.put(state)
        self.confirm("u1", 2, weekly=14)
        self.assertEqual(self.counts(), (1, 1))

    def test_an_invalid_zero_note_is_rejected(self):
        self.route(10, 10, unit="u1")
        state = self.state()
        state["_pending"]["u1"]["zero_windows"] = 3
        self.put(state)
        with self.assertRaisesRegex(ValueError, "zero_windows"):
            self.confirm("u1", weekly=14)

    def test_the_current_time_can_be_text(self):
        self.record(2)
        calibration = lanes.parse_calibration(self.state())
        estimate = lanes.estimate_burn("claude", OPUS, "medium", "m", calibration=calibration, now=stamp(90))
        self.assertEqual(estimate["five_hour_pct"], 4.0)

    def test_a_shared_zero_does_not_hide_the_later_pool_sample(self):
        for first, last in (("a", "b"), ("b", "a")):  # b confirms the shared zero
            with self.subTest(last=last):
                self.put({})
                self.record(6)
                for unit in ("a", "b"):
                    self.route(10, 10, unit=unit)
                for unit in ("a", "b"):
                    self.confirm(unit, five_hour=10)
                self.confirm(first, 2, weekly=14)
                self.confirm(last, 3, weekly=14)
                self.assertEqual(self.counts(), (1, 2))

    def test_a_deferred_zero_does_not_hide_the_weekly_pool_sample(self):
        for five_hour in (10, 14):
            with self.subTest(five_hour=five_hour):
                self.put({})
                self.record(6)
                for unit in ("a", "b"):
                    self.route(10, 10, unit=unit)
                self.confirm("a", five_hour=five_hour, weekly=12)
                lanes.cancel_unit(self.path, unit="b", now=NOW + timedelta(minutes=2))
                self.assertEqual(self.counts(), (1, 2))

    def test_a_deferred_zero_does_not_hide_the_later_weekly_sample_of_its_unit(self):
        for five_hour in (10, 14):
            with self.subTest(five_hour=five_hour):
                self.put({})
                self.record(6)
                for unit in ("a", "b"):
                    self.route(10, 10, unit=unit)
                self.confirm("a", five_hour=five_hour)
                lanes.cancel_unit(self.path, unit="b", now=NOW + timedelta(minutes=2), unstarted=True)
                self.confirm("a", 3, weekly=14)
                self.assertEqual(self.counts(), (2, 2))


if __name__ == "__main__":
    unittest.main()
