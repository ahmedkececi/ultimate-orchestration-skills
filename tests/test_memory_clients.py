"""Offline memory review fixtures for the three clients."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_memory_audit import SCRIPT, create_symlink_or_skip, make_msg, write_jsonl
from test_spend import message, number


STAMP = "2026-12-20T12:00:00Z"


class MemoryClientsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.ws = self.home / "my project"
        self.ws.mkdir()
        self.project = re.sub(r"[^A-Za-z0-9-]", "-", str(self.ws))
        self.env = {**os.environ, "HOME": str(self.home), "USERPROFILE": str(self.home),
                    "CLAUDE_CONFIG_DIR": str(self.home / ".claude"), "CODEX_HOME": str(self.home / "active")}
        self.env.pop("CODEX_POOL_CONFIG", None)

    def run_cli(self, *args, script=SCRIPT):
        result = subprocess.run([sys.executable, "-I", "-B", str(script), *args], cwd=self.ws,
                                env=self.env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout), result.stderr

    def scan(self, *args, script=SCRIPT):
        result, stderr = self.run_cli(f"--project={self.project}", "--out-dir", str(self.home / "out"),
                                      *args, script=script)
        summary = Path(result["summary_path"])
        self.addCleanup(lambda: self.run_cli("--clean", str(summary), script=script) if summary.exists() else None)
        return result, summary.read_text(encoding="utf-8"), stderr

    def log(self, name, rows):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        write_jsonl(path, rows)
        return path

    def claude(self, name, content, **fields):
        return self.log(f".claude/projects/{self.project}/{name}.jsonl",
                        [make_msg(STAMP, "user", content, **{"cwd": str(self.ws), **fields})])

    @staticmethod
    def event(kind, text, **fields):
        return {"type": "event_msg", "timestamp": STAMP, "payload": {"type": kind, "message": text, **fields}}

    def codex(self, name, content, **meta):
        return self.log(name, [
            {"type": "session_meta", "timestamp": STAMP, "payload": {
                "id": Path(name).stem, "cwd": str(self.ws), "originator": "codex_cli_rs", "source": "cli", **meta}},
            self.event("user_message", content, id="same-message"),
            {"type": "response_item", "timestamp": STAMP, "payload": {"type": "message", "role": "user",
                "content": [{"type": "input_text", "text": "INJECTED CONTEXT"}]}},
            self.event("agent_reasoning", "HIDDEN REASONING"),
            self.event("agent_message", "Noted, extra context"),
        ])

    def agy_log(self, root, name, *rows):
        return self.log(root / "brain" / name / ".system_generated/logs/transcript.jsonl", rows)

    def agy(self, name, content, cwd=None, desktop=False, db_mode=1, **fields):
        database = self.agy_database(name, folders=(cwd or self.ws,), desktop=desktop, mode=db_mode)
        return self.agy_log(database.parent.parent, name,
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "timestamp": STAMP, "content": content, **fields},
            {"type": "USER_INPUT", "source": "SYSTEM", "timestamp": STAMP, "content": "INJECTED AGY"},
            {"type": "PLANNER_RESPONSE", "source": "MODEL", "timestamp": STAMP, "content": "Noted by agy"},
        )

    def agy_database(self, name, *, folders=None, desktop=False, mode=1, steps=()):
        root = self.home / ".gemini" / ("antigravity" if desktop else "antigravity-cli")
        database = root / "conversations" / f"{name}.db"
        database.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(database) as db:
            db.execute("CREATE TABLE steps (idx INTEGER, step_type INTEGER, metadata BLOB, step_payload BLOB)")
            db.execute("CREATE TABLE gen_metadata (idx INTEGER, data BLOB)")
            db.execute("CREATE TABLE trajectory_meta (trajectory_type INTEGER, source INTEGER)")
            db.execute("CREATE TABLE trajectory_metadata_blob (data BLOB)")
            db.execute("INSERT INTO trajectory_meta VALUES (0, ?)", (1 if desktop else 17,))
            blob = b"".join(message(1, folder.as_uri().encode("ascii")) for folder in (folders or (self.ws,)))
            db.execute("INSERT INTO trajectory_metadata_blob VALUES (?)", (blob + (number(25, mode) if mode else b""),))
        db.close()
        self.agy_steps(database, *steps)
        return database

    def agy_steps(self, database, *steps):
        stamp = int(datetime.fromisoformat(STAMP.replace("Z", "+00:00")).timestamp())
        with sqlite3.connect(database) as db:
            for idx, kind, text in steps:
                payload = message(20, message(1, text.encode())) if kind == 15 else message(19, message(2, text.encode()))
                db.execute("INSERT INTO steps VALUES (?, ?, ?, ?)",
                           (idx, kind, message(1, number(1, stamp + idx)), payload))
        db.close()

    def test_default_clients_keep_separate_sessions_and_filter_noise(self):
        self.claude("same", "Use short names", uuid="same-message")
        self.codex("active/sessions/same.jsonl", "Use short names")
        self.agy("same", "Use short names")
        self.claude("foreign", "FOREIGN CLAUDE", cwd=str(self.home / "other"))
        self.claude("headless", "WORKER CLAUDE", entrypoint="sdk-cli")
        self.codex("active/sessions/foreign.jsonl", "FOREIGN CODEX", cwd=str(self.home / "other"))
        self.codex("active/sessions/headless.jsonl", "WORKER CODEX", source="exec")
        self.agy("foreign", "FOREIGN AGY", cwd=self.home / "other")
        self.agy("headless", "WORKER AGY", mode="headless")
        run, summary, stderr = self.scan("--since", "2026-12-19")
        self.assertEqual(stderr, "")
        self.assertEqual(run["sessions"], 3)
        for client in ("claude", "codex", "antigravity"):
            self.assertIn(f"[{client}] USER: Use short names", summary)
        self.assertIn("[codex] ASSISTANT: Noted, extra context", summary)
        self.assertIn("[antigravity] ASSISTANT: Noted by agy", summary)
        for hidden in ("FOREIGN", "WORKER", "INJECTED", "HIDDEN REASONING"):
            self.assertNotIn(hidden, summary)

    def test_due_counts_the_same_cleaned_clients_without_writing_a_review(self):
        from test_memory_due import memory_due

        (self.ws / ".orchestration").mkdir()
        self.claude("human", "x" * 7000 + "<system-reminder>hide</system-reminder>")
        self.claude("worker", "x" * 50000, entrypoint="sdk-cli")
        self.codex("active/sessions/human.jsonl", "x" * 7000)
        self.codex("active/sessions/worker.jsonl", "x" * 50000, source="exec")
        log = self.agy("human", "x" * 7000)
        self.agy("worker", "x" * 50000, mode="headless")
        now = datetime.fromisoformat(STAMP.replace("Z", "+00:00")) + timedelta(days=1)
        with patch.dict(os.environ, self.env), patch.object(memory_due.time, "time", return_value=now.timestamp()), \
                patch.object(memory_due, "_has_claude", return_value=True):
            memory_due._count(self.ws)
            self.assertIn("21,032", memory_due.notice(self.ws, language="en"))
            with log.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT",
                                         "timestamp": STAMP, "content": "x" * 10000}) + "\n")
            with patch.object(memory_due.time, "time", return_value=(now + timedelta(days=1)).timestamp()):
                memory_due._count(self.ws)
                self.assertIn("31,032", memory_due.notice(self.ws, language="en"))
        audit = self.ws / ".orchestration/memory-audit"
        self.assertEqual([path.name for path in audit.iterdir()], ["state"])
        for path in (audit / "state").iterdir():
            self.assertNotIn(b"x" * 70, path.read_bytes())

    def test_codex_homes_limits_and_cursor(self):
        source = self.codex("active/sessions/active.jsonl", "Active pin 1234567 and extra words")
        default = self.codex(".codex/archived_sessions/default.jsonl", "Default home")
        if shutil.which("zstd"):
            subprocess.run(["zstd", "-q", str(default)], check=True)
            default.unlink()
        self.codex("seat/sessions/pool.jsonl", "Pool home")
        config = self.ws / ".orchestration/codex-pool.json"
        config.parent.mkdir()
        config.write_text(json.dumps({"thresholds": {"five_hour": 80, "weekly": 80},
                                      "homes": [{"name": "seat", "path": str(self.home / "seat"),
                                                 "tier": "personal"}]}),
                          encoding="utf-8")
        self.agy("unused", "Antigravity text")
        self.codex("active/archived_sessions/copy.jsonl", "Active pin 1234567 and extra words", id="active")
        options = ("--client", "codex", "--user-limit", "23", "--assistant-limit", "5")
        run, summary, stderr = self.scan(*options, "--since", "2026-12-19")
        self.assertEqual(stderr, "")
        self.assertEqual(run["sessions"], 3)
        for expected in ("Active pin [REDACTED] a [...]", "Default home", "Pool home", "ASSISTANT: Noted"):
            self.assertIn(expected, summary)
        for hidden in ("extra words", "1234567", "extra context", "Antigravity text"):
            self.assertNotIn(hidden, summary)
        self.run_cli("--close", run["summary_path"])
        self.assertEqual(self.scan(*options)[0]["sessions"], 0)
        with source.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(self.event("user_message", "Late correction")) + "\n")
        run, summary, _ = self.scan(*options)
        self.assertEqual(run["sessions"], 1)
        self.assertIn("Late correction", summary)
        self.assertNotIn("Active pin", summary)
        self.run_cli("--clean", run["summary_path"])
        run, summary, _ = self.scan(*options)
        self.assertIn("Late correction", summary)
        self.run_cli("--close", run["summary_path"])
        self.assertEqual(self.scan(*options)[0]["sessions"], 0)

    def test_antigravity_cursor_tracks_the_transcript(self):
        log = self.agy("local", "Initial 987654321 text")
        options = ("--client", "antigravity", "--assistant-limit", "0")
        run, summary, _ = self.scan(*options, "--since", "2026-12-19")
        self.assertIn("USER: Initial [REDACTED] text", summary)
        self.assertNotIn("Noted by agy", summary)
        self.run_cli("--close", run["summary_path"])
        with log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "timestamp": STAMP,
                                     "content": "Late Antigravity correction"}) + "\n")
        run, summary, _ = self.scan(*options)
        self.assertIn("Late Antigravity correction", summary)
        self.assertNotIn("Initial", summary)
        self.run_cli("--close", run["summary_path"])
        self.assertEqual(self.scan(*options)[0]["sessions"], 0)

    def test_antigravity_conversation_ids_distinguish_transcripts(self):
        self.agy("conv-1234", "Use short names", uuid="same-message")
        self.agy("conv-5678", "Use short names", uuid="same-message")
        run, summary, _ = self.scan("--client", "antigravity", "--since", "2026-12-19")
        self.assertEqual(run["sessions"], 2)
        self.assertIn("## Session conv-123 [antigravity]", summary)
        self.assertIn("## Session conv-567 [antigravity]", summary)
        self.assertEqual(summary.count("[antigravity] USER: Use short names"), 2)

    def test_antigravity_desktop_uses_any_workspace_folder(self):
        database = self.agy_database("desktop", desktop=True, mode=None, folders=(self.home / "elsewhere", self.ws))
        self.agy_log(database.parent.parent, "desktop", {
            "type": "USER_INPUT", "source": "USER_EXPLICIT", "timestamp": STAMP, "content": "Desktop correction",
        })
        self.agy("desktop-copy", "Copied correction", desktop=True)
        self.agy("desktop-copy", "Copied correction")
        self.agy("foreign-desktop", "Foreign desktop", desktop=True, cwd=self.home / "elsewhere")
        run, summary, _ = self.scan("--client", "antigravity", "--since", "2026-12-19")
        self.assertEqual(run["sessions"], 2)
        self.assertIn("USER: Desktop correction", summary)
        self.assertEqual(summary.count("USER: Copied correction"), 1)
        self.assertNotIn("Foreign desktop", summary)

    def test_antigravity_cli_uses_mode_and_history(self):
        self.agy("interactive", "Interactive correction")
        old = self.agy("old", "History correction", db_mode=None)
        with sqlite3.connect(old.parents[4] / "conversations/old.db") as db:
            db.execute("DROP TABLE trajectory_meta")
        db.close()
        self.agy("unknown", "Unknown correction", db_mode=None)
        self.agy("headless", "Worker correction", db_mode=2)
        self.log(".gemini/antigravity-cli/history.jsonl", [{"conversationId": "old"}, {"conversationId": "headless"}])
        run, summary, _ = self.scan("--client", "antigravity", "--since", "2026-12-19")
        self.assertEqual(run["sessions"], 2)
        self.assertEqual(run["unknown_antigravity_mode"], 1)
        self.assertIn("USER: Interactive correction", summary)
        self.assertIn("USER: History correction", summary)
        self.assertNotIn("Unknown correction", summary)
        self.assertNotIn("Worker correction", summary)
        self.assertEqual(summary.count("Skipped 1 Antigravity CLI session with unknown mode."), 1)

    def test_antigravity_counts_legacy_files_and_damaged_databases(self):
        for folder in ("antigravity", "antigravity-cli"):
            path = self.home / f".gemini/{folder}/conversations"
            path.mkdir(parents=True)
            (path / "old.pb").write_bytes(b"opaque")
            (path / "broken.db").write_bytes(b"broken")
        run, summary, _ = self.scan("--client", "antigravity", "--since", "2026-12-19")
        self.assertEqual(run["sessions"], 0)
        self.assertEqual((run["legacy_antigravity"], run["unreadable_antigravity"]), (2, 2))
        self.assertEqual(summary.count("Skipped 2 legacy Antigravity files with unknown projects."), 1)
        self.assertEqual(summary.count("Skipped 2 unreadable Antigravity databases."), 1)

    def test_antigravity_falls_back_to_database_text_and_times(self):
        for name, transcript in (("missing", None), ("unreadable", b"invalid JSON\n"), ("directory", b"")):
            database = self.agy_database(name, steps=(
                (0, 14, "Before cutoff"), (1, 14, f"<system-reminder>hide</system-reminder>{name} Türkçe 1234567 " + "x" * 400 + " tail"),
                (2, 15, "Reply as context"), (3, 16, "Tool output"),
            ))
            if transcript is not None:
                path = self.agy_log(database.parent.parent, name)
                if transcript:
                    path.write_bytes(transcript)
                else:
                    path.unlink()
                    path.mkdir()
        options = ("--client", "antigravity", "--since", STAMP, "--assistant-limit", "5")
        run, summary, _ = self.scan(*options)
        self.assertEqual(run["sessions"], 3)
        for name in ("missing", "unreadable", "directory"):
            self.assertIn(f"[2026-12-20T12:00] [antigravity] USER: {name} Türkçe [REDACTED] " + "x" * 400 + " tail", summary)
        self.assertEqual(summary.count("ASSISTANT: Reply"), 3)
        for hidden in ("Before cutoff", "hide", "1234567", "as context", "Tool output"):
            self.assertNotIn(hidden, summary)
        run, summary, _ = self.scan(*options, "--user-limit", "10")
        self.assertIn("USER: missing Tü [...]", summary)
        self.assertEqual(sorted(database.parent.iterdir()), sorted(database.parent.glob("*.db")))

    def test_antigravity_database_cursor_follows_later_transcript(self):
        database = self.agy_database("switch", steps=((0, 14, "First correction"), (1, 15, "Old reply")))
        options = ("--client", "antigravity")
        run, summary, _ = self.scan(*options, "--since", "2026-12-19")
        self.assertIn("USER: First correction", summary)
        self.run_cli("--close", run["summary_path"])
        self.agy_steps(database, (2, 14, "Appended to database"))
        run, summary, _ = self.scan(*options)
        self.assertIn("USER: Appended to database", summary)
        self.assertNotIn("First correction", summary)
        self.run_cli("--close", run["summary_path"])
        root = database.parent.parent
        path = self.agy_log(root, "switch", *[
            {"type": kind, "source": source, "timestamp": f"2026-12-20T12:00:0{idx}.123+00:00",
             "content": content, "uuid": f"message-{idx}"}
            for idx, (kind, source, content) in enumerate((
                ("USER_INPUT", "USER_EXPLICIT", "First correction"), ("PLANNER_RESPONSE", "MODEL", "Old reply"),
                ("USER_INPUT", "USER_EXPLICIT", "Appended to database"), ("USER_INPUT", "USER_EXPLICIT", "New from transcript"),
            ))
        ])
        self.agy_steps(database, (3, 14, "New from transcript"))
        run, summary, _ = self.scan(*options)
        self.assertEqual(run["sessions"], 1)
        self.assertEqual(summary.count("USER: New from transcript"), 1)
        for hidden in ("First correction", "Old reply", "Appended to database"):
            self.assertNotIn(hidden, summary)
        self.run_cli("--close", run["summary_path"])
        path.unlink()
        self.assertEqual(self.scan(*options)[0]["sessions"], 0)

    def test_links_above_log_roots_are_allowed_and_links_inside_are_skipped(self):
        alias = self.home / "alias"
        create_symlink_or_skip(self, alias, self.home, is_dir=True)
        self.env.update(HOME=str(alias), USERPROFILE=str(alias), CODEX_HOME=str(alias / "active"))
        codex = self.codex("active/sessions/local.jsonl", "Local Codex log")
        linked_codex = self.codex("outside/linked.jsonl", "Linked Codex log")
        create_symlink_or_skip(self, codex.with_name("linked.jsonl"), linked_codex)
        self.agy("local", "Local Antigravity log")
        logs = self.agy("linked", "Linked Antigravity log").parent
        target = logs.rename(logs.with_name("elsewhere"))
        create_symlink_or_skip(self, logs, target, is_dir=True)

        for client, name in (("codex", "Codex"), ("antigravity", "Antigravity")):
            with self.subTest(client=client):
                run, summary, stderr = self.scan("--client", client, "--since", "2026-12-19")
                self.assertEqual(stderr, "")
                self.assertEqual((run["sessions"], run["skipped_links"]), (1, 1))
                self.assertIn(f"Local {name} log", summary)
                self.assertNotIn(f"Linked {name} log", summary)

    def test_missing_client_is_silent_and_standalone_has_one_notice(self):
        self.claude("human", "Keep this")
        for client in ("codex", "antigravity"):
            run, _, stderr = self.scan("--client", client, "--since", "2026-12-19")
            self.assertEqual((run["sessions"], stderr), (0, ""))
        standalone = self.home / "extract_transcripts.py"
        shutil.copyfile(SCRIPT, standalone)
        self.codex("active/sessions/ignored.jsonl", "Ignored")
        run, summary, stderr = self.scan("--since", "2026-12-19", script=standalone)
        self.assertEqual(run["sessions"], 1)
        self.assertIn("Keep this", summary)
        self.assertNotIn("Ignored", summary)
        self.assertEqual(stderr.splitlines(), ["Benchmark helpers are unavailable. Reading Claude Code only."])
