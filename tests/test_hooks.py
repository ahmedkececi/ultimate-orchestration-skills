"""Tests for the cross-client lifecycle hook (Claude Code, Codex CLI, Antigravity)."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
HOOK_SCRIPT = REPO_ROOT / "skills" / "update-orchestration-skills" / "scripts" / "orchestration_hook.py"


def run_hook(client, event, payload=None, *, workspace=None, env_extra=None):
    cmd = [sys.executable, "-I", "-B", str(HOOK_SCRIPT), "--client", client, "--event", event]
    if workspace is not None:
        cmd.extend(["--workspace", str(workspace)])
    env = os.environ.copy()
    env.pop("ORCHESTRATION_ALLOW_PUSH", None)
    if env_extra:
        env.update(env_extra)
    stdin_text = "" if payload is None else json.dumps(payload)
    return subprocess.run(cmd, input=stdin_text, capture_output=True, text=True, env=env)


class PreToolUseHookTests(unittest.TestCase):
    def test_blocks_git_push_across_all_three_clients(self):
        claude_payload = {"tool_name": "Bash", "tool_input": {"command": "git push origin main"}}
        codex_payload = {"tool_name": "Bash", "tool_input": {"command": "npm test && git -C repo push"}}
        agy_payload = {"toolCall": {"name": "run_command", "args": {"CommandLine": "git push --tags"}}}

        for client, payload in (("claude", claude_payload), ("codex", codex_payload)):
            with self.subTest(client=client):
                res = run_hook(client, "pre-tool-use", payload)
                self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
                self.assertIn("git push", res.stderr)

        agy_res = run_hook("antigravity", "pre-tool-use", agy_payload)
        self.assertEqual(agy_res.returncode, 0, agy_res.stderr)
        data = json.loads(agy_res.stdout)
        self.assertEqual(data["decision"], "force_ask")
        self.assertIn("git push", data["reason"])

    def test_allows_quoted_git_push_mentions_and_env_override(self):
        safe_cmds = [
            'git commit -m "chore: block git push in hooks"',
            'grep -n "git push" README.md',
            "git status --short",
        ]
        for cmd in safe_cmds:
            with self.subTest(cmd=cmd):
                res = run_hook("claude", "pre-tool-use", {"tool_name": "Bash", "tool_input": {"command": cmd}})
                self.assertEqual(res.returncode, 0, res.stderr)

        override = run_hook(
            "codex",
            "pre-tool-use",
            {"tool_name": "Bash", "tool_input": {"command": "git push origin main"}},
            env_extra={"ORCHESTRATION_ALLOW_PUSH": "1"},
        )
        self.assertEqual(override.returncode, 0, override.stderr)

    def test_blocks_restricted_paths_and_allows_safe_env_templates(self):
        blocked_paths = [".env", "app/.env.local", "secrets/token.json", "data/pii/users.csv"]
        for path in blocked_paths:
            with self.subTest(blocked=path):
                res_cc = run_hook("claude", "pre-tool-use", {"tool_name": "Read", "tool_input": {"file_path": path}})
                self.assertEqual(res_cc.returncode, 2)

                res_agy = run_hook("antigravity", "pre-tool-use", {"toolCall": {"name": "read_file", "args": {"Path": path}}})
                self.assertEqual(res_agy.returncode, 0)
                self.assertEqual(json.loads(res_agy.stdout)["decision"], "deny")

        # Shell command reading .env must also be denied, while .env.example is allowed.
        shell_env = run_hook("codex", "pre-tool-use", {"tool_name": "Bash", "tool_input": {"command": "cat .env"}})
        self.assertEqual(shell_env.returncode, 2)

        allowed_paths = [".env.example", ".env.sample", ".env.template", "src/app.py"]
        for path in allowed_paths:
            with self.subTest(allowed=path):
                res_cc = run_hook("claude", "pre-tool-use", {"tool_name": "Read", "tool_input": {"file_path": path}})
                self.assertEqual(res_cc.returncode, 0, res_cc.stderr)
                res_agy = run_hook("antigravity", "pre-tool-use", {"toolCall": {"name": "read_file", "args": {"Path": path}}})
                self.assertEqual(res_agy.returncode, 0)
                self.assertEqual(json.loads(res_agy.stdout), {})


class SessionStartHookTests(unittest.TestCase):
    def test_silent_when_no_orchestration_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            res_cc = run_hook("claude", "session-start", {"cwd": tmp})
            self.assertEqual(res_cc.returncode, 0)
            self.assertEqual(res_cc.stdout.strip(), "")

            res_agy = run_hook("antigravity", "session-start", {"workspacePaths": [tmp]})
            self.assertEqual(res_agy.returncode, 0)
            self.assertEqual(json.loads(res_agy.stdout), {})

    def test_injects_compact_summary_across_clients(self):
        with tempfile.TemporaryDirectory() as tmp:
            orch = Path(tmp) / ".orchestration"
            orch.mkdir()
            (orch / "provider-state.json").write_text(
                json.dumps(
                    {
                        "codex": {"status": "up", "five_hour_pct": 24, "weekly_pct": 61, "observed_at": "2026-12-20T18:00:00Z"},
                        "_calibration": {"version": 1, "lanes": {}},
                    }
                ),
                encoding="utf-8",
            )
            (orch / "orchestration-checkpoint.md").write_text(
                "Goal: Ship hooks cleanly\nRemaining: Unit 2\n",
                encoding="utf-8",
            )

            for client in ("claude", "codex"):
                with self.subTest(client=client):
                    res = run_hook(client, "session-start", {"cwd": tmp})
                    self.assertEqual(res.returncode, 0, res.stderr)
                    self.assertIn("codex(up, 5h:24%, wk:61%", res.stdout)
                    self.assertIn("Goal: Ship hooks cleanly", res.stdout)
                    self.assertNotIn("_calibration", res.stdout)

            res_agy = run_hook("antigravity", "session-start", {"workspacePaths": [tmp]})
            self.assertEqual(res_agy.returncode, 0, res_agy.stderr)
            out = json.loads(res_agy.stdout)
            msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("codex(up, 5h:24%, wk:61%", msg)
            self.assertIn("Goal: Ship hooks cleanly", msg)


class HookConfigFilesTests(unittest.TestCase):
    def test_shipped_hook_templates_are_valid_json(self):
        claude_cfg = json.loads((REPO_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        self.assertIn("SessionStart", claude_cfg["hooks"])
        self.assertIn("PreToolUse", claude_cfg["hooks"])

        codex_cfg = json.loads((REPO_ROOT / "examples" / "hooks" / "codex-hooks.json").read_text(encoding="utf-8"))
        self.assertIn("SessionStart", codex_cfg["hooks"])
        self.assertIn("PreToolUse", codex_cfg["hooks"])

        agy_cfg = json.loads((REPO_ROOT / "examples" / "hooks" / "antigravity-hooks.json").read_text(encoding="utf-8"))
        self.assertIn("SessionStart", agy_cfg["orchestration-session-start"])
        self.assertIn("PreToolUse", agy_cfg["orchestration-safety-gate"])


if __name__ == "__main__":
    unittest.main()
