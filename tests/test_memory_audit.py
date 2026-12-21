"""Unit tests for the memory-audit offline transcript extractor (extract_transcripts.py)."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "skills" / "memory-audit" / "scripts" / "extract_transcripts.py"
SKILL_MD = REPO_ROOT / "skills" / "memory-audit" / "SKILL.md"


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
        self.assertIn("name: memory-audit", text)
        self.assertIn("disable-model-invocation: true", text)
        self.assertIn('argument-hint: "[optional --since YYYY-MM-DD]"', text)
        self.assertIn("avenoxai/avenoxbeyin", text)
        self.assertIn("MIT", text)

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


if __name__ == "__main__":
    unittest.main()
