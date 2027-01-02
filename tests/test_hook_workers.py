"""Worker detection and Antigravity tool calls in the PreToolUse hook."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import _test_env  # noqa: F401


SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "skills" / "qb-benchmarks" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import orchestration_hook  # noqa: E402


class WorkerHookTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, ORCHESTRATION_ENFORCE_LANE_GATE="1")
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("ORCHESTRATION_WORKER_SCRIPTS", None)
        os.environ.pop("ORCHESTRATION_ALLOW_KEY_FILES", None)

    def action(self, tool, **args):
        payload = {"toolCall": {"name": tool, "args": args}}
        return orchestration_hook.evaluate_pre_tool_use(payload, Path.cwd())[0]

    def check_commands(self, expected, commands):
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(self.action("Bash", command=command), expected)

    def test_claude_print_requires_a_lane(self):
        self.check_commands("deny", (
            "claude -p work", "claude --model opus --print work", "claude work -p",
            "env CI=true timeout 30 /bin/claude --print --verbose", "CI=true claude -p",
            "echo work | claude --print", "claude -p -- --help",
            "claude -p 'LANE: claude 20%\n--brief missing.md'",
        ))
        self.check_commands("allow", (
            "claude", "claude --model opus", "claude auth status", "claude mcp list",
            "claude --help", "claude --version", "claude -p --help", "claude -- -p",
            "echo claude -p work", "claude --print 'LANE: claude 20%\nWork'",
        ))
        self.assertEqual(self.action("run_command", CommandLine="timeout 5 claude -p work"), "deny")

    def test_configured_scripts_use_run_and_keep_bundled_launchers(self):
        custom = ("python3 -I -B scripts/worker.py run", "node -r setup.js scripts/dispatch.mjs run")
        bundled = ("python3 codex_pool.py run -- exec work", "python agy.py run")
        self.check_commands("allow", custom)
        self.check_commands("deny", bundled)
        os.environ["ORCHESTRATION_WORKER_SCRIPTS"] = "worker.py, dispatch.mjs, "
        self.check_commands("deny", custom + bundled)
        self.check_commands("allow", (
            "python worker.py status", "node dispatch.mjs run --help", "node other-dispatch.mjs run",
            "python -m worker.py run", "node dispatch.mjs run 'ŞERİT: codex %20'",
        ))

    def test_antigravity_search_uses_paths_and_file_patterns(self):
        for tool, args in (
            ("grep_search", {"SearchPath": "secrets", "Query": "x"}),
            ("grep_search", {"SearchPath": "~/.ssh", "Query": "work"}),
            ("grep_search", {"searchPath": "secrets", "Query": "x"}),
            ("grep_search", {"Includes": ["*.py", "**/*.pem"]}),
            ("find_by_name", {"SearchDirectory": "data/pii", "Pattern": "*.txt"}),
            ("find_by_name", {"SearchDirectory": ".aws", "Pattern": "credentials"}),
            ("find_by_name", {"searchDirectory": ".aws", "pattern": "credentials"}),
            ("find_by_name", {"SearchDirectory": "src", "Extensions": ["ts", "pem"]}),
            ("find_by_name", {"extensions": ["key"]}),
            ("find_by_name", {"Pattern": "**/.env"}),
        ):
            with self.subTest(tool=tool, args=args):
                self.assertEqual(self.action(tool, **args), "deny")
        self.assertEqual(self.action("grep_search", Query=".env", SearchPath="src"), "allow")
        self.assertEqual(self.action("find_by_name", SearchDirectory=".ssh", Pattern="*.pub"), "allow")
        self.assertEqual(self.action("find_by_name", SearchDirectory=".ssh", Extensions=["pub"]), "allow")

    def test_antigravity_subagent_checks_lane_and_brief(self):
        self.assertEqual(self.action("invoke_subagent", Prompt="Work"), "deny")
        self.assertEqual(self.action("invoke_subagent", Prompt="LANE: gemini 20%\nWork"), "allow")
        self.assertEqual(self.action("invoke_subagent", Prompt="LANE: gemini 20%\n--brief missing.md"), "deny")

    def test_dispatch_requires_a_known_lane(self):
        self.check_commands("deny", ("claude -p 'LANE: fake 0%'", "codex exec 'LANE: 5h 20%'", "gemini -p work",
                                     "gemini --prompt work", "swarm run work", "codex exec 'LANE: fake 5% use codex'"))
        self.check_commands("allow", ("gemini --help", "gemini -p 'LANE: gemini 10%'", "swarm --help",
                                      "codex exec 'LANE: gpt-6.2-sol:high 5h 0% wk 0%'",
                                      "claude -p 'LANE: claude:work 5h 12%'",
                                      "qb run start --unit a", "python3 run.py start", "python3 unit.py start"))
        self.assertEqual(self.action("swarm", action="add", brief="work"), "deny")
        self.assertEqual(self.action("swarm", action="add", brief="ŞERİT: gemini %5"), "allow")
        self.assertEqual(self.action("swarm", action="title", name="team"), "allow")
        with tempfile.TemporaryDirectory() as folder:
            profile = Path(folder) / ".orchestration/project-profile.md"
            profile.parent.mkdir()
            profile.write_text('<!-- orchestration-lanes:v1 -->\n```json\n'
                               '[{"model":"local-one","effort":"high","pool":"solo","runner":"local",'
                               '"roles":["coding"]}]\n```\n', encoding="utf-8")
            for name, expected in (("solo", "allow"), ("local-one:high", "allow"), ("local-one:fake", "deny"),
                                   ("codex", "deny"), ("fake", "deny")):
                with self.subTest(name=name):
                    data = {"tool_name": "Agent", "tool_input": {"prompt": "LANE: " + name + " 10%"}}
                    self.assertEqual(orchestration_hook.evaluate_pre_tool_use(data, folder)[0], expected)

    def test_antigravity_mcp_uses_inner_name_and_arguments(self):
        os.environ["ORCHESTRATION_ALLOW_ACTIONS"] = ""
        for tool, args, expected in (("merge_pull_request", {"pr": 1}, "ask"), ("delete_database", {}, "ask"),
                                     ("sendMessage", {"dryRun": True}, "allow"), ("list_issues", {}, "allow")):
            with self.subTest(tool=tool):
                self.assertEqual(self.action("call_mcp_tool", ServerName="repo", ToolName=tool, Arguments=args), expected)
        self.assertEqual(self.action("call_mcp_tool", name="delete_database"), "ask")
