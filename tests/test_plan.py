"""Read-only quota planning and the public/restricted pair experiment."""

import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/qb-benchmarks/scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import plan
import connect_ai
import resolve_lanes as r
import shared_quota


NOW = "2026-12-26T16:00:00Z"
T = r.parse_iso_utc(NOW)
OPUS = "claude-opus-5-6:medium"
SOL = "gpt-6.2-sol:high"
PROFILE = ROOT / "skills/qb-opus/project-profile.example.md"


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

    def test_connection_permissions_and_cumulative_budget(self):
        from test_resolve_lanes import authorized_lane, profile_text
        model = SOL.split(":")[0]
        lane = authorized_lane(model, "high", "codex", roles=["coding", "review"], restricted_data=True)
        (self.ws / r.WORKSPACE_PROFILE).write_text(profile_text(lane))
        card = dict(runner="codex", base_url="http://localhost", key_env=None, models=[model],
                    limit="tokens", total_tokens=10000, budget="team", data_class="publishable", trials={})
        path = self.ws / connect_ai.CARDS
        with patch.dict(os.environ, ORCHESTRATION_SHARED_QUOTA=str(self.ws / "private/quota.json")):
            connect_ai.register_budget(self.ws, card, None)
            path.write_text(json.dumps({"codex": card}))
            self.inputs = plan.load_inputs(self.ws, T)
            with self.subTest("trial"):
                self.assertFalse(self.run_plan(state(), unit("A", size="xs"))["feasible"])
            card["trials"][model] = dict(date="2026-12-26", passed=True, digest=connect_ai.digest(card))
            path.write_text(json.dumps({"codex": card}))
            self.inputs = plan.load_inputs(self.ws, T)
            a = unit("A", size="xs")
            self.assertTrue(self.run_plan(state(), a)["feasible"])
            for work in ((unit("A", restricted=True, size="xs"),), (unit("A"),),
                         (a, unit("B", size="xs"), unit("C", size="xs")), (dict(a, review="normal"),)):
                with self.subTest(work=work):
                    self.assertFalse(self.run_plan(state(), *work)["feasible"])
            reviewer = authorized_lane("claude-opus-5-6", "medium", "claude", roles=["review"])
            other = dict(card, models=[reviewer["model"]], runner="claude", trials={})
            other["trials"][reviewer["model"]] = dict(date="2026-12-26", passed=True, digest=connect_ai.digest(other))
            (self.ws / r.WORKSPACE_PROFILE).write_text(profile_text(lane, reviewer))
            path.write_text(json.dumps({"codex": card, "claude": other}))
            self.inputs = plan.load_inputs(self.ws, T)
            self.assertFalse(self.run_plan(state(), dict(a, review="independent"))["feasible"])
            connect_ai.set_budget(self.ws, "codex", card, "12000")
            self.assertTrue(self.run_plan(state(), dict(a, review="independent"))["feasible"])
            self.assertEqual(connect_ai.budgets(self.ws)[0]["spent"], 0)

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

    def test_below_tier_review_can_proceed_with_one_family(self):
        job = unit("B", restricted=True, lane="claude-sonnet-5-6:high")
        row = self.run_plan(state(), job)["units"][0]
        self.assertEqual((row["review"], row["status"]), ("recommended", "now"))
        self.assertIsNone(row["review_lane"])
        self.assertFalse(self.run_plan(state(), dict(job, review="independent"))["feasible"])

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

    def test_other_project_reservations_match_the_start(self):
        raw = state((56.25, 10, 10))
        self.path.write_text(json.dumps(raw))
        unit_path = self.ws / "units.json"
        unit_path.write_text(json.dumps(request(unit("A", lane=OPUS))))
        shared = self.ws / "shared" / "quota.json"
        with patch.dict(os.environ, ORCHESTRATION_SHARED_QUOTA=str(shared)):
            without = self.run_plan(raw, unit("A", lane=OPUS))["units"][0]["projected"]["claude"]["five_hour_pct"]
            enabled = subprocess.run([sys.executable, "-I", "-B", str(SCRIPTS / "shared_quota.py"), "enable"],
                                     text=True, capture_output=True)
            self.assertEqual(enabled.returncode, 0, enabled.stderr)
            other = self.ws / "other"
            other.mkdir()
            shared_quota.reserve(other, "claude", "active", 32, 0, T)
            before = shared.read_bytes()
            expected = r.resolve_from_paths(workspace=self.ws, now=T, candidate=OPUS, unit_size="m")
            self.assertEqual(expected["candidate"]["projected_five_hour_pct"], round(without + 32, 2))
            self.assertFalse(expected["decision"]["can_start"])
            report = json.loads(self.cli(unit_path, 3))
            self.assertFalse(report["feasible"])
            self.assertEqual(shared.read_bytes(), before)

    def test_future_measurements_do_not_change_the_plan(self):
        raw = state()
        self.path.write_text(json.dumps(raw))
        models = [OPUS, SOL]
        rows = [dict(model=model, effort=effort, metric="coding", cohort="test", unit="points",
                     date="2026-12-27", source="test", url="https://example.com", value=value)
                for (model, effort), value in zip((lane.split(":") for lane in models), (99, 98))]
        text = r.BUNDLED_MEASUREMENTS.read_text().split(r.WORKSPACE_DELIMITER)[0]
        (self.ws / r.WORKSPACE_MEASUREMENTS).write_text(
            text + r.WORKSPACE_DELIMITER + "\n<!-- observations:start -->\n```json\n" +
            json.dumps(dict(measurements=rows)) + "\n```\n<!-- observations:end -->\n")
        self.inputs = plan.load_inputs(self.ws, T)
        expected = r.resolve_from_paths(workspace=self.ws, now=T, candidate=OPUS, unit_size="m")
        actual = self.run_plan(raw, unit("A", lane=OPUS))["units"][0]
        self.assertEqual(actual["score"], expected["candidate"]["score"])
        self.assertNotEqual(actual["score"], 99)

    def test_overlapping_files_are_reported_in_serial_order(self):
        a = unit("A", lane=OPUS, files=["./src/", "readme.md"])
        b = unit("B", lane=OPUS, files=["src/main.py"], priority=3)
        c = unit("C", lane=OPUS, files=["src/main.py"], after=["B", "A"])
        d = unit("D", lane=OPUS, files=["src-other/main.py"])
        e = unit("E", lane=OPUS)
        report = self.run_plan(state(), a, b, c, d, e)
        self.assertEqual(report["file_conflicts"], [{"units": ["B", "A"], "path": "src/main.py"}])
        self.assertLess(report["order"].index("B"), report["order"].index("A"))
        self.assertEqual(report["units"][0]["serial_after"], ["B"])
        rendered = plan.markdown(report)
        self.assertIn("B and A overlap at src/main.py", rendered)
        self.assertEqual(rendered.count("File conflicts were not checked for E."), 1)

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
                        self.assertEqual(a["review"], "recommended")
                        if a["review_lane"]:
                            self.assertNotEqual(a["pool"], a["review_pool"])
                    count += 1
            self.assertGreaterEqual(count, minimum)
        self.assertLess(time.monotonic() - start, 20)


if __name__ == "__main__":
    unittest.main()
