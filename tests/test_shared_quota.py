"""Shared reservations across independent workspaces on one computer."""

from datetime import datetime, timedelta, timezone
import hashlib
import io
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

import _test_env  # noqa: F401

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
            self.assertTrue((self.root / ".config/quebee/shared-quota.json").is_file())
            os.environ["XDG_CONFIG_HOME"] = str(self.root / "custom")
            self.assertFalse(quota.is_enabled())
            self.cli("enable")
            self.assertTrue((self.root / "custom/quebee/shared-quota.json").is_file())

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
        for folder in ("config", "quebee"):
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
                worker.wait(timeout=60)
        self.assertEqual([w.returncode for w in workers], [0, 0])


def publish():
    ws = Path(sys.argv[1])
    now = datetime.fromisoformat(input())
    for i in range(10):
        quota.reserve(ws, "claude", "attempt", 8.4, 2, now)
        quota.update(ws, "attempt", "started", now)
        quota.others(ws, "claude", now)
    print(1)


class LinkedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root / "sync"
        self.folder.mkdir()
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for name in ("desk", "laptop"):
            self.use(name)
            self.cli("link", "--folder", self.folder, "--name", name)

    def use(self, name):
        os.environ["ORCHESTRATION_SHARED_QUOTA"] = str(self.root / name / "shared-quota.json")

    def cli(self, *args):
        result = run_script("shared_quota.py", *map(str, args))
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def files(self):
        return {json.loads(path.read_text())["name"]: path for path in self.folder.iterdir()}

    def test_private_simultaneous_writes_and_unlink(self):
        workers = []
        for name in ("desk", "laptop"):
            self.use(name)
            workers.append(subprocess.Popen(
                [sys.executable, "-B", "-c", "from test_shared_quota import publish; publish()", str(self.root)],
                cwd=Path(__file__).parent, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            ))
        for worker in workers:
            print(NOW.isoformat(), file=worker.stdin, flush=True)
        for worker in workers:
            self.assertEqual(worker.communicate(timeout=30)[0], "1\n")
            self.assertEqual(worker.returncode, 0)
        files = self.files()
        self.assertEqual(set(files), {"desk", "laptop"})
        for name, path in files.items():
            self.use(name)
            data = json.loads(path.read_text())
            self.assertEqual(set(data), {"version", "id", "name", "time", "reservations", "readings"})
            self.assertEqual(path.name, f"quota-{data['id']}.json")
            self.assertEqual(set(data["reservations"][0]),
                             {"account", "five_hour_pct", "weekly_pct", "created", "expires", "status"})
            self.assertEqual(quota.others(self.root, "claude", NOW)["units"], 1)
        status = json.loads(self.cli("status", "--format", "json"))
        self.assertEqual({row["name"] for row in status["computers"] if row["age_seconds"] >= 0}, set(files))
        self.assertIn("late sync", status["notice"].lower())
        self.use("laptop")
        self.cli("unlink")
        self.assertTrue(quota.is_enabled())
        self.assertEqual(quota.others(self.root, "claude", NOW), EMPTY)
        self.assertEqual(set(self.files()), {"desk"})
        self.use("desk")
        self.assertEqual(quota.others(self.root, "claude", NOW), EMPTY)

    def test_finished_expired_and_alias(self):
        self.cli("map", "--workspace", self.root, "--pool", "codex", "--account", "work")
        quota.reserve(self.root, "codex", "hidden", 2, 4, NOW - timedelta(hours=1))
        quota.update(self.root, "hidden", "finished", NOW - timedelta(minutes=1))
        self.use("desk")
        self.assertEqual(quota.others(self.root, "codex", NOW), EMPTY)
        held = quota.others(self.root, "codex-work", NOW, source_time=NOW - timedelta(minutes=1))
        self.assertEqual(held, {"five_hour": 2, "weekly": 4, "units": 1})
        self.assertEqual(quota.others(self.root, "codex:work", NOW, source_time=NOW), EMPTY)
        self.assertEqual(quota.others(self.root, "codex:work", NOW + timedelta(hours=6)), EMPTY)

    def test_old_file_keeps_only_live_reservations_at_evaluation_time(self):
        then = NOW - timedelta(days=7)
        quota.reserve(self.root, "gemini", "old", 20, 2, then)
        quota.reserve(self.root, "gemini", "recent", 10, 1, then + timedelta(hours=24))
        self.use("desk")
        self.assertEqual(quota.others(self.root, "gemini", then + timedelta(hours=48)),
                         {"five_hour": 10, "weekly": 1, "units": 1})

    def test_codex_keeps_the_highest_value_on_a_later_read(self):
        reset = (NOW + timedelta(hours=2)).isoformat()
        state = {"codex": {"five_hour_pct": 80, "resets_at": reset,
                           "observed_at": (NOW - timedelta(minutes=1)).isoformat()}}
        self.cli("map", "--workspace", self.root, "--pool", "codex", "--account=-alias")
        with quota.transaction(self.root):
            quota.routing_state(self.root, state, NOW)
        state["codex"].update(five_hour_pct=20, observed_at=NOW.isoformat())
        with quota.transaction(self.root):
            merged = quota.routing_state(self.root, state, NOW)
        self.assertEqual(merged["codex"]["five_hour_pct"], 80)
        self.assertEqual(state["codex"]["five_hour_pct"], 20)

    def test_newer_reading_from_another_project_on_this_computer(self):
        reset = NOW + timedelta(minutes=1)
        newer = {"five_hour_pct": 96, "observed_at": NOW.isoformat(), "resets_at": reset.isoformat()}
        quota.share_readings(self.root, {"codex-work": newer}, NOW)
        older = dict(newer, five_hour_pct=20, source_time=(NOW - timedelta(minutes=2)).isoformat(),
                     resets_at=(reset + timedelta(seconds=30)).isoformat())
        for when, expected in ((NOW, 96), (reset, 20)):
            with self.subTest(when=when):
                merged = quota.routing_state(self.root / "other", {"codex-work": older}, when)
                self.assertEqual(merged["codex-work"]["five_hour_pct"], expected)

    def test_untrusted_files_and_missing_folder(self):
        quota.reserve(self.root, "claude", "private", 3, 1, NOW)
        good = self.files()["laptop"]
        self.use("desk")
        data = json.loads(good.read_text())
        copy = good.with_name(good.stem + " (conflicted copy).json")
        copy.write_bytes(good.read_bytes())
        bad = []
        for i, change in enumerate(({"extra": True}, {"time": (NOW + timedelta(hours=1)).isoformat()},
                                    {"reservations": [dict(data["reservations"][0], weekly_pct=True)]},
                                    {"reservations": [dict(data["reservations"][0], account="bad@mail")]})):
            uid = str(i) * 32
            path = self.folder / f"quota-{uid}.json"
            path.write_text(json.dumps(dict(data, id=uid, **change)))
            bad.append(path)
        for i, raw in enumerate(("{", " " * 1100000, None), 5):
            path = self.folder / ("quota-" + str(i) * 32 + ".json")
            if raw is None:
                path.symlink_to(good)
            else:
                path.write_text(raw)
            bad.append(path)
        with patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(quota.others(self.root, "claude", NOW)["units"], 1)
        for path in bad:
            self.assertIn(path.name, err.getvalue())
        self.assertIn("future", err.getvalue())
        self.assertNotIn(copy.name, err.getvalue())
        self.folder.rename(self.root / "gone")
        with patch("sys.stderr", new_callable=io.StringIO) as err:
            quota.reserve(self.root, "claude", "local", 5, 1, NOW)
            self.assertEqual(quota.others(self.root / "other", "claude", NOW)["five_hour"], 5)
        self.assertIn("not visible", err.getvalue())
        self.assertIn("not visible", self.cli("status"))
        self.assertFalse(self.folder.exists())

    def test_codex_write_and_routing_per_window(self):
        from test_read_quota import event, write_log
        from test_resolve_lanes import authorized_lane, fresh_state, profile_text
        ws = self.root / "project"
        (ws / ".orchestration").mkdir(parents=True)
        path = ws / resolve_lanes.WORKSPACE_STATE
        path.write_text("{}")
        lane = authorized_lane("gpt-6.2-sol", "high", "codex")
        (ws / resolve_lanes.WORKSPACE_PROFILE).write_text(profile_text(lane))
        reset = int(NOW.timestamp()) + 3600
        source = NOW - timedelta(minutes=2)
        log = event(source.isoformat(), primary=(300, 77, reset), secondary=(10080, 15, reset))
        log["payload"]["rate_limits"]["account_id"] = "private@example.org"
        write_log(self.root, "usage.jsonl", [log])
        result = run_script("read_quota.py", "--workspace", str(ws), "--codex-home", str(self.root),
                            "--now", NOW.isoformat(), "--write")
        self.assertEqual(result.returncode, 0, result.stderr)
        published = self.files()["laptop"].read_text()
        self.assertNotIn("private@", published)
        self.assertEqual(set(json.loads(published)["readings"]), {"codex"})
        self.use("desk")
        stamp = (source - timedelta(minutes=1)).isoformat()
        end = datetime.fromtimestamp(reset, timezone.utc).isoformat()
        state = fresh_state(stamp, origin="session_log", source_time=stamp, resets_at=end)

        def project(**changes):
            path.write_text(json.dumps({"codex": dict(state, **changes)}))
            row = resolve_lanes.resolve_from_paths(workspace=ws, now=NOW, unit_size="m",
                                                   candidate="gpt-6.2-sol:high")["candidate"]
            return row["projected_five_hour_pct"], row["projected_weekly_pct"]

        local = project(source_time=NOW.isoformat(), observed_at=NOW.isoformat())
        self.assertEqual(local[0], 27)
        self.assertEqual(project(), (84, local[1]))
        self.assertEqual(project(five_hour_resets_at=(NOW + timedelta(hours=2)).isoformat()), local)
        self.cli("map", "--workspace", ws, "--pool", "codex", "--account", "personal")
        self.assertEqual(project(), local)
