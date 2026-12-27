"""Shared reservations across independent workspaces on one computer."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_resolve_lanes import resolve_lanes, run_script  # noqa: E402
import shared_quota as quota


NOW = datetime.now(timezone.utc)
EMPTY = {"five_hour": 0, "weekly": 0, "units": 0}


def compete():
    workspace = Path(sys.argv[1])
    for line in sys.stdin:
        now = datetime.fromisoformat(line.strip())
        with quota.transaction(workspace):
            held = quota.others(workspace, "claude", now)
            allowed = 80 + held["five_hour"] + 8.4 < 90
            if allowed:
                time.sleep(0.002)  # Give the other process time to contend before the write.
                quota.reserve(workspace, "claude", "attempt", 8.4, 2, now)
        print(int(allowed), flush=True)


class SharedQuotaTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.a, self.b = self.root / "private-a", self.root / "private-b"
        self.a.mkdir()
        self.b.mkdir()
        self.path = self.root / "config" / "shared.json"
        env = patch.dict(os.environ, ORCHESTRATION_SHARED_QUOTA=str(self.path))
        env.start()
        self.addCleanup(env.stop)

    def cli(self, *args, success=True):
        result = run_script("shared_quota.py", *map(str, args))
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result.stdout

    def test_disabled_has_no_side_effects_and_enable_is_explicit(self):
        self.assertFalse(quota.is_enabled())
        with quota.transaction(self.a):
            self.assertEqual(quota.others(self.a, "claude", NOW), EMPTY)
            quota.reserve(self.a, "claude", "unit", 1, 2, NOW)
            quota.update(self.a, "unit", "started", NOW)
            quota.release(self.a, "unit")
            quota.reconcile(self.a, [])
        self.assertFalse(json.loads(self.cli("status", "--format", "json"))["enabled"])
        self.cli("map", "--workspace", self.a, "--pool", "claude", "--account", "work", success=False)
        self.assertFalse(self.path.parent.exists())

    def test_default_and_xdg_locations(self):
        with patch.dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root)):
            del os.environ["ORCHESTRATION_SHARED_QUOTA"]
            os.environ.pop("XDG_CONFIG_HOME", None)
            self.cli("enable")
            self.assertTrue((self.root / ".config/uos/shared-quota.json").is_file())
            os.environ["XDG_CONFIG_HOME"] = str(self.root / "custom")
            self.assertFalse(quota.is_enabled())
            self.cli("enable")
            self.assertTrue((self.root / "custom/uos/shared-quota.json").is_file())

    def test_private_atomic_state_and_archive(self):
        self.cli("enable")
        self.assertTrue(quota.is_enabled())
        rid = quota.reserve(self.a, "claude", "secret-title", 8.4, 2, NOW)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        original = self.path.read_text()
        data = json.loads(original)
        project = hashlib.sha256((str(self.a) + data["salt"]).encode()).hexdigest()[:16]
        self.assertEqual(rid, project + ":" + hashlib.sha256(b"secret-title").hexdigest())
        self.assertEqual(set(data["reservations"][rid]), {
            "account", "project", "five_hour_pct", "weekly_pct", "created", "expires", "status",
        })
        self.assertNotIn("secret-title", original)
        self.assertNotIn(self.a.name, original)
        with patch.object(os, "replace", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                quota.release(self.a, "secret-title")
        self.cli("enable")
        self.assertEqual(self.path.read_text(), original)
        self.cli("disable")
        self.assertFalse(quota.is_enabled())
        self.assertEqual([p.read_text() for p in self.path.parent.glob("shared.json.*")], [original])
        self.cli("enable")
        self.assertNotEqual(data["salt"], json.loads(self.path.read_text())["salt"])

    def test_bad_state_cannot_be_treated_as_disabled_or_overwritten(self):
        self.cli("enable")
        rid = quota.reserve(self.a, "claude", "job", 1, 2, NOW)
        data = json.loads(self.path.read_text())
        record = data["reservations"][rid]
        invalid = ["{", "[]", "{}", json.dumps(dict(data, version=2))]
        for change in ({"weekly_pct": -1}, {"five_hour_pct": float("nan")}, {"expires": "bad"},
                       {"status": "lost"}, {"account": "a@b.com"}, {"project": "0" * 16}):
            invalid.append(json.dumps(dict(data, reservations={rid: {**record, **change}})))
        for raw in invalid:
            with self.subTest(raw=raw):
                self.path.write_text(raw)
                with self.assertRaises(ValueError):
                    quota.is_enabled()
                with self.assertRaises(ValueError):
                    with quota.transaction(self.b):
                        self.fail("Entered a transaction with invalid state.")
                self.cli("enable", success=False)
                self.assertEqual(self.path.read_text(), raw)
        self.path.write_text(json.dumps(data))
        if os.name != "nt":
            self.path.chmod(0)
            with self.assertRaises((OSError, ValueError)):
                quota.is_enabled()

    def test_symlink_above_private_directory_is_allowed(self):
        link = self.root / "linked"
        link.symlink_to(self.a, target_is_directory=True)
        for folder in ("config", "uos"):
            with self.subTest(folder=folder):
                if folder == "config":
                    os.environ["ORCHESTRATION_SHARED_QUOTA"] = str(link / folder / "shared-quota.json")
                else:
                    del os.environ["ORCHESTRATION_SHARED_QUOTA"]
                    os.environ["XDG_CONFIG_HOME"] = str(link)
                self.cli("enable")
                self.assertTrue(quota.is_enabled())
                self.assertTrue((self.a / folder / "shared-quota.json").is_file())

    def test_reject_symlinks(self):
        self.path.parent.symlink_to(self.a, target_is_directory=True)
        with self.assertRaises((OSError, ValueError)):
            quota.is_enabled()
        self.cli("enable", success=False)
        self.assertFalse(list(self.a.iterdir()))
        self.path.parent.unlink()
        self.path.parent.mkdir(mode=0o700)
        self.path.symlink_to(self.b / "missing")
        with self.assertRaises((OSError, ValueError)):
            quota.is_enabled()
        self.cli("enable", success=False)
        self.assertFalse(list(self.b.iterdir()))

    def test_replay_and_other_projects(self):
        self.cli("enable")
        with quota.transaction(self.a):
            rid = quota.reserve(self.a, "claude", "same", 8.4, 2, NOW)
            self.assertEqual(quota.reserve(self.a / ".." / self.a.name, "claude", "same", 8.4, 2, NOW), rid)
            self.assertEqual(quota.others(self.a, "claude", NOW), EMPTY)
            with self.assertRaises(ValueError):
                quota.reserve(self.a, "claude", "same", 1, 2, NOW)
        held = quota.others(self.b, "claude", NOW)
        self.assertEqual(held, {"five_hour": 8.4, "weekly": 2, "units": 1})
        self.assertEqual(round(80 + held["five_hour"] + 8.4, 1), 96.8)
        self.assertNotEqual(quota.reserve(self.b, "claude", "same", 1, 3, NOW), rid)
        self.assertEqual(quota.others(self.root, "claude", NOW), {"five_hour": 9.4, "weekly": 5, "units": 2})
        quota.release(self.b, "same")
        self.assertEqual(quota.others(self.b, "claude", NOW), held)

    def test_accounts_and_private_aliases(self):
        self.cli("enable")
        quota.reserve(self.a, "codex", "one", 1, 2, NOW)
        quota.reserve(self.a, "codex-work", "two", 3, 4, NOW)
        self.assertEqual(quota.others(self.b, "codex", NOW)["five_hour"], 1)
        self.assertEqual(quota.others(self.b, "codex:work", NOW)["five_hour"], 3)
        self.assertEqual(quota.others(self.b, "codex:home", NOW), EMPTY)
        for alias in ("mail@example.org", "A", "two words", "a" * 65):
            self.cli("map", "--workspace", self.a, "--pool", "claude", "--account", alias, success=False)
        self.cli("map", "--workspace", self.a, "--pool", "claude", "--account", "work-1")
        quota.reserve(self.a, "claude", "three", 1, 2, NOW)
        self.assertEqual(quota.others(self.b, "claude", NOW), EMPTY)
        self.cli("map", "--workspace", self.b, "--pool", "claude", "--account", "work-1")
        self.assertEqual(quota.others(self.b, "claude", NOW)["units"], 1)
        self.assertNotIn("@", self.path.read_text())

    def test_new_reading_does_not_clear_a_finished_unit_for_other_projects(self):
        self.cli("enable")
        finish = NOW - timedelta(minutes=2)
        quota.reserve(self.a, "claude", "unit", 8.4, 2, NOW - timedelta(minutes=35))
        quota.update(self.a, "unit", "finished", finish)
        fresh = NOW - timedelta(minutes=1)
        stale = NOW - timedelta(minutes=3)
        for workspace in (self.a, self.root):
            with self.subTest(workspace=workspace):
                self.assertEqual(quota.others(workspace, "claude", NOW, source_time=fresh), EMPTY)
                self.assertEqual(quota.others(self.b, "claude", NOW, source_time=stale),
                                 {"five_hour": 8.4, "weekly": 2, "units": 1})

    def test_finished_waits_for_a_new_reading_of_this_account_or_six_hours(self):
        self.cli("enable")
        finish = NOW + timedelta(hours=2)
        later = finish + timedelta(microseconds=1)
        for unit in ("first", "second"):
            quota.reserve(self.a, "claude", unit, 1, 2, NOW)
            quota.update(self.a, unit, "started", NOW)
        quota.update(self.a, "first", "finished", finish)
        quota.others(self.b, "codex", later, source_time=later)
        self.assertEqual(quota.others(self.b, "claude", finish, source_time=later)["units"], 2)
        self.assertEqual(quota.others(self.b, "claude", later, source_time=finish)["units"], 2)
        self.assertEqual(quota.others(self.b, "claude", later, source_time=later.isoformat())["units"], 1)
        quota.update(self.a, "second", "finished", finish)
        expiry = finish + timedelta(hours=6)
        self.assertEqual(quota.others(self.b, "claude", expiry - timedelta(seconds=1))["units"], 2)
        self.assertEqual(quota.others(self.b, "claude", expiry), EMPTY)

    def test_pending_expiry_is_from_creation(self):
        self.cli("enable")
        for unit in ("reserved", "started"):
            quota.reserve(self.a, "codex", unit, 1, 2, NOW)
        quota.update(self.a, "started", "started", NOW + timedelta(hours=1))
        expiry = NOW + resolve_lanes.PENDING_TTL
        self.assertEqual(quota.others(self.b, "codex", expiry - timedelta(seconds=1))["units"], 2)
        self.assertEqual(quota.others(self.b, "codex", expiry), EMPTY)

    def test_shared_write_precedes_local_write_and_reconcile_is_project_local(self):
        self.cli("enable")
        quota.reserve(self.a, "claude", "pending", 1, 2, NOW)
        quota.reserve(self.b, "claude", "orphan", 3, 4, NOW)
        with self.assertRaises(OSError):
            with quota.transaction(self.a):
                quota.reserve(self.a, "claude", "orphan", 8.4, 2, NOW)
                raise OSError("Local write failed.")
        self.assertEqual(quota.others(self.b, "claude", NOW)["units"], 2)
        quota.reconcile(self.a, {"pending"})
        self.assertEqual(quota.others(self.b, "claude", NOW)["five_hour"], 1)
        self.assertEqual(quota.others(self.a, "claude", NOW)["five_hour"], 3)

    def test_totals_use_resolver_precision(self):
        self.cli("enable")
        for unit in ("one", "two", "three"):
            quota.reserve(self.a, "claude", unit, 8.4, 0.1, NOW)
        with self.subTest(output="others"):
            self.assertEqual(quota.others(self.b, "claude", NOW), {"five_hour": 25.2, "weekly": 0.3, "units": 3})
        with self.subTest(output="status"):
            account = json.loads(self.cli("status", "--format", "json"))["accounts"]["claude"]
            self.assertEqual((account["five_hour_pct"], account["weekly_pct"]), (25.2, 0.3))

    def test_status_groups_units_and_shows_age_without_names(self):
        self.cli("enable")
        for ws, unit in ((self.a, "secret"), (self.a, "other"), (self.b, "secret")):
            quota.reserve(ws, "claude", unit, 1, 2, NOW - timedelta(minutes=5))
        output = self.cli("status", "--format", "json")
        account = json.loads(output)["accounts"]["claude"]
        self.assertEqual((account["five_hour_pct"], account["weekly_pct"]), (3, 6))
        self.assertEqual(sorted(p["units"] for p in account["projects"].values()), [1, 2])
        for key, project in account["projects"].items():
            self.assertRegex(key, "^[0-9a-f]{16}$")
            self.assertGreaterEqual(project["age_seconds"], 300)
        status = self.cli("status")
        self.assertIn("1 unit,", status)
        self.assertIn("2 units,", status)
        for text in (output, status):
            self.assertNotIn("secret", text)
            self.assertNotIn(self.a.name, text)
            self.assertIn("other computers", text.lower())
            self.assertIn("web page", text)

    def test_parallel_projects_reserve_once_per_account(self):
        self.cli("enable")
        workers = []
        try:
            for ws in (self.a, self.b):
                workers.append(subprocess.Popen(
                    [sys.executable, "-B", "-c", "from test_shared_quota import compete; compete()", str(ws)],
                    cwd=Path(__file__).parent, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                ))
            for i in range(200):
                if i == 100:
                    self.cli("map", "--workspace", self.b, "--pool", "claude", "--account", "work")
                now = NOW + i * resolve_lanes.PENDING_TTL
                for worker in workers:
                    print(now.isoformat(), file=worker.stdin, flush=True)
                self.assertEqual(sum(int(w.stdout.readline()) for w in workers), 1 if i < 100 else 2, i)
        finally:
            for worker in workers:
                worker.stdin.close()
                worker.stdout.close()
                worker.wait(timeout=20)
        self.assertEqual([w.returncode for w in workers], [0, 0])
