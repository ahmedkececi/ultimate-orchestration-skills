"""Pending identity, observation provenance, and quota reservations."""

from datetime import timedelta
import json
import multiprocessing
from pathlib import Path
import tempfile
import unittest

from test_resolve_lanes import authorized_lane, profile_text, resolve_lanes as lanes, run_script


NOW = lanes.parse_iso_utc("2026-12-20T12:00:00Z")
MODEL = "gpt-6.2-sol"


def stamp(seconds=0):
    return lanes.format_iso_utc(NOW + timedelta(seconds=seconds))


def route(workspace, unit, *, seconds=0, size="m", **kwargs):
    return lanes.resolve_from_paths(
        workspace=workspace, now=NOW + timedelta(seconds=seconds),
        candidate=f"{MODEL}:high", unit_size=size, unit=unit, **kwargs,
    )


def request_worker(workspace, name, barrier, output):
    barrier.wait(15)
    report = route(workspace, name)
    output.put((name, report["pending_unit"]["stored"]))


class ResolverPhaseThreeTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.workspace = Path(root.name)
        self.path = self.workspace / lanes.WORKSPACE_STATE
        self.path.parent.mkdir()
        (self.workspace / lanes.WORKSPACE_PROFILE).write_text(
            profile_text(authorized_lane(MODEL, "high", "codex")), encoding="utf-8"
        )
        self.put({"codex": self.reading(10, 10, seconds=-240)})

    def state(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def put(self, state):
        self.path.write_text(json.dumps(state), encoding="utf-8")

    @staticmethod
    def reading(five, weekly, *, seconds=0, **extra):
        return {"five_hour_pct": five, "weekly_pct": weekly, "observed_at": stamp(seconds), **extra}

    def update(self, five, weekly, *, seconds, **extra):
        state = self.state()
        state["codex"] = self.reading(five, weekly, seconds=seconds, **extra)
        self.put(state)

    def test_09_reread_of_same_measurement_leaves_pending_and_calibration_unchanged(self):
        self.update(10, 10, seconds=0, source_time=stamp())
        self.assertTrue(route(self.workspace, "task")["pending_unit"]["stored"])
        self.update(10, 10, seconds=7200, source_time=stamp())
        before = self.path.read_bytes()
        burn = lanes.record_burn(self.path, unit="task", now=stamp(7200))
        self.assertFalse(burn["calibration_updated"])
        self.assertFalse(burn["pending_cleared"])
        self.assertEqual(self.path.read_bytes(), before)

    def test_09_single_unchanged_fresh_percentage_cannot_erase_cold_start(self):
        route(self.workspace, "task")
        self.update(10, 10, seconds=120)
        burn = lanes.record_burn(self.path, unit="task", now=stamp(120))
        self.assertEqual(burn["deltas"]["five_hour_pct"], 0)
        self.assertEqual(burn["estimated_burn"]["five_hour_pct"], 5)

    def test_10_burn_rejects_identity_mismatch_without_changing_state(self):
        route(self.workspace, "task")
        before = self.path.read_bytes()
        for mismatch in ({"provider": "claude"}, {"model": "other-model"},
                         {"effort": "xhigh"}, {"unit_size": "xl"}):
            with self.subTest(mismatch=mismatch):
                with self.assertRaisesRegex(ValueError, "identity"):
                    lanes.record_burn(self.path, unit="task", before_5h=10, after_5h=45,
                                      now=stamp(60), **mismatch)
                self.assertEqual(self.path.read_bytes(), before)

    def test_11_same_request_replays_and_conflicting_size_cannot_replace_baseline(self):
        original = route(self.workspace, "task")["pending_unit"]
        self.update(15, 15, seconds=60)
        before = self.path.read_bytes()
        replay = route(self.workspace, "task", seconds=60)
        self.assertTrue(replay["pending_unit"]["reused"])
        self.assertEqual(original["snapshot"], replay["pending_unit"]["snapshot"])
        self.assertFalse(replay["candidate"]["dispatch_ok"])
        with self.assertRaisesRegex(ValueError, "identity conflict"):
            route(self.workspace, "task", seconds=60, size="xl")
        self.assertEqual(self.path.read_bytes(), before)

    def test_11_completed_and_cancelled_ids_cannot_be_reopened(self):
        route(self.workspace, "complete")
        self.update(12, 12, seconds=60)
        lanes.record_burn(self.path, unit="complete", now=stamp(60))
        route(self.workspace, "cancel", seconds=60)
        self.assertTrue(lanes.cancel_unit(self.path, unit="cancel", now=NOW)["cancelled"])
        before = self.path.read_bytes()
        for unit in ("complete", "cancel"):
            with self.subTest(unit=unit):
                with self.assertRaisesRegex(ValueError, "terminal status"):
                    route(self.workspace, unit, seconds=60)
        with self.assertRaisesRegex(ValueError, "No pending burn snapshot"):
            lanes.record_burn(self.path, unit="complete", now=stamp(60))
        self.assertTrue(lanes.cancel_unit(self.path, unit="cancel", now=NOW)["reused"])
        self.assertEqual(self.path.read_bytes(), before)

    def test_12_new_attempt_keeps_task_time_separate_and_retains_unknown_fields(self):
        route(self.workspace, "first")
        state = self.state()
        snapshot = state["_pending"]["first"]
        self.assertEqual(snapshot["created_at"], stamp())
        self.assertEqual(snapshot["observed_at"], stamp(-240))
        snapshot["operator_metadata"] = {"reference": "kept"}
        self.put(state)
        route(self.workspace, "second", seconds=60)
        self.assertEqual(self.state()["_pending"]["first"]["created_at"], stamp())
        self.assertEqual(self.state()["_pending"]["first"]["operator_metadata"], {"reference": "kept"})

    def test_13_overlap_is_learned_once_and_only_at_pool_level(self):
        route(self.workspace, "first")
        route(self.workspace, "second")
        self.update(15, 15, seconds=60)
        first = lanes.record_burn(self.path, unit="first", now=stamp(60))
        self.assertFalse(first["calibration_updated"])
        self.update(18, 18, seconds=120)
        second = lanes.record_burn(self.path, unit="second", now=stamp(120))
        self.assertEqual(second["deltas"]["five_hour_pct"], 8)
        self.assertEqual(second["pool_calibration"]["samples"], 1)
        self.assertNotIn(f"codex/{MODEL}/high", self.state()["_calibration"]["lanes"])

    def test_14_two_processes_contend_for_the_same_quota_and_cancel_releases_it(self):
        self.update(82, 10, seconds=0)
        ctx = multiprocessing.get_context("spawn")
        barrier = ctx.Barrier(2)
        output = ctx.Queue()
        workers = [ctx.Process(target=request_worker, args=(self.workspace, name, barrier, output))
                   for name in ("left", "right")]
        try:
            for worker in workers:
                worker.start()
            results = dict(output.get(timeout=20) for _ in workers)
            for worker in workers:
                worker.join(10)
                self.assertEqual(worker.exitcode, 0)
            held, = self.state()["_pending"]
            rejected, = (name for name, stored in results.items() if not stored)
            cancelled = run_script("resolve_lanes.py", "--state", str(self.path),
                                   "--cancel-unit", held, "--format", "json")
            self.assertEqual(cancelled.returncode, 0, cancelled.stderr)
            self.assertTrue(json.loads(cancelled.stdout)["cancelled"])
            self.assertTrue(route(self.workspace, rejected)["pending_unit"]["stored"])
        finally:
            for worker in workers:
                if worker.is_alive():
                    worker.terminate()
                worker.join()
            output.close()

    def test_14_observed_use_reduces_the_outstanding_reservation_only_once(self):
        self.update(74, 10, seconds=0)
        route(self.workspace, "first")
        route(self.workspace, "second")
        self.update(79, 10, seconds=60)
        report = route(self.workspace, "third", seconds=60)
        self.assertFalse(report["pending_unit"]["stored"])
        self.assertEqual(report["candidate"]["projected_five_hour_pct"], 95)

    def test_14_reservation_expires_at_48_hours_without_a_prune(self):
        self.update(82, 10, seconds=0)
        route(self.workspace, "expires")
        threshold = 48 * 3600
        self.update(82, 10, seconds=threshold - 1)
        self.assertFalse(route(self.workspace, "too-soon", seconds=threshold - 1)["pending_unit"]["stored"])
        self.update(82, 10, seconds=threshold)
        self.assertTrue(route(self.workspace, "next", seconds=threshold)["pending_unit"]["stored"])
        with self.assertRaisesRegex(ValueError, "has expired"):
            route(self.workspace, "expires", seconds=threshold)

    def test_out_of_order_burn_credits_the_finishing_unit_first(self):
        self.update(75, 10, seconds=0)
        for unit in ("u1", "u2"):
            snapshot = route(self.workspace, unit)["pending_unit"]["snapshot"]
            self.assertEqual(snapshot["reservations"]["codex"]["five_hour"]["remaining"], 7.0)

        self.update(82, 12, seconds=60)
        burn = lanes.record_burn(self.path, unit="u2", now=stamp(60))
        self.assertTrue(burn["pending_cleared"])
        pending = self.state()["_pending"]
        self.assertEqual(pending["u1"]["reservations"]["codex"]["five_hour"]["remaining"], 7.0)
        self.assertNotIn("u2", pending)
        third = route(self.workspace, "u3", seconds=60)
        self.assertEqual(third["candidate"]["projected_five_hour_pct"], 96.0)
        self.assertFalse(third["candidate"]["dispatch_ok"])
        self.assertFalse(third["pending_unit"]["stored"])

    def test_out_of_order_burn_credits_only_excess_to_other_units(self):
        self.update(75, 10, seconds=0)
        for unit in ("u1", "u2"):
            self.assertTrue(route(self.workspace, unit)["pending_unit"]["stored"])

        self.update(84, 12, seconds=60)
        self.assertTrue(lanes.record_burn(self.path, unit="u2", now=stamp(60))["pending_cleared"])
        remaining = self.state()["_pending"]["u1"]["reservations"]["codex"]["five_hour"]["remaining"]
        self.assertEqual(remaining, 5.0)

    def test_out_of_order_burn_reconciles_a_six_minute_old_observation(self):
        self.update(75, 10, seconds=0)
        for unit in ("u1", "u2"):
            snapshot = route(self.workspace, unit)["pending_unit"]["snapshot"]
            self.assertEqual(snapshot["reservations"]["codex"]["five_hour"]["remaining"], 7.0)

        self.update(82, 12, seconds=60)
        self.assertTrue(lanes.record_burn(self.path, unit="u2", now=stamp(420))["pending_cleared"])
        self.assertEqual(self.state()["_pending"]["u1"]["reservations"]["codex"]["five_hour"]["remaining"], 7.0)
        self.update(82, 12, seconds=420)
        third = route(self.workspace, "u3", seconds=420)
        self.assertEqual(third["candidate"]["projected_five_hour_pct"], 96.0)
        self.assertFalse(third["candidate"]["dispatch_ok"])
        self.assertFalse(third["pending_unit"]["stored"])

    def test_out_of_order_burn_reassigns_credit_after_dispatch_or_cancellation(self):
        for interleave in ("dispatch", "cancel"):
            with self.subTest(interleave=interleave):
                self.put({"codex": self.reading(40, 10)})
                for unit in ("u1", "u2"):
                    snapshot = route(self.workspace, unit, size="xl")["pending_unit"]["snapshot"]
                    self.assertEqual(snapshot["reservations"]["codex"]["five_hour"]["remaining"], 22.4)
                if interleave == "cancel":
                    self.assertTrue(route(self.workspace, "cancelled", size="xs")["pending_unit"]["stored"])

                self.update(62.4, 12, seconds=60)
                if interleave == "dispatch":
                    third = route(self.workspace, "u3", size="xs", seconds=60)
                    self.assertTrue(third["pending_unit"]["stored"])
                    self.assertEqual(third["candidate"]["projected_five_hour_pct"], 86.55)
                    self.assertEqual(third["pending_unit"]["snapshot"]["reservations"]["codex"]["five_hour"]["remaining"], 1.75)
                    advisory = route(self.workspace, None, size="xs", seconds=60)
                    self.assertEqual(advisory["candidate"]["projected_five_hour_pct"], 88.3)
                else:
                    self.assertTrue(lanes.cancel_unit(self.path, unit="cancelled", now=NOW + timedelta(minutes=1))["cancelled"])

                pending = self.state()["_pending"]
                outstanding = sum(entry["reservations"]["codex"]["five_hour"]["remaining"] for entry in pending.values())
                self.assertAlmostEqual(outstanding, 24.15 if interleave == "dispatch" else 22.4)
                self.assertTrue(lanes.record_burn(self.path, unit="u2", now=stamp(60))["pending_cleared"])
                pending = self.state()["_pending"]
                self.assertEqual(pending["u1"]["reservations"]["codex"]["five_hour"]["remaining"], 22.4)
                self.assertNotIn("u2", pending)
                fourth = route(self.workspace, "u4", size="xl", seconds=60)
                self.assertEqual(fourth["candidate"]["projected_five_hour_pct"], 108.95 if interleave == "dispatch" else 107.2)
                self.assertFalse(fourth["candidate"]["dispatch_ok"])

    def test_zero_burn_leaves_credit_from_before_the_unit_started(self):
        self.update(40, 10, seconds=0)
        self.assertTrue(route(self.workspace, "u1", size="xl")["pending_unit"]["stored"])
        self.update(62.4, 12, seconds=60)
        self.assertTrue(route(self.workspace, "u2", size="xs", seconds=60)["pending_unit"]["stored"])

        self.update(62.4, 12, seconds=120)
        self.assertTrue(lanes.record_burn(self.path, unit="u2", now=stamp(120))["pending_cleared"])
        self.assertEqual(self.state()["_pending"]["u1"]["reservations"]["codex"]["five_hour"]["remaining"], 0.0)
        self.assertTrue(lanes.record_burn(self.path, unit="u1", now=stamp(120))["pending_cleared"])
        self.assertNotIn("_pending", self.state())

    def test_zero_burn_releases_previously_assigned_credit_to_its_peer(self):
        self.update(40, 10, seconds=0)
        for unit in ("u2", "u1"):
            self.assertTrue(route(self.workspace, unit, size="xl")["pending_unit"]["stored"])
        self.update(62.4, 12, seconds=60)
        self.assertTrue(route(self.workspace, "u3", size="xs", seconds=60)["pending_unit"]["stored"])
        self.assertEqual(self.state()["_pending"]["u2"]["reservations"]["codex"]["five_hour"]["remaining"], 0.0)

        self.update(62.4, 12, seconds=120)
        burn = lanes.record_burn(self.path, unit="u2", now=stamp(120), before_5h=62.4, after_5h=62.4)
        self.assertTrue(burn["pending_cleared"])
        self.assertEqual(self.state()["_pending"]["u1"]["reservations"]["codex"]["five_hour"]["remaining"], 0.0)
        self.assertTrue(lanes.record_burn(self.path, unit="u1", now=stamp(120))["pending_cleared"])
        self.assertTrue(lanes.record_burn(self.path, unit="u3", now=stamp(120))["pending_cleared"])
        self.assertNotIn("_pending", self.state())

    def test_seat_burn_reconciles_the_shared_codex_reservation(self):
        self.put({
            "codex": self.reading(75, 10),
            "codex-seat1": self.reading(10, 10),
            "codex-seat2": self.reading(10, 10),
        })
        self.assertTrue(route(self.workspace, "u1", account="codex-seat1")["pending_unit"]["stored"])
        self.assertTrue(route(self.workspace, "u2", account="codex-seat2")["pending_unit"]["stored"])

        state = self.state()
        state["codex-seat1"] = self.reading(17, 12, seconds=60)
        state["codex"] = self.reading(82, 12, seconds=60)
        self.put(state)
        self.assertTrue(lanes.record_burn(self.path, unit="u1", now=stamp(60))["pending_cleared"])
        shared = self.state()["_pending"]["u2"]["reservations"]["codex"]["five_hour"]
        self.assertEqual(shared["remaining"], 7.0)
        self.assertEqual(shared["pct"], 82.0)
        third = route(self.workspace, "u3", account="codex-seat2", seconds=60)
        self.assertEqual(third["candidate"]["projected_five_hour_pct"], 96.0)
        self.assertFalse(third["candidate"]["dispatch_ok"])

    def test_seat_burn_reconciles_normalized_model_scope_with_unrelated_bad_reading(self):
        model_key = MODEL.upper()
        self.put({
            "codex": self.reading(10, 10),
            "codex-seat1": self.reading(10, 10),
            "codex-seat2": self.reading(10, 10),
            model_key: self.reading(75, 10),
        })
        self.assertTrue(route(self.workspace, "u1", account="codex-seat1")["pending_unit"]["stored"])
        self.assertTrue(route(self.workspace, "u2", account="codex-seat2")["pending_unit"]["stored"])

        state = self.state()
        state["codex-seat1"] = self.reading(17, 12, seconds=60)
        state[model_key] = self.reading(82, 12, seconds=60)
        state["gemini"] = {"five_hour_pct": "invalid"}
        state["claude"] = None
        self.put(state)
        result = lanes.record_burn(self.path, unit="u1", now=stamp(60))
        self.assertFalse(result["pending_cleared"])
        self.assertEqual(result["pending_scopes"], {"codex": ["five_hour", "weekly"]})
        recorded = self.state()
        self.assertEqual(recorded["gemini"], state["gemini"])
        self.assertIsNone(recorded["claude"])
        model_reservation = recorded["_pending"]["u2"]["reservations"][MODEL]["five_hour"]
        self.assertEqual(model_reservation["remaining"], 7.0)
        self.assertEqual(model_reservation["pct"], 82.0)

    def test_shared_capacity_waits_for_each_scope_and_retry_does_not_relearn(self):
        for scope in ("codex", MODEL):
            for after, allowed in ((82, True), (89, False)):
                with self.subTest(scope=scope, after=after):
                    self.put({
                        scope: self.reading(82, 10),
                        "codex-a": self.reading(10, 10),
                        "codex-b": self.reading(10, 10),
                    })
                    self.assertTrue(route(self.workspace, "a", account="codex-a")["candidate"]["dispatch_ok"])
                    self.put({**self.state(), "codex-a": self.reading(17, 12, seconds=60)})
                    first = lanes.record_burn(self.path, unit="a", now=stamp(60))
                    self.assertFalse(first["pending_cleared"])
                    self.assertEqual(first["pending_scopes"], {scope: ["five_hour", "weekly"]})
                    calibration = self.state()["_calibration"]
                    blocked = route(self.workspace, "b", seconds=61, account="codex-b")["candidate"]
                    self.assertEqual(blocked["projected_five_hour_pct"], 96)
                    self.assertFalse(blocked["dispatch_ok"])

                    self.put({**self.state(), scope: self.reading(after, 10, seconds=90, weekly_source_time=stamp())})
                    partial = lanes.record_burn(self.path, unit="a", now=stamp(90))
                    self.assertEqual(partial["pending_scopes"], {scope: ["weekly"]})
                    self.assertFalse(partial["pending_cleared"])
                    self.put({**self.state(), scope: self.reading(after, 12, seconds=120)})
                    final = lanes.record_burn(self.path, unit="a", now=stamp(120))
                    self.assertTrue(final["pending_cleared"])
                    self.assertEqual(final["pending_scopes"], {})
                    self.assertEqual(self.state()["_calibration"], calibration)
                    decision = route(self.workspace, "b", seconds=121, account="codex-b")["candidate"]
                    self.assertEqual(decision["dispatch_ok"], allowed)

    def test_intermediate_shared_reading_cannot_release_the_unobserved_balance(self):
        for scope in ("codex", MODEL):
            for midway in (82, 85):
                with self.subTest(scope=scope, midway=midway):
                    self.put({scope: self.reading(82, 10), "codex-a": self.reading(10, 10),
                              "codex-b": self.reading(10, 10)})
                    self.assertTrue(route(self.workspace, "a", account="codex-a")["candidate"]["dispatch_ok"])
                    self.put({**self.state(), scope: self.reading(midway, 10, seconds=5),
                              "codex-a": self.reading(17, 12, seconds=60)})
                    result = lanes.record_burn(self.path, unit="a", now=stamp(60))
                    self.assertFalse(result["pending_cleared"])
                    self.assertEqual(result["pending_scopes"][scope], ["five_hour", "weekly"])
                    self.assertEqual(self.state()["_pending"]["a"]["reservations"][scope]["five_hour"]["remaining"],
                                     89 - midway)
                    other = route(self.workspace, "b", seconds=61, account="codex-b")["candidate"]
                    self.assertFalse(other["dispatch_ok"])
                    self.assertEqual(other["projected_five_hour_pct"], 96)
                    self.put({**self.state(), scope: self.reading(89, 12, seconds=65)})
                    final = lanes.record_burn(self.path, unit="a", now=stamp(70))
                    self.assertTrue(final["pending_cleared"])
                    self.assertFalse(final["calibration_updated"])

    def test_explicit_worker_finish_accepts_either_post_run_read_order(self):
        for home_time, shared_time in ((60, 65), (65, 60)):
            self.put({"codex": self.reading(82, 10), "codex-a": self.reading(10, 10)})
            route(self.workspace, "a", account="codex-a")
            self.put({**self.state(), "codex": self.reading(89, 12, seconds=shared_time),
                      "codex-a": self.reading(17, 12, seconds=home_time)})
            before = self.path.read_bytes()
            for when in (-1, 80):
                with self.assertRaises(ValueError):
                    lanes.record_burn(self.path, unit="a", now=stamp(70), finished_at=stamp(when))
            self.assertEqual(self.path.read_bytes(), before)
            result = run_script("resolve_lanes.py", "--workspace", str(self.workspace), "--record-burn",
                                "--unit", "a", "--finished-at", stamp(55), "--now", stamp(70), "--format", "json")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)["pending_cleared"])

    def test_partial_burn_keeps_weekly_capacity_reserved_until_observed(self):
        self.update(10, 80, seconds=0)
        self.assertTrue(route(self.workspace, "u1", size="xl")["pending_unit"]["stored"])
        self.update(26, 80, seconds=60, weekly_source_time=stamp())
        burn = lanes.record_burn(self.path, unit="u1", now=stamp(60))
        self.assertEqual(burn["pending_windows"], ["weekly"])
        reserved = self.state()["_pending"]["u1"]["reservations"]["codex"]
        self.assertEqual(reserved["five_hour"]["remaining"], 0.0)
        self.assertEqual(reserved["weekly"]["remaining"], 8.96)
        second = route(self.workspace, "u2", size="xl", seconds=60)
        self.assertFalse(second["candidate"]["dispatch_ok"])
        self.assertFalse(second["pending_unit"]["stored"])

    def test_cancelled_overlap_peer_releases_its_weight_for_solo_calibration(self):
        self.assertTrue(route(self.workspace, "u1", size="xs")["pending_unit"]["stored"])
        self.assertTrue(route(self.workspace, "u2", size="xl")["pending_unit"]["stored"])
        self.assertTrue(lanes.cancel_unit(self.path, unit="u2", now=NOW)["cancelled"])
        self.assertNotIn("window_overlaps", self.state()["_pending"]["u1"])

        self.update(15, 12, seconds=60)
        burn = lanes.record_burn(self.path, unit="u1", now=stamp(60))
        self.assertEqual(self.state()["_calibration"]["pools"]["codex"]["five_hour_per_m"], 20.0)
        self.assertFalse(burn["pool_only"])

    def test_expired_overlap_peer_releases_its_weight_for_solo_calibration(self):
        self.assertTrue(route(self.workspace, "expired", size="xl")["pending_unit"]["stored"])
        self.assertTrue(route(self.workspace, "survivor", size="xs", seconds=60)["pending_unit"]["stored"])
        threshold = 48 * 3600
        self.update(15, 12, seconds=threshold)
        burn = lanes.record_burn(self.path, unit="survivor", now=stamp(threshold))
        self.assertEqual(self.state()["_calibration"]["pools"]["codex"]["five_hour_per_m"], 20.0)
        self.assertFalse(burn["pool_only"])

    def test_cancellation_keeps_completed_overlap_members_in_pool_weight(self):
        for unit, size in (("completed", "m"), ("cancelled", "xl"), ("survivor", "xs")):
            self.assertTrue(route(self.workspace, unit, size=size)["pending_unit"]["stored"])
        self.update(13, 11, seconds=60)
        first = lanes.record_burn(self.path, unit="completed", now=stamp(60))
        self.assertTrue(first["pending_cleared"])
        self.assertFalse(first["calibration_updated"])
        self.assertTrue(lanes.cancel_unit(self.path, unit="cancelled", now=NOW)["cancelled"])

        self.update(15, 12, seconds=120)
        burn = lanes.record_burn(self.path, unit="survivor", now=stamp(120))
        self.assertEqual(burn["pool_calibration"]["five_hour_per_m"], 4.0)
        self.assertTrue(burn["pool_only"])

    def test_15_reset_excludes_only_the_changed_window_from_calibration(self):
        self.update(10, 10, seconds=0, five_hour_resets_at=stamp(60), weekly_resets_at=stamp(600))
        route(self.workspace, "task")
        self.update(14, 12, seconds=120, five_hour_resets_at=stamp(18000), weekly_resets_at=stamp(600))
        burn = lanes.record_burn(self.path, unit="task", now=stamp(120))
        self.assertEqual(burn["skipped_windows"], ["five_hour_pct"])
        self.assertIsNone(burn["deltas"]["five_hour_pct"])
        self.assertEqual(burn["deltas"]["weekly_pct"], 2)
