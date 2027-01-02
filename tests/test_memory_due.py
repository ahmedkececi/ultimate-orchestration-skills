"""Memory reminders and undo use only invented local files."""

from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_memory_audit import SCRIPT, make_msg, write_jsonl

sys.path.insert(0, str(SCRIPT.parent))
import memory_due
sys.path.insert(0, str(SCRIPT.parents[2] / "qb-benchmarks/scripts"))
import orchestration_hook


class MemoryDueTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.ws = self.home / "project"
        self.audit = self.ws / ".orchestration/memory-audit"
        self.audit.parent.mkdir(parents=True)
        self.project = memory_due.extractor.project_name(self.ws)
        self.log = self.home / ".claude/projects" / self.project / "session.jsonl"
        self.log.parent.mkdir(parents=True)
        self.now = datetime(2026, 12, 28, 9, tzinfo=timezone.utc)
        env = patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                         CLAUDE_CONFIG_DIR=str(self.home / ".claude"), CODEX_HOME=str(self.home / ".codex"),
                         CODEX_POOL_CONFIG=str(self.home / "no-pool.json"), CLAUDE_CODE_ENTRYPOINT="cli",
                         CLAUDE_CODE_SESSION_ATTENDED="1")
        env.start()
        self.addCleanup(env.stop)
        self.client = self.home / ("claude.cmd" if os.name == "nt" else "claude")
        self.client.touch(mode=0o755)
        self.client.chmod(0o755)
        (self.home / ".claude/.credentials.json").write_text("{}")
        path = patch.dict(os.environ, PATH=str(self.home) + os.pathsep + os.environ["PATH"])
        path.start()
        self.addCleanup(path.stop)

    def clock(self, **later):
        return patch.object(memory_due.time, "time", return_value=(self.now + timedelta(**later)).timestamp())

    def cli(self, *args, lang="en", code=0):
        result = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT.with_name("memory_due.py")),
                                 "--lang", lang, *args], cwd=self.ws, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout + result.stderr

    def row(self, count, *, days=0, **fields):
        return make_msg((self.now - timedelta(days=days, hours=1)).isoformat(), "user", "x" * count, **fields)

    def test_a_new_session_counts_and_offers_the_review_once(self):
        (self.ws / ".orchestration/project-profile.md").write_text("# Profile\n")
        memory_due.extractor.due_path(self.audit).parent.mkdir(parents=True)
        memory_due.extractor.write_json(memory_due.extractor.due_path(self.audit), {
            "chars": 120000, "attempt": datetime.now().timestamp()})
        hook = SCRIPT.parents[2] / "qb-benchmarks/scripts/orchestration_hook.py"

        def start(**env):
            return subprocess.run([sys.executable, "-I", "-B", str(hook), "--client", "claude", "--event", "session-start"],
                                  input=json.dumps({"cwd": str(self.ws), "source": "startup"}), capture_output=True,
                                  text=True, encoding="utf-8", env={**os.environ, "QUEBEE_NO_UPDATE": "1", **env}).stdout

        self.assertNotIn("120,000", start(CLAUDE_CODE_ENTRYPOINT="sdk-cli"))
        text = start()
        self.assertRegex(text, "120[,.]000")
        self.assertIn("Start only after the user agrees", text)
        self.assertNotRegex(start(), "120[,.]000")

    def test_workers_do_not_claim_the_managers_offer(self):
        (self.ws / ".orchestration/project-profile.md").write_text("# Profile\n")
        cursor = memory_due.extractor
        due = cursor.due_path(self.audit)
        due.parent.mkdir(parents=True)
        hook = SCRIPT.parents[2] / "qb-benchmarks/scripts/orchestration_hook.py"
        for client, worker, manager in (
            ("claude", {"agent_type": "worker"}, {}),
            ("codex", {"originator": "codex_exec"}, {"originator": "codex_cli_rs"}),
            ("antigravity", {"conversationId": "child", "rootConversationId": "root"},
             {"conversationId": "root", "rootConversationId": "root"}),
        ):
            with self.subTest(client=client):
                cursor.write_json(due, {"chars": 120000, "attempt": datetime.now().timestamp()})

                def start(fields):
                    return subprocess.run(
                        [sys.executable, "-I", "-B", str(hook), "--client", client, "--event", "session-start"],
                        input=json.dumps(dict(cwd=str(self.ws), source="startup", **fields)), capture_output=True,
                        text=True, encoding="utf-8", env={**os.environ, "QUEBEE_NO_UPDATE": "1",
                                                          "CLAUDE_CODE_ENTRYPOINT": "cli"}).stdout

                worker_text, manager_text = start(worker), start(manager)
                self.assertNotRegex(worker_text, "120[,.]000")
                self.assertRegex(manager_text, "120[,.]000")

    def test_memory_offer_needs_the_skill_file(self):
        (self.ws / ".orchestration/project-profile.md").write_text("# Profile\n")
        cursor = memory_due.extractor
        due = cursor.due_path(self.audit)
        due.parent.mkdir(parents=True)
        cursor.write_json(due, {"chars": 120000, "attempt": datetime.now().timestamp()})
        script = self.home / "skills/qb-benchmarks/scripts/orchestration_hook.py"
        script.parent.mkdir(parents=True)
        memory = self.home / "skills/qb-memory"
        (memory / "scripts").mkdir(parents=True)

        def start():
            output = io.StringIO()
            payload = {"cwd": str(self.ws), "originator": "codex_cli_rs", "source": "startup"}
            with patch.object(orchestration_hook, "_read_stdin_json", return_value=payload), redirect_stdout(output):
                orchestration_hook.main(["--client", "codex", "--event", "session-start"])
            return output.getvalue()

        with patch.object(orchestration_hook, "__file__", str(script)), patch.object(sys, "path", sys.path[:]), \
                patch.dict(os.environ, QUEBEE_NO_UPDATE="1"), patch.object(memory_due, "count") as count:
            missing = start()
            (memory / "SKILL.md").touch()
            present = start()
        self.assertNotRegex(missing, "120[,.]000")
        self.assertRegex(present, "120[,.]000")
        self.assertEqual(count.call_count, 2)

    def test_review_needs_claude_and_caps_this_portion(self):
        memory_due._change(self.ws, chars=800000)
        with patch.object(memory_due.shutil, "which", return_value=None):
            self.assertIsNone(memory_due.notice(self.ws))
        credentials = self.home / ".claude/.credentials.json"
        credentials.unlink()
        self.assertIsNone(memory_due.notice(self.ws))
        credentials.touch()
        self.assertIn("99,750", memory_due.notice(self.ws, language="en"))

    def test_thresholds_and_daily_notice(self):
        cursor = memory_due.extractor
        cursor.write_cursor(self.audit, self.project, {
            "timestamp": (self.now - timedelta(days=3)).isoformat(), "closed_at": self.now.isoformat(),
        })
        write_jsonl(self.log.with_name("worker.jsonl"), [self.row(200000, entrypoint="headless", isSidechain=True)])
        write_jsonl(self.log, [self.row(19999)])
        original = cursor.cursor_path(self.audit, self.project).read_bytes()
        with self.clock():
            memory_due._count(self.ws)
            self.assertIsNone(memory_due.notice(self.ws))
        write_jsonl(self.log, [self.row(20000)])
        with self.clock(hours=6):
            memory_due._count(self.ws)
            self.assertIsNone(memory_due.notice(self.ws))
        with self.clock(days=7):
            notice = memory_due.notice(self.ws, language="en")
            for phrase in ("20,000", "about 30,000", "Claude", "undo", '"ok"', "SKILL.md"):
                self.assertIn(phrase, notice)
            self.assertIsNone(memory_due.notice(self.ws))
        with self.clock(days=8):
            self.assertIn("20.000", memory_due.notice(self.ws, language="tr"))
        self.assertEqual(cursor.cursor_path(self.audit, self.project).read_bytes(), original)

    def test_unreviewed_window_throttle_and_no_growth(self):
        write_jsonl(self.log, [self.row(100000, days=8), self.row(19999, days=6)])
        with self.clock():
            memory_due._count(self.ws)
            self.assertIsNone(memory_due.notice(self.ws))
        with self.clock(hours=6), patch.object(memory_due.extractor, "iter_messages") as scan:
            memory_due._count(self.ws)
            scan.assert_not_called()
        with self.log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(self.row(1)) + "\n")
        with self.clock(hours=7), patch.object(memory_due.extractor, "iter_messages") as scan:
            memory_due._count(self.ws)
            scan.assert_not_called()
        with self.clock(hours=12):
            memory_due._count(self.ws)
            self.assertIn("20,000", memory_due.notice(self.ws, language="en"))
        with self.clock(days=2):
            self.assertIsNone(memory_due.notice(self.ws))

    def test_later_waits_for_seven_days_or_another_hundred_thousand(self):
        for growth, wake in ((99999, 7), (100000, 1)):
            with self.subTest(growth=growth):
                path = self.ws / str(growth)
                (path / ".orchestration").mkdir(parents=True)
                with self.clock():
                    memory_due._change(path, chars=100000, closed=self.now.timestamp())
                    self.assertIsNotNone(memory_due.notice(path))
                    memory_due.later(path)
                with self.clock(days=1):
                    memory_due._change(path, chars=100000 + growth)
                    self.assertEqual(memory_due.notice(path) is not None, wake == 1)
                if wake == 7:
                    with self.clock(days=7):
                        self.assertIsNotNone(memory_due.notice(path))

    def test_count_detects_new_growth_after_a_truncate(self):
        write_jsonl(self.log, [self.row(100000)])
        with self.clock():
            memory_due._count(self.ws)
        self.log.write_bytes(b"")
        with self.clock(hours=6), patch.object(memory_due.extractor, "iter_messages") as scan:
            memory_due._count(self.ws)
            scan.assert_not_called()
        write_jsonl(self.log, [self.row(20000)])
        with self.clock(hours=12):
            memory_due._count(self.ws)
            self.assertIn("20,000", memory_due.notice(self.ws, language="en"))

    def test_default_switches_and_detached_launch(self):
        self.assertIn("on", self.cli("auto", "status"))
        self.assertIn("off", self.cli("ask", "status"))
        self.assertIn("açık", self.cli("ask", "on", lang="tr"))
        self.assertIn("off", self.cli("auto", "off"))
        memory_due._change(self.ws, chars=100000)
        with patch.object(memory_due.subprocess, "Popen") as launch:
            memory_due.count(self.ws)
            self.assertIsNone(memory_due.notice(self.ws))
            launch.assert_not_called()
        self.cli("auto", "on")
        with patch.object(memory_due.subprocess, "Popen") as launch:
            memory_due.count(self.ws)
            launch.assert_called_once()
            for key, value in memory_due.DETACHED.items():
                self.assertEqual(launch.call_args.kwargs[key], value)
        self.assertIsNone(memory_due.notice(self.ws / "missing"))

    def test_close_replaces_the_due_count_with_the_unread_portion(self):
        write_jsonl(self.log, [self.row(100000, uuid="first"), self.row(20000, uuid="second")])
        with self.clock():
            memory_due._count(self.ws)
            extractor = memory_due.extractor
            args = extractor.build_parser().parse_args(["--workspace", str(self.ws), "--out-dir", str(self.audit),
                                                        "--max-chars", "700"])
            # The extractor normally uses the wall clock for its first review.
            with patch.object(extractor, "resolve_since", return_value=(self.now - timedelta(days=7), "default")):
                run = extractor.extract_project(args)
            self.assertEqual(run["remaining_messages"], 1)
            extractor.close_run(run["summary_path"])
            self.assertEqual(extractor.read_due(self.audit)["chars"], 20000)
            self.assertIsNone(memory_due.notice(self.ws))

    def test_undo_refuses_an_edit_made_after_review(self):
        rules = self.ws / "AGENTS.md"
        rules.write_text("before", encoding="utf-8")
        added = self.audit.parent / "backlog.md"
        self.cli("backup", str(rules), str(added))
        files = list((self.audit / "backups").glob("*/*"))
        self.assertTrue(files)
        if os.name != "nt":
            self.assertTrue(all(path.stat().st_mode & 0o777 == 0o600 for path in files if path.is_file()))
        rules.write_text("from the review", encoding="utf-8")
        added.write_text("new task", encoding="utf-8")
        self.cli("seal")
        rules.write_text("a later edit", encoding="utf-8")
        self.assertIn("AGENTS.md", self.cli("undo", code=1))
        self.assertEqual(rules.read_text(encoding="utf-8"), "a later edit")
        self.assertFalse(added.exists())

    def test_undo_restores_unchanged_files_and_keeps_the_set_for_retry(self):
        rules = self.ws / "CLAUDE.md"
        backlog = self.audit.parent / "backlog.md"
        rules.write_bytes(b"before\r\n")
        self.cli("backup", str(rules), str(backlog))
        rules.write_text("from the review", encoding="utf-8")
        backlog.write_text("new task", encoding="utf-8")
        self.cli("seal")
        backlog.write_text("new task\nanother task", encoding="utf-8")

        output = self.cli("undo", code=1)
        self.assertIn("Restored: " + str(rules), output)
        self.assertIn("Left in place: " + str(backlog), output)
        self.assertEqual(rules.read_bytes(), b"before\r\n")
        self.assertEqual(backlog.read_text(encoding="utf-8"), "new task\nanother task")
        self.assertEqual(len(list((self.audit / "backups").iterdir())), 1)

        retry = self.cli("undo", code=1)
        self.assertNotIn(str(rules), retry)
        self.assertIn("Left in place: " + str(backlog), retry)
        backlog.unlink()
        self.cli("undo")
        self.assertFalse(list((self.audit / "backups").iterdir()))

    def test_undo_restores_old_bytes_and_removes_new_file(self):
        rules = self.ws / "CLAUDE.md"
        added = self.ws / ".orchestration/backlog.md"
        rules.write_bytes(b"before\r\n")
        self.cli("backup", "CLAUDE.md", str(added))
        rules.write_bytes(b"after\n")
        added.write_text("new task", encoding="utf-8")
        self.cli("seal")
        self.cli("undo")
        self.assertEqual(rules.read_bytes(), b"before\r\n")
        self.assertFalse(added.exists())
