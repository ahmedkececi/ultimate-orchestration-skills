"""Regression tests for tests/run_parallel.py."""

import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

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
            # test_codex_pool is in SPLIT_MODULES; sys.exit(0) at import must stay isolated.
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


if __name__ == "__main__":
    unittest.main()
