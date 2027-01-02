"""Regression tests for tests/run_parallel.py."""

import contextlib
import io
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import _test_env  # noqa: F401

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

import run_parallel


PASS_TEST = (
    "import unittest\n"
    "class T(unittest.TestCase):\n"
    "    def test_ok(self):\n"
    "        self.assertTrue(True)\n"
)

FAIL_TEST = (
    "import unittest\n"
    "class T(unittest.TestCase):\n"
    "    def test_fail(self):\n"
    "        self.fail('boom')\n"
)


class RunParallelTests(unittest.TestCase):
    def _make_tests_dir(self, tmp):
        tests_dir = Path(tmp) / "tests"
        tests_dir.mkdir()
        return tests_dir

    def test_discovers_subpackages_and_test_glob(self):
        with tempfile.TemporaryDirectory() as tmp:
            tests_dir = self._make_tests_dir(tmp)
            (tests_dir / "test_one.py").write_text(PASS_TEST, encoding="utf-8")
            (tests_dir / "testTwo.py").write_text(PASS_TEST, encoding="utf-8")

            extra = tests_dir / "extra"
            extra.mkdir()
            (extra / "__init__.py").write_text("", encoding="utf-8")
            (extra / "test_two.py").write_text(FAIL_TEST, encoding="utf-8")

            nested = extra / "nested"
            nested.mkdir()
            (nested / "__init__.py").write_text("", encoding="utf-8")
            (nested / "testThree.py").write_text(PASS_TEST, encoding="utf-8")

            # Non-package directory (no __init__.py) must be ignored, like unittest discover.
            not_pkg = tests_dir / "not_a_pkg"
            not_pkg.mkdir()
            (not_pkg / "test_ignored.py").write_text(FAIL_TEST, encoding="utf-8")

            units = run_parallel.discover_units(tests_dir)
            labels = [label for label, _ in units]
            self.assertEqual(
                set(labels),
                {
                    "tests.test_one",
                    "tests.testTwo",
                    "tests.extra.test_two",
                    "tests.extra.nested.testThree",
                },
            )

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = run_parallel.run_suite(tests_dir, jobs=2)
            out = buf.getvalue()
            self.assertEqual(rc, 1, out)
            self.assertIn("=== FAIL: tests.extra.test_two", out)
            self.assertIn("FAILED: 4 tests, 1 failed", out)

    def test_split_module_sys_exit_at_import_does_not_terminate_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            tests_dir = self._make_tests_dir(tmp)
            # test_codex_pool is in SLOW_FIRST; sys.exit(0) at import must stay isolated.
            (tests_dir / "test_codex_pool.py").write_text(
                "import sys\nsys.exit(0)\n",
                encoding="utf-8",
            )
            (tests_dir / "test_other_fail.py").write_text(FAIL_TEST, encoding="utf-8")

            script = (
                "from pathlib import Path\n"
                "import sys\n"
                f"sys.path.insert(0, {_TESTS_DIR!r})\n"
                "import run_parallel\n"
                f"raise SystemExit(run_parallel.run_suite(Path({str(tests_dir)!r}), jobs=2))\n"
            )
            proc = subprocess.run(
                [sys.executable, "-B", "-c", script],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(proc.returncode, 1, f"stdout={proc.stdout!r}\nstderr={proc.stderr!r}")
            self.assertIn("=== FAIL: tests.test_codex_pool", proc.stdout)
            self.assertIn("=== FAIL: tests.test_other_fail", proc.stdout)
            self.assertIn("FAILED: 1 tests, 2 failed", proc.stdout)

    def test_split_module_splits_without_importing_in_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tests_dir = self._make_tests_dir(tmp)
            methods = "\n".join(
                f"    def test_big_{i}(self):\n        self.assertTrue(True)"
                for i in range(12)
            )
            (tests_dir / "test_codex_pool.py").write_text(
                "import unittest\n"
                "class BigTests(unittest.TestCase):\n"
                f"{methods}\n"
                "class SmallTests(unittest.TestCase):\n"
                "    def test_a(self):\n        self.assertTrue(True)\n"
                "    def test_b(self):\n        self.assertTrue(True)\n",
                encoding="utf-8",
            )

            sys.modules.pop("tests.test_codex_pool", None)
            units = run_parallel.discover_units(tests_dir)
            self.assertNotIn("tests.test_codex_pool", sys.modules)
            self.assertEqual(len(units), 3)

            halves = []
            for part in ((1, 2), (2, 2)):
                with mock.patch.object(run_parallel, "run_unit", side_effect=lambda cwd, label, targets: (
                        label, True, 1, "", "", "")) as run, contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(run_parallel.run_suite(tests_dir, jobs=2, shard=part), 0)
                halves.append({call.args[1] for call in run.call_args_list})
            self.assertEqual(halves[0] | halves[1], {label for label, _ in units})
            self.assertFalse(halves[0] & halves[1])
            for wrong in ("0/2", "3/2", "1", "a/b"):
                with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                    run_parallel.parse_args(["--shard", wrong])

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = run_parallel.run_suite(tests_dir, jobs=2)
            out = buf.getvalue()
            self.assertEqual(rc, 0, out)
            self.assertIn("OK: 14 tests", out)

    def test_requested_accepts_dotted_and_path_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            tests_dir = self._make_tests_dir(tmp)
            (tests_dir / "test_one.py").write_text(PASS_TEST, encoding="utf-8")
            extra = tests_dir / "extra"
            extra.mkdir()
            (extra / "__init__.py").write_text("", encoding="utf-8")
            (extra / "test_two.py").write_text(PASS_TEST, encoding="utf-8")

            cases = [
                ("test_one", "tests.test_one"),
                ("test_one.py", "tests.test_one"),
                ("tests/test_one.py", "tests.test_one"),
                ("tests\\test_one.py", "tests.test_one"),
                ("tests.test_one", "tests.test_one"),
                ("extra.test_two", "tests.extra.test_two"),
                ("tests.extra.test_two", "tests.extra.test_two"),
                ("tests/extra/test_two.py", "tests.extra.test_two"),
            ]
            for raw, expected in cases:
                with self.subTest(raw=raw):
                    units = run_parallel.discover_units(tests_dir, requested=[raw])
                    self.assertEqual(units, [(expected, [expected])])

    def test_zero_tests_and_import_crash_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            tests_dir = self._make_tests_dir(tmp)
            (tests_dir / "test_empty.py").write_text("X = 1\n", encoding="utf-8")
            (tests_dir / "test_crash.py").write_text("raise RuntimeError('crash')\n", encoding="utf-8")

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = run_parallel.run_suite(tests_dir, jobs=2)
            out = buf.getvalue()
            self.assertEqual(rc, 1, out)
            self.assertIn("tests.test_empty (ran 0 tests)", out)
            self.assertIn("tests.test_crash", out)
            self.assertIn("FAILED: 0 tests, 2 failed", out)


class ChangedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tests = self.root / "tests"
        self.tests.mkdir()
        self.files = []
        self.write("tests/test_other.py", PASS_TEST)
        self.tracked = []
        self.untracked = []

    def write(self, name, source):
        self.files.append(name)
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")

    def git(self, cmd, **kwargs):
        if cmd[1] == "merge-base":
            self.assertEqual(set(cmd[2:]), {"HEAD", "origin/main"})
            return b"abc\n"
        if cmd[1] == "rev-parse":
            if "bad^{commit}" in cmd:
                raise subprocess.CalledProcessError(128, cmd)
            self.assertIn("HEAD~2^{commit}", cmd)
            return b"def\n"
        if cmd[1] == "diff":
            self.assertIn("--no-renames", cmd)
            files = self.tracked
        elif "--cached" in cmd:
            files = self.files
        else:
            self.assertIn("--others", cmd)
            self.assertIn("--exclude-standard", cmd)
            files = self.untracked
        self.assertIn("-z", cmd)
        return "".join(name + "\0" for name in files).encode()

    def invoke(self, *args):
        buf = io.StringIO()
        with mock.patch.object(run_parallel, "TESTS_DIR", self.tests), \
                mock.patch.object(subprocess, "check_output", side_effect=self.git) as git, \
                mock.patch.object(run_parallel, "prepare"), \
                mock.patch.dict(os.environ), \
                mock.patch.object(run_parallel, "run_suite", return_value=0) as suite, \
                contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = run_parallel.main(["--changed", *args])
        self.calls = [call.args[0] for call in git.call_args_list]
        self.suite = suite
        return rc, buf.getvalue()

    def test_default_includes_untracked_and_follows_imports_and_paths(self):
        self.write("scripts/leaf.py", "import middle")
        self.write("scripts/middle.py", "from . import leaf")
        self.write("scripts/entry.py", "from scripts.middle import work")
        self.write("tests/test_cli.py", 'tool = "scripts/entry.py"')
        self.write("tests/test_api.py", "import scripts.middle as api")
        self.write("tests/test_client.py", "from test_api import api")
        self.write("tests/test_all_scripts.py", 'files = scripts.glob("*.py")')
        self.write("tests/sub/__init__.py", "")
        self.write("tests/sub/test_docs.py", 'guide = root / "my guide.md"')
        self.tracked = ["scripts/leaf.py"]
        self.untracked = ["docs/my guide.md"]
        rc, out = self.invoke("-j", "2")
        self.assertEqual(rc, 0)
        self.assertIn("abc", next(cmd for cmd in self.calls if cmd[1] == "diff"))
        expected = {"test_cli", "test_api", "test_client", "test_all_scripts", "sub.test_docs"}
        self.assertEqual(set(self.suite.call_args.kwargs["requested"]), expected)
        self.assertEqual(self.suite.call_args.kwargs["jobs"], 2)
        for name in expected | {"leaf.py", "my guide.md"}:
            self.assertIn(name, out)

    def test_explicit_base_includes_changed_test_and_json_reader(self):
        self.write("tests/test_data.py", 'data = "data/config.json"')
        self.tracked = ["tests/test_other.py", "data/config.json"]
        rc, out = self.invoke("HEAD~2")
        self.assertEqual(rc, 0)
        self.assertIn("def", next(cmd for cmd in self.calls if cmd[1] == "diff"))
        self.assertEqual(set(self.suite.call_args.kwargs["requested"]), {"test_other", "test_data"})
        self.assertIn("config.json", out)

    def test_script_data_change_reaches_importers_even_with_a_direct_match(self):
        self.write("scripts/reader.py", 'files = ["guide.md", "config.json", "VERSION"]')
        self.write("scripts/entry.py", "import reader")
        self.write("tests/test_direct.py", 'files = ["guide.md", "config.json", "VERSION"]')
        self.write("tests/test_reader.py", "import reader")
        self.write("tests/test_entry.py", 'tool = "scripts/entry.py"')
        for name in ("guide.md", "config.json", "VERSION"):
            with self.subTest(name=name):
                self.tracked = ["data/" + name]
                rc, out = self.invoke()
                self.assertEqual(rc, 0)
                expected = ["test_direct", "test_entry", "test_reader"]
                self.assertEqual(self.suite.call_args.kwargs["requested"], expected, out)

    def test_script_error_message_does_not_count_as_an_import(self):
        self.write("scripts/worker.py", "pass")
        self.write("scripts/display.py", 'raise ValueError("See worker.py for details")')
        self.write("tests/test_display.py", "import display")
        self.write("tests/test_worker.py", "import worker")
        self.tracked = ["scripts/worker.py"]
        rc, out = self.invoke()
        self.assertEqual(rc, 0)
        self.assertEqual(self.suite.call_args.kwargs["requested"], ["test_worker"], out)

    def test_uncertain_change_runs_everything_even_with_a_known_change(self):
        for path in ("unknown.txt", "tests/helpers.py", "tests/run_parallel.py", "tests/test_gone.py"):
            with self.subTest(path=path):
                self.tracked = ["tests/test_other.py", path]
                rc, out = self.invoke()
                self.assertEqual(rc, 0)
                self.assertIsNone(self.suite.call_args.kwargs["requested"])
                self.assertIn("all", out)
                self.assertIn(path, out)

    def test_unparseable_source_runs_everything(self):
        self.write("scripts/broken.py", "import (")
        self.tracked = ["tests/test_other.py"]
        rc, out = self.invoke()
        self.assertEqual(rc, 0)
        self.assertIsNone(self.suite.call_args.kwargs["requested"])
        self.assertIn("broken.py", out)

    def test_no_changes(self):
        rc, out = self.invoke()
        self.assertEqual(rc, 0)
        self.assertIn("no changes", out.lower())
        self.suite.assert_not_called()

    def test_bad_base_is_an_error(self):
        rc, out = self.invoke("bad")
        self.assertNotEqual(rc, 0)
        self.assertIn("bad", out)
        self.suite.assert_not_called()


if __name__ == "__main__":
    unittest.main()
