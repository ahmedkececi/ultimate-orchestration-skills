"""Unit tests for target-scoped rejection classification (reject_tracker.py)."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "skills" / "update-orchestration-skills" / "scripts" / "reject_tracker.py"


def run_cli(workspace, *args):
    cmd = [sys.executable, "-I", "-B", str(SCRIPT), "--workspace", str(workspace), *args]
    return subprocess.run(cmd, capture_output=True, text=True)


class RejectTrackerTests(unittest.TestCase):
    def test_isolated_help_exits_0(self):
        res = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), "--help"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("record", res.stdout)

    def test_env_failures_never_count_and_warn_on_second_hit(self):
        with tempfile.TemporaryDirectory() as tmp:
            r1 = run_cli(
                tmp, "--format", "json", "record",
                "--target", "auth-flow", "--unit", "U-1", "--type", "env",
                "--reason", "Tool denied read", "--date", "2026-12-20",
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            d1 = json.loads(r1.stdout)
            self.assertEqual(d1["summary"]["counted_rejects"], 0)
            self.assertEqual(d1["summary"]["env_failures"], 1)
            self.assertEqual(d1["summary"]["status"], "open")

            r2 = run_cli(
                tmp, "--format", "json", "record",
                "--target", "auth-flow", "--unit", "U-2", "--type", "env",
                "--reason", "Worker timed out", "--date", "2026-12-20",
            )
            self.assertEqual(r2.returncode, 0, r2.stderr)
            d2 = json.loads(r2.stdout)
            self.assertEqual(d2["summary"]["counted_rejects"], 0)
            self.assertEqual(d2["summary"]["env_failures"], 2)
            self.assertEqual(d2["summary"]["status"], "open")
            self.assertTrue(any("fallback lane" in w for w in d2["warnings"]))

    def test_impl_allows_one_escalation_on_second_reject_then_parks_on_third(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1st impl reject with evidence
            r1 = run_cli(
                tmp, "--format", "json", "record",
                "--target", "billing-parser", "--unit", "U-1", "--type", "impl",
                "--reason", "Currency rounding failed", "--evidence", "pytest exit 1",
                "--date", "2026-12-20",
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertEqual(json.loads(r1.stdout)["summary"]["status"], "open")

            # 2nd impl reject with evidence -> opens ONE escalation, not parked yet
            r2 = run_cli(
                tmp, "--format", "json", "record",
                "--target", "billing-parser", "--unit", "U-2", "--type", "impl",
                "--reason", "Negative subtotal failed", "--evidence", "pytest test_neg exit 1",
                "--date", "2026-12-20",
            )
            self.assertEqual(r2.returncode, 0, r2.stderr)
            d2 = json.loads(r2.stdout)
            self.assertEqual(d2["summary"]["status"], "open")
            self.assertTrue(d2["summary"]["escalation_allowed"])
            self.assertTrue(d2["summary"]["escalation_used"])

            # 3rd impl reject -> automatically PARKED
            r3 = run_cli(
                tmp, "--format", "json", "record",
                "--target", "billing-parser", "--unit", "U-3", "--type", "impl",
                "--reason", "Still failing after escalation", "--evidence", "pytest exit 1",
                "--date", "2026-12-20",
            )
            self.assertEqual(r3.returncode, 0, r3.stderr)
            d3 = json.loads(r3.stdout)
            self.assertEqual(d3["summary"]["status"], "PARKED")
            self.assertTrue(d3["summary"]["locked"])

    def test_evidenceless_impl_reclassifies_as_scope_and_parks_on_second_reject(self):
        with tempfile.TemporaryDirectory() as tmp:
            r1 = run_cli(
                tmp, "--format", "json", "record",
                "--target", "pdf-extract", "--unit", "U-1", "--type", "scope",
                "--reason", "New edge-case class discovered", "--date", "2026-12-20",
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)

            # impl without --evidence -> conservatively reclassified as scope -> PARKED immediately
            r2 = run_cli(
                tmp, "--format", "json", "record",
                "--target", "pdf-extract", "--unit", "U-2", "--type", "impl",
                "--reason", "Reviewer felt uneasy", "--date", "2026-12-20",
            )
            self.assertEqual(r2.returncode, 0, r2.stderr)
            d2 = json.loads(r2.stdout)
            self.assertEqual(d2["entry"]["rejects"][-1]["type"], "scope")
            self.assertEqual(d2["summary"]["status"], "PARKED")
            self.assertFalse(d2["summary"]["escalation_allowed"])

    def test_lock_approve_reopen_and_symlink_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            lk = run_cli(
                tmp, "lock", "--target", "legacy-sync", "--status", "LOCKED",
                "--reason", "Frozen until v2", "--date", "2026-12-19",
            )
            self.assertEqual(lk.returncode, 0, lk.stderr)

            ap = run_cli(tmp, "approve", "--target", "legacy-sync", "--date", "2026-12-20")
            self.assertEqual(ap.returncode, 0, ap.stderr)

            ro = run_cli(tmp, "--format", "json", "reopen", "--target", "legacy-sync", "--date", "2026-12-20")
            self.assertEqual(ro.returncode, 0, ro.stderr)
            d = json.loads(ro.stdout)
            self.assertEqual(d["summary"]["status"], "open")
            self.assertEqual(d["entry"]["operator_approval"], "2026-12-20")

            # Symlinked registry file must be refused.
            target_file = Path(tmp) / "outside.json"
            target_file.write_text("{}", encoding="utf-8")
            reg_path = Path(tmp) / ".orchestration" / "target-rejects.json"
            reg_path.unlink()
            os.symlink(target_file, reg_path)
            bad = run_cli(tmp, "status")
            self.assertEqual(bad.returncode, 1)
            self.assertIn("symlink", bad.stderr.lower())


if __name__ == "__main__":
    unittest.main()
