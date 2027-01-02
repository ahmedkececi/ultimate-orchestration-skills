"""Unit tests for per-session records-only commit guard (records_commit_guard.py)."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import _test_env  # noqa: F401


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "qb-benchmarks" / "scripts"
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

    def _repo_after_records_commit(self, ws, checkpoint):
        _git(ws, "init", "-q")
        (ws / "app.py").write_text("x = 1\n", encoding="utf-8")
        _git(ws, "add", "app.py")
        _git(ws, "commit", "-q", "-m", "base")
        _stamp_session(ws)
        cp = ws / ".orchestration" / "orchestration-checkpoint.md"
        cp.write_text(checkpoint, encoding="utf-8")
        _git(ws, "add", str(cp))
        _git(ws, "commit", "-q", "-m", "start")
        return cp

    def test_autonomous_close_is_allowed_only_when_it_removes_the_marker(self):
        marker = "- **AUTONOMOUS ACTIVE** · end `07:00`\n"
        for start, end, expected in (
            (marker, "done\n", 0),
            (marker, marker + "more\n", 1),
            ("plain\n", "done\n", 1),
            ("plain\n", marker, 1),
            ("```\n" + marker + "```\n", "done\n", 1),
        ):
            with self.subTest(start=start, end=end), tempfile.TemporaryDirectory() as tmp:
                ws = Path(tmp)
                cp = self._repo_after_records_commit(ws, start)
                cp.write_text(end, encoding="utf-8")
                _git(ws, "add", str(cp))
                res = run_guard(ws)
                self.assertEqual(res.returncode, expected, res.stderr)
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            cp = self._repo_after_records_commit(ws, marker)
            _git(ws, "rm", "-q", "--cached", str(cp))
            self.assertEqual(run_guard(ws).returncode, 1)

    def test_exception_reason_is_part_of_the_allowed_commit(self):
        ledger = ".orchestration/orchestration-ledger.md"
        reason = {"RECORDS_COMMIT_REASON": "closing · ğ"}
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            cp = self._repo_after_records_commit(ws, "one\n")
            for number in (1, 2):
                cp.write_text(f"edit {number}\n", encoding="utf-8")
                _git(ws, "add", str(cp))
                res = run_guard(ws, env_extra=reason)
                self.assertEqual((res.returncode, res.stderr), (0, ""))
                _git(ws, "commit", "-q", "-m", f"exception {number}")
                saved = subprocess.run(["git", "show", f"HEAD:{ledger}"], cwd=ws, capture_output=True, check=True).stdout
                self.assertEqual(saved.decode("utf-8").count("RECORDS_COMMIT_EXCEPTION: closing · ğ ["), number)

            # Unstaged edits of the operator stay out of the commit.
            with (ws / ledger).open("a", encoding="utf-8") as handle:
                handle.write("private draft\n")
            cp.write_text("edit 3\n", encoding="utf-8")
            _git(ws, "add", str(cp))
            self.assertEqual(run_guard(ws, env_extra=reason).returncode, 0)
            staged = _git(ws, "show", f":{ledger}").stdout
            self.assertNotIn("private draft", staged)
            self.assertIn("private draft", (ws / ledger).read_text(encoding="utf-8"))

    def test_an_aborted_commit_leaves_no_exception_reason(self):
        ledger = ".orchestration/orchestration-ledger.md"
        for previous in (None, "- earlier\n", "- no newline"):
            for follow_up in ("reason", "no reason", "product", "nothing"):
                with self.subTest(previous=previous, follow_up=follow_up), tempfile.TemporaryDirectory() as tmp:
                    ws = Path(tmp)
                    cp = self._repo_after_records_commit(ws, "one\n")
                    if previous is not None:
                        (ws / ledger).write_bytes(previous.encode())
                        _git(ws, "add", ledger)
                        _git(ws, "commit", "-q", "-m", "ledger")
                    cp.write_text("two\n", encoding="utf-8")
                    _git(ws, "add", str(cp))
                    # The guard allows the commit, then Git aborts it.
                    self.assertEqual(run_guard(ws, env_extra={"RECORDS_COMMIT_REASON": "aborted"}).returncode, 0)
                    self.assertIn("aborted", _git(ws, "show", f":{ledger}").stdout)
                    if follow_up == "product":
                        (ws / "app.py").write_text("x = 2\n", encoding="utf-8")
                        _git(ws, "add", "app.py")
                    extra = {"RECORDS_COMMIT_REASON": "final"} if follow_up == "reason" else None
                    res = run_guard(ws, env_extra=extra)
                    self.assertEqual(res.returncode, 1 if follow_up in ("no reason", "nothing") else 0, res.stderr)
                    on_disk = (ws / ledger).read_bytes() if (ws / ledger).exists() else None
                    self.assertNotIn(b"aborted", on_disk or b"")
                    if follow_up == "reason":
                        _git(ws, "commit", "-q", "-m", "done")
                        saved = _git(ws, "show", f"HEAD:{ledger}").stdout
                        self.assertNotIn("aborted", saved)
                        self.assertEqual(saved.count("final"), 1)
                        self.assertEqual(run_guard(ws).returncode, 0)  # Nothing staged; the landed line stays.
                        self.assertIn(b"final", (ws / ledger).read_bytes())
                    else:
                        self.assertEqual(on_disk, previous and previous.encode())
                        self.assertNotIn("ledger", _git(ws, "diff", "--cached", "--name-only").stdout)

    def test_equal_reasons_in_the_same_second_are_told_apart(self):
        now = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
        ledger = ".orchestration/orchestration-ledger.md"
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            cp = self._repo_after_records_commit(ws, "one\n")
            for text, reason, commits in (("two\n", "handoff", True), ("three\n", "handoff", False),
                                          ("three\n", "different", True)):
                cp.write_text(text, encoding="utf-8")
                _git(ws, "add", str(cp))
                code, message = check_records_commit(ws, env={"RECORDS_COMMIT_REASON": reason}, now=now)
                self.assertEqual(code, 0, message)
                if commits:
                    _git(ws, "commit", "-q", "--no-verify", "-m", "records")
            saved = _git(ws, "show", f"HEAD:{ledger}").stdout
            self.assertEqual((saved.count("handoff"), saved.count("different")), (1, 1))

    def test_a_damaged_attempt_file_does_not_block_product_commits(self):
        for content in ("{", "[1]", '{"line": "x"}', '[{"line": ""}]'):
            with self.subTest(content=content), tempfile.TemporaryDirectory() as tmp:
                ws = Path(tmp)
                cp = self._repo_after_records_commit(ws, "one\n")
                (ws / ".git" / "orchestration-records-attempts.json").write_text(content, encoding="utf-8")
                cp.write_text("two\n", encoding="utf-8")
                _git(ws, "add", str(cp))
                blocked = run_guard(ws, env_extra={"RECORDS_COMMIT_REASON": "final"})
                self.assertEqual(blocked.returncode, 1)
                (ws / "app.py").write_text("x = 2\n", encoding="utf-8")
                _git(ws, "add", "app.py")
                allowed = run_guard(ws)
                self.assertEqual(allowed.returncode, 0, allowed.stderr)
                self.assertIn("orchestration-records-attempts.json", allowed.stdout + allowed.stderr)

    def test_exception_reason_respects_an_ignored_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            cp = self._repo_after_records_commit(ws, "one\n")
            (ws / ".gitignore").write_text("orchestration-ledger.md\n", encoding="utf-8")
            cp.write_text("two\n", encoding="utf-8")
            _git(ws, "add", str(cp))
            res = run_guard(ws, env_extra={"RECORDS_COMMIT_REASON": "local"})
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("git-ignored", res.stderr)
            self.assertNotIn("ledger", _git(ws, "diff", "--cached", "--name-only").stdout)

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
                Path(tmp),
                records_commit_guard._exception_line("caf\udce9 handoff", datetime(2026, 12, 20, tzinfo=timezone.utc)),
            )
            ledger = (Path(tmp) / records_commit_guard.LEDGER_REL).read_text(encoding="utf-8")
        self.assertIn("RECORDS_COMMIT_EXCEPTION: caf? handoff", ledger)


if __name__ == "__main__":
    unittest.main()
