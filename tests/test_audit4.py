"""Phase four session provenance, tracked local state, and startup readiness checks."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import _test_env  # noqa: F401

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_resolve_lanes import authorized_lane, profile_text, resolve_lanes
from test_records_commit_guard import _git, run_guard
from test_session_audit import VALID_LANES_BLOCK, run_cli

import manager_lock
import session_audit


START = resolve_lanes.parse_iso_utc("2026-12-20T12:00:00Z")


class AuditStartupTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workspace = Path(directory.name)
        self.orch = self.workspace / ".orchestration"
        self.orch.mkdir()
        (self.orch / "project-profile.md").write_text("# Profile\n" + VALID_LANES_BLOCK, encoding="utf-8")
        self.state_path = self.orch / "provider-state.json"
        self.stamp_path = self.orch / "session-stamp.json"
        self.checkpoint = self.orch / "orchestration-checkpoint.md"

    def git(self, *args):
        return _git(self.workspace, *args)

    def cli(self, *args):
        return run_cli(self.workspace, "--no-update-check", *args)

    def audit(self, now):
        return session_audit.run_audit(self.workspace, now=now, check_update=False)

    def test_reaudit_keeps_guard_boundary_until_a_different_manager_claim(self):
        self.git("init", "-q")
        (self.workspace / "app.py").write_text("value = 1\n", encoding="utf-8")
        self.git("add", "app.py")
        self.git("commit", "-qm", "Initial product")
        first_code, first_claim = manager_lock.claim_lock(self.workspace, who="Sol", now=START)
        self.assertEqual(first_code, 0)
        self.audit(START)
        initial = json.loads(self.stamp_path.read_bytes())
        self.assertNotIn(first_claim["token"], self.stamp_path.read_text(encoding="utf-8"))

        self.checkpoint.write_text("# First handoff\n", encoding="utf-8")
        self.git("add", str(self.checkpoint))
        self.assertEqual(run_guard(self.workspace).returncode, 0)
        self.git("commit", "-qm", "First handoff")
        self.checkpoint.write_text("# Second handoff\n", encoding="utf-8")
        self.git("add", str(self.checkpoint))
        blocked = run_guard(self.workspace)
        self.assertEqual(blocked.returncode, 1)
        self.assertIn("BLOCKED:", blocked.stderr)

        rerun = START + timedelta(minutes=1)
        self.assertEqual(manager_lock.heartbeat_lock(self.workspace, token=first_claim["token"], now=rerun)[0], 0)
        self.audit(rerun)
        unchanged_boundary = json.loads(self.stamp_path.read_bytes())
        self.assertEqual(unchanged_boundary["head"], initial["head"])
        self.assertEqual(unchanged_boundary["stamped_at"], initial["stamped_at"])
        self.assertEqual(unchanged_boundary["last_checked_at"], resolve_lanes.format_iso_utc(rerun))
        self.assertEqual(run_guard(self.workspace).returncode, 1)

        self.assertEqual(manager_lock.release_lock(self.workspace, token=first_claim["token"], now=rerun)[0], 0)
        self.audit(rerun)
        self.assertEqual(json.loads(self.stamp_path.read_bytes())["head"], initial["head"])
        second_code, second_claim = manager_lock.claim_lock(self.workspace, who="Sol", now=rerun)
        self.assertEqual(second_code, 0)
        self.assertNotEqual(first_claim["token"], second_claim["token"])
        self.assertEqual(run_guard(self.workspace).returncode, 1)
        self.audit(rerun)

        next_stamp = json.loads(self.stamp_path.read_bytes())
        self.assertEqual(next_stamp["head"], self.git("rev-parse", "HEAD").stdout.strip())
        self.assertEqual(next_stamp["stamped_at"], resolve_lanes.format_iso_utc(rerun))
        self.assertEqual(run_guard(self.workspace).returncode, 0)

    def test_index_reports_state_and_backup_but_not_checkpoint(self):
        self.git("init", "-q")
        self.state_path.write_text("{}\n", encoding="utf-8")
        backup = self.orch / "pending-backups" / "nested" / "provider-state-example.json"
        backup.parent.mkdir(parents=True)
        backup.write_text("{}\n", encoding="utf-8")
        self.checkpoint.write_text("# Shareable handoff\n", encoding="utf-8")
        self.git("add", "-f", str(self.state_path), str(backup), str(self.checkpoint))
        report = self.cli("--no-stamp", "--format", "json")
        self.assertEqual(report.returncode, 0, report.stderr)
        tracked = json.loads(report.stdout)["git"]["tracked_local_files"]
        self.assertEqual(tracked, [
            ".orchestration/pending-backups/nested/provider-state-example.json",
            ".orchestration/provider-state.json",
        ])

    def test_guide_ignore_examples_cover_local_state_without_hiding_checkpoint(self):
        self.git("init", "-q")
        root = Path(__file__).resolve().parents[1]
        guide = (root / "examples/workspace-and-faq.md").read_text(encoding="utf-8")
        for filename, section in zip(("English", "Türkçe"), guide.split("## Türkçe\n", 1)):
            examples = section.split("```gitignore\n")[1:]
            self.assertEqual(len(examples), 1, f"Expected one gitignore example in {filename}")
            patterns = examples[0].split("```", 1)[0]
            (self.workspace / ".gitignore").write_text(patterns, encoding="utf-8")
            for path in (".orchestration/provider-state.json",
                         ".orchestration/pending-backups/nested/provider-state-example.json"):
                with self.subTest(file=filename, path=path):
                    self.git("check-ignore", "--no-index", path)
            not_ignored = subprocess.run(
                ["git", "check-ignore", "--no-index", ".orchestration/orchestration-checkpoint.md"],
                cwd=self.workspace, capture_output=True, text=True,
            )
            self.assertEqual(not_ignored.returncode, 1, not_ignored.stderr)

    def test_combined_autonomous_plan_and_audit_report_all_gates(self):
        self.state_path.write_text(json.dumps({"codex": {
            "status": "up", "five_hour_pct": 10, "weekly_pct": 20,
            "observed_at": datetime.now(timezone.utc).isoformat(),
        }}), encoding="utf-8")
        plan = self.orch / "autonomous-example.md"
        options = ("--autonomous", "--autonomous-plan", str(plan), "--no-stamp", "--format", "json")
        plan.write_text("# Plan\nTarget: none\n", encoding="utf-8")
        valid = self.cli(*options)
        self.assertEqual(valid.returncode, 0, valid.stderr)
        report = json.loads(valid.stdout)
        self.assertTrue({"lock", "quota", "health", "plan", "readiness"} <= report.keys())
        self.assertTrue(report["plan"]["valid"])
        self.assertTrue(report["plan"]["read_only"])
        self.assertEqual(report["readiness"]["status"], "ready")

        plan.write_text("# Plan\nTarget: one\nTarget: two\n", encoding="utf-8")
        invalid = self.cli(*options)
        self.assertEqual(invalid.returncode, 1, invalid.stderr)
        invalid_report = json.loads(invalid.stdout)
        self.assertFalse(invalid_report["plan"]["valid"])
        self.assertIn("health", invalid_report)

        plan.write_text("# Plan\nTarget: none\n", encoding="utf-8")
        self.state_path.write_text("{", encoding="utf-8")
        unsafe = self.cli(*options)
        self.assertEqual(unsafe.returncode, 1, unsafe.stderr)
        unsafe_report = json.loads(unsafe.stdout)
        self.assertTrue(unsafe_report["plan"]["valid"])
        self.assertEqual(unsafe_report["readiness"]["status"], "invalid")

    def test_readiness_requires_one_complete_pool_and_reports_missing_windows(self):
        (self.orch / "project-profile.md").write_text(profile_text(
            authorized_lane("gpt-6.2-sol", "high", "codex"), authorized_lane("gemini-4-hydrogen", "high", "gemini"),
        ), encoding="utf-8")
        for state, expected in (
            ({"codex": {}}, 1),
            ({"codex": {"five_hour_pct": 0}}, 1),
            ({"codex": {}, "gemini": {"supported_windows": ["five_hour"], "five_hour_pct": 0,
                                      "observed_at": datetime.now(timezone.utc).isoformat()}}, 0),
        ):
            with self.subTest(state=state):
                self.state_path.write_text(json.dumps(state), encoding="utf-8")
                result = self.cli("--autonomous", "--strict", "--dry-run", "--format", "json")
                self.assertEqual(result.returncode, expected, result.stderr)
                data = json.loads(result.stdout)
                self.assertEqual(data["readiness"]["status"], "setup_required" if expected else "ready")
                self.assertIn("weekly", data["quota"]["measurements"]["codex"]["missing"])

    def test_bad_counter_timestamps_fail_autonomous_readiness(self):
        for field in ("observed_at", "weekly_source_time", "five_hour_resets_at"):
            with self.subTest(field=field):
                entry = {"five_hour_pct": 10, "weekly_pct": 20, "observed_at": START.isoformat()}
                entry[field] = "invalid"
                self.state_path.write_text(json.dumps({"codex": entry}), encoding="utf-8")
                result = self.cli("--autonomous", "--strict", "--dry-run", "--format", "json")
                self.assertEqual(result.returncode, 1)
                readiness = json.loads(result.stdout)["readiness"]
                self.assertEqual(readiness["status"], "invalid")
                self.assertIn(field, readiness["reason"])

    def test_readiness_distinguishes_corruption_and_first_setup(self):
        flags = ("--require-ready", "--no-stamp", "--format", "json")
        for raw, expected in ((None, "setup_required"), ("{}", "setup_required"), ("{", "invalid"),
                              ('{"codex": "malformed"}', "invalid")):
            with self.subTest(raw=raw):
                if raw is not None:
                    self.state_path.write_text(raw, encoding="utf-8")
                result = self.cli(*flags)
                self.assertEqual(result.returncode, 1, result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(report["readiness"]["status"], expected)
                self.assertEqual(bool(report["quota"].get("error")), expected == "invalid")

        self.state_path.write_text("{", encoding="utf-8")
        manual_audit = self.cli("--strict", "--no-stamp")
        self.assertEqual(manual_audit.returncode, 0, manual_audit.stderr)
        self.assertIn("Quota state error", manual_audit.stdout)
        self.assertNotIn("missing or empty", manual_audit.stdout)
