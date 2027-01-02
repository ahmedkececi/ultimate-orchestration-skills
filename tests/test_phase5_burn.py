"""Per-window burn recording through the resolver and its CLI."""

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

from test_resolve_lanes import authorized_lane, profile_text, resolve_lanes as lanes, run_script


NOW = lanes.parse_iso_utc("2026-12-20T12:00:00Z")
SOL = "gpt-6.2-sol"
NEON = "gemini-4-neon"


def stamp(seconds=0):
    return lanes.format_iso_utc(NOW + timedelta(seconds=seconds))


class PartialBurnTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.workspace = Path(root.name)
        self.path = self.workspace / lanes.WORKSPACE_STATE
        self.path.parent.mkdir()
        (self.workspace / lanes.WORKSPACE_PROFILE).write_text(
            profile_text(authorized_lane(SOL, "high", "codex"), authorized_lane(NEON, "high", "gemini")),
            encoding="utf-8",
        )
        self.put({})

    def state(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def put(self, state):
        self.path.write_text(json.dumps(state), encoding="utf-8")

    def observe(self, five_hour, weekly, *, seconds=0, pool="codex", **metadata):
        state = self.state()
        state[pool] = {
            "five_hour_pct": five_hour,
            "weekly_pct": weekly,
            "observed_at": stamp(seconds),
            "five_hour_source_time": stamp(seconds),
            "weekly_source_time": stamp(seconds),
            **metadata,
        }
        self.put(state)

    def begin(self, unit="u1", *, seconds=0, model=SOL):
        result = lanes.resolve_from_paths(
            workspace=self.workspace, candidate=f"{model}:high", unit_size="m",
            unit=unit, now=NOW + timedelta(seconds=seconds),
        )
        self.assertTrue(result["pending_unit"]["stored"], result["candidate"]["reasons"])
        return result["pending_unit"]["snapshot"]

    def burn_cli(self, seconds, *args):
        return run_script(
            "resolve_lanes.py", "--workspace", str(self.workspace), "--record-burn", "--unit", "u1",
            "--now", stamp(seconds), "--format", "json", *args,
        )

    def burn(self, seconds, unit="u1", **kwargs):
        return lanes.record_burn(self.path, unit=unit, now=stamp(seconds), **kwargs)

    def assert_completed(self):
        state = self.state()
        self.assertNotIn("u1", state.get("_pending", {}))
        self.assertEqual(state["_finished_units"]["u1"], "completed")

    def test_missing_weekly_can_be_recorded_later_without_relearning_five_hour(self):
        self.observe(10, 20)
        snapshot = self.begin()
        for window in ("five_hour", "weekly"):
            self.assertGreater(snapshot["reservations"]["codex"][window]["remaining"], 0)
        state = self.state()
        state["_pending"]["u1"]["operator_metadata"] = {"keep": [1, 2]}
        self.put(state)

        self.observe(None, None, seconds=30)
        before_finish = self.state()
        waiting = self.burn(30)
        self.assertFalse(waiting["pending_cleared"])
        self.assertFalse(waiting["calibration_updated"])
        self.assertEqual(waiting["pending_windows"], ["five_hour", "weekly"])
        self.assertEqual(waiting["finished_at"], stamp(30))
        before_finish["_pending"]["u1"]["finished_at"] = stamp(30)
        self.assertEqual(self.state(), before_finish)
        recorded = self.path.read_bytes()
        self.burn(30)
        self.assertEqual(self.path.read_bytes(), recorded)

        self.observe(13, None, seconds=60)
        first_result = self.burn_cli(60)
        self.assertEqual(first_result.returncode, 0, first_result.stderr)
        first = json.loads(first_result.stdout)
        self.assertEqual(first["deltas"], {"five_hour_pct": 3.0, "weekly_pct": None})
        self.assertEqual(first["lane_calibration"]["five_hour_per_m"], 3.0)
        self.assertFalse(first["pending_cleared"])
        self.assertEqual(first["pending_windows"], ["weekly"])
        self.assertEqual(first["window_status"], {"five_hour": "learned", "weekly": "pending"})
        pending = self.state()["_pending"]["u1"]
        self.assertEqual(pending["window_status"], first["window_status"])
        self.assertEqual(pending["operator_metadata"], {"keep": [1, 2]})
        self.assertNotIn("u1", self.state().get("_finished_units", {}))
        # BLOCKER 3: release the confirmed window and keep the pending weekly reservation.
        reservations = pending["reservations"]["codex"]
        self.assertEqual(reservations["five_hour"]["remaining"], 0.0)
        self.assertEqual(
            reservations["weekly"]["remaining"], snapshot["reservations"]["codex"]["weekly"]["remaining"],
        )

        before_retry = self.path.read_bytes()
        retry = self.burn(90, after_5h=19)
        self.assertEqual(retry["pending_windows"], ["weekly"])
        self.assertEqual(retry["confirmed_windows"], [])
        self.assertEqual(self.path.read_bytes(), before_retry)

        self.observe(19, 22, seconds=120)
        late_result = self.burn_cli(120)
        self.assertEqual(late_result.returncode, 0, late_result.stderr)
        late = json.loads(late_result.stdout)
        self.assertEqual(late["deltas"], {"five_hour_pct": None, "weekly_pct": 2.0})
        self.assertEqual(late["lane_calibration"]["weekly_per_m"], 2.0)
        for field in ("lane_calibration", "pool_calibration"):
            self.assertEqual(late[field]["five_hour_per_m"], first[field]["five_hour_per_m"])
            self.assertEqual(late[field]["samples"], first[field]["samples"])
        self.assertEqual(late["lane_calibration"]["by_size"]["m"], {
            "samples": 1, "five_hour_pct": 3.0, "weekly_pct": 2.0,
        })
        self.assertTrue(late["pending_cleared"])
        self.assertEqual(late["window_status"], {"five_hour": "learned", "weekly": "learned"})
        self.assertEqual(late["pending_windows"], [])
        self.assert_completed()
        terminal = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "Terminal status: completed"):
            self.burn(180)
        self.assertEqual(self.path.read_bytes(), terminal)

    def test_finish_unit_keeps_late_weekly_reading_before_next_dispatch(self):
        for use_cli in (False, True):
            with self.subTest(use_cli=use_cli):
                self.put({})
                self.observe(10, 20)
                self.begin()
                before = self.state()
                if use_cli:
                    result = run_script(
                        "resolve_lanes.py", "--workspace", str(self.workspace), "--finish-unit", "u1",
                        "--finished-at", stamp(55), "--now", stamp(56), "--format", "json",
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    finished = json.loads(result.stdout)
                else:
                    finished = lanes.mark_unit_finished(self.path, unit="u1", now=stamp(55))
                self.assertEqual(lanes.parse_iso_utc(finished["finished_at"]), lanes.parse_iso_utc(stamp(55)))
                before["_pending"]["u1"]["finished_at"] = finished["finished_at"]
                self.assertEqual(self.state(), before)
                recorded = self.path.read_bytes()
                self.assertEqual(lanes.mark_unit_finished(self.path, unit="u1", now=stamp(57)), finished)
                with self.assertRaisesRegex(ValueError, "Cannot change a recorded completion time"):
                    lanes.mark_unit_finished(self.path, unit="u1", finished_at=stamp(56), now=stamp(57))
                self.assertEqual(self.path.read_bytes(), recorded)

                self.observe(13, 20, seconds=60, weekly_source_time=stamp())
                first = self.burn(70)
                self.assertEqual(first["deltas"], {"five_hour_pct": 3.0, "weekly_pct": None})
                self.assertEqual(first["finished_at"], finished["finished_at"])
                self.observe(13, 24, seconds=80, weekly_source_time=stamp(65))
                self.begin("u2", seconds=90)
                endpoint = self.state()["_pending"]["u1"]["window_endpoints"]["weekly"]
                self.assertEqual(endpoint["source_time"], stamp(65))
                late = self.burn(91)
                self.assertEqual(late["deltas"], {"five_hour_pct": None, "weekly_pct": 4.0})
                self.assertTrue(late["pending_cleared"])
                self.observe(16, 25, seconds=120)
                self.assertEqual(self.burn(120, unit="u2")["deltas"]["weekly_pct"], 1.0)

    def test_single_window_provider_completes_immediately(self):
        self.observe(10, 98, pool="gemini", supported_windows=["five_hour"])
        self.assertIsNone(self.begin(model=NEON)["weekly_pct"])
        self.observe(13, 99, pool="gemini", seconds=60, supported_windows=["five_hour"])
        result = self.burn(60)
        self.assertTrue(result["pending_cleared"])
        self.assertEqual(result["window_status"], {"five_hour": "learned", "weekly": "unmeasurable"})
        self.assertEqual(result["deltas"], {"five_hour_pct": 3.0, "weekly_pct": None})
        self.assert_completed()

    def test_reset_skips_one_window_while_stale_weekly_waits(self):
        self.observe(10, 20, five_hour_resets_at=stamp(30))
        self.begin()
        self.observe(2, 20, seconds=60, five_hour_resets_at=stamp(18000), weekly_source_time=stamp())
        first = self.burn(60)
        self.assertFalse(first["calibration_updated"])
        self.assertFalse(first["pending_cleared"])
        self.assertEqual(first["skipped_windows"], ["five_hour_pct"])
        self.assertEqual(first["window_status"], {"five_hour": "skipped", "weekly": "pending"})

        self.observe(19, 22, seconds=120, five_hour_resets_at=stamp(18000))
        late = self.burn(120)
        self.assertEqual(late["window_status"], {"five_hour": "skipped", "weekly": "learned"})
        self.assertEqual(late["deltas"], {"five_hour_pct": None, "weekly_pct": 2.0})
        self.assertEqual(late["lane_calibration"]["samples"], 1)
        self.assertTrue(late["pending_cleared"])
        self.assert_completed()

    def test_reset_time_jitter_is_the_same_window_but_a_real_move_is_not(self):
        for shift, learned in ((0, True), (1, True), (36, True), (-6, True), (1800, False)):
            with self.subTest(shift=shift):
                self.put({})
                self.observe(10, 20, five_hour_resets_at=stamp(9000), weekly_resets_at=stamp(90000))
                self.begin()
                self.observe(13, 21, seconds=60, five_hour_resets_at=stamp(9000 + shift),
                             weekly_resets_at=stamp(90000 + shift))
                result = self.burn(60)
                self.assertEqual(result["skipped_windows"], [] if learned else ["five_hour_pct", "weekly_pct"])
                self.assertEqual(result["deltas"]["five_hour_pct"], 3.0 if learned else None)

    def test_explicit_cold_zero_skips_five_hour_and_waits_for_weekly(self):
        self.observe(10, 20)
        self.begin()
        first = self.burn(60, before_5h=10, after_5h=10)
        self.assertEqual(first["deltas"]["five_hour_pct"], 0.0)
        self.assertFalse(first["calibration_updated"])
        self.assertFalse(first["pending_cleared"])
        self.assertEqual(first["window_status"], {"five_hour": "skipped", "weekly": "pending"})

        self.observe(19, 22, seconds=120)
        late = self.burn(120)
        self.assertEqual(late["deltas"], {"five_hour_pct": None, "weekly_pct": 2.0})
        self.assertEqual(late["lane_calibration"]["samples"], 1)
        self.assertTrue(late["pending_cleared"])
        self.assert_completed()

    def test_legacy_snapshot_without_status_can_record_both_windows(self):
        for omit in (("observations",), ("five_hour_pct", "weekly_pct")):
            with self.subTest(omit=omit):
                self.put({})
                self.observe(10, 20)
                self.begin()
                state = self.state()
                pending = state["_pending"]["u1"]
                for field in ("window_status", *omit):
                    pending.pop(field)
                self.put(state)

                self.observe(13, 22, seconds=60)
                result = self.burn(60)
                self.assertEqual(result["deltas"], {"five_hour_pct": 3.0, "weekly_pct": 2.0})
                self.assertEqual(result["window_status"], {"five_hour": "learned", "weekly": "learned"})
                self.assertTrue(result["pending_cleared"])
                self.assert_completed()

    def test_delayed_window_is_shared_once_in_either_completion_order(self):
        for order in (("u1", "u2"), ("u2", "u1")):
            with self.subTest(order=order):
                self.put({})
                self.observe(10, 20)
                self.begin()
                self.observe(13, 20, seconds=60, weekly_source_time=stamp())
                self.assertEqual(self.burn(60)["pending_windows"], ["weekly"])
                second = self.begin("u2", seconds=61)
                self.assertEqual(set(second["window_overlaps"]), {"weekly"})
                self.observe(16, 24, seconds=120)
                first, last = (self.burn(120, unit=uid) for uid in order)
                self.assertIsNone(first["deltas"]["weekly_pct"])
                self.assertEqual(last["deltas"]["weekly_pct"], 4)
                self.assertEqual(last["pool_calibration"]["weekly_per_m"], 2)
                self.assertIsNone(last["lane_calibration"]["weekly_per_m"])
                self.assertEqual(last["lane_calibration"]["five_hour_per_m"], 3)
                self.assertEqual(last["lane_calibration"]["samples"], 2)
                self.assertNotIn("_pending", self.state())

    def test_completed_window_before_next_dispatch_stays_independent(self):
        for action in ("cancel", "first_then_second", "second_then_first"):
            with self.subTest(action=action):
                self.put({})
                self.observe(10, 20)
                self.begin()
                self.observe(13, 20, seconds=60, weekly_source_time=stamp())
                self.assertEqual(self.burn(60)["pending_windows"], ["weekly"])
                self.observe(13, 24, seconds=80)
                self.begin("u2", seconds=90)
                if action == "second_then_first":
                    self.observe(16, 25, seconds=120)
                    second = self.burn(120, unit="u2")
                    first = self.burn(121)
                else:
                    first = self.burn(91)
                    if action == "cancel":
                        lanes.cancel_unit(self.path, unit="u2", now=NOW + timedelta(seconds=92))
                    else:
                        self.observe(16, 25, seconds=120)
                        second = self.burn(120, unit="u2")
                self.assertEqual(first["deltas"]["weekly_pct"], 4)
                self.assertFalse(first["pool_only"])
                if action != "cancel":
                    self.assertEqual(second["deltas"]["weekly_pct"], 1)
                else:
                    self.assertEqual(first["lane_calibration"]["weekly_per_m"], 4)
                self.assertNotIn("_pending", self.state())

    def test_upgrade_restores_ungrouped_legacy_pending_windows(self):
        for order in (("u1", "u2"), ("u2", "u1")):
            self.put({})
            self.observe(10, 20)
            self.begin()
            self.observe(13, 20, seconds=60, weekly_source_time=stamp())
            self.burn(60)
            self.begin("u2", seconds=61)
            # Before per-window overlaps, a partially learned unit was not grouped.
            state = self.state()
            for snapshot in state["_pending"].values():
                snapshot.pop("window_overlaps", None)
                snapshot.pop("finished_at", None)
            self.put(state)
            self.observe(16, 24, seconds=120)
            results = [self.burn(120, unit=uid) for uid in order]
            self.assertEqual([res["deltas"]["weekly_pct"] for res in results], [None, 4])
            self.assertEqual(results[-1]["pool_calibration"]["weekly_per_m"], 2)
            self.assertIsNone(results[-1]["lane_calibration"]["weekly_per_m"])

    def test_legacy_whole_attempt_overlap_still_learns_once(self):
        self.observe(10, 20)
        self.begin()
        self.begin("u2")
        state = self.state()
        for snap in state["_pending"].values():
            groups = snap.pop("window_overlaps")
            snap["overlap"] = {**groups["weekly"], "observations": snap["observations"]}
        self.put(state)
        self.observe(16, 24, seconds=120)
        self.assertFalse(self.burn(120)["calibration_updated"])
        last = self.burn(120, unit="u2")
        self.assertEqual(last["pool_calibration"]["weekly_per_m"], 2)
        self.assertEqual(last["pool_calibration"]["five_hour_per_m"], 3)
        self.assertIsNone(last["lane_calibration"])

    def test_manual_single_pair_keeps_other_manual_window_open(self):
        for window, args, later in (
            ("weekly", {"before_5h": 10, "after_5h": 13}, {"after_weekly": 22}),
            ("five_hour", {"before_weekly": 20, "after_weekly": 22}, {"after_5h": 13}),
        ):
            with self.subTest(window=window):
                self.put({})
                self.observe(10, 20, origin="manual")
                self.begin()
                first = self.burn(60, **args)
                self.assertEqual(first["pending_windows"], [window])
                held = self.state()["_pending"]["u1"]["reservations"]["codex"][window]
                self.assertGreater(held["remaining"], 0)
                final = self.burn(120, **later)
                self.assertTrue(final["pending_cleared"])
                self.assertEqual(final["lane_calibration"]["samples"], 1)
                self.assertEqual(final["lane_calibration"]["weekly_per_m"], 2)
                self.assertEqual(final["lane_calibration"]["five_hour_per_m"], 3)

    def test_partial_burn_reassigns_old_credit_only_for_the_confirmed_window(self):
        self.observe(60, 20)
        self.begin()
        baseline = self.begin("u2")
        self.observe(67, 20, seconds=60, weekly_source_time=stamp())
        self.begin("u3", seconds=60)

        first = self.burn(420, unit="u2")
        self.assertEqual(first["confirmed_windows"], ["five_hour"])
        self.assertEqual(first["pending_windows"], ["weekly"])
        pending = self.state()["_pending"]
        self.assertEqual(pending["u1"]["reservations"]["codex"]["five_hour"]["remaining"], 7.0)
        reserved = pending["u2"]["reservations"]["codex"]
        self.assertEqual(reserved["five_hour"]["remaining"], 0.0)
        self.assertEqual(reserved["weekly"]["remaining"], baseline["reservations"]["codex"]["weekly"]["remaining"])

        self.observe(67, 22, seconds=480, five_hour_source_time=stamp(60))
        last = self.burn(480, unit="u2")
        self.assertEqual(last["confirmed_windows"], ["weekly"])
        self.assertTrue(last["pending_cleared"])
        self.assertEqual(self.state()["_pending"]["u1"]["reservations"]["codex"]["five_hour"]["remaining"], 7.0)

    def test_existing_overlap_resolves_each_window_once_at_pool_level(self):
        self.observe(10, 20)
        self.begin()
        self.begin("u2")
        self.observe(13, None, seconds=60)
        first = self.burn(60)
        self.assertEqual(first["window_status"], {"five_hour": "skipped", "weekly": "pending"})
        self.assertFalse(first["calibration_updated"])

        self.observe(16, 24, seconds=120)
        second = self.burn(120, unit="u2")
        self.assertEqual(second["window_status"], {"five_hour": "learned", "weekly": "skipped"})
        self.assertEqual(second["deltas"], {"five_hour_pct": 6.0, "weekly_pct": None})
        self.assertIsNone(second["lane_calibration"])
        self.assertTrue(second["pending_cleared"])

        late = self.burn(120)
        self.assertEqual(late["deltas"], {"five_hour_pct": None, "weekly_pct": 4.0})
        self.assertEqual(late["pool_calibration"]["five_hour_per_m"], second["pool_calibration"]["five_hour_per_m"])
        self.assertEqual(late["pool_calibration"]["samples"], 1)
        self.assertIsNone(late["lane_calibration"])
        self.assertTrue(late["pending_cleared"])
        self.assert_completed()


if __name__ == "__main__":
    unittest.main()
