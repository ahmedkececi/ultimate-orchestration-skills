"""Team ownership in separate copies of a project."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import sys
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_unit import Workspace, START, FINISH
from test_resolve_lanes import run_script
import unit


class TeamTests(Workspace):
    def setUp(self):
        super().setUp()
        self.other = self.project("two")
        self.folder = self.root / "people"
        self.folder.mkdir()
        for ws, name in ((self.ws, "ayse"), (self.other, "ali")):
            output = self.team(ws, "join", "--name", name, "--folder", self.folder)
            self.assertIn(".gitignore", output)

    def team(self, ws, *args):
        result = run_script("team_work.py", "--workspace", str(ws), *map(str, args))
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def cli(self, ws, *args, ok=True):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out), patch("receipt.git", return_value=bytes(ws)), \
                patch("receipt.commit", return_value="a" * 40):
            code = unit.main(["--workspace", str(ws), *args])
        self.assertEqual(code == 0, ok, out.getvalue())
        return out.getvalue()

    def file(self, name):
        return next(p for p in self.folder.iterdir() if json.loads(p.read_text())["name"] == name)

    def test_conflicts_override_finish_and_leave(self):
        self.cli(self.ws, *START, "--owns", "src/lib", 'path"file', "--target", "private")
        path = self.file("ayse")
        data = self.read(path)
        self.assertEqual(set(data), {"name", "time", "units"})
        item, = data["units"]
        self.assertEqual(set(item), {"owned", "start", "expires"})
        status = self.team(self.other, "status")
        self.assertIn("ayse", status)
        self.assertIn('path\\"file', status)
        for name in ("src", "src/lib", "src/lib/x", "."):
            output = self.cli(self.other, *START, "--owns", name, ok=False)
            self.assertIn("ayse", output)
            self.assertIn(item["start"], output)
        self.cli(self.other, *START, "--owns", "src/library")
        second = [*START[:2], "u2", *START[3:], "--owns", "src/lib/x"]
        self.cli(self.other, *second, "--despite-others")
        self.assertEqual(len(self.read(self.file("ali"))["units"]), 2)
        self.cli(self.ws, *FINISH, "cancelled")
        self.assertEqual(self.read(path)["units"], [])
        self.team(self.ws, "leave")
        self.assertFalse(path.exists())
        self.assertTrue(self.file("ali").exists())

    def test_missing_folder_and_bad_peer(self):
        self.cli(self.ws, *START, "--owns", "src")
        path = self.file("ayse")
        data = self.read(path)
        data["units"][0]["owned"] = ["../secret", "src", "\x1b[31m"]
        path.write_text(json.dumps(data))
        output = self.cli(self.other, *START, "--owns", "src")
        self.assertIn(path.name, output)
        self.assertNotIn("\x1b", output)
        self.folder.rename(self.root / "gone")
        self.assertEqual(self.cli(self.other, *FINISH, "cancelled").count("Warning:"), 1)
        self.assertEqual(self.cli(self.ws, *START[:2], "u2", *START[3:], "--owns", "lib").count("Warning:"), 1)
        self.assertFalse(self.folder.exists())

    def test_write_failure_warns_once_and_replay_repairs(self):
        path = self.file("ayse")
        path.unlink()
        target = self.root / "untouched"
        target.write_text("unchanged")
        path.symlink_to(target)
        self.assertEqual(self.cli(self.ws, *START, "--owns", "src").count("Warning:"), 1)
        self.assertEqual(target.read_text(), "unchanged")
        path.unlink()
        self.cli(self.ws, *START, "--owns", "src")
        self.assertEqual(self.read(path)["units"][0]["owned"], ["src"])

    def test_expiry(self):
        self.cli(self.ws, *START, "--owns", "src")
        path = self.file("ayse")
        data = self.read(path)
        then = datetime.now(timezone.utc) - timedelta(days=3)
        data["units"][0].update(start=then.isoformat(), expires=(then + timedelta(days=2)).isoformat())
        path.write_text(json.dumps(data))
        self.assertNotIn("src", self.team(self.other, "status"))
        self.cli(self.other, *START, "--owns", "src")

    def test_separate_folders_both_orders(self):
        args = ["link", "--folder", str(self.folder)]
        self.assertNotEqual(run_script("shared_quota.py", *args).returncode, 0)
        folder = self.root / "quota"
        folder.mkdir()
        self.assertEqual(run_script("shared_quota.py", "link", "--folder", str(folder)).returncode, 0)
        result = run_script("team_work.py", "join", "--workspace", str(self.project("three")),
                            "--folder", str(folder), "--name", "can")
        self.assertNotEqual(result.returncode, 0)
