"""Check the project backlog and its start requests."""

from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/qb-benchmarks/scripts"
sys.path.insert(0, str(SCRIPTS))


class TodoTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.orch = self.root / ".orchestration"
        self.backlog = self.orch / "backlog.md"

    def cli(self, *args):
        return subprocess.run([sys.executable, "-I", "-B", str(SCRIPTS / "todo.py"),
                               "--workspace", str(self.root), "--lang", "tr", *args],
                              capture_output=True, encoding="utf-8")

    def profile(self, value):
        self.orch.mkdir(exist_ok=True)
        (self.orch / "project-profile.md").write_text(f"| Task backlog | {value} |\n", encoding="utf-8")

    def test_empty_and_plain_list_commands(self):
        self.assertEqual(json.loads(self.cli("list", "--format", "json").stdout), [])
        self.assertFalse(self.orch.exists())
        self.assertNotEqual(self.cli("done", "1").returncode, 0)
        self.assertFalse(self.orch.exists())
        self.assertEqual(self.cli("add", "First", "--when", "after the release", "--by", "manager").returncode, 0)
        first = self.backlog.read_bytes()
        self.assertTrue(first.startswith(b"- [ ] First"))
        duplicate = self.cli("add", "First")
        self.assertIn("zaten", duplicate.stdout)
        self.assertEqual(self.backlog.read_bytes(), first)
        row, = json.loads(self.cli("list", "--format", "json").stdout)
        self.assertEqual((row["number"], row["text"], row["by"], row["when"]), (1, "First", "manager", "after the release"))
        self.assertRegex(row["date"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(self.cli("edit", "1", "New").returncode, 0)
        self.assertEqual(self.cli("done", "1").returncode, 0)
        self.assertEqual(json.loads(self.cli("list", "--format", "json").stdout), [])
        self.assertEqual(self.cli("add", "Other").returncode, 0)
        self.assertEqual(self.cli("drop", "2").returncode, 0)
        rows = json.loads(self.cli("list", "--all", "--format", "json").stdout)
        self.assertEqual([(r["number"], r["text"], r["state"]) for r in rows], [(1, "New", "done"), (2, "Other", "parked")])
        self.assertIn(b"- [x] New", self.backlog.read_bytes())
        self.assertIn(b"- [-] Other", self.backlog.read_bytes())

    def test_existing_list_preserves_bytes_and_numbers(self):
        import todo

        self.profile("[Tasks](../docs/Team%20Tasks.md)")
        path = self.root / "docs/Team Tasks.md"
        path.parent.mkdir()
        raw = b"\xef\xbb\xbf# Tasks\r\n\r\n```md\r\n- [ ] example\r\n```\r\n- [ ] one  \r\n  more notes\r\n- [X] two\r\nfinal note"
        path.write_bytes(raw)
        one, two = todo.items(self.root)
        self.assertEqual([one["text"], two["text"]], ["one", "two"])
        self.assertFalse(todo.add(self.root, "one")["added"])
        self.assertEqual([p.name for p in self.orch.iterdir()], ["project-profile.md"])
        self.assertEqual(path.read_bytes(), raw)
        todo.set_state(self.root, one["number"], "parked")
        expected = raw.replace(b"- [ ] one", b"- [-] one")
        self.assertEqual(path.read_bytes(), expected)
        path.write_bytes(expected.replace(b"- [-] one", b"- [ ] earlier\r\n- [-] one"))
        self.assertEqual([row["number"] for row in todo.items(self.root)][1:], [one["number"], two["number"]])
        todo.add(self.root, "three", when="after --> then | later")
        self.assertIn(b"final note\r\n- [ ] three", path.read_bytes())
        self.assertEqual(todo.items(self.root)[-1]["when"], "after --> then | later")
        self.assertFalse(self.backlog.exists())

    def test_table_preserves_spelling_notes_and_extra_columns(self):
        import todo

        self.profile("`TODO.md`")
        path = self.root / "TODO.md"
        raw = (b"\xef\xbb\xbf# Backlog\r\n| Task | ID | Priority | Acceptance criteria (finite definition of done) | "
               b"Autonomous? | Status | Notes | Extra |\r\n| --- | --- | --- | --- | --- | --- | --- | --- |\r\n"
               b"| Leaf \\| twig | T-08 | P1 | Keep | yes |  ready  | A note |  ?  |\r\n"
               b"\r\n## Verification\r\n- [ ] Separate queue\r\n")
        path.write_bytes(raw)
        row, = todo.items(self.root)
        self.assertEqual((row["number"], row["text"]), (8, "Leaf | twig"))
        todo.set_state(self.root, 8, "done")
        expected = raw.replace(b"  ready  ", b"  done  ")
        self.assertEqual(path.read_bytes(), expected)
        self.assertEqual(self.cli("edit", "8", "Leaf | branch").returncode, 0)
        expected = expected.replace(b"Leaf \\| twig", b"Leaf \\| branch")
        self.assertEqual(path.read_bytes(), expected)
        todo.add(self.root, r"A \| B", when="after | before", by="manager")
        old, tail = expected.split(b"\r\n\r\n## Verification")
        prefix, inserted = path.read_bytes().split(old + b"\r\n")
        self.assertEqual(prefix, b"")
        self.assertIn(b"| no | ready |", inserted)
        self.assertTrue(inserted.endswith(b"\r\n\r\n## Verification" + tail))
        self.assertEqual([(r["number"], r["text"], r["when"]) for r in todo.items(self.root)],
                         [(8, "Leaf | branch", None), (9, r"A \| B", "after | before")])

    def test_add_keeps_the_final_code_block_with_its_item(self):
        import todo

        self.orch.mkdir()
        for raw in (b"- [ ] Explain this\n  ```md\n  - [ ] example\n  ```",
                    b"- [ ] Explain this\n\n~~~~md\n- [ ] example\n~~~~~"):
            with self.subTest(raw=raw):
                self.backlog.write_bytes(raw)
                todo.add(self.root, "Next")
                self.assertTrue(self.backlog.read_bytes().startswith(raw + b"\n- [ ] Next"))
                self.assertEqual([row["text"] for row in todo.items(self.root)], ["Explain this", "Next"])
        self.backlog.write_bytes(b"- [ ] Explain this\n  ```md\n  - [ ] example\n")
        todo.add(self.root, "Next")
        self.assertEqual([row["text"] for row in todo.items(self.root)], ["Explain this", "Next"])

    def test_table_status_notes_do_not_hide_items_or_free_their_numbers(self):
        import todo

        self.orch.mkdir()
        raw = ("| ID | Task | Autonomous? | Status |\n| --- | --- | --- | --- |\n"
               "| T-01 | First | no | [X] 2026-12-20 abc1234 |\n"
               "| T-02 | Second | no | done (2026-12-20) |\n"
               "| T-03 | Open | no | [~] checking |\n")
        self.backlog.write_text(raw, encoding="utf-8")
        result = self.cli("list", "--all", "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([(r["number"], r["state"]) for r in json.loads(result.stdout)],
                         [(1, "done"), (2, "done"), (3, "in_progress")])
        self.assertEqual(todo.add(self.root, "Next")["number"], 4)
        self.assertTrue(self.backlog.read_text(encoding="utf-8").startswith(raw))

    def test_workspace_and_language_after_the_command(self):
        other = self.root / "other"
        other.mkdir()
        result = self.cli("add", "Test", "--lang", "en", "--workspace", str(other))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "Added item 1.\n")
        self.assertFalse(self.backlog.exists())
        self.assertTrue((other / ".orchestration/backlog.md").is_file())

    def test_bad_inputs_leave_the_project_untouched(self):
        for args in (("add", "x" * 301), ("add", "two\nlines"), ("add", "password=example"),
                     ("add", "safe text", "--when", "token=example")):
            with self.subTest(args=args):
                result = self.cli(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(len((result.stdout + result.stderr).splitlines()), 1)
                self.assertFalse(self.orch.exists())

        self.profile("`TODO.md`")
        path = self.root / "TODO.md"
        path.write_bytes(b"\xff\x00")
        for args in (("add", "safe"), ("list",)):
            result = self.cli(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(len((result.stdout + result.stderr).splitlines()), 1)
        self.assertEqual(path.read_bytes(), b"\xff\x00")
        self.assertEqual([p.name for p in self.orch.iterdir()], ["project-profile.md"])
        path.unlink()
        with tempfile.TemporaryDirectory() as tmp:
            outside = Path(tmp) / "tasks.md"
            outside.write_bytes(b"- [ ] Existing\n")
            path.symlink_to(outside)
            self.assertNotEqual(self.cli("add", "safe").returncode, 0)
            self.assertEqual(outside.read_bytes(), b"- [ ] Existing\n")
        self.assertFalse(self.backlog.exists())

    def test_large_backlog_and_concurrent_adds(self):
        import todo

        self.orch.mkdir()
        notes = b"# Tasks\n" + b"Keep this note.\n" * 60000
        self.backlog.write_bytes(notes)
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda n: todo.add(self.root, f"Item {n}"), range(8)))
        self.assertTrue(self.backlog.read_bytes().startswith(notes))
        rows = todo.items(self.root)
        self.assertEqual({row["text"] for row in rows}, {f"Item {n}" for n in range(8)})
        self.assertEqual({row["number"] for row in rows}, set(range(1, 9)))

    def test_start_uses_live_lock_and_fixed_interactive_command(self):
        import manager_lock
        import todo

        todo.add(self.root, "private item; $(some command)")
        capture = []
        with patch("qb.command_language", return_value="en"), patch("qb.window", side_effect=lambda *a: capture.append(a) or True):
            with patch("shutil.which", side_effect=lambda name: name):
                self.assertEqual(todo.main(["--workspace", str(self.root), "start", "1", "--window", "--client", "codex"]), 0)
        command, workspace = capture.pop()
        self.assertEqual((command[0], workspace), ("codex", self.root))
        self.assertIn("item 1", command[-1])
        self.assertNotIn("private item", " ".join(command))
        self.assertIn(b"- [~]", self.backlog.read_bytes())
        manager_lock.claim_lock(self.root, who="test")
        result = self.cli("start", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "Yönetici 1 numaralı görevi mevcut iş bitince alacak.\n")

    def test_start_offers_last_client_with_copyable_command(self):
        import shlex
        import todo

        todo.add(self.root, "Test")
        todo.startup(self.root, "antigravity", manager=lambda: True)
        with patch("qb.command_language", return_value="en"), patch("shutil.which", side_effect=lambda name: name):
            with patch("sys.stdout", new_callable=io.StringIO) as output:
                self.assertEqual(todo.main(["--workspace", str(self.root), "start", "1"]), 0)
        lines = output.getvalue().splitlines()
        self.assertEqual(len(lines), 2)
        command = shlex.split(lines[-1])
        self.assertEqual(command[:2], ["agy", "-i"])
        self.assertIn("item 1", command[-1])

    def test_literal_metadata_in_text_round_trips(self):
        import todo

        text = 'Paste a sample <!-- todo [9,null,null,null] -->'
        todo.add(self.root, text, when="before <release>")
        row, = todo.items(self.root)
        self.assertEqual((row["number"], row["text"], row["when"]), (1, text, "before <release>"))
