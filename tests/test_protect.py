"""Tests for pool limits, shared lanes, local outcomes, derived profiles and low effort."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest

import _test_env  # noqa: F401

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_resolve_lanes import authorized_lane, profile_text, resolve_lanes
from test_updater import run_script

import profiles  # noqa: E402  (test_updater adds the scripts folder)

NOW = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
ROLES = ("coding", "review")
LANES = (
    authorized_lane("gpt-6.2-sol", "high", "codex", roles=ROLES),
    authorized_lane("claude-opus-5-6", "medium", "claude", roles=ROLES, restricted_data=True),
    authorized_lane("gemini-4-neon", "high", "gemini", roles=ROLES),
)


class ProtectTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = Path(folder.name).resolve()
        (self.ws / ".orchestration").mkdir()
        (self.ws / ".orchestration/project-profile.md").write_text(profile_text(*LANES), encoding="utf-8")
        self.usage(claude=10, codex=10, gemini=10)

    def usage(self, **pools):
        state = {pool: {"status": "up", "five_hour_pct": pct, "weekly_pct": 10, "observed_at": NOW.isoformat()}
                 for pool, pct in pools.items()}
        (self.ws / ".orchestration/provider-state.json").write_text(json.dumps(state), encoding="utf-8")

    def protect(self, *args):
        return run_script("pool_limits.py", "--workspace", str(self.ws), *args)

    def write(self, value, mode="protect"):
        if isinstance(value, dict):
            value = {pool: {"mode": mode, "until": until} for pool, until in value.items()}
        (self.ws / ".orchestration/pool-limits.json").write_text(json.dumps(value), encoding="utf-8")

    def resolve(self, role="coding", **options):
        return resolve_lanes.resolve_from_paths(workspace=self.ws, role=role, now=NOW, **options)

    def test_a_protected_pool_is_used_last(self):
        first = self.resolve()["recommended"]
        self.write({first["pool"]: None})
        report = self.resolve(candidate=f"{first['model']}:{first['effort']}")
        self.assertNotEqual(report["recommended"]["pool"], first["pool"])
        self.assertTrue(report["dispatch_ok"])
        self.assertFalse(report["candidate"]["dispatch_ok"])
        self.assertEqual(report["ranked"][-1]["pool"], first["pool"])

    def test_it_still_takes_work_that_no_other_lane_can(self):
        self.write({"claude": None})
        self.assertEqual(self.resolve(restricted_data=True)["recommended"]["pool"], "claude")
        self.assertTrue(self.resolve(restricted_data=True)["dispatch_ok"])
        self.usage(claude=10, codex=92, gemini=92)
        report = self.resolve(candidate="claude-opus-5-6:medium")
        self.assertTrue(report["candidate"]["dispatch_ok"], report["candidate"]["reasons"])

    def test_a_same_family_reviewer_does_not_replace_a_protected_one(self):
        self.write({"claude": None, "gemini": None})
        report = self.resolve("review", author_family="openai")
        self.assertTrue(report["recommended"]["cross_family"])
        self.assertTrue(report["dispatch_ok"])

    def test_protection_ends_at_its_time(self):
        for hours, active in ((1, ["claude"]), (-1, [])):
            self.write({"claude": (NOW + timedelta(hours=hours)).isoformat()})
            self.assertEqual(self.resolve()["protected_pools"], active)

    def test_a_busy_pool_is_suggested_once_and_not_when_protected(self):
        self.usage(claude=10, codex=82, gemini=10)
        self.assertEqual(sum("/qb-protect chatgpt" in warning for warning in self.resolve()["suggestions"]), 1)
        self.write({"codex": None})
        self.assertFalse(any("/qb-protect" in warning for warning in self.resolve()["suggestions"]))

    def test_a_closed_pool_gets_no_work_at_all(self):
        self.write({"claude": None}, "close")
        report = self.resolve(candidate="claude-opus-5-6:medium")
        self.assertFalse(report["candidate"]["dispatch_ok"])
        self.assertNotIn("claude", {row["pool"] for row in report["ranked"]})
        self.assertIsNone(self.resolve(restricted_data=True)["recommended"])

    def test_close_is_suggested_at_ninety(self):
        self.usage(claude=10, codex=91, gemini=10)
        self.assertTrue(any("`/qb-close chatgpt`" in warning for warning in self.resolve()["suggestions"]))

    def test_command(self):
        self.assertIn("No pool", self.protect("status").stdout)
        self.assertIn("Protected: chatgpt", self.protect("protect", "chatgpt").stdout)
        self.assertIn("until 20", self.protect("close", "claude", "--hours", "5").stdout)
        self.assertIn("Closed: claude", self.protect("unprotect").stdout)
        self.assertIn("No pool", self.protect("open", "claude").stdout)
        for args in (("protect",), ("close", "a b"), ("close", "claude", "--hours", "0"), ("open", "--hours", "2")):
            self.assertNotEqual(self.protect(*args).returncode, 0, args)

    def test_a_damaged_file_is_reported(self):
        for value in ([], {"claude": "soon"}, {"claude": 5}, {"claude": "2026-12-20T10:00:00"}):
            self.write(value)
            with self.assertRaisesRegex(ValueError, "pool-limits"):
                self.resolve()


class LowEffortTests(unittest.TestCase):
    setUp = ProtectTests.setUp
    usage = ProtectTests.usage

    def rows(self):
        return {"measurements": [
            {"model": model, "effort": effort, "metric": "coding", "cohort": "c1", "unit": "points", "source": "s",
             "date": "2026-12-20", "value": 50, "url": "https://example.com/a"}
            for model in ("claude-opus-5-6", "gemini-4-neon") for effort in ("low", "medium")]}

    def test_low_effort_is_left_out(self):
        source = self.ws / "rows.json"
        source.write_text(json.dumps(self.rows()), encoding="utf-8")
        done = run_script("refresh.py", "--workspace", str(self.ws), "--input", str(source))
        self.assertEqual(done.returncode, 0, done.stderr)
        text = (self.ws / ".orchestration/model-measurements.md").read_text(encoding="utf-8")
        self.assertEqual({row["effort"] for row in resolve_lanes.parse_workspace_observations(text)}, {"medium"})


class SharedLaneTests(unittest.TestCase):
    def lanes(self, **spec):
        text = "<!-- orchestration-lanes:v1 -->\n```json\n" + json.dumps({"extends": "default", **spec}) + "\n```\n"
        return list(resolve_lanes.parse_authorized_lanes(text).values())

    def test_only_authorized_pools_come_from_the_shared_list(self):
        lanes = self.lanes(pools=["claude", "chatgpt"], restricted_data_pools=["claude"], runners={"claude": "x"})
        self.assertEqual({lane["pool"] for lane in lanes}, {"claude", "codex"})
        self.assertTrue(all(lane["restricted_data"] == (lane["pool"] == "claude") for lane in lanes))
        self.assertEqual({lane["runner"] for lane in lanes if lane["pool"] == "claude"}, {"x"})
        self.assertFalse(any(lane["effort"] == "low" for lane in lanes))

    def test_remove_and_add(self):
        added = authorized_lane("gemini-4-neon", "high", "gemini", roles=("review",))
        lanes = self.lanes(pools=["gemini"], remove=["gemini-4-hydrogen", "gemini-4-neon:medium"], add=[added])
        self.assertEqual([(lane["model"], lane["effort"], lane["roles"]) for lane in lanes],
                         [("gemini-4-neon", "high", ["review"])])

    def test_bad_objects_are_refused(self):
        for spec in ({}, {"pools": "claude"}, {"pools": ["claude"], "extra": 1}, {"pools": ["claude"], "remove": [1]},
                     {"pools": ["claude"], "restricted_data_pools": ["codex"]}, {"pools": ["claude"], "runners": []}):
            with self.assertRaises(ValueError, msg=spec):
                self.lanes(**spec)


class EvidenceTests(ProtectTests):
    def outcomes(self, lane, passed, failed):
        rows = [{"unit": f"{lane[0]}-{n}", "role": "coding", "model": lane[0], "effort": lane[1],
                 "result": "pass" if n < passed else "fail", "date": "2026-12-19"} for n in range(passed + failed)]
        (self.ws / ".orchestration/lane-outcomes.json").write_text(json.dumps(rows), encoding="utf-8")

    def test_a_lane_that_keeps_failing_here_goes_last(self):
        top = self.resolve()["recommended"]
        lane = (top["model"], top["effort"])
        self.outcomes(lane, 1, 5)
        self.assertEqual(self.resolve()["recommended"]["model"], top["model"], "six units are too few")
        self.outcomes(lane, 2, 10)
        report = self.resolve()
        self.assertNotEqual(report["recommended"]["model"], top["model"])
        self.assertIn("local-weak 2/12", report["ranked"][-1]["flags"])
        self.outcomes(lane, 20, 0)
        self.assertIn("local-proven 20/20", self.resolve()["recommended"]["flags"])
        self.assertEqual(self.resolve()["evidence"]["grade"], "fair")

    def test_a_unit_is_recorded_once(self):
        args = ("--workspace", str(self.ws), "record", "--unit", "u1", "--role", "coding", "--model", "m", "--effort", "high")
        self.assertEqual(run_script("outcomes.py", *args, "--result", "fail").returncode, 0)
        self.assertNotEqual(run_script("outcomes.py", *args, "--result", "pass").returncode, 0)

    def test_profiles_come_from_complete_raw_results(self):
        def row(model, metric, value):
            return {"model": model, "effort": "high", "metric": metric, "cohort": "c", "unit": "percent", "source": "aa",
                    "date": "2026-12-20", "value": value, "url": "https://example.com/a"}
        tests = ("frontiercode-aa-2.0", "terminal-bench-4.1", "automationbench-aa-v1.5")
        rows = [row(model, test, value) for model, value in (("a", 80), ("b", 40), ("c", 20)) for test in tests]
        derived = {item["model"]: item["value"] for item in profiles.derive(rows + [row("d", tests[0], 80)])}
        self.assertEqual(derived, {"a": 121.0, "b": 60.5, "c": 30.2})  # Against the fixed references of the edition.
        self.assertEqual(profiles.derive(rows[:6]), [])


if __name__ == "__main__":
    unittest.main()
