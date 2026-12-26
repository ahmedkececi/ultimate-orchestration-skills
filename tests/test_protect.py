"""Tests for /protect and for leaving low effort out of benchmark imports."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

from test_resolve_lanes import authorized_lane, profile_text, resolve_lanes
from test_updater import run_script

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
        return run_script("protect.py", "--workspace", str(self.ws), *args)

    def write(self, value):
        (self.ws / ".orchestration/protected-pools.json").write_text(json.dumps(value), encoding="utf-8")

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
        self.usage(claude=10, codex=75, gemini=10)
        self.assertEqual(sum("/protect chatgpt" in warning for warning in self.resolve()["warnings"]), 1)
        self.write({"codex": None})
        self.assertFalse(any("/protect" in warning for warning in self.resolve()["warnings"]))

    def test_command(self):
        self.assertIn("No pool", self.protect("status").stdout)
        self.assertIn("Protected: codex", self.protect("on", "chatgpt").stdout)
        self.assertIn("until 20", self.protect("on", "claude", "--hours", "5").stdout)
        self.assertNotIn("codex", self.protect("off", "chatgpt").stdout)
        self.assertIn("No pool", self.protect("off").stdout)
        for args in (("on",), ("on", "a b"), ("on", "claude", "--hours", "0"), ("off", "--hours", "2")):
            self.assertNotEqual(self.protect(*args).returncode, 0, args)

    def test_a_damaged_file_is_reported(self):
        for value in ([], {"claude": "soon"}, {"claude": 5}, {"claude": "2026-12-20T10:00:00"}):
            self.write(value)
            with self.assertRaisesRegex(ValueError, "protected-pools"):
                self.resolve()


class LowEffortTests(unittest.TestCase):
    setUp = ProtectTests.setUp
    usage = ProtectTests.usage

    def rows(self):
        return {"measurements": [
            {"model": model, "effort": effort, "metric": "coding", "cohort": "c1", "unit": "points", "source": "s",
             "date": "2026-12-20", "value": 50, "url": "https://example.com/a"}
            for model in ("claude-opus-5-6", "gemini-4-neon") for effort in ("low", "medium")]}

    def test_low_effort_is_left_out_unless_the_profile_uses_it(self):
        source = self.ws / "rows.json"
        source.write_text(json.dumps(self.rows()), encoding="utf-8")
        output = self.ws / ".orchestration/model-measurements.md"
        lane = authorized_lane("gemini-4-neon", "low", "gemini")
        for lanes, kept in (((*LANES, lane), {("gemini-4-neon", "low")}), (LANES, set())):
            (self.ws / ".orchestration/project-profile.md").write_text(profile_text(*lanes), encoding="utf-8")
            done = run_script("refresh.py", "--workspace", str(self.ws), "--input", str(source))
            self.assertEqual(done.returncode, 0, done.stderr)
            found = {(row["model"], row["effort"]) for row in
                     resolve_lanes.parse_workspace_observations(output.read_text(encoding="utf-8"))}
            self.assertEqual({row for row in found if row[1] == "low"}, kept)
            self.assertIn(("claude-opus-5-6", "medium"), found)


if __name__ == "__main__":
    unittest.main()
