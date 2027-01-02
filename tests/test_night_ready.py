"""Overnight startup, review feasibility and closing time."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_plan import OPUS, PROFILE, request, state
from test_session_audit import run_cli


MARKER = "<!-- orchestration-units:v1 -->"
END = "2026-12-27T07:00:00+02:00"


class NightReadyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name)
        self.orch = self.ws / ".orchestration"
        self.orch.mkdir()
        (self.orch / "project-profile.md").write_bytes(PROFILE.read_bytes())
        self.plan = self.ws / "night.md"
        self.history = self.orch / "closing-times.json"
        self.quota(10)

    def quota(self, claude, reset=None):
        pools = state((claude, 10, 10))
        if reset:
            pools["claude"]["five_hour_resets_at"] = reset
        for pool in pools.values():
            pool["observed_at"] = datetime.now(timezone.utc).isoformat()
        (self.orch / "provider-state.json").write_text(json.dumps(pools), encoding="utf-8")

    def write_plan(self, *units):
        self.plan.write_text(f"Target: parser\n{MARKER}\n```json\n{json.dumps(request(*units))}\n```\n",
                             encoding="utf-8")

    def audit(self, *args, code=0):
        result = run_cli(self.ws, "--autonomous", "--strict", "--dry-run", "--format", "json", *args)
        self.assertEqual(result.returncode, code, result.stderr)
        return json.loads(result.stdout)

    def test_free_public_lane_cannot_start_restricted_first_unit(self):
        self.quota(96)
        self.write_plan({"id": "private", "restricted": True})
        args = ("--autonomous-plan", self.plan.name)
        report = self.audit(*args, code=1)
        self.assertTrue(report["environment"]["ready"])
        self.assertFalse(report["first_unit"]["can_start"])
        self.assertIsNone(report["first_unit"]["lane"])
        self.assertIn("quota", report["first_unit"]["reason"])
        self.assertEqual(report["plan_complete"]["status"], "no")
        self.assertEqual(run_cli(self.ws, "--autonomous", "--dry-run", *args).returncode, 0)
        self.write_plan({"id": "private", "restricted": True}, {"id": "public", "restricted": False})
        self.assertEqual(self.audit(*args)["first_unit"]["id"], "public")

    def test_author_can_start_without_an_independent_reviewer(self):
        self.write_plan({"id": "billing", "restricted": True, "lane": OPUS, "review": "independent"})
        args = ("--autonomous-plan", self.plan.name)
        report = self.audit(*args)
        self.assertTrue(report["first_unit"]["can_start"])
        self.assertEqual(report["first_unit"]["lane"], OPUS)
        complete = report["plan_complete"]
        self.assertEqual(complete["status"], "no")
        self.assertEqual(complete["blocked"][0]["id"], "billing")
        self.assertIn("independent", complete["blocked"][0]["reason"])
        text = run_cli(self.ws, "--strict", "--autonomous", "--dry-run", *args).stdout
        self.assertIn("Environment: ready", text)
        self.assertIn(OPUS, text)
        self.assertIn("Plan complete: no", text)
        self.assertRegex(text, "Morning Queue.*billing.*independent")

    def test_no_lane_available_still_names_the_blocked_unit(self):
        path = self.orch / "provider-state.json"
        pools = json.loads(path.read_bytes())
        for pool in pools.values():
            pool["five_hour_pct"] = 96
        path.write_text(json.dumps(pools), encoding="utf-8")
        self.write_plan({"id": "blocked", "restricted": False})
        report = self.audit("--autonomous-plan", self.plan.name, code=1)
        self.assertFalse(report["environment"]["ready"])
        self.assertIn("No authorized lane", report["environment"]["reason"])
        self.assertFalse(report["first_unit"]["can_start"])
        self.assertEqual(report["plan_complete"]["status"], "no")
        self.assertEqual(report["plan_complete"]["blocked"][0]["id"], "blocked")

    def test_plan_accounts_for_shared_quota_and_optional_work(self):
        self.quota(70)
        units = [dict(id=name, restricted=True, lane=OPUS) for name in "ABC"]
        self.write_plan(*units)
        report = self.audit("--autonomous-plan", self.plan.name)
        self.assertTrue(report["first_unit"]["can_start"])
        self.assertEqual(report["plan_complete"]["status"], "no")
        self.assertEqual([u["id"] for u in report["plan_complete"]["blocked"]], ["C"])
        units[-1]["required"] = False
        self.write_plan(*units)
        self.assertEqual(self.audit("--autonomous-plan", self.plan.name)["plan_complete"]["status"], "yes")

    def test_reset_before_closing_waits_instead_of_joining_morning_queue(self):
        reset = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(hours=1)
        stamp = reset.strftime("%Y-%m-%dT%H:%M:%SZ")
        self.quota(70, stamp)
        self.write_plan(*(dict(id=name, restricted=True, lane=OPUS) for name in "ABC"))
        args = ("--autonomous-plan", self.plan.name, "--end-time", (reset + timedelta(hours=8)).isoformat())
        report = self.audit(*args)
        complete = report["plan_complete"]
        self.assertEqual(complete["status"], "unknown")
        self.assertEqual(complete["blocked"], [])
        self.assertEqual([(u["id"], u["reset_at"]) for u in complete["waiting"]], [("C", stamp)])
        self.assertFalse(any("Morning Queue" in w for w in report["context_budget"]["warnings"]))
        text = run_cli(self.ws, "--autonomous", "--strict", "--dry-run", *args).stdout
        self.assertIn(f"C: Wait until {stamp}", text)
        self.assertNotIn("Morning Queue: C", text)

    def test_waiting_dependencies_and_measured_cutoff(self):
        reset = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(hours=1)
        self.quota(96, reset.isoformat())
        self.write_plan(dict(id="A", restricted=True, lane=OPUS),
                        dict(id="C", restricted=False, after=["B"]),
                        dict(id="B", restricted=False, after=["A"]))
        args = ("--autonomous-plan", self.plan.name, "--end-time", (reset + timedelta(minutes=30)).isoformat())
        report = self.audit(*args, code=1)
        self.assertFalse(report["first_unit"]["can_start"])
        self.assertEqual(report["plan_complete"]["blocked"], [])
        self.assertCountEqual([u["id"] for u in report["plan_complete"]["waiting"]], "ABC")
        for minutes in (20, 25):
            with self.subTest(minutes=minutes):
                self.history.write_text(json.dumps({"version": 1, "minutes": [minutes] * 5}), encoding="utf-8")
                report = self.audit(*args, code=1)
                complete = report["plan_complete"]
                self.assertEqual(complete["status"], "no")
                self.assertCountEqual([u["id"] for u in complete["blocked"]], "ABC")
                self.assertEqual(complete["waiting"], [])
                self.assertTrue(any("Morning Queue: A" in w and "closing" in w
                                    for w in report["context_budget"]["warnings"]))

    def test_wait_does_not_hide_an_impossible_review(self):
        self.quota(70, (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
        units = [dict(id=name, restricted=True, lane=OPUS) for name in "ABC"]
        self.write_plan(*units, dict(id="review", restricted=True, review="independent"),
                        dict(id="join", restricted=False, after=["C", "review"]))
        complete = self.audit("--autonomous-plan", self.plan.name)["plan_complete"]
        self.assertEqual(complete["status"], "no")
        self.assertEqual([u["id"] for u in complete["blocked"]], ["review", "join"])
        self.assertEqual([u["id"] for u in complete["waiting"]], ["C"])

    def test_missing_reviewer_blocks_only_a_required_review(self):
        unit = {"id": "fallback", "restricted": True, "lane": "claude-sonnet-5-6:high"}
        self.write_plan(unit)
        # For work below the tier a review is only recommended.
        self.assertEqual(self.audit("--autonomous-plan", self.plan.name)["plan_complete"]["status"], "yes")
        self.write_plan(dict(unit, review="independent"))
        report = self.audit("--autonomous-plan", self.plan.name)
        self.assertTrue(report["first_unit"]["can_start"])
        self.assertIn("independent", report["plan_complete"]["blocked"][0]["reason"])
        self.assertTrue(any("Morning Queue" in item and "fallback" in item
                            for item in report["context_budget"]["warnings"]))

    def test_first_unit_starts_with_prerequisite(self):
        self.write_plan({"id": "audit", "restricted": False, "after": ["build"]},
                        {"id": "build", "restricted": False})
        report = self.audit("--autonomous-plan", self.plan.name)
        self.assertEqual("build", report["first_unit"]["id"])
        self.assertTrue(report["first_unit"]["can_start"])
        self.assertEqual(report["plan_complete"]["status"], "yes")

    def test_invalid_unit_block_fails_even_in_validation_only_mode(self):
        for block in ("{}", '```json\n{"version":1,"units":[{"id":"a"}]}\n```',
                      '```json\n{"version":1,"version":1,"units":[{"id":"a","restricted":false}]}\n```',
                      f"{MARKER}\n```json\n{{}}\n```"):
            with self.subTest(block=block):
                self.plan.write_text(f"Target: none\n{MARKER}\n{block}\n", encoding="utf-8")
                result = run_cli(self.ws, "--autonomous-plan", self.plan.name, "--format", "json")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertFalse(json.loads(result.stdout)["valid"])

    def test_fenced_example_is_not_a_unit_list(self):
        self.plan.write_text(f"Target: none\n~~~~\n{MARKER}\n```json\n{{}}\n```\n~~~~\n", encoding="utf-8")
        report = self.audit("--autonomous-plan", self.plan.name)
        self.assertIsNone(report["first_unit"]["can_start"])
        self.assertEqual(report["plan_complete"]["status"], "unknown")
        self.assertEqual(report["plan_complete"]["reason"], "the plan lists no units")

    def test_closing_is_advisory_and_uses_nearest_rank(self):
        for values, reserve, latest in (([], 20, "04:40"), ([45] * 4, 20, "04:40"),
                                        ([3] * 5, 20, "04:40"), ([2, 4, 6, 8, 24], 34, "04:26"),
                                        ([60, 25] + [4] * 8, 35, "04:25")):
            with self.subTest(values=values):
                if values:
                    self.history.write_text(json.dumps({"version": 1, "minutes": values}), encoding="utf-8")
                closing = self.audit("--end-time", END)["closing"]
                self.assertEqual(closing["reserve_minutes"], reserve)
                self.assertEqual(closing["assumed"], len(values) < 5)
                self.assertEqual(closing["latest_start"], f"2026-12-27T{latest}:00Z")

    def test_record_closing_keeps_last_twenty_and_respects_dry_run(self):
        self.history.write_text(json.dumps({"version": 1, "minutes": list(range(1, 21))}), encoding="utf-8")
        before = self.history.read_bytes()
        preview = run_cli(self.ws, "--record-closing", "22", "--dry-run")
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertEqual(self.history.read_bytes(), before)
        result = run_cli(self.ws, "--record-closing", "21.5")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(self.history.read_bytes()), {"version": 1, "minutes": list(range(2, 21)) + [21.5]})
        self.assertFalse((self.orch / "session-stamp.json").exists())

    def test_bad_history_is_advisory_and_never_overwritten(self):
        self.history.write_text('{"version":1,"minutes":[true]}', encoding="utf-8")
        before = self.history.read_bytes()
        text = run_cli(self.ws, "--strict", "--autonomous", "--dry-run", "--end-time", END)
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn("04:40:00Z", text.stdout)
        self.assertIn("assumption", text.stdout)
        self.assertIn("closing-times.json", text.stdout)
        self.assertNotEqual(run_cli(self.ws, "--record-closing", "5").returncode, 0)
        self.assertEqual(self.history.read_bytes(), before)

    def test_record_closing_rejects_bad_minutes_and_creates_history(self):
        for value in ("nan", "inf", "-1"):
            self.assertNotEqual(run_cli(self.ws, "--record-closing", value).returncode, 0)
        self.assertFalse(self.history.exists())
        self.assertEqual(run_cli(self.ws, "--record-closing", "14").returncode, 0)
        self.assertEqual(json.loads(self.history.read_bytes()), {"version": 1, "minutes": [14]})
