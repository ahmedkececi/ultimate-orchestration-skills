"""Unit tests for per-session records-only commit guard (records_commit_guard.py)."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "update-orchestration-skills" / "scripts"
SCRIPT = SCRIPTS_DIR / "records_commit_guard.py"

sys.path.insert(0, str(SCRIPTS_DIR))

import manager_lock
import records_commit_guard
from records_commit_guard import check_records_commit
from session_audit import write_session_stamp


def _git_env():
    env = os.environ.copy()
    env.update(
        {
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
    )
    return env


def _git(ws, *args):
    return subprocess.run(["git", *args], cwd=ws, capture_output=True, text=True, check=True, env=_git_env())


def run_guard(workspace, env_extra=None):
    env = os.environ.copy()
    env.pop("RECORDS_COMMIT_REASON", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), "--workspace", str(workspace)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )


def _stamp_session(ws):
    head = _git(ws, "rev-parse", "HEAD").stdout.strip()
    orch = ws / ".orchestration"
    orch.mkdir(exist_ok=True)
    (orch / "session-stamp.json").write_text(
        json.dumps({"head": head, "stamped_at": "2026-12-20T10:00:00Z"}),
        encoding="utf-8",
    )


class RecordsCommitGuardTests(unittest.TestCase):
    def test_isolated_help_exits_0(self):
        res = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), "--help"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--workspace", res.stdout)

    def test_non_records_and_mixed_commits_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _git(ws, "init", "-q")
            (ws / "src").mkdir()
            (ws / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
            _git(ws, "add", "src/app.py")
            _git(ws, "commit", "-q", "-m", "feat: initial")
            _stamp_session(ws)

            # Pure product change staged -> allowed
            (ws / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
            _git(ws, "add", "src/app.py")
            res_prod = run_guard(ws)
            self.assertEqual(res_prod.returncode, 0, res_prod.stderr)

            # Mixed product + orchestration record staged -> allowed
            (ws / ".orchestration" / "orchestration-checkpoint.md").write_text("Goal: A\n", encoding="utf-8")
            _git(ws, "add", ".orchestration/orchestration-checkpoint.md")
            res_mixed = run_guard(ws)
            self.assertEqual(res_mixed.returncode, 0, res_mixed.stderr)

    def test_first_records_commit_allowed_second_blocked_and_reason_override_appends_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _git(ws, "init", "-q")
            (ws / "src").mkdir()
            (ws / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
            _git(ws, "add", "src/app.py")
            _git(ws, "commit", "-q", "-m", "feat: base")
            _stamp_session(ws)

            cp = ws / ".orchestration" / "orchestration-checkpoint.md"

            # 1st records-only commit in session -> allowed
            cp.write_text("Goal: handoff 1\n", encoding="utf-8")
            _git(ws, "add", ".orchestration/orchestration-checkpoint.md")
            first = run_guard(ws)
            self.assertEqual(first.returncode, 0, first.stderr)
            _git(ws, "commit", "-q", "-m", "docs: handoff 1")

            # 2nd records-only commit in same session -> blocked (exit 1)
            cp.write_text("Goal: handoff 2\n", encoding="utf-8")
            _git(ws, "add", ".orchestration/orchestration-checkpoint.md")
            second = run_guard(ws)
            self.assertEqual(second.returncode, 1)
            self.assertIn("BLOCKED:", second.stderr)

            # With RECORDS_COMMIT_REASON -> allowed and appends audit line to orchestration-ledger.md
            override = run_guard(ws, env_extra={"RECORDS_COMMIT_REASON": "urgent handoff correction"})
            self.assertEqual(override.returncode, 0, override.stderr)
            ledger = ws / ".orchestration" / "orchestration-ledger.md"
            self.assertTrue(ledger.is_file())
            ledger_text = ledger.read_text(encoding="utf-8")
            self.assertIn("RECORDS_COMMIT_EXCEPTION: urgent handoff correction", ledger_text)

    def test_missing_session_stamp_warns_and_exits_0(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _git(ws, "init", "-q")
            (ws / ".orchestration").mkdir()
            (ws / ".orchestration" / "orchestration-checkpoint.md").write_text("Goal: init\n", encoding="utf-8")
            _git(ws, "add", ".orchestration/orchestration-checkpoint.md")

            res = run_guard(ws)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("WARNING:", res.stderr)
            self.assertIn("session-stamp.json", res.stderr)

    def test_legacy_stamp_before_claim_requires_audit_before_first_records_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _git(ws, "init", "-q")
            (ws / "app.py").write_text("x = 1\n", encoding="utf-8")
            _git(ws, "add", "app.py")
            _git(ws, "commit", "-qm", "Initial product")
            initial_head = _git(ws, "rev-parse", "HEAD").stdout.strip()
            _stamp_session(ws)

            claimed_at = datetime(2026, 12, 20, 10, 1, tzinfo=timezone.utc)
            self.assertEqual(manager_lock.claim_lock(ws, who="Sol", now=claimed_at)[0], 0)
            checkpoint = ws / ".orchestration" / "orchestration-checkpoint.md"
            checkpoint.write_text("Goal: handoff 1\n", encoding="utf-8")
            _git(ws, "add", ".orchestration/orchestration-checkpoint.md")
            self.assertEqual(
                check_records_commit(ws, env={}),
                (1, "BLOCKED: run session_audit.py to stamp the current manager session."),
            )

            stamp = write_session_stamp(ws, claimed_at)
            self.assertEqual(stamp["status"], "written", stamp)
            self.assertEqual(stamp["head"], initial_head)
            self.assertEqual(check_records_commit(ws, env={}), (0, None))
            _git(ws, "commit", "-qm", "First handoff")

            stamp = write_session_stamp(ws, claimed_at + timedelta(minutes=1))
            self.assertEqual(stamp["status"], "written", stamp)
            self.assertEqual(stamp["head"], initial_head)
            checkpoint.write_text("Goal: handoff 2\n", encoding="utf-8")
            _git(ws, "add", ".orchestration/orchestration-checkpoint.md")
            code, message = check_records_commit(ws, env={})
            self.assertEqual(code, 1)
            self.assertIn("BLOCKED: only one records-only commit is allowed per session", message)

    def test_legacy_stamp_at_or_after_claim_or_without_timestamp_keeps_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _git(ws, "init", "-q")
            (ws / "app.py").write_text("x = 1\n", encoding="utf-8")
            _git(ws, "add", "app.py")
            _git(ws, "commit", "-qm", "Initial product")
            head = _git(ws, "rev-parse", "HEAD").stdout.strip()
            orch = ws / ".orchestration"
            orch.mkdir()
            claimed_at = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
            self.assertEqual(manager_lock.claim_lock(ws, who="Sol", now=claimed_at)[0], 0)
            (orch / "orchestration-checkpoint.md").write_text("Goal: handoff\n", encoding="utf-8")
            _git(ws, "add", ".orchestration/orchestration-checkpoint.md")

            stamp_path = orch / "session-stamp.json"
            for fields in (
                {"stamped_at": "2026-12-20T10:00:00Z"},
                {"stamped_at": "2026-12-20T10:01:00Z"},
                {},
            ):
                with self.subTest(fields=fields):
                    stamp_path.write_text(json.dumps({"head": head, **fields}), encoding="utf-8")
                    self.assertEqual(check_records_commit(ws, env={}), (0, None))

            stamp_path.write_text(json.dumps({"head": head, "stamped_at": "invalid"}), encoding="utf-8")
            code, message = check_records_commit(ws, env={})
            self.assertEqual(code, 1)
            self.assertIn("ERROR: could not read .orchestration/session-stamp.json", message)


class LedgerEncodingTests(unittest.TestCase):
    def test_reason_with_undecodable_bytes_is_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            records_commit_guard._append_ledger_exception(
                Path(tmp), "caf\udce9 handoff", datetime(2026, 12, 20, tzinfo=timezone.utc)
            )
            ledger = (Path(tmp) / records_commit_guard.LEDGER_REL).read_text(encoding="utf-8")
        self.assertIn("RECORDS_COMMIT_EXCEPTION: caf? handoff", ledger)


if __name__ == "__main__":
    unittest.main()
