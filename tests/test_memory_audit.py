"""Unit tests for the qb-memory offline transcript extractor (extract_transcripts.py)."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "skills" / "qb-memory" / "scripts" / "extract_transcripts.py"
SKILL_MD = REPO_ROOT / "skills" / "qb-memory" / "SKILL.md"


def run_cli(*args):
    cmd = [sys.executable, "-I", "-B", str(SCRIPT), *args]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")


def iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def write_jsonl(path: Path, records):
    lines = [json.dumps(rec, ensure_ascii=False) for rec in records]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def make_msg(ts: str, msg_type: str, content, **extra):
    rec = {
        "timestamp": ts,
        "type": msg_type,
        "message": {"content": content},
    }
    rec.update(extra)
    return rec


def queued(ts, prompt, kind="human", **extra):
    return {
        "timestamp": ts,
        "type": "attachment",
        "attachment": {"type": "queued_command", "prompt": prompt, "origin": {"kind": kind}, **extra},
    }


def create_symlink_or_skip(
    test_case: unittest.TestCase, link_path: Path, target_path: Path, is_dir: bool = False
):
    try:
        os.symlink(str(target_path), str(link_path), target_is_directory=is_dir)
    except (OSError, NotImplementedError) as exc:
        if sys.platform == "win32":
            test_case.skipTest(f"Symlink creation unavailable on Windows runner: {exc}")
        raise


class MemoryAuditTests(unittest.TestCase):
    def test_isolated_help_exits_zero(self):
        res = run_cli("--help")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--list", res.stdout)
        self.assertIn("--project", res.stdout)
        self.assertIn("--out-dir", res.stdout)
        self.assertIn("--close", res.stdout)
        self.assertIn("--clean", res.stdout)
        self.assertNotIn("ModuleNotFoundError", res.stderr)

    def test_skill_frontmatter_and_attribution(self):
        text = SKILL_MD.read_text(encoding="utf-8")
        self.assertIn("name: qb-memory", text)
        self.assertIn("disable-model-invocation: true", text)
        self.assertIn('argument-hint: "[optional --since YYYY-MM-DD]"', text)
        self.assertIn("avenoxai/avenoxbeyin", text)
        self.assertIn("MIT", text)

    def test_skill_fits_review_budget(self):
        self.assertLessEqual(len(SKILL_MD.read_bytes()), 7 * 1024)

    def test_list_projects_skips_empty_and_symlinked_dirs(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "projects"
            root.mkdir()
            valid = root / "-Users-dev-alpha"
            valid.mkdir()
            write_jsonl(
                valid / "sess1111.jsonl",
                [make_msg(iso_z(now - timedelta(hours=1)), "user", "hello")],
            )
            (root / "-Users-dev-empty").mkdir()

            outside = Path(tmp) / "outside-project"
            outside.mkdir()
            write_jsonl(
                outside / "sess2222.jsonl",
                [make_msg(iso_z(now - timedelta(hours=1)), "user", "secret")],
            )
            linked = root / "-Users-dev-linked"
            try:
                os.symlink(str(outside), str(linked), target_is_directory=True)
            except (OSError, NotImplementedError):
                pass

            res = run_cli("--list", "--projects-dir", str(root))
            self.assertEqual(res.returncode, 0, res.stderr)
            rows = json.loads(res.stdout)
            self.assertEqual([r["project"] for r in rows], ["-Users-dev-alpha"])
            self.assertEqual(rows[0]["sessions"], 1)

    def test_basic_is_a_secret_only_before_credentials(self):
        with patch.object(sys, "path", [str(SCRIPT.parent), *sys.path]):
            import extract_transcripts as ext

        text = "Allow basic auth on /api, basic authentication and basic tests in python3.9."
        self.assertEqual(ext.sanitize_text(text), text)
        for text in ("Authorization: Basic c2VjcmV0", "curl with basic dXNlcjpwYXNzd29yZA== now", "Bearer hidden",
                     'HTTP_AUTHORIZATION="Basic dXNlcjpwd2Q="', "The value is Basic YWxpY2U6c2VjcmV0."):
            self.assertIn("[REDACTED]", ext.sanitize_text(text))
            self.assertNotRegex(ext.sanitize_text(text), "c2Vj|dXNl|YWxp|hidden")

    def test_extract_redacts_secrets_and_filters_noise(self):
        now = datetime.now(timezone.utc)
        since_day = (now - timedelta(days=1)).strftime("%Y-%m-%d")
        t_base = now - timedelta(hours=2)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "projects"
            out_dir = Path(tmp) / "audit-out"
            project = "-Users-dev-demo"
            proj_dir = root / project
            proj_dir.mkdir(parents=True)

            # Subagent transcript in subdirectory must be ignored.
            sub_dir = proj_dir / "subagents"
            sub_dir.mkdir()
            write_jsonl(
                sub_dir / "sub9999.jsonl",
                [make_msg(iso_z(t_base + timedelta(minutes=1)), "user", "SUBAGENT_SHOULD_NOT_APPEAR")],
            )

            records = [
                # Meta, sidechain, compact summary -> all skipped.
                make_msg(iso_z(t_base + timedelta(minutes=1)), "user", "META_SKIP", isMeta=True),
                make_msg(iso_z(t_base + timedelta(minutes=2)), "user", "SIDECHAIN_SKIP", isSidechain=True),
                make_msg(iso_z(t_base + timedelta(minutes=3)), "assistant", "COMPACT_SKIP", isCompactSummary=True),
                # Hook chatter -> skipped.
                make_msg(iso_z(t_base + timedelta(minutes=4)), "user", "PreToolUse hook blocked command"),
                make_msg(iso_z(t_base + timedelta(minutes=5)), "user", "Stop hook feedback: check tests"),
                # System reminder + IDE/command tags + secrets -> stripped/redacted.
                make_msg(
                    iso_z(t_base + timedelta(minutes=6)),
                    "user",
                    "<system-reminder>HIDDEN_SYSTEM</system-reminder>"
                    "<ide_opened_file>HIDDEN_IDE</ide_opened_file>"
                    "<command-name>/test</command-name>"
                    "<local-command-stdout>HIDDEN_CMD</local-command-stdout>"
                    "Keys: sk-proj1234567890abcdef "
                    "ghp_1234567890abcdefghij1234 "
                    "github_pat_1234567890abcdefghij1234 "
                    "AIzaSyD1234567890abcdefghij1234567890 "
                    "AKIAIOSFODNN7EXAMPLE "
                    "xoxb-1234567890-abcdef "
                    "pin 987654321 ok",
                ),
                # Structured assistant list content (only type=="text" kept; tool_use ignored).
                make_msg(
                    iso_z(t_base + timedelta(minutes=7)),
                    "assistant",
                    [
                        {"type": "tool_use", "text": "TOOL_SHOULD_SKIP"},
                        {"type": "text", "text": "Confirmed rule with account 123456789."},
                    ],
                ),
            ]
            write_jsonl(proj_dir / "abcdef12-3456.jsonl", records)

            res = run_cli(
                f"--project={project}",
                "--out-dir",
                str(out_dir),
                "--projects-dir",
                str(root),
                "--since",
                since_day,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            payload = json.loads(res.stdout)
            self.assertEqual(payload["sessions"], 1)
            self.assertEqual(payload["source"], "since")
            self.assertEqual(payload["skipped_links"], 0)
            self.assertIsNotNone(payload["review_note"])

            summary_path = Path(payload["summary_path"])
            self.assertTrue(summary_path.is_file())
            if os.name != "nt":
                run_dir_mode = stat.S_IMODE(summary_path.parent.lstat().st_mode)
                self.assertEqual(run_dir_mode, 0o700)
                file_mode = stat.S_IMODE(summary_path.lstat().st_mode)
                self.assertEqual(file_mode, 0o600)

            summary = summary_path.read_text(encoding="utf-8")
            self.assertIn("## Session abcdef12", summary)
            self.assertIn(
                "USER: Keys: [REDACTED] [REDACTED] [REDACTED] [REDACTED] [REDACTED] [REDACTED] pin [REDACTED] ok",
                summary,
            )
            self.assertIn("ASSISTANT: Confirmed rule with account [REDACTED].", summary)

            for forbidden in (
                "SUBAGENT_SHOULD_NOT_APPEAR",
                "META_SKIP",
                "SIDECHAIN_SKIP",
                "COMPACT_SKIP",
                "PreToolUse hook",
                "Stop hook",
                "HIDDEN_SYSTEM",
                "HIDDEN_IDE",
                "HIDDEN_CMD",
                "TOOL_SHOULD_SKIP",
                "sk-proj1234567890abcdef",
                "ghp_1234567890abcdefghij1234",
                "github_pat_1234567890abcdefghij1234",
                "AIzaSyD1234567890abcdefghij1234567890",
                "AKIAIOSFODNN7EXAMPLE",
                "xoxb-1234567890-abcdef",
                "987654321",
                "123456789",
            ):
                self.assertNotIn(forbidden, summary)

            clean_res = run_cli("--clean", str(summary_path))
            self.assertEqual(clean_res.returncode, 0, clean_res.stderr)
            self.assertFalse(summary_path.parent.exists())

    def test_symlink_and_invalid_project_name_refusal(self):
        now = datetime.now(timezone.utc)
        since_day = (now - timedelta(days=1)).strftime("%Y-%m-%d")
        t_msg = iso_z(now - timedelta(hours=1))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "projects"
            out_dir = Path(tmp) / "audit-out"
            root.mkdir()

            for bad_name in ("../escape", "a/b", "proj*", "proj?", "proj[1]", "."):
                with self.subTest(bad_name=bad_name):
                    res = run_cli(
                        f"--project={bad_name}",
                        "--out-dir",
                        str(out_dir),
                        "--projects-dir",
                        str(root),
                    )
                    self.assertNotEqual(res.returncode, 0)
                    self.assertIn("Invalid project name", res.stderr)

            # Symlinked project directory must be refused.
            real_outside = Path(tmp) / "outside-proj"
            real_outside.mkdir()
            write_jsonl(
                real_outside / "sess1.jsonl",
                [make_msg(t_msg, "user", "outside message")],
            )
            linked_proj = root / "-Users-dev-symlinked"
            create_symlink_or_skip(self, linked_proj, real_outside, is_dir=True)

            sym_proj_res = run_cli(
                "--project=-Users-dev-symlinked",
                "--out-dir",
                str(out_dir),
                "--projects-dir",
                str(root),
                "--since",
                since_day,
            )
            self.assertNotEqual(sym_proj_res.returncode, 0)
            self.assertIn("symlink", sym_proj_res.stderr.lower())

            # Symlinked .jsonl file inside a valid project directory must be skipped & counted.
            legit_proj = root / "-Users-dev-legit"
            legit_proj.mkdir()
            write_jsonl(
                legit_proj / "real.jsonl",
                [make_msg(t_msg, "user", "legit message")],
            )
            secret_file = Path(tmp) / "secret.jsonl"
            write_jsonl(
                secret_file,
                [make_msg(t_msg, "user", "LEAKED_SYMLINK_CONTENT")],
            )
            create_symlink_or_skip(self, legit_proj / "linked.jsonl", secret_file, is_dir=False)

            res = run_cli(
                "--project=-Users-dev-legit",
                "--out-dir",
                str(out_dir),
                "--projects-dir",
                str(root),
                "--since",
                since_day,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            payload = json.loads(res.stdout)
            self.assertEqual(payload["sessions"], 1)
            self.assertEqual(payload["skipped_links"], 1)
            summary_path = Path(payload["summary_path"])
            summary = summary_path.read_text(encoding="utf-8")
            self.assertIn("legit message", summary)
            self.assertNotIn("LEAKED_SYMLINK_CONTENT", summary)

            clean_res = run_cli("--clean", str(summary_path))
            self.assertEqual(clean_res.returncode, 0, clean_res.stderr)

    def test_cursor_advances_on_close_and_preserves_on_clean_plus_same_day_numbering(self):
        now = datetime.now(timezone.utc)
        since_0 = iso_z(now - timedelta(hours=4))
        t1 = iso_z(now - timedelta(hours=3))
        t2 = iso_z(now - timedelta(hours=2))
        t3 = iso_z(now - timedelta(hours=1))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "projects"
            out_dir = Path(tmp) / "audit-out"
            project = "-Users-dev-cursor-test"
            proj_dir = root / project
            proj_dir.mkdir(parents=True)

            write_jsonl(
                proj_dir / "sess0001.jsonl",
                [
                    make_msg(t1, "user", "First session preference"),
                    make_msg(t2, "assistant", "Noted first preference"),
                ],
            )

            # Run 1: extract, then abort via --clean -> cursor must NOT exist, note preserved.
            r1 = run_cli(
                f"--project={project}",
                "--out-dir",
                str(out_dir),
                "--projects-dir",
                str(root),
                "--since",
                since_0,
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            p1 = json.loads(r1.stdout)
            note1 = Path(p1["review_note"])
            summary1 = Path(p1["summary_path"])
            self.assertTrue(note1.is_file())
            self.assertFalse(note1.stem.endswith("-2"))

            clean1 = run_cli("--clean", str(summary1))
            self.assertEqual(clean1.returncode, 0, clean1.stderr)
            clean1_data = json.loads(clean1.stdout)
            self.assertTrue(clean1_data["dir_removed"])
            self.assertEqual(clean1_data["review_note"]["status"], "preserved")
            self.assertTrue(note1.is_file())
            self.assertFalse((out_dir / "state").exists())

            # Run 2 (same day): cursor still absent -> extracts same session again, creates `-2.md`.
            r2 = run_cli(
                f"--project={project}",
                "--out-dir",
                str(out_dir),
                "--projects-dir",
                str(root),
                "--since",
                since_0,
            )
            self.assertEqual(r2.returncode, 0, r2.stderr)
            p2 = json.loads(r2.stdout)
            note2 = Path(p2["review_note"])
            summary2 = Path(p2["summary_path"])
            self.assertEqual(p2["sessions"], 1)
            self.assertTrue(note2.is_file())
            self.assertTrue(note2.name.endswith("-2.md"), f"Expected -2.md suffix, got {note2.name}")
            self.assertTrue(note1.is_file(), "First review note must remain intact")

            # Close Run 2 -> advances per-project cursor and removes temp dir.
            close2 = run_cli("--close", str(summary2))
            self.assertEqual(close2.returncode, 0, close2.stderr)
            close2_data = json.loads(close2.stdout)
            self.assertTrue(close2_data["dir_removed"])
            self.assertEqual(close2_data["cursor"]["timestamp"], t2)
            state_files = list((out_dir / "state").glob("*.json"))
            self.assertEqual(len(state_files), 1)
            cursor_json = json.loads(state_files[0].read_text(encoding="utf-8"))
            self.assertEqual(cursor_json["schema"], 1)
            self.assertEqual(cursor_json["project"], project)
            self.assertEqual(cursor_json["timestamp"], t2)

            # Run 3 (using cursor, no newer messages): 0 sessions, NO review note created.
            r3 = run_cli(
                f"--project={project}",
                "--out-dir",
                str(out_dir),
                "--projects-dir",
                str(root),
            )
            self.assertEqual(r3.returncode, 0, r3.stderr)
            p3 = json.loads(r3.stdout)
            self.assertEqual(p3["source"], "cursor")
            self.assertEqual(p3["sessions"], 0)
            self.assertIsNone(p3["review_note"])
            summary3 = Path(p3["summary_path"])
            clean3 = run_cli("--clean", str(summary3))
            self.assertEqual(clean3.returncode, 0, clean3.stderr)

            # Add a newer session after cursor -> Run 4 extracts ONLY the new session and creates `-3.md`.
            write_jsonl(
                proj_dir / "sess0002.jsonl",
                [make_msg(t3, "user", "Second session follow-up")],
            )
            r4 = run_cli(
                f"--project={project}",
                "--out-dir",
                str(out_dir),
                "--projects-dir",
                str(root),
            )
            self.assertEqual(r4.returncode, 0, r4.stderr)
            p4 = json.loads(r4.stdout)
            self.assertEqual(p4["source"], "cursor")
            self.assertEqual(p4["sessions"], 1)
            note4 = Path(p4["review_note"])
            self.assertTrue(note4.name.endswith("-3.md"), f"Expected -3.md suffix, got {note4.name}")
            summary4 = Path(p4["summary_path"])
            summary4_text = summary4.read_text(encoding="utf-8")
            self.assertIn("Second session follow-up", summary4_text)
            self.assertNotIn("First session preference", summary4_text)

            close4 = run_cli("--close", str(summary4))
            self.assertEqual(close4.returncode, 0, close4.stderr)

    def _extract(self, project, out_dir, root, *extra):
        res = run_cli(
            f"--project={project}", "--out-dir", str(out_dir), "--projects-dir", str(root), *extra
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def _cursor_fixture(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        root = base / "projects"
        project = "cursor-regression"
        transcript = root / project / "session.jsonl"
        transcript.parent.mkdir(parents=True)
        return root, project, base / "audit-out", transcript

    def _run_extraction(self, root, project, out_dir, *extra):
        run = self._extract(project, out_dir, root, *extra)
        summary = Path(run["summary_path"])
        self.addCleanup(lambda: run_cli("--clean", str(summary)) if summary.exists() else None)
        return summary

    def _close_extraction(self, summary):
        closed = run_cli("--close", str(summary))
        self.assertEqual(closed.returncode, 0, closed.stderr)

    def test_review_hides_credentials_and_preserves_identifiers(self):
        root, project, out_dir, transcript = self._cursor_fixture()
        identifiers = "20261230 12345678-1234-4234-a567-123456789012 " + "abcdef1234567890abcd" * 2
        secrets = ["gsk_" + "a" * 40, "hf_" + "b" * 34, "sk_live_" + "c" * 24, "ya29." + "d" * 40,
                   "eyJ" + "a" * 20 + "." + "b" * 20 + "." + "c" * 20, "password=hidden",
                   "postgres://user:hide-me@db/name", "-----BEGIN PRIVATE KEY-----\r\nprivate-data\r\n-----END PRIVATE KEY-----"]
        write_jsonl(transcript, [make_msg("2026-12-20T12:00:00Z", "user", identifiers + "\n" + "\n".join(secrets))])
        summary = self._run_extraction(root, project, out_dir, "--since", "2026-12-19").read_text(encoding="utf-8")
        for value in secrets[:5] + ["hidden", "hide-me", "private-data", "PRIVATE KEY"]:
            with self.subTest(value=value):
                self.assertNotIn(value, summary)
        self.assertIn(identifiers, summary)
        self.assertEqual(summary.count("[REDACTED]"), len(secrets))

    def test_bounded_review_closes_only_the_oldest_portion(self):
        root, project, out_dir, transcript = self._cursor_fixture()
        write_jsonl(transcript, [
            make_msg("2026-12-20T12:00:00Z", "user", "First correction " + "x" * 45),
            make_msg("2026-12-20T12:02:00Z", "assistant", "Third reply " + "x" * 45),
        ])
        other = transcript.with_name("other.jsonl")
        write_jsonl(other, [make_msg("2026-12-20T12:01:00Z", "user", "Second correction " + "x" * 45)])
        os.utime(transcript, (other.stat().st_mtime + 30,) * 2)
        for expected, remaining in (("First correction", 2), ("Second correction", 1), ("Third reply", 0)):
            run = self._extract(project, out_dir, root, "--max-chars", "130",
                                *(('--since', '2026-12-19') if expected == "First correction" else ()))
            summary = Path(run["summary_path"])
            self.addCleanup(lambda path=summary: run_cli("--clean", str(path)) if path.exists() else None)
            self.assertLessEqual(run["chars"], 130)
            self.assertEqual(run["remaining_messages"], remaining)
            self.assertIn(expected, summary.read_text(encoding="utf-8"))
            self._close_extraction(summary)
        run = self._extract(project, out_dir, root, "--max-chars", "130")
        self.assertEqual(run["sessions"], 0)
        self.assertEqual(run_cli("--clean", run["summary_path"]).returncode, 0)

    def test_skill_accepts_one_ok_with_a_clear_apply_boundary(self):
        text = SKILL_MD.read_text(encoding="utf-8")
        self.assertLessEqual(len(text.encode("utf-8")), 7135)
        for instruction in ("ask status", "--max-chars", "backup", "seal", "for you to decide", "--by manager"):
            self.assertIn(instruction, text.lower())

    def test_only_human_sessions_support_a_rule(self):
        root, project, out_dir, transcript = self._cursor_fixture()
        ts = "2026-12-20T12:00:00Z"
        write_jsonl(transcript, [
            queued(ts, [{"type": "text", "text": "Use short names 123456"}, {"type": "tool_result", "text": "skip"}]),
            make_msg(ts, "assistant", "Understood"),
        ])
        write_jsonl(transcript.with_name("other.jsonl"), [
            make_msg(ts, "user", "Use short names", textNotTyped=True, mayNotBeTyped=True),
        ])
        noise = [make_msg(ts, "assistant", "skip")]
        for kind in ("agent", "task", "task-notification", "peer", "coordinator"):
            noise.extend([queued(ts, "skip", kind), make_msg(ts, "user", "skip", origin={"kind": kind})])
        for flag in ("isMeta", "isSynthetic", "isSidechain", "isCompactSummary", "hostSaysNotTyped",
                     "textNotTyped", "mayNotBeTyped"):
            noise.extend([make_msg(ts, "user", "skip", **{flag: True}), queued(ts, "skip", **{flag: True}),
                          {**queued(ts, "skip"), flag: True}])
        write_jsonl(transcript.with_name("noise.jsonl"), noise)
        summary = self._run_extraction(root, project, out_dir, "--since", "2026-12-19")
        text = summary.read_text(encoding="utf-8")
        self.assertIn("USER: Use short names [REDACTED]", text)
        self.assertIn("ASSISTANT: Understood", text)
        self.assertEqual(text.count("USER: Use short names"), 2)
        self.assertIn("2 sessions", text)
        self.assertNotIn("skip", text)

    def test_client_notices_and_unknown_origins_are_not_operator_text(self):
        root, project, out_dir, transcript = self._cursor_fixture()
        ts = "2026-12-20T12:00:00Z"
        write_jsonl(transcript, [
            make_msg(ts, "user", "[Request interrupted by user]"),
            make_msg(ts, "user", "[Request interrupted by user for tool use]"),
            make_msg(ts, "user", "Another Claude session sent a message: hidden"),
            queued(ts, "Another Claude session sent a message: hidden"),
            make_msg(ts, "user", "hidden", origin={"kind": "future"}),
            queued(ts, "hidden", "future"),
            queued(ts, "hidden", "task-notification"),
            queued("2026-12-18T12:00:00Z", "hidden", "future"),
            make_msg(ts, "user", "Explain [Request interrupted by user]"),
        ])
        run = self._extract(project, out_dir, root, "--since", "2026-12-19")
        summary = Path(run["summary_path"])
        text = summary.read_text(encoding="utf-8")
        self._close_extraction(summary)
        self.assertEqual(text.count("USER:"), 1)
        self.assertIn("USER: Explain [Request interrupted by user]", text)
        self.assertNotIn("hidden", text + json.dumps(run))
        self.assertEqual(run["skipped_unknown_origins"], 2)
        self.assertIn("Skipped 2 rows with unknown origin", text)

    def test_queued_copies_pair_once_before_redaction(self):
        root, project, out_dir, transcript = self._cursor_fixture()
        ts = "2026-12-20T12:00:00Z"
        write_jsonl(transcript, [
            queued(ts, "pair"), make_msg("2026-12-20T12:00:05Z", "user", "pair", uuid="copy"),
            queued(ts, "pair"),
            make_msg(ts, "user", "reverse"), queued(ts, "reverse"),
            queued(ts, "later"), make_msg("2026-12-20T12:00:06Z", "user", "later"),
            queued(ts, "Order 111111"), make_msg(ts, "user", "Order 222222"),
            {**queued(ts, "separate"), "sessionId": "a"}, make_msg(ts, "user", "separate", sessionId="b"),
            queued(ts, "again"), make_msg(ts, "assistant", "OK"), make_msg(ts, "user", "again"),
            queued(ts, "repeat"), queued(ts, "repeat"),
        ])
        text = self._run_extraction(root, project, out_dir, "--since", "2026-12-19").read_text(encoding="utf-8")
        self.assertEqual(text.count("USER: reverse"), 1)
        for prompt in ("pair", "later", "Order [REDACTED]", "separate", "again", "repeat"):
            self.assertEqual(text.count("USER: " + prompt), 2, prompt)

    def test_queued_copy_across_close_and_rewrite(self):
        root, project, out_dir, transcript = self._cursor_fixture()
        ts = "2026-12-20T12:00:00Z"
        rows = [queued(ts, "old"), {**queued("2026-12-20T12:00:01Z", "new"), "uuid": "queued"}]
        write_jsonl(transcript, rows)
        first = self._run_extraction(root, project, out_dir, "--since", ts)
        text = first.read_text(encoding="utf-8")
        self.assertIn("USER: new", text)
        self.assertNotIn("USER: old", text)
        self._close_extraction(first)
        cursor_path = next((out_dir / "state").glob("*.json"))
        cursor = json.loads(cursor_path.read_text(encoding="utf-8"))
        self.assertIn("id:queued", cursor["seen_ids"])
        self.assertEqual(cursor["files"][transcript.name]["offset"], transcript.stat().st_size)
        copy = make_msg("2026-12-20T12:00:02Z", "user", "new", uuid="copy")
        write_jsonl(transcript, rows + [copy, queued(ts, "late")])
        second = self._run_extraction(root, project, out_dir)
        text = second.read_text(encoding="utf-8")
        self.assertNotIn("USER: new", text)
        self.assertIn("USER: late", text)
        self._close_extraction(second)
        write_jsonl(transcript, [copy, queued(ts, "late")])
        replay = self._run_extraction(root, project, out_dir)
        self.assertNotIn("## Session", replay.read_text(encoding="utf-8"))

    def test_old_cursor_rechecks_user_history_before_an_append(self):
        root, project, out_dir, transcript = self._cursor_fixture()
        ts = "2026-12-20T12:00:00Z"
        peer = make_msg(ts, "user", "peer", origin={"kind": "peer"}, uuid="p")
        write_jsonl(transcript, [peer])
        data = transcript.read_bytes()
        state = out_dir / "state"
        state.mkdir(parents=True)
        digest = hashlib.sha256(project.encode()).hexdigest()[:12]
        (state / f"{project}-{digest}.json").write_text(json.dumps({
            "schema": 1, "project": project, "timestamp": ts, "seen_ids": ["id:p"],
            "files": {transcript.name: {"offset": len(data), "has_user": True,
                                        "prefix_sha256": hashlib.sha256(data).hexdigest()}},
        }), encoding="utf-8")
        answer = make_msg(ts, "assistant", "response")
        write_jsonl(transcript, [peer, answer])
        summary = self._run_extraction(root, project, out_dir)
        self.assertNotIn("## Session", summary.read_text(encoding="utf-8"))
        self._close_extraction(summary)
        write_jsonl(transcript, [peer, answer, queued(ts, "real question")])
        text = self._run_extraction(root, project, out_dir).read_text(encoding="utf-8")
        self.assertIn("USER: real question", text)
        self.assertIn("ASSISTANT: response", text)
        self.assertNotIn("USER: peer", text)

    def test_old_fingerprint_does_not_hide_a_new_operator_repeat(self):
        root, project, out_dir, transcript = self._cursor_fixture()
        ts = "2026-12-20T12:00:00Z"
        original = make_msg(ts, "user", "continue")
        write_jsonl(transcript, [original])
        self._close_extraction(self._run_extraction(root, project, out_dir, "--since", "2026-12-19"))
        # The old scanner gave a peer the same fingerprint as an ordinary user.
        write_jsonl(transcript, [{**original, "origin": {"kind": "peer"}}, queued(ts, "wait"), original])
        text = self._run_extraction(root, project, out_dir).read_text(encoding="utf-8")
        self.assertEqual(text.count("USER: continue"), 1)
        self.assertEqual(text.count("USER: wait"), 1)

    def test_redacted_same_timestamp_rows_survive_append_and_rewrite(self):
        root, project, out_dir, transcript = self._cursor_fixture()
        args = (root, project, out_dir)
        rows = [make_msg("2026-12-20T12:00:00Z", "user", f"Check order {order}")
                for order in ("123456", "654321", "111111")]
        write_jsonl(transcript, rows[:2])
        first = self._run_extraction(*args, "--since", "2026-12-19")
        self.assertEqual(first.read_text(encoding="utf-8").count("Check order"), 2)
        self.assertNotIn("123456", first.read_text(encoding="utf-8"))
        self._close_extraction(first)
        with transcript.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(rows[2]) + "\n")
        appended = self._run_extraction(*args)
        self.assertEqual(appended.read_text(encoding="utf-8").count("Check order"), 1)
        self._close_extraction(appended)
        write_jsonl(transcript, [{"type": "meta"}] + rows)
        replay = self._run_extraction(*args)
        self.assertNotIn("Check order", replay.read_text(encoding="utf-8"))

    def test_rewritten_file_emits_unseen_messages_at_and_before_cursor(self):
        root, project, out_dir, transcript = self._cursor_fixture()
        already_seen = make_msg("2026-12-20T12:00:10Z", "user", "Reviewed opening", uuid="a")
        write_jsonl(transcript, [already_seen])
        self._close_extraction(self._run_extraction(root, project, out_dir, "--since", "2026-12-20"))

        replacement = transcript.with_suffix(".replace")
        unseen = (
            ("12:00:10", "Same timestamp message", "b"),
            ("12:00:05", "Earlier timestamp message", "c"),
            ("12:00:11", "Later timestamp message", "d"),
        )
        write_jsonl(replacement, [already_seen] + [
            make_msg(f"2026-12-20T{ts}Z", "assistant", content, uuid=ident)
            for ts, content, ident in unseen
        ])
        replacement.replace(transcript)
        summary = self._run_extraction(root, project, out_dir)
        output = summary.read_text(encoding="utf-8")
        for _, content, _ in unseen:
            self.assertEqual(output.count(content), 1)
        self.assertNotIn("Reviewed opening", output)
        self._close_extraction(summary)
        self.assertNotIn("## Session", self._run_extraction(root, project, out_dir).read_text(encoding="utf-8"))

    def test_same_size_rewrite_before_legacy_anchor_is_detected(self):
        root, project, out_dir, transcript = self._cursor_fixture()
        old = make_msg("2026-12-20T12:00:10Z", "user", "Original opening", uuid="a")
        tail = make_msg("2026-12-20T12:00:15Z", "assistant", "Reviewed padding " + "x" * 70000, uuid="tail")
        write_jsonl(transcript, [old, tail])
        self._close_extraction(self._run_extraction(root, project, out_dir, "--since", "2026-12-20"))
        original = transcript.read_bytes()
        before = transcript.stat()
        replacement = make_msg("2026-12-20T12:00:20Z", "user", "Replaced opening", uuid="b")
        write_jsonl(transcript, [replacement, tail])
        os.utime(transcript, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual(transcript.stat().st_ino, before.st_ino)
        self.assertEqual(transcript.stat().st_size, before.st_size)
        self.assertEqual(transcript.read_bytes()[-256:], original[-256:])

        summary = self._run_extraction(root, project, out_dir)
        output = summary.read_text(encoding="utf-8")
        self.assertIn("Replaced opening", output)
        self.assertNotIn("Reviewed padding", output)

    def test_unchanged_legacy_anchor_upgrades_on_close(self):
        root, project, out_dir, transcript = self._cursor_fixture()
        write_jsonl(transcript, [make_msg("2026-12-20T12:00:10Z", "user", "Reviewed opening", uuid="a")])
        self._close_extraction(self._run_extraction(root, project, out_dir, "--since", "2026-12-20"))
        cursor_path = next((out_dir / "state").glob("*.json"))
        cursor = json.loads(cursor_path.read_text(encoding="utf-8"))
        data = transcript.read_bytes()
        entry = cursor["files"][transcript.name]
        entry.pop("prefix_sha256", None)
        entry["anchor"] = hashlib.sha256(data[-256:]).hexdigest()[:32]
        cursor_path.write_text(json.dumps(cursor), encoding="utf-8")

        summary = self._run_extraction(root, project, out_dir)
        self.assertNotIn("## Session", summary.read_text(encoding="utf-8"))
        self._close_extraction(summary)
        updated = json.loads(cursor_path.read_text(encoding="utf-8"))["files"][transcript.name]
        self.assertEqual(updated["prefix_sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(updated["offset"], entry["offset"])

    def test_duplicate_unseen_identity_is_emitted_once_per_extraction(self):
        root, project, out_dir, transcript = self._cursor_fixture()
        write_jsonl(transcript, [make_msg("2026-12-20T12:00:10Z", "user", "Reviewed opening", uuid="a")])
        self._close_extraction(self._run_extraction(root, project, out_dir, "--since", "2026-12-20"))
        duplicate = make_msg("2026-12-20T12:00:11Z", "user", "Unseen duplicate message", uuid="b")
        with transcript.open("a", encoding="utf-8") as handle:
            handle.write((json.dumps(duplicate) + "\n") * 2)
        write_jsonl(transcript.with_name("other.jsonl"), [duplicate])

        summary = self._run_extraction(root, project, out_dir)
        self.assertEqual(summary.read_text(encoding="utf-8").count("Unseen duplicate message"), 1)
        self._close_extraction(summary)
        self.assertNotIn("## Session", self._run_extraction(root, project, out_dir).read_text(encoding="utf-8"))

    def test_old_transcript_user_history_allows_appended_assistant(self):
        root, project, out_dir, transcript = self._cursor_fixture()
        now = datetime.now(timezone.utc)
        old = now - timedelta(days=8)
        write_jsonl(transcript, [make_msg(iso_z(old), "user", "Old legitimate question", uuid="a")])
        os.utime(transcript, (old.timestamp(), old.timestamp()))
        write_jsonl(transcript.with_name("recent.jsonl"), [
            make_msg(iso_z(now - timedelta(hours=1)), "user", "Recent unrelated question", uuid="recent"),
        ])
        summary = self._run_extraction(root, project, out_dir)
        self.assertNotIn("Old legitimate question", summary.read_text(encoding="utf-8"))
        self._close_extraction(summary)

        with transcript.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(make_msg(iso_z(now), "assistant", "Fresh assistant response", uuid="b")) + "\n")
        summary = self._run_extraction(root, project, out_dir)
        output = summary.read_text(encoding="utf-8")
        self.assertIn("Fresh assistant response", output)
        self.assertNotIn("Old legitimate question", output)
        self._close_extraction(summary)
        cursor = json.loads(next((out_dir / "state").glob("*.json")).read_text(encoding="utf-8"))
        self.assertTrue(cursor["files"][transcript.name]["has_user"])

    def test_explicit_since_close_leaves_unreviewed_messages_for_incremental_run(self):
        for mode in ("empty", "nonempty", "legacy"):
            with self.subTest(mode=mode):
                root, project, out_dir, transcript = self._cursor_fixture()
                write_jsonl(transcript, [
                    make_msg("2026-12-20T12:00:10Z", "user", "Reviewed opening", uuid="a"),
                ])
                self._close_extraction(self._run_extraction(root, project, out_dir, "--since", "2026-12-20"))
                cursor_path = next((out_dir / "state").glob("*.json"))
                saved = json.loads(cursor_path.read_text(encoding="utf-8"))
                if mode == "legacy":
                    saved.pop("files")
                    cursor_path.write_text(json.dumps(saved), encoding="utf-8")
                with transcript.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(make_msg(
                        "2026-12-20T12:00:15Z", "assistant", "Unreviewed earlier answer", uuid="b"
                    )) + "\n")
                    if mode != "empty":
                        handle.write(json.dumps(make_msg(
                            "2026-12-20T12:00:25Z", "assistant", "Reviewed later answer", uuid="c"
                        )) + "\n")

                summary = self._run_extraction(root, project, out_dir, "--since", "2026-12-20T12:00:20Z")
                override = summary.read_text(encoding="utf-8")
                self.assertNotIn("Unreviewed earlier answer", override)
                self.assertEqual("Reviewed later answer" in override, mode != "empty")
                self._close_extraction(summary)
                updated = json.loads(cursor_path.read_text(encoding="utf-8"))
                self.assertEqual(updated.get("files"), saved.get("files"))

                incremental = self._run_extraction(root, project, out_dir).read_text(encoding="utf-8")
                self.assertIn("Unreviewed earlier answer", incremental)
                self.assertNotIn("Reviewed later answer", incremental)
                self.assertNotIn("Reviewed opening", incremental)

    def test_out_of_order_closes_with_tied_mtime_keep_furthest_offset(self):
        root, project, out_dir, transcript = self._cursor_fixture()
        write_jsonl(transcript, [make_msg("2026-12-20T12:00:10Z", "user", "Reviewed opening", uuid="a")])
        self._close_extraction(self._run_extraction(root, project, out_dir, "--since", "2026-12-20"))
        times = transcript.stat()
        runs = []
        for seconds, ident in [(20, "b"), (30, "c")]:
            with transcript.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(make_msg(
                    f"2026-12-20T12:00:{seconds}Z", "assistant", f"Answer {ident}", uuid=ident
                )) + "\n")
            os.utime(transcript, ns=(times.st_atime_ns, times.st_mtime_ns))
            runs.append(self._run_extraction(root, project, out_dir))

        legacy = self._run_extraction(root, project, out_dir)
        marker_path = legacy.parent / ".memory-audit-run"
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
        marker["pending_files"][transcript.name].pop("prefix_sha256")
        marker_path.write_text(json.dumps(marker), encoding="utf-8")

        self._close_extraction(runs[1])
        self._close_extraction(runs[0])
        cursor_path = next((out_dir / "state").glob("*.json"))
        entry = json.loads(cursor_path.read_text(encoding="utf-8"))["files"][transcript.name]
        self.assertEqual(entry["offset"], transcript.stat().st_size)
        self.assertEqual(entry["prefix_sha256"], hashlib.sha256(transcript.read_bytes()).hexdigest())
        self._close_extraction(legacy)
        self.assertEqual(json.loads(cursor_path.read_text(encoding="utf-8"))["files"][transcript.name], entry)

    def test_same_second_and_late_arriving_messages_are_extracted_once(self):
        project = "-Users-dev-f1-overlap"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "projects"
            out_dir = Path(tmp) / "audit-out"
            proj_dir = root / project
            proj_dir.mkdir(parents=True)
            write_jsonl(
                proj_dir / "sess-one.jsonl",
                [
                    make_msg("2026-12-20T12:00:00Z", "user", "File one opening question", uuid="u1-a"),
                    make_msg("2026-12-20T12:00:10Z", "assistant", "File one final answer", uuid="u1-b"),
                ],
            )

            p1 = self._extract(project, out_dir, root, "--since", "2026-12-20T11:00:00Z")
            self.assertEqual(p1["sessions"], 1)
            close1 = run_cli("--close", p1["summary_path"])
            self.assertEqual(close1.returncode, 0, close1.stderr)
            self.assertEqual(json.loads(close1.stdout)["cursor"]["timestamp"], "2026-12-20T12:00:10Z")

            write_jsonl(
                proj_dir / "sess-two.jsonl",
                [
                    make_msg("2026-12-20T12:00:05Z", "user", "Late earlier message", uuid="u2-a"),
                    make_msg("2026-12-20T12:00:10Z", "user", "Same second alpha", uuid="u2-b"),
                    make_msg("2026-12-20T12:00:10Z", "assistant", "Same second beta", uuid="u2-c"),
                    make_msg("2026-12-20T12:00:11Z", "user", "One second later", uuid="u2-d"),
                ],
            )

            p2 = self._extract(project, out_dir, root)
            self.assertEqual(p2["source"], "cursor")
            self.assertEqual(p2["sessions"], 1)
            text2 = Path(p2["summary_path"]).read_text(encoding="utf-8")
            for expected in (
                "Late earlier message",
                "Same second alpha",
                "Same second beta",
                "One second later",
            ):
                self.assertIn(expected, text2)
            self.assertNotIn("File one opening question", text2)
            self.assertNotIn("File one final answer", text2)
            close2 = run_cli("--close", p2["summary_path"])
            self.assertEqual(close2.returncode, 0, close2.stderr)
            self.assertEqual(json.loads(close2.stdout)["cursor"]["timestamp"], "2026-12-20T12:00:11Z")

            p3 = self._extract(project, out_dir, root)
            self.assertEqual(p3["sessions"], 0)
            self.assertIsNone(p3["review_note"])
            self.assertEqual(run_cli("--clean", p3["summary_path"]).returncode, 0)

            # Appending same-second messages (no uuid) to a tracked file: both distinct ones surface once.
            with (proj_dir / "sess-two.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(make_msg("2026-12-20T12:00:11Z", "user", "Appended gamma")) + "\n")
                handle.write(json.dumps(make_msg("2026-12-20T12:00:11Z", "user", "Appended delta")) + "\n")
            p4 = self._extract(project, out_dir, root)
            self.assertEqual(p4["sessions"], 1)
            text4 = Path(p4["summary_path"]).read_text(encoding="utf-8")
            self.assertIn("Appended gamma", text4)
            self.assertIn("Appended delta", text4)
            self.assertNotIn("Same second alpha", text4)
            self.assertNotIn("One second later", text4)
            self.assertEqual(run_cli("--close", p4["summary_path"]).returncode, 0)

            p5 = self._extract(project, out_dir, root)
            self.assertEqual(p5["sessions"], 0)
            self.assertEqual(run_cli("--clean", p5["summary_path"]).returncode, 0)

            # In-place rewrite of a tracked file (same inode, longer, different prefix): the stale
            # offset must not be trusted; only genuinely new content surfaces.
            sess_one = proj_dir / "sess-one.jsonl"
            ino_before = sess_one.stat().st_ino
            with sess_one.open("r+", encoding="utf-8") as handle:
                handle.seek(0)
                handle.truncate()
                handle.write(
                    "\n".join(
                        json.dumps(rec)
                        for rec in (
                            make_msg("2026-12-20T12:01:00Z", "user", "Rewritten head question " + "q" * 400),
                            make_msg("2026-12-20T12:00:10Z", "assistant", "File one final answer", uuid="u1-b"),
                            make_msg("2026-12-20T12:01:30Z", "user", "Rewritten tail question"),
                        )
                    )
                    + "\n"
                )
            self.assertEqual(sess_one.stat().st_ino, ino_before)
            p6 = self._extract(project, out_dir, root)
            self.assertEqual(p6["sessions"], 1)
            text6 = Path(p6["summary_path"]).read_text(encoding="utf-8")
            self.assertIn("Rewritten head question", text6)
            self.assertIn("Rewritten tail question", text6)
            self.assertNotIn("File one final answer", text6)
            self.assertEqual(run_cli("--close", p6["summary_path"]).returncode, 0)

    def test_legacy_schema1_cursor_without_files_still_works(self):
        project = "-Users-dev-legacy-cursor"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "projects"
            out_dir = Path(tmp) / "audit-out"
            proj_dir = root / project
            proj_dir.mkdir(parents=True)
            write_jsonl(
                proj_dir / "sess-old.jsonl",
                [
                    make_msg("2026-12-20T12:00:00Z", "user", "Old processed question"),
                    make_msg("2026-12-20T12:00:10Z", "assistant", "Old processed answer"),
                    make_msg("2026-12-20T12:00:20Z", "user", "Fresh legacy question"),
                ],
            )
            sys.path.insert(0, str(SCRIPT.parent))
            try:
                import extract_transcripts  # noqa: E402

                legacy_path = extract_transcripts.cursor_path(out_dir, project)
            finally:
                sys.path.remove(str(SCRIPT.parent))
            legacy_path.parent.mkdir(parents=True)
            legacy_path.write_text(
                json.dumps(
                    {
                        "schema": 1,
                        "project": project,
                        "timestamp": "2026-12-20T12:00:10Z",
                        "session": "sess-old",
                        "note": None,
                        "closed_at": "2026-12-20T13:00:00+00:00",
                    }
                ),
                encoding="utf-8",
            )

            p1 = self._extract(project, out_dir, root)
            self.assertEqual(p1["source"], "cursor")
            self.assertEqual(p1["sessions"], 1)
            text1 = Path(p1["summary_path"]).read_text(encoding="utf-8")
            self.assertIn("Fresh legacy question", text1)
            self.assertNotIn("Old processed answer", text1)
            close1 = run_cli("--close", p1["summary_path"])
            self.assertEqual(close1.returncode, 0, close1.stderr)
            cursor_json = json.loads(legacy_path.read_text(encoding="utf-8"))
            self.assertEqual(cursor_json["schema"], 1)
            self.assertEqual(cursor_json["timestamp"], "2026-12-20T12:00:20Z")
            self.assertIn("sess-old.jsonl", cursor_json["files"])

            p2 = self._extract(project, out_dir, root)
            self.assertEqual(p2["sessions"], 0)
            self.assertEqual(run_cli("--clean", p2["summary_path"]).returncode, 0)

    def test_clean_refuses_unknown_files_and_forged_marker(self):
        now = datetime.now(timezone.utc)
        since_day = (now - timedelta(days=1)).strftime("%Y-%m-%d")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "projects"
            out_dir = Path(tmp) / "audit-out"
            project = "-Users-dev-guard"
            proj_dir = root / project
            proj_dir.mkdir(parents=True)
            write_jsonl(
                proj_dir / "s1.jsonl",
                [make_msg(iso_z(now - timedelta(hours=1)), "user", "keep safe")],
            )

            res = run_cli(
                f"--project={project}",
                "--out-dir",
                str(out_dir),
                "--projects-dir",
                str(root),
                "--since",
                since_day,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            summary_path = Path(json.loads(res.stdout)["summary_path"])
            run_dir = summary_path.parent

            # Drop an unknown file into run_dir -> --clean deletes known files, keeps dir, exits 1.
            stray = run_dir / "stray-user-file.txt"
            stray.write_text("do not delete me", encoding="utf-8")
            clean_res = run_cli("--clean", str(summary_path))
            self.assertEqual(clean_res.returncode, 1)
            clean_data = json.loads(clean_res.stdout)
            self.assertFalse(clean_data["dir_removed"])
            self.assertIn("stray-user-file.txt", clean_data["remaining"])
            self.assertTrue(stray.is_file())
            stray.unlink()
            run_dir.rmdir()

            # Forged directory with mismatched (dev, ino) marker must be refused untouched.
            forged_dir = Path(tmp) / "memory-audit-forged"
            forged_dir.mkdir()
            forged_summary = forged_dir / "memory-audit-summary.md"
            forged_summary.write_text("fake", encoding="utf-8")
            (forged_dir / ".memory-audit-run").write_text(
                json.dumps({"dir_identity": [1, 2]}), encoding="utf-8"
            )
            forged_res = run_cli("--clean", str(forged_summary))
            self.assertNotEqual(forged_res.returncode, 0)
            self.assertTrue(forged_summary.is_file())


class DamagedTranscriptTests(unittest.TestCase):
    def test_damaged_rows_do_not_stop_the_extraction(self):
        ts = iso_z(datetime.now(timezone.utc) - timedelta(hours=1))
        rows = (
            b"[" * 200000,
            json.dumps(make_msg(ts, "user", "half emoji \ud83d here")).encode(),
            json.dumps(make_msg(ts, "user", [{"type": "text", "text": None}, {"type": "text", "text": "kept"}])).encode(),
        )
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "projects" / "demo"
            project.mkdir(parents=True)
            (project / "abcdef12.jsonl").write_bytes(b"\n".join(rows) + b"\n")
            res = run_cli("--project=demo", "--projects-dir", str(project.parent), "--out-dir", str(Path(tmp) / "out"))
            self.assertEqual(res.returncode, 0, res.stderr)
            summary_path = Path(json.loads(res.stdout)["summary_path"])
            summary = summary_path.read_text(encoding="utf-8")
            self.assertEqual(run_cli("--clean", str(summary_path)).returncode, 0)
        self.assertIn("half emoji ? here", summary)
        self.assertIn("USER: kept", summary)


if __name__ == "__main__":
    unittest.main()
