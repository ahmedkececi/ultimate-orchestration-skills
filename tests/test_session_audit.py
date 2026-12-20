"""Unit tests for one-command session, context-budget, and HEALTH-7D audit (session_audit.py)."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "skills" / "update-orchestration-skills" / "scripts" / "session_audit.py"


def run_cli(workspace, *args, env_extra=None):
    import os

    cmd = [sys.executable, "-I", "-B", str(SCRIPT), "--workspace", str(workspace), *args]
    env = os.environ.copy()
    env.setdefault("ORCHESTRATION_NO_UPDATE_CHECK", "1")
    if env_extra:
        env.update(env_extra)
    return subprocess.run(cmd, capture_output=True, text=True, env=env)


class SessionAuditTests(unittest.TestCase):
    def test_isolated_help_exits_0(self):
        res = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), "--help"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--strict", res.stdout)
        self.assertIn("--prune-pending", res.stdout)

    def test_discovers_custom_backlog_and_verification_queue_from_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / ".orchestration").mkdir()
            (ws / "docs").mkdir()
            (ws / "docs" / "todo.md").write_text(
                "# Tasks\n\n## §0. Focus\n- WIP: 1\n\n## §1. Queue\n- [ ] Build parser\n",
                encoding="utf-8",
            )
            (ws / "docs" / "verify.md").write_text("# Verification\n- [ ] Browser audit\n", encoding="utf-8")
            (ws / ".orchestration" / "project-profile.md").write_text(
                "| Setting | Config |\n| --- | --- |\n"
                "| Task backlog | `docs/todo.md` |\n"
                "| Deferred verification queue | `docs/verify.md` |\n",
                encoding="utf-8",
            )
            (ws / ".orchestration" / "orchestration-checkpoint.md").write_text(
                "Goal: Ship v1.5\n", encoding="utf-8"
            )

            res = run_cli(ws, "--strict", "--format", "json")
            self.assertEqual(res.returncode, 0, res.stderr)
            report = json.loads(res.stdout)
            self.assertEqual(report["configured_docs"]["backlog"], "docs/todo.md")
            self.assertEqual(report["configured_docs"]["verification_queue"], "docs/verify.md")
            self.assertEqual(report["context_budget"]["over"], [])
            self.assertIn("docs/todo.md (§0)", report["context_budget"]["startup_parts"])

    def test_strict_exits_1_when_checkpoint_or_startup_budget_exceeded(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / ".orchestration").mkdir()
            # Exceeds 8 KB checkpoint budget
            (ws / ".orchestration" / "orchestration-checkpoint.md").write_text("a" * 9000 + "\n", encoding="utf-8")

            non_strict = run_cli(ws)
            self.assertEqual(non_strict.returncode, 0, non_strict.stderr)
            self.assertIn("[OVER]", non_strict.stdout)

            strict = run_cli(ws, "--strict")
            self.assertEqual(strict.returncode, 1)
            self.assertIn("8192 B", strict.stdout)

    def test_prune_pending_dry_run_and_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            orch = ws / ".orchestration"
            orch.mkdir()
            state_path = orch / "provider-state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "codex": {"status": "up", "five_hour_pct": 12, "weekly_pct": 30, "observed_at": "2026-12-20T18:00:00Z"},
                        "_pending": {
                            "stale-unit": {"recorded_at": "2020-01-01T00:00:00Z", "provider": "codex"},
                            "fresh-unit": {"recorded_at": "2099-01-01T00:00:00Z", "provider": "codex"},
                        },
                    }
                ),
                encoding="utf-8",
            )

            dry = run_cli(ws, "--prune-pending", "--dry-run", "--format", "json")
            self.assertEqual(dry.returncode, 0, dry.stderr)
            dry_data = json.loads(dry.stdout)
            self.assertEqual(dry_data["quota"]["stale"], ["stale-unit"])
            self.assertEqual(dry_data["quota"]["kept"], ["fresh-unit"])
            self.assertEqual(dry_data["quota"]["pruned"], 0)
            self.assertIn("stale-unit", json.loads(state_path.read_text(encoding="utf-8"))["_pending"])

            real = run_cli(ws, "--prune-pending", "--format", "json")
            self.assertEqual(real.returncode, 0, real.stderr)
            real_data = json.loads(real.stdout)
            self.assertEqual(real_data["quota"]["pruned"], 1)
            updated = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertNotIn("stale-unit", updated["_pending"])
            self.assertIn("fresh-unit", updated["_pending"])

    def test_health_7d_detects_records_only_commits_and_parked_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            git_env = {
                "GIT_AUTHOR_NAME": "Test",
                "GIT_AUTHOR_EMAIL": "test@example.com",
                "GIT_COMMITTER_NAME": "Test",
                "GIT_COMMITTER_EMAIL": "test@example.com",
            }
            subprocess.run(["git", "init", "-q"], cwd=ws, check=True)
            (ws / ".orchestration").mkdir()
            (ws / "src").mkdir()

            # 1 product commit + 4 records-only commits => 20% product share (< 25% -> RED)
            (ws / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
            subprocess.run(["git", "add", "src/app.py"], cwd=ws, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "feat: app"], cwd=ws, env=git_env, check=True)

            for i in range(4):
                (ws / ".orchestration" / "orchestration-checkpoint.md").write_text(f"Note {i}\n", encoding="utf-8")
                subprocess.run(["git", "add", ".orchestration/orchestration-checkpoint.md"], cwd=ws, check=True)
                subprocess.run(["git", "commit", "-q", "-m", f"docs: checkpoint {i}"], cwd=ws, env=git_env, check=True)

            res = run_cli(ws, "--format", "json")
            self.assertEqual(res.returncode, 0, res.stderr)
            h = json.loads(res.stdout)["health"]
            self.assertEqual(h["total_commits"], 5)
            self.assertEqual(h["product_commits"], 1)
            self.assertEqual(h["records_only_commits"], 4)
            self.assertEqual(h["product_share_pct"], 20.0)
            self.assertEqual(h["level"], "RED")


if __name__ == "__main__":
    unittest.main()
