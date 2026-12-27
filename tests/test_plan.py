"""Read-only quota planning and the public/restricted pair experiment."""

import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/uos-benchmarks/scripts"
sys.path.insert(0, str(SCRIPTS))
import plan
import resolve_lanes as r


NOW = "2026-12-26T16:00:00Z"
T = r.parse_iso_utc(NOW)
OPUS = "claude-opus-5-6:medium"
SOL = "gpt-6.2-sol:high"
PROFILE = ROOT / "skills/uos-opus/project-profile.example.md"


def state(levels=(10, 10, 10)):
    return {pool: dict(status="up", five_hour_pct=value, weekly_pct=10, observed_at=NOW)
            for pool, value in zip(("claude", "codex", "gemini"), levels)}


def unit(name, **changes):
    return {**dict(id=name, role="coding", size="m", restricted=False, min_score=None,
                   after=[], required=True, priority=1, review="none"), **changes}


def request(*units):
    return {"version": 1, "units": list(units)}


class PlanningTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.ws = Path(temp.name)
        self.path = self.ws / r.WORKSPACE_STATE
        self.path.parent.mkdir()
        (self.ws / r.WORKSPACE_PROFILE).write_bytes(PROFILE.read_bytes())
        self.inputs = plan.load_inputs(self.ws, T)

    def run_plan(self, raw, *units):
        return plan.plan(request(*units), raw, T, **self.inputs)

    def cli(self, path, code, fmt="json"):
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPTS / "plan.py"), "--workspace", str(self.ws),
             "--units", str(path), "--now", NOW, "--format", fmt], text=True, capture_output=True)
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stderr if code == 2 else result.stdout

    def test_strict_input(self):
        a = unit("A")
        for field, value in (("role", "work"), ("size", "xl"), ("priority", True), ("priority", 4),
                             ("required", 1), ("restricted", None), ("lane", "opus"), ("after", "A"),
                             ("min_score", True), ("min_score", float("nan")), ("min_score", 101),
                             ("review", "same"), ("deadline", "soon"), ("deadline", "2026-12-27"), ("surprise", 1)):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                self.run_plan(state(), {**a, field: value})
        for data in ([], {"version": True, "units": [a]}, request(a, a), request({"id": "A"}),
                     request(unit("A", after=["B"])), request(unit("A", after=["B"]), unit("B", after=["A"])),
                     request(*(unit(str(i)) for i in range(13)))):
            with self.subTest(data=data), self.assertRaises(ValueError):
                plan.plan(data, state(), T, **self.inputs)
        self.path.write_text(json.dumps({**request(a), "unexpected": True}))
        self.assertIn("unexpected", self.cli(self.path, 2))

    def test_defaults_and_permissions(self):
        report = self.run_plan(state(), {"id": "A", "restricted": True})
        self.assertIn("A.size", report["assumed"])
        self.assertTrue(report["assumed"]["A.required"])
        self.assertTrue(all(x["pool"] == "claude" for x in report["units"][0]["lanes"]))
        for changes in (dict(restricted=True, lane=SOL), dict(min_score=95), dict(role="accuracy", lane=OPUS)):
            self.assertFalse(self.run_plan(state(), unit("A", **changes))["feasible"])
        (self.ws / r.WORKSPACE_PROFILE).write_text("No lanes")
        report = plan.plan(request(unit("A")), state(), T, **plan.load_inputs(self.ws, T))
        self.assertEqual(report["units"][0]["status"], "operator needed")

    def test_review_uses_quota_and_data_permission(self):
        a = unit("A", lane=OPUS, restricted=True, review="independent")
        row = self.run_plan(state(), a)["units"][0]
        self.assertEqual(row["status"], "operator needed")
        self.assertIn("independent", row["reason"])
        normal = self.run_plan(state(), {**a, "review": "normal"})["units"][0]
        self.assertGreater(normal["projected"]["claude"]["five_hour_pct"], 18.4)
        self.assertFalse(self.run_plan(state((80, 10, 10)), {**a, "review": "normal"})["feasible"])
        row = self.run_plan(state(), unit("A", lane=SOL))["units"][0]
        self.assertIn(row["review_lane"], ("gemini-4-neon:high", OPUS, "claude-sonnet-5-6:high"))
        self.assertGreater(row["projected"]["codex"]["weekly_pct"], 10)

    def test_reason_follows_the_lane_that_meets_the_floor(self):
        a = unit("A", restricted=True, min_score=91, review="independent")
        row = self.run_plan(state(), a)["units"][0]
        self.assertIn("independent", row["reason"])
        a["review"] = "none"
        row = self.run_plan(state((86, 10, 10)), a)["units"][0]
        self.assertEqual(row["status"], "impossible")
        self.assertIn("quota", row["reason"])

    def test_cumulative_conflict(self):
        report = self.run_plan(state((70, 10, 10)), *(unit(x, lane=OPUS) for x in "ABC"))
        self.assertEqual(report["order"], ["A", "B"])
        self.assertIn("B on " + OPUS, report["conflict"])
        self.assertIn("C waiting", report["conflict"])

    def test_reset_requires_all_blocking_windows_and_respects_deadline(self):
        raw = state((80, 10, 10))
        a = unit("A", lane=OPUS, priority=3)
        b = unit("B", lane=OPUS)
        report = self.run_plan(raw, b, a)
        self.assertEqual(report["order"], ["A"])
        self.assertEqual(report["units"][0]["status"], "impossible")
        self.assertNotIn("until", report["conflict"])
        raw["claude"]["five_hour_resets_at"] = "2026-12-27"
        self.assertEqual(self.run_plan(raw, a, b)["units"][1]["status"], "impossible")
        raw["claude"]["five_hour_resets_at"] = "2026-12-26T17:00:00Z"
        report = self.run_plan(raw, a, b)
        self.assertEqual(report["units"][1]["status"], "after reset")
        self.assertIn("Starting A on " + OPUS + " now leaves B waiting until 17:00", report["conflict"])
        b["deadline"] = "2026-12-26T16:30:00Z"
        self.assertEqual(self.run_plan(raw, a, b)["units"][1]["status"], "impossible")
        raw["claude"]["weekly_pct"] = 91
        self.assertEqual(self.run_plan(raw, a)["units"][0]["status"], "impossible")

    def test_reset_during_earlier_work(self):
        b = unit("B", restricted=True, lane=OPUS)
        for lane, level, clock in ((SOL, 95, "16:10"), (OPUS, 80, "16:03"), (SOL, 95, "20:00")):
            with self.subTest(lane=lane, reset=clock):
                raw = state((level, 10, 10))
                reset = f"2026-12-26T{clock}:00Z"
                raw["claude"]["five_hour_resets_at"] = reset
                a = unit("A", lane=lane, priority=3)
                if clock == "20:00":
                    next(x for x in self.inputs["candidates"] if plan.name(x) == SOL)["latency_s"] = None
                report = self.run_plan(raw, a, b)
                self.assertEqual(report["order"], ["A"])
                self.assertEqual(report["units"][1]["status"], "after reset")
                self.assertEqual(report["units"][1]["reset_at"], reset)
                if lane == OPUS:
                    self.assertIn("leaves B waiting until 16:03 UTC on 2026-12-26", report["conflict"])

    def test_reset_deadline_includes_earlier_work(self):
        raw = state((80, 10, 10))
        raw["claude"]["five_hour_resets_at"] = "2026-12-26T16:03:00Z"
        a = unit("A", lane=OPUS, priority=3)
        b = unit("B", lane=OPUS, deadline="2026-12-26T16:08:00Z")
        self.assertEqual(self.run_plan(raw, a, b)["units"][1]["status"], "impossible")
        b["deadline"] = "2026-12-26T16:10:00Z"
        self.assertEqual(self.run_plan(raw, a, b)["units"][1]["status"], "after reset")

    def test_single_wait_and_automatic_review_are_explicit(self):
        raw = state((95, 10, 10))
        raw["claude"]["five_hour_resets_at"] = "2026-12-26T17:00:00Z"
        self.assertIn("17:00", self.run_plan(raw, unit("A", lane=OPUS))["conflict"])
        row = self.run_plan(state(), unit("B", restricted=True, lane="claude-sonnet-5-6:high"))["units"][0]
        self.assertEqual(row["status"], "operator needed")
        self.assertEqual(row["review"], "independent")

    def test_order_dependencies_and_optional_work(self):
        a = unit("A", lane=OPUS)
        b = unit("B", lane=OPUS, deadline="2026-12-26T16:05:00Z")
        report = self.run_plan(state(), a, b)
        self.assertEqual(report["order"], ["B", "A"])
        self.assertEqual(report["search"], "best")
        self.assertFalse(self.run_plan(state(), a, {**b, "after": ["A"]})["feasible"])
        optional = unit("C", lane=OPUS, required=False, priority=3)
        self.assertEqual(self.run_plan(state((80, 10, 10)), optional, a)["order"], ["A"])
        self.assertEqual(self.run_plan(state(), {**a, "after": ["C"]}, optional)["order"], ["C", "A"])
        report = self.run_plan(state((78, 10, 10)), unit("A"), optional)
        self.assertEqual(report["units"][0]["lane"], OPUS)
        self.assertTrue(report["feasible"])

    def test_cli_read_only_and_reservations(self):
        self.path.write_text(json.dumps(state((78, 10, 10))))
        path = ROOT / "examples/plan.json"

        def snapshot():
            return {p: p.read_bytes() if p.is_file() else None for p in self.ws.rglob("*")}

        before = snapshot()
        report = json.loads(self.cli(path, 0))
        self.assertEqual(report["units"][0]["status"], "with another lane")
        self.assertEqual(report["units"][0]["lane"], SOL)
        self.assertIn("leaves B waiting", report["conflict"])
        self.assertIn(SOL, self.cli(path, 0, "markdown"))
        self.assertEqual(snapshot(), before)
        r.resolve_from_paths(workspace=self.ws, now=T, candidate=OPUS, unit="running", unit_size="m")
        before = snapshot()
        self.assertFalse(json.loads(self.cli(path, 3))["feasible"])
        self.assertEqual(snapshot(), before)

    def test_pool_limits_and_stale_state(self):
        path = self.path.parent / "pool-limits.json"
        for mode in ("close", "protect"):
            path.write_text(json.dumps({"claude": {"mode": mode, "until": None}}))
            self.inputs = plan.load_inputs(self.ws, T)
            self.assertFalse(self.run_plan(state(), unit("A", lane=OPUS))["feasible"])
        raw = state()
        raw["codex"]["observed_at"] = "2026-12-26T15:00:00Z"
        self.assertFalse(self.run_plan(raw, unit("A", lane=SOL))["feasible"])

    def test_bounded_and_repeatable(self):
        units = [unit(str(i), size="xs", review="independent") for i in range(12)]
        start = time.monotonic()
        result = self.run_plan(state(), *units)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(result["search"], "best found")
        self.assertLessEqual(result["nodes"], result["node_limit"])
        self.assertEqual(len(result["order"]), 12)
        self.assertEqual(result, self.run_plan(state(), *units))

    def test_pair_matrix(self):
        start = time.monotonic()
        b = unit("B", restricted=True, lane=OPUS)
        grid = list(itertools.product(range(70, 90), (10, 82, 91), (10, 84, 96)))
        self.assertEqual(len(grid), 180)
        fixed = unit("A", lane=OPUS)
        self.assertEqual(sum(self.run_plan(state(levels), fixed, b)["feasible"] for levels in grid), 36)
        for floor, minimum in ((75, 74), (85, 54), (91, 36)):
            count = 0
            for levels in grid:
                report = self.run_plan(state(levels), unit("A", min_score=floor), b)
                if report["feasible"]:
                    a, restricted = report["units"]
                    self.assertEqual(restricted["lane"], OPUS)
                    self.assertGreaterEqual(a["score"], floor)
                    if a["score"] < 91:
                        self.assertIsNotNone(a["review_lane"])
                        self.assertNotEqual(a["pool"], a["review_pool"])
                    count += 1
            self.assertGreaterEqual(count, minimum)
        self.assertLess(time.monotonic() - start, 20)


if __name__ == "__main__":
    unittest.main()
