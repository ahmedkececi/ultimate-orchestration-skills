"""Unit tests for target-scoped rejection classification (reject_tracker.py)."""

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "update-orchestration-skills" / "scripts"
SCRIPT = SCRIPTS_DIR / "reject_tracker.py"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import reject_tracker  # noqa: E402


def run_cli(workspace, *args):
    cmd = [sys.executable, "-I", "-B", str(SCRIPT), "--workspace", str(workspace), *args]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")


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

    def test_reopen_cycle_resets_active_count_preserves_history_and_requires_two_new_rejects(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Two scope rejections -> PARKED
            run_cli(
                tmp, "record", "--target", "ocr-pipe", "--unit", "U-1",
                "--type", "scope", "--reason", "First mismatch", "--date", "2026-12-18",
            )
            r2 = run_cli(
                tmp, "--format", "json", "record", "--target", "ocr-pipe", "--unit", "U-2",
                "--type", "scope", "--reason", "Second mismatch", "--date", "2026-12-19",
            )
            self.assertEqual(json.loads(r2.stdout)["summary"]["status"], "PARKED")

            # Approve + reopen
            ap = run_cli(tmp, "approve", "--target", "ocr-pipe", "--date", "2026-12-20")
            self.assertEqual(ap.returncode, 0, ap.stderr)
            ro = run_cli(tmp, "--format", "json", "reopen", "--target", "ocr-pipe", "--date", "2026-12-20")
            self.assertEqual(ro.returncode, 0, ro.stderr)
            ro_data = json.loads(ro.stdout)

            ev = reject_tracker.evaluate_entry(ro_data["entry"])
            self.assertFalse(ev["park_required"])
            self.assertEqual(ev["counted_rejects"], 0)
            self.assertEqual(ev["total_rejects"], 2)
            self.assertEqual(len(ro_data["entry"]["rejects"]), 2)
            self.assertEqual(ev["status"], "open")

            # 1st new counted rejection in the new cycle must NOT park immediately
            n1 = run_cli(
                tmp, "--format", "json", "record", "--target", "ocr-pipe", "--unit", "U-3",
                "--type", "scope", "--reason", "New cycle first", "--date", "2026-12-20",
            )
            self.assertEqual(n1.returncode, 0, n1.stderr)
            n1_data = json.loads(n1.stdout)
            self.assertEqual(n1_data["summary"]["counted_rejects"], 1)
            self.assertEqual(n1_data["summary"]["total_rejects"], 3)
            self.assertEqual(n1_data["summary"]["status"], "open")
            self.assertFalse(n1_data["summary"]["park_required"])

            # 2nd new counted rejection in the new cycle parks again
            n2 = run_cli(
                tmp, "--format", "json", "record", "--target", "ocr-pipe", "--unit", "U-4",
                "--type", "scope", "--reason", "New cycle second", "--date", "2026-12-20",
            )
            self.assertEqual(n2.returncode, 0, n2.stderr)
            n2_data = json.loads(n2.stdout)
            self.assertEqual(n2_data["summary"]["counted_rejects"], 2)
            self.assertEqual(n2_data["summary"]["total_rejects"], 4)
            self.assertEqual(n2_data["summary"]["status"], "PARKED")
            self.assertTrue(n2_data["summary"]["park_required"])

    def test_env_failure_after_approve_preserves_operator_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_cli(tmp, "lock", "--target", "db-sync", "--status", "PARKED", "--date", "2026-12-19")
            run_cli(tmp, "approve", "--target", "db-sync", "--date", "2026-12-20")

            r_env = run_cli(
                tmp, "--format", "json", "record", "--target", "db-sync", "--unit", "U-9",
                "--type", "env", "--reason", "Quota timeout", "--date", "2026-12-20",
            )
            self.assertEqual(r_env.returncode, 0, r_env.stderr)
            data = json.loads(r_env.stdout)
            self.assertEqual(data["entry"]["operator_approval"], "2026-12-20")

    def test_recording_on_already_parked_or_locked_target_emits_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            for status in ("PARKED", "LOCKED"):
                target = f"t-{status.lower()}"
                with self.subTest(status=status):
                    run_cli(tmp, "lock", "--target", target, "--status", status, "--date", "2026-12-19")
                    rec = run_cli(
                        tmp, "--format", "json", "record", "--target", target, "--unit", "U-5",
                        "--type", "scope", "--reason", "Dispatched while locked", "--date", "2026-12-20",
                    )
                    self.assertEqual(rec.returncode, 0, rec.stderr)
                    data = json.loads(rec.stdout)
                    self.assertTrue(
                        any(f"already {status}" in w for w in data["warnings"]),
                        data["warnings"],
                    )

    def test_preserves_file_mode_on_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg_path = Path(tmp) / ".orchestration" / "target-rejects.json"
            reg_path.parent.mkdir(parents=True)
            reg_path.write_text("{}\n", encoding="utf-8")
            if os.name == "posix":
                os.chmod(reg_path, 0o644)

            res = run_cli(
                tmp, "record", "--target", "mode-check", "--unit", "U-1",
                "--type", "scope", "--reason", "Check mode", "--date", "2026-12-20",
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            if os.name == "posix":
                mode = stat.S_IMODE(reg_path.stat().st_mode)
                self.assertEqual(mode, 0o644)
                self.assertNotEqual(mode, 0o600)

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
            try:
                os.symlink(target_file, reg_path)
            except (OSError, NotImplementedError) as exc:
                if sys.platform == "win32":
                    self.skipTest(f"Symlink creation unavailable on Windows runner: {exc}")
                raise
            bad = run_cli(tmp, "status")
            self.assertEqual(bad.returncode, 1)
            self.assertIn("symlink", bad.stderr.lower())


if __name__ == "__main__":
    unittest.main()
