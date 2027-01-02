"""Offline tests for snapshots and isolated work copies."""

import importlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401


HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "skills" / "qb-benchmarks" / "scripts" / "workcopy.py"
sys.path.insert(0, str(SCRIPT.parent))


class WorkcopyTests(unittest.TestCase):
    def setUp(self):
        self.workcopy = importlib.import_module("workcopy")
        folders = tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(folders.cleanup)
        self.root = Path(folders.name).resolve()
        self.ws = self.root / "project"
        self.ws.mkdir()
        env = patch.dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                         GIT_CEILING_DIRECTORIES=str(HERE),
                         GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.com",
                         GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.com")
        env.start()
        self.addCleanup(env.stop)
        self.git("init", "-q")
        self.write(".gitignore", ".env\nlocal.cfg\nignored/\n")
        self.write("src/ç file", "initial\n")
        self.write("src/delete", "restore me\n")
        self.write("other", "other\n")
        self.base = self.record()

    def git(self, *args, ws=None):
        return subprocess.check_output(["git", *args], cwd=ws or self.ws, stderr=subprocess.PIPE)

    def record(self, ws=None, *, parent=None):
        self.git("add", "-A", ws=ws)
        tree = self.git("write-tree", ws=ws).decode().strip()
        parents = ["-p", parent] if parent else []
        oid = self.git("commit-tree", tree, *parents, "-m", "fixture", ws=ws).decode().strip()
        self.git("update-ref", "HEAD", oid, ws=ws)
        return oid

    def write(self, name, data, ws=None):
        path = (ws or self.ws) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)
        return path

    def open(self, uid="U-1", ws=None):
        return Path(self.workcopy.open_copy(ws or self.ws, uid)["path"])

    def cli(self, *args, code=0):
        result = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), *args,
                                 "--workspace", str(self.ws), "--format", "json"],
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        return json.loads(result.stdout)

    def test_snapshot_undo_redo_preserve_index_and_unowned_files(self):
        path = self.write("src/ç file", b"staged\x00")
        self.git("add", "--", "src/ç file")
        path.write_bytes(b"before work\x00")
        self.write("src/untracked", "before")
        ignored = self.write("src/local.cfg", "private")
        index = (self.ws / ".git/index").read_bytes()
        saved = self.workcopy.snapshot(self.ws, "U-1", ["src"])
        self.assertEqual(saved["ignored"], ["src/local.cfg"])
        self.assertEqual(self.git("show", "refs/quebee/pre-U-1:src/ç file"), b"before work\x00")
        self.assertEqual(path.read_bytes(), b"before work\x00")
        self.assertEqual(index, (self.ws / ".git/index").read_bytes())
        (self.ws / "src/delete").unlink()
        (self.ws / "src/untracked").unlink()
        path.write_bytes(b"after\x00")
        self.write("src/new file", "new")
        self.write("other", "unowned edit")
        self.workcopy.undo(self.ws, "U-1")
        self.assertEqual(path.read_bytes(), b"before work\x00")
        self.assertEqual((self.ws / "src/delete").read_text(), "restore me\n")
        self.assertEqual((self.ws / "src/untracked").read_text(), "before")
        self.assertFalse((self.ws / "src/new file").exists())
        self.workcopy.undo(self.ws, "U-1")
        self.workcopy.undo(self.ws, "U-1", redo=True)
        self.assertEqual(path.read_bytes(), b"after\x00")
        self.assertEqual((self.ws / "src/new file").read_text(), "new")
        self.assertFalse((self.ws / "src/delete").exists())
        self.assertEqual((self.ws / "other").read_text(), "unowned edit")
        self.assertEqual(ignored.read_text(), "private")
        self.assertEqual(index, (self.ws / ".git/index").read_bytes())
        self.assertEqual(self.git("rev-parse", "HEAD").decode().strip(), self.base)

    def test_setup_and_combine_use_the_projects_allowed_settings(self):
        check = [sys.executable, "-B", "-c", "import os; assert 'GH_TOKEN' not in os.environ "
                 "and os.getenv('DATABASE_URL') == 'test-db'"]
        self.write(".orchestration/check-env.json", '{"version":1,"allow":["DATABASE_URL"]}')
        self.write(".orchestration/copy-setup.json", json.dumps({"run": check}))
        with patch.dict(os.environ, GH_TOKEN="private", DATABASE_URL="test-db"):
            self.open()
            result = self.workcopy.combine(self.ws, ["U-1"], [check], 10)
        self.assertEqual(result["status"], "passed")

    def test_undo_checks_receipt_and_redo_checks_for_new_edits(self):
        self.workcopy.snapshot(self.ws, "U-1", ["src"])
        path = self.write("src/ç file", "worker\n")
        receipt = SCRIPT.with_name("receipt.py")
        subprocess.run([sys.executable, "-I", "-B", str(receipt), "--workspace", str(self.ws),
                        "run", "--unit", "U-1", "--base", self.base, "--owned", "src",
                        "--check", shlex.join([sys.executable, "-B", "-c", "pass"])],
                       capture_output=True, check=True, timeout=30)
        path.write_bytes(b"later\n")
        late = self.write("src/late file", "also later")
        result = self.workcopy.undo(self.ws, "U-1")
        self.assertEqual(result["conflicts"], ["src/late file", "src/ç file"])
        self.assertEqual(path.read_bytes(), b"later\n")
        self.workcopy.undo(self.ws, "U-1", force=True)
        self.assertEqual(path.read_bytes(), b"initial\n")
        self.assertFalse(late.exists())
        path.write_bytes(b"new after undo\n")
        self.assertEqual(self.workcopy.undo(self.ws, "U-1", redo=True)["conflicts"], ["src/ç file"])
        self.workcopy.undo(self.ws, "U-1", redo=True, force=True)
        self.assertEqual(path.read_bytes(), b"later\n")
        self.assertEqual(late.read_bytes(), b"also later")

    def test_open_linked_workspace_and_only_explicit_setup_files(self):
        linked = self.root / "linked workspace"
        self.git("worktree", "add", "--detach", str(linked), self.base)
        self.write(".env", "private", linked)
        self.write("local.cfg", "settings", linked)
        config = self.write(".orchestration/copy-setup.json", json.dumps({
            "copy": ["local.cfg"],
            "run": [sys.executable, "-B", "-c",
                    "from pathlib import Path; assert Path('local.cfg').read_text() == 'settings'"],
        }), linked)
        path = self.write("src/ç file", "local edit", linked)
        self.workcopy.snapshot(linked, "U-1", ["src"])
        result = self.workcopy.open_copy(linked, "U-1")
        copy = Path(result["path"])
        self.assertIn("src/ç file", result["uncommitted"])
        self.assertNotIn(linked, copy.parents)
        self.assertNotIn(self.ws, copy.parents)
        self.assertEqual(self.git("rev-parse", "HEAD", ws=copy).decode().strip(), self.base)
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD", ws=copy).strip(), b"HEAD")
        self.assertEqual((copy / "src/ç file").read_bytes(), b"initial\n")
        self.assertEqual((copy / "local.cfg").read_bytes(), b"settings")
        self.assertFalse((copy / ".env").exists())
        config.unlink()
        self.assertEqual(path.read_bytes(), b"local edit")
        self.workcopy.close_copy(linked, "U-1")
        self.assertFalse(copy.exists())

    def test_open_reports_staged_only_and_owned_state_paths(self):
        self.workcopy.snapshot(self.ws, "U-1", ["src", ".orchestration"])
        path = self.write("src/ç file", "staged only")
        self.git("add", "src/ç file")
        path.write_bytes(b"initial\n")
        self.write(".orchestration/owned note", "local")
        self.write("other", "unowned edit")
        index = (self.ws / ".git/index").read_bytes()
        result = self.workcopy.open_copy(self.ws, "U-1")
        self.assertEqual(result["uncommitted"], [".orchestration/owned note", "src/ç file"])
        self.assertEqual((self.ws / ".git/index").read_bytes(), index)

    def test_automatic_copy_uses_a_temporary_project_snapshot(self):
        other = self.write("other", "staged")
        self.git("add", "other")
        other.write_bytes(b"working")
        self.write("helper", "new")
        self.write(".env", "private")
        self.write(".orchestration/runs/U-1/job.json", "private check")
        index = (self.ws / ".git/index").read_bytes()
        opened = self.workcopy.open_copy(self.ws, "U-1", clean=["src"])
        copy, base = Path(opened["path"]), opened["base"]
        self.assertEqual(self.git("rev-parse", "HEAD", ws=copy).decode().strip(), base)
        self.assertEqual((copy / "other").read_bytes(), b"working")
        self.assertEqual((copy / "helper").read_bytes(), b"new")
        self.assertFalse((copy / ".env").exists())
        self.assertNotIn(b".orchestration", self.git("ls-tree", "-r", "--name-only", base))
        self.write("src/new", "work", copy)
        self.assertEqual(self.workcopy.land(self.ws, "U-1", ["src"])["files"], {"src/new": "A"})
        record = self.git("hash-object", ".orchestration/runs/U-1/job.json").decode().strip()
        with self.assertRaises(subprocess.CalledProcessError):  # Landing did not store it either.
            self.git("cat-file", "-e", record)
        self.workcopy.close_copy(self.ws, "U-1")
        self.assertNotIn(base, self.git("rev-list", "--all").decode().splitlines())
        self.assertEqual(self.git("rev-parse", "HEAD").decode().strip(), self.base)
        self.assertFalse(self.git("for-each-ref", "refs/stash"))
        self.assertEqual((self.ws / ".git/index").read_bytes(), index)

    def test_owned_local_skill_lands_and_can_close(self):
        name = ".orchestration/skill-local/x.md"
        copy = self.open()
        self.write(name, "from copy", copy)
        with self.assertRaisesRegex(ValueError, "skill-local/x.md"):
            self.workcopy.close_copy(self.ws, "U-1")
        self.assertEqual(self.workcopy.land(self.ws, "U-1", [name])["files"], {name: "A"})
        self.workcopy.close_copy(self.ws, "U-1")
        self.assertEqual((self.ws / name).read_text(), "from copy")

    def test_conflicting_local_skill_keeps_the_copy_open(self):
        name = ".orchestration/skill-local/x.md"
        local = self.write(name, "from copy", self.open())
        project = self.write(name, "from project")
        self.assertEqual(self.workcopy.land(self.ws, "U-1", [name])["conflicts"], [name])
        with self.assertRaisesRegex(ValueError, "skill-local/x.md"):
            self.workcopy.close_copy(self.ws, "U-1")
        self.assertEqual((local.read_text(), project.read_text()), ("from copy", "from project"))

    def test_setup_failure_cleans_copy_and_refuses_unignored_source(self):
        config = self.write(".orchestration/copy-setup.json", json.dumps({"copy": ["other"]}))
        with self.assertRaisesRegex(ValueError, "ignored"):
            self.open()
        config.write_text(json.dumps({"run": [sys.executable, "-B", "-c", "raise SystemExit(7)"]}),
                          encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "setup"):
            self.open()
        config.unlink()
        copy = self.open()
        self.assertFalse((copy / ".orchestration/copy-setup.json").exists())
        self.workcopy.close_copy(self.ws, "U-1")

    def test_setup_file_from_local_ignore_rule_is_not_landed_or_archived(self):
        self.write(".gitignore", ".env\nlocal.cfg\nignored/\nlocal-settings\n")
        self.write("local-settings", "settings")
        self.write(".orchestration/copy-setup.json", json.dumps({"copy": ["local-settings"]}))
        copy = self.open()
        self.assertEqual((copy / "local-settings").read_bytes(), b"settings")
        self.write("src/ç file", "work", copy)
        result = self.workcopy.land(self.ws, "U-1", ["src"])
        self.assertEqual(result["status"], "landed")
        data = self.workcopy.close_copy(self.ws, "U-1")
        names = self.git("ls-tree", "-r", "--name-only", data["ref"])
        self.assertNotIn(b"local-settings", names)

    def test_land_checks_scope_conflicts_and_leaves_index_alone(self):
        copy = self.open()
        self.write("src/ç file", "from copy\n", copy)
        self.write("src/new file", b"\x00bin", copy)
        (copy / "src/delete").unlink()
        extra = self.write("other", "outside", copy)
        result = self.workcopy.land(self.ws, "U-1", ["src"])
        self.assertEqual(result["outside_owned"], ["other"])
        self.assertEqual((self.ws / "src/ç file").read_bytes(), b"initial\n")
        extra.write_bytes(b"other\n")
        path = self.write("src/ç file", "conflict\n")
        self.write("other", "staged edit")
        self.git("add", "other")
        index = (self.ws / ".git/index").read_bytes()
        result = self.workcopy.land(self.ws, "U-1", ["src"])
        self.assertEqual(result["conflicts"], ["src/ç file"])
        self.assertFalse((self.ws / "src/new file").exists())
        self.assertTrue((self.ws / "src/delete").exists())
        self.assertEqual(path.read_bytes(), b"conflict\n")
        path.write_bytes(b"initial\n")
        self.workcopy.land(self.ws, "U-1", ["src"])
        self.assertEqual(path.read_bytes(), b"from copy\n")
        self.assertEqual((self.ws / "src/new file").read_bytes(), b"\x00bin")
        self.assertFalse((self.ws / "src/delete").exists())
        self.assertFalse(self.workcopy.land(self.ws, "U-1", ["src"]).get("conflicts"))
        self.assertEqual(index, (self.ws / ".git/index").read_bytes())

    def test_land_refuses_to_replace_directory_with_unsaved_ignored_file(self):
        copy = self.open()
        (copy / "src/delete").unlink()
        (copy / "src/ç file").unlink()
        (copy / "src").rmdir()
        self.write("src", "replace directory\n", copy)
        private = self.write("src/local.cfg", "keep secret")
        result = self.workcopy.land(self.ws, "U-1", ["src"])
        self.assertIn("src", result["conflicts"])
        self.assertEqual(private.read_bytes(), b"keep secret")
        self.assertEqual((self.ws / "src/delete").read_bytes(), b"restore me\n")
        self.assertEqual((self.ws / "src/ç file").read_bytes(), b"initial\n")
        private.unlink()
        self.assertEqual(self.workcopy.land(self.ws, "U-1", ["src"])["status"], "landed")
        self.assertEqual((self.ws / "src").read_bytes(), b"replace directory\n")

    def test_undo_restores_exact_bytes_with_line_endings_configured(self):
        attrs = self.write(".gitattributes", "src/** text eol=lf\n")
        self.record(parent=self.base)
        path = self.write("src/ç file", b"before\r\n")
        self.workcopy.snapshot(self.ws, "U-1", ["src"])
        path.write_bytes(b"after\r\n")
        self.workcopy.undo(self.ws, "U-1")
        self.assertTrue(attrs.is_file())
        self.assertEqual(path.read_bytes(), b"before\r\n")

    def test_close_saves_committed_work_index_and_files(self):
        copy = self.open()
        self.write("src/ç file", "committed by worker\n", copy)
        head = self.record(copy, parent=self.base)
        path = self.write("src/new file", b"staged\x00", copy)
        self.git("add", "src/new file", ws=copy)
        path.write_bytes(b"working\x00")
        ignored = self.write(".env", "private", copy)
        with self.assertRaisesRegex(ValueError, "\\.env"):
            self.workcopy.close_copy(self.ws, "U-1")
        self.assertEqual(ignored.read_bytes(), b"private")
        ignored.unlink()
        self.workcopy.close_copy(self.ws, "U-1")
        self.assertFalse(copy.exists())
        ref = "refs/quebee/copy-U-1"
        self.assertEqual(self.git("show", ref + ":src/new file"), b"working\x00")
        self.assertEqual(self.git("show", ref + "^:src/new file"), b"staged\x00")
        self.assertEqual(self.git("rev-parse", ref + "^^").decode().strip(), head)
        self.assertFalse((self.ws / "src/new file").exists())

    def test_closing_reopened_unit_keeps_earlier_copy_backup(self):
        first = self.open()
        self.write("src/ç file", "first", first)
        saved = self.workcopy.close_copy(self.ws, "U-1")
        second = self.open()
        self.write("src/ç file", "second", second)
        current = self.workcopy.close_copy(self.ws, "U-1")
        ancestors = self.git("rev-list", current["ref"]).decode().splitlines()
        self.assertIn(saved["commit"], ancestors)

    def test_close_removes_unchanged_ignored_setup_output(self):
        self.write(".orchestration/copy-setup.json", json.dumps({
            "run": [sys.executable, "-B", "-c", "from pathlib import Path; "
                    "Path('ignored').mkdir(); Path('ignored/deps').write_bytes(b'setup')"],
        }))
        copy = self.open()
        deps = self.write("ignored/deps", "keep this edit", copy)
        with self.assertRaisesRegex(ValueError, "ignored/deps"):
            self.workcopy.close_copy(self.ws, "U-1")
        self.assertEqual(deps.read_bytes(), b"keep this edit")
        deps.write_bytes(b"setup")
        result = self.workcopy.close_copy(self.ws, "U-1")
        self.assertFalse(copy.exists())
        self.assertNotIn("ref", result)

    def test_close_removes_python_bytecode_after_landing(self):
        self.write(".gitignore", ".env\nlocal.cfg\nignored/\n__pycache__/\n*.pyc\n")
        self.record(parent=self.base)
        copy = self.open()
        self.write("src/cache_module.py", "value = 1\n", copy)
        subprocess.run([sys.executable, "-E", "-B", "-c",
                        "import py_compile; py_compile.compile('src/cache_module.py', doraise=True)"],
                       cwd=copy, check=True, timeout=30)
        self.assertTrue(list((copy / "src/__pycache__").glob("cache_module.*.pyc")))
        self.assertEqual(self.workcopy.land(self.ws, "U-1", ["src"])["status"], "landed")
        result = self.workcopy.close_copy(self.ws, "U-1")
        self.assertFalse(copy.exists())
        names = self.git("ls-tree", "-r", "--name-only", result["ref"])
        self.assertIn(b"src/cache_module.py\n", names)
        self.assertNotIn(b"__pycache__", names)

    def test_close_drops_ignored_build_output_only_when_told(self):
        copy = self.open()
        self.write("ignored/build.log", "output", copy)
        self.write("src/new.py", "kept", copy)
        self.cli("close", "--unit", "U-1", code=2)
        self.assertTrue(copy.exists())
        self.cli("close", "--unit", "U-1", "--discard-ignored")
        self.assertFalse(copy.exists())
        self.assertEqual(self.git("show", "refs/quebee/copy-U-1:src/new.py"), b"kept")

    def test_combine_refuses_shell_words_before_opening_copies(self):
        data = self.cli("combine", "--unit", "missing", "--check", "true && false", code=2)
        self.assertIn("Repeat --check", data["error"])
        with self.assertRaisesRegex(ValueError, "Repeat --check"):
            self.workcopy.combine(self.ws, ["missing"], [["true", "&&", "false"]], 10)

    def test_combine_runs_copy_setup(self):
        self.write("local.cfg", "settings")
        self.write(".orchestration/copy-setup.json", json.dumps({
            "copy": ["local.cfg"],
            "run": [sys.executable, "-B", "-c", "from pathlib import Path; "
                    "Path('ignored').mkdir(); "
                    "Path('ignored/ready').write_bytes(Path('local.cfg').read_bytes())"],
        }))
        left, right = self.open("U-1"), self.open("U-2")
        check = [sys.executable, "-B", "-c", "from pathlib import Path; "
                 "assert Path('local.cfg').read_bytes() == b'settings'; "
                 "assert Path('ignored/ready').read_bytes() == b'settings'; Path('check file').touch()"]
        result = self.workcopy.combine(self.ws, ["U-1", "U-2"], [check], 10)
        self.assertEqual(result["status"], "passed", result["checks"])
        for folder in (self.ws, left, right):
            self.assertFalse((folder / "check file").exists())
        self.assertFalse((self.ws / "ignored").exists())

    def test_combine_runs_checks_on_all_units_and_reports_conflict(self):
        left = self.open("U-1")
        right = self.open("U-2")
        self.assertNotEqual(left, right)
        self.write("src/ç file", "left\n", left)
        self.write("other", "right\n", right)
        check = [sys.executable, "-B", "-c", "from pathlib import Path; "
                 "assert Path('src/ç file').read_bytes() == b'left\\n'; "
                 "assert Path('other').read_bytes() == b'right\\n'; Path('check file').touch()"]
        result = self.workcopy.combine(self.ws, ["U-1", "U-2"], [check], 10)
        self.assertEqual(result["checks"][0]["exit_code"], 0)
        failed = self.workcopy.combine(self.ws, ["U-1", "U-2"],
                                       [[sys.executable, "-B", "-c", "raise SystemExit(6)"]], 10)
        self.assertEqual(failed["checks"][0]["exit_code"], 6)
        for folder in (self.ws, left, right):
            self.assertFalse((folder / "check file").exists())
        self.assertEqual((self.ws / "other").read_bytes(), b"other\n")
        self.write("src/ç file", "right\n", right)
        result = self.workcopy.combine(self.ws, ["U-1", "U-2"], [check], 10)
        self.assertEqual(result["conflicts"], {"src/ç file": ["U-1", "U-2"]})
        self.assertEqual(result["checks"], [])
        self.assertEqual(self.git("worktree", "list", "--porcelain").count(b"worktree "), 3)

    def test_prune_dry_run_and_explicit_delete(self):
        self.git("update-ref", "refs/quebee/old", self.base)
        with patch.dict(os.environ, GIT_COMMITTER_DATE="2000-01-01T00:00:00Z"):
            self.workcopy.snapshot(self.ws, "U-1", ["src"])
        self.workcopy.snapshot(self.ws, "U-2", ["src"])
        self.git("update-ref", "refs/other/keep", self.base)
        before = self.git("for-each-ref", "refs/quebee")
        result = self.cli("prune")
        self.assertEqual(result["refs"], ["refs/quebee/pre-U-1"])
        self.assertEqual(self.git("for-each-ref", "refs/quebee"), before)
        self.cli("prune", "--delete")
        self.assertNotIn(b"refs/quebee/pre-U-1", self.git("for-each-ref", "refs/quebee"))
        self.assertIn(b"refs/quebee/pre-U-2", self.git("for-each-ref", "refs/quebee"))
        self.assertIn(b"refs/other/keep", self.git("for-each-ref", "refs/other"))

    def test_symlink_changes_do_not_follow_targets(self):
        self.git("config", "core.symlinks", "true")  # Git for Windows turns it off.
        outside = self.root / "outside"
        outside.mkdir()
        secret = self.write("secret", "keep", outside)
        link = self.ws / "src/link"
        link.symlink_to(outside, target_is_directory=True)
        self.workcopy.snapshot(self.ws, "U-1", ["src"])
        link.unlink()
        self.workcopy.undo(self.ws, "U-1")
        self.assertEqual(os.readlink(link).removeprefix("\\\\?\\"), str(outside))
        self.assertEqual(secret.read_text(), "keep")
        copy = self.open("U-2")
        self.write("src/link/secret", "do not write outside", copy)
        result = self.workcopy.land(self.ws, "U-2", ["src/link/secret"])
        self.assertIn("src/link/secret", result["conflicts"])
        self.assertEqual(secret.read_text(), "keep")
        self.assertTrue(link.is_symlink())

    def test_combine_removes_the_worktree_under_the_lock(self):
        self.open()
        remove = self.workcopy._remove

        def locked(ws, path):
            from state_lock import file_mutex
            with self.assertRaises(TimeoutError):
                with file_mutex(ws / ".git/.quebee-workcopy.lock", timeout_sec=0):
                    pass
            remove(ws, path)

        with patch.object(self.workcopy, "_remove", side_effect=locked) as cleanup:
            self.workcopy.combine(self.ws, ["U-1"], [], 10)
        cleanup.assert_called_once()

    def test_type_change_does_not_shift_conflict_names(self):
        self.git("config", "core.symlinks", "true")
        link = self.ws / "src/a"
        link.symlink_to("delete")
        before = self.workcopy._capture(self.ws)
        link.unlink()
        self.write("src/a", "regular")
        self.write("src/delete", "new")
        after = self.workcopy._capture(self.ws)
        link.unlink()
        link.symlink_to("other")
        self.write("src/delete", "restore me\n")
        files = self.workcopy._diff(self.ws, before, after)
        self.assertEqual(self.workcopy._apply(self.ws, before, after, files), ["src/a"])
        self.assertTrue(link.is_symlink())

    def test_copy_errors_say_where_to_run(self):
        with self.assertRaisesRegex(ValueError, "cd .*project"):
            self.open(ws=self.ws / "src")
        self.git("update-index", "--add", "--cacheinfo", "160000", self.base, "vendor")
        self.assertEqual(self.workcopy.snapshot(self.ws, "U-1", ["src"])["status"], "saved")
        with self.assertRaisesRegex(ValueError, "without --copy"):
            self.open()

    def test_cli_snapshot_open_land_close_undo_and_redo(self):
        self.cli("snapshot", "--unit", "U-1", "--owned", "src")
        copy = Path(self.cli("open", "--unit", "U-1")["path"])
        self.write("src/ç file", "cli edit\n", copy)
        check = shlex.join([sys.executable, "-B", "-c",
                            "from pathlib import Path; assert Path('src/ç file').read_bytes() == b'cli edit\\n'"])
        self.assertEqual(self.cli("combine", "--unit", "U-1", "--check", check)["status"], "passed")
        self.cli("land", "--unit", "U-1", "--owned", "src")
        self.cli("close", "--unit", "U-1")
        self.cli("undo", "--unit", "U-1")
        self.assertEqual((self.ws / "src/ç file").read_bytes(), b"initial\n")
        self.cli("redo", "--unit", "U-1")
        self.assertEqual((self.ws / "src/ç file").read_bytes(), b"cli edit\n")


if __name__ == "__main__":
    unittest.main()
