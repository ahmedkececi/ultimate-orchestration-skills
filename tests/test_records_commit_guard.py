"""Unit tests for per-session records-only commit guard (records_commit_guard.py)."""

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


if __name__ == "__main__":
    unittest.main()
