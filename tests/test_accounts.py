"""Project account selection with fake homes and clients."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import hashlib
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

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_resolve_lanes import authorized_lane, fresh_state, profile_text, resolve_lanes as lanes, run_script  # noqa: E402
import accounts
import panel
import read_quota
import session_audit
import shared_quota
import unit


NOW = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
MODEL = "claude-opus-5-6"


class AccountTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(directory.cleanup)
        self.ws = Path(directory.name).resolve()
        self.state = self.ws / lanes.WORKSPACE_STATE
        self.state.parent.mkdir()
        self.config = self.state.with_name("accounts.json")
        self.home = self.ws / "work dir"
        self.home.mkdir()
        env = patch.dict(os.environ, HOME=str(self.ws), USERPROFILE=str(self.ws), CLAUDE_CONFIG_DIR=str(self.ws / "other"),
                         GEMINI_DAEMON_DIR=str(self.ws / "daemon"),
                         ORCHESTRATION_SHARED_QUOTA=str(self.ws / "private" / "shared.json"))
        env.start()
        self.addCleanup(env.stop)
        self.state.write_text(json.dumps({"claude": fresh_state(NOW.isoformat())}))
        (self.ws / lanes.WORKSPACE_PROFILE).write_text(profile_text(
            authorized_lane(MODEL, "medium", "claude"), authorized_lane("gemini-4-neon", "high", "gemini")))

    def select(self, name="work"):
        self.config.write_text(json.dumps({"version": 1, "accounts": {
            "claude": {"name": name, "home": "~/work dir"}, "gemini": {"name": "private"},
        }}))

    def cli(self, *args, success=True):
        result = run_script("accounts.py", *args, "--workspace", str(self.ws))
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result.stdout

    def resolve(self, **args):
        return lanes.resolve_from_paths(workspace=self.ws, now=NOW, unit_size="s", **args)

    def read(self, *args, expected=0):
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            code = read_quota.main([*args, "--workspace", str(self.ws), "--write", "--format", "json",
                                    "--now", NOW.isoformat()])
        self.assertEqual(code, expected, err.getvalue())
        return json.loads(out.getvalue()) if code == 0 else None

    def test_the_client_reads_the_default_gemini_login_first(self):
        client, app = {"origin": "agy_usage"}, {"origin": "local_rpc"}
        with patch.object(read_quota, "find_agy", return_value="agy") as found, patch.dict(os.environ), \
                patch.object(read_quota, "read_antigravity", return_value=app) as local, \
                patch.object(read_quota, "read_antigravity_usage", return_value=client) as usage:
            os.environ.pop("GEMINI_DAEMON_DIR", None)
            self.assertIs(read_quota.read_gemini_login(NOW), client)
            self.assertIs(read_quota.read_gemini_login(NOW, self.ws), app)
            usage.side_effect = read_quota.QuotaError("no login", kind="unavailable")
            self.assertIs(read_quota.read_gemini_login(NOW), app)
            local.side_effect = usage.side_effect
            for client, advice in (("agy", "Run `agy login`"), (None, "Install the `agy` client")):
                found.return_value = client
                with self.assertRaisesRegex(read_quota.QuotaError, advice):
                    read_quota.read_gemini_login(NOW)
            local.side_effect, usage.side_effect = None, AssertionError
            os.environ["GEMINI_DAEMON_DIR"] = str(self.ws)
            self.assertIs(read_quota.read_gemini_login(NOW), app)

    def test_commands(self):
        self.assertEqual(self.cli("env", "--pool", "claude"), "")
        self.assertFalse(self.config.exists())
        self.cli("set", "--pool", "claude", "--name", "work", "--home", "~/work dir")
        self.cli("set", "--pool", "gemini", "--name", "private")
        self.assertIn("work", self.cli("list"))
        self.assertEqual(shlex.split(self.cli("env", "--pool", "claude")), ["CLAUDE_CONFIG_DIR=" + str(self.home)])
        self.assertEqual(self.cli("env", "--pool", "gemini"), "")
        saved = self.config.read_bytes()
        for bad in ("user@example.invalid", "X", "x/y", "x" * 33, ""):
            self.cli("set", "--pool", "claude", "--name", bad, success=False)
        self.cli("set", "--pool", "codex", "--name", "other", success=False)
        self.assertEqual(self.config.read_bytes(), saved)
        self.cli("unset", "--pool", "claude")
        self.assertEqual(json.loads(self.config.read_text())["accounts"], {"gemini": {"name": "private"}})

    def test_spare_accounts(self):
        self.cli("set", "--pool", "claude", "--name", "a1")
        self.assertNotIn("spares", json.loads(self.config.read_text()))
        for name in ("a2", "a3", "a4", "a5"):
            self.cli("add", "--pool", "claude", "--name", name, "--home", "~/" + name)
        saved = self.config.read_bytes()
        self.cli("add", "--pool", "claude", "--name", "a6", "--home", "~/a6", success=False)
        self.assertEqual(self.cli("list").splitlines(), ["claude:a1"] + [f"claude:a{n} spare" for n in range(2, 6)])
        self.assertEqual(shlex.split(self.cli("env", "--pool", "claude", "--name", "a3")),
                         ["CLAUDE_CONFIG_DIR=" + str(self.ws / "a3")])
        self.cli("env", "--pool", "claude", "--name", "a9", success=False)
        self.cli("switch", "--pool", "claude", "--name", "a9", success=False)
        self.assertEqual(self.config.read_bytes(), saved)
        self.cli("switch", "--pool", "claude", "--name", "a3")
        self.assertEqual([row["name"] for row in accounts.load_all(self.ws)["claude"]], ["a3", "a4", "a5", "a1", "a2"])
        self.cli("unset", "--pool", "claude", "--name", "a3")
        self.assertEqual(accounts.selections(accounts.load(self.ws)), {"claude": "claude:a4"})
        for name, home in (("a4", "~/new"), ("a6", "~/a5")):
            self.cli("add", "--pool", "claude", "--name", name, "--home", home, success=False)
        self.cli("add", "--pool", "claude", "--name", "a6", success=False)  # a1 has the default folder.
        self.cli("unset", "--pool", "claude")
        self.assertEqual(json.loads(self.config.read_text()), {"version": 1, "accounts": {}})

    @unittest.skipIf(os.name == "nt", "Antigravity keeps one login for each Windows user")
    def test_gemini_home(self):
        self.cli("set", "--pool", "gemini", "--name", "private", "--home", "~/work dir")
        self.assertEqual(shlex.split(self.cli("env", "--pool", "gemini")), ["HOME=" + str(self.home)])
        client = self.ws / "agy"
        client.write_text("""#!/bin/sh
test "$HOME" = "%s" && test "$*" = "usage --json" || exit 1
cat <<'X'
{"command":{"data":{"groups":[{"buckets":[
{"id":"gemini-weekly","remaining_fraction":0.7,"reset_time":"2026-12-23T00:00:00Z"},
{"id":"gemini-5h","remaining_fraction":0.05,"reset_time":"2026-12-21T14:00:00Z"}]}]}}}
X
""" % self.home)
        client.chmod(0o700)
        with patch.dict(os.environ, PATH=str(self.ws) + os.pathsep + os.environ["PATH"]):
            self.read("--source", "antigravity")
        entry = json.loads(self.state.read_text())["gemini:private"]
        self.assertEqual((entry["five_hour_pct"], entry["weekly_pct"]), (95, 30))
        self.assertEqual(entry["supported_windows"], ["five_hour", "weekly"])
        client.write_text("#!/bin/sh\necho secret@example.invalid; exit 1\n")
        with patch.dict(os.environ, PATH=str(self.ws) + os.pathsep + os.environ["PATH"]), \
                self.assertRaises(read_quota.QuotaError) as caught:
            read_quota.read_account(self.ws, "gemini:private", NOW)
        self.assertNotIn("secret", str(caught.exception))

    @unittest.skipIf(os.name == "nt", "The fake client is a shell script")
    def test_expired_claude_login_is_renewed_once(self):
        self.select()
        login = self.home / ".credentials.json"
        login.write_text(json.dumps({"claudeAiOauth": {"accessToken": "old", "expiresAt": 1}}))
        client = self.ws / "claude"
        client.write_text("""#!/bin/sh
echo "$*" >> "$HOME/calls"
echo '{"claudeAiOauth":{"accessToken":"new","expiresAt":9999999999999}}' > "$CLAUDE_CONFIG_DIR/.credentials.json"
""")
        client.chmod(0o700)
        reply = {"five_hour": {"utilization": 42}, "seven_day": {"utilization": 31}}
        with patch.dict(os.environ, PATH=str(self.ws) + os.pathsep + os.environ["PATH"]), \
                patch.object(read_quota, "_read_claude_keychain_block", return_value={}), \
                patch.object(read_quota, "_fetch_claude_live", return_value=(reply, None, None)) as fetch:
            reading = read_quota.read_account(self.ws, "claude:work", NOW)
            read_quota.read_account(self.ws, "claude:work", NOW)
        self.assertEqual((reading["provider"], reading["five_hour_pct"]), ("claude:work", 42))
        self.assertEqual([call.args[0] for call in fetch.call_args_list], ["new", "new"])
        self.assertEqual((self.ws / "calls").read_text(), "-p /usage --no-session-persistence\n")

    def test_keychain_item_of_a_separate_folder(self):
        with patch.object(sys, "platform", "darwin"), \
                patch.object(read_quota, "_read_claude_keychain_block", return_value={}) as keychain:
            for args in ({"credentials_path": Path("/tmp/work/.credentials.json")}, {}):
                with self.assertRaises(read_quota.QuotaError):
                    read_quota.read_claude(NOW, named_account=True, **args)
        digests = [hashlib.sha256(str(folder).encode()).hexdigest()[:8] for folder in (Path("/tmp/work"), self.ws / "other")]
        self.assertEqual([call.args[0] for call in keychain.call_args_list],
                         ["Claude Code-credentials-" + digest for digest in digests])

    @unittest.skipIf(os.name == "nt", "The fake clients are shell scripts")
    def test_check_hides_client_output(self):
        self.select()
        (self.ws / "daemon").mkdir()
        for client, check in (("claude", 'test "$CLAUDE_CONFIG_DIR" = "$HOME/work dir"'), ("agy", "exit 1")):
            path = self.ws / client
            path.write_text("#!/bin/sh\necho secret@example.invalid\necho secret >&2\n" + check + "\n")
            path.chmod(0o700)
        with patch.dict(os.environ, PATH=str(self.ws)):
            result = run_script("accounts.py", "check", "--workspace", str(self.ws))
        self.assertNotIn("secret", result.stdout + result.stderr)
        self.assertIn("claude:work folder=yes login=yes", result.stdout)
        self.assertIn("gemini:private folder=yes login=no", result.stdout)

    def test_invalid_file_stops_dispatch(self):
        self.config.write_text('{"version":1,"accounts":{"claude":{"name":"bad@example.invalid"}}}')
        with self.assertRaises(ValueError):
            self.resolve(unit="blocked")
        self.assertNotIn("_pending", json.loads(self.state.read_text()))

    def test_selected_home_and_all(self):
        self.select()
        (self.home / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"accessToken": "fake"}}))
        reply = {"five_hour": {"utilization": 42}, "seven_day": {"utilization": 31}}
        with patch.object(read_quota, "_fetch_claude_live", return_value=(reply, None, None)) as fetch, \
                patch.object(read_quota, "_read_claude_keychain_block", return_value={}), \
                patch.object(read_quota, "find_antigravity_hub", return_value={}), \
                patch.object(read_quota, "fetch_antigravity_status"), \
                patch.object(read_quota, "extract_antigravity_pools", return_value=[
                    {"pool": "gemini", "used_pct": 35, "reset_time": None}]):
            result = self.read("--source", "all", "--codex-home", str(self.ws / "empty"))
        self.assertEqual(result["written_pools"], ["claude:work", "gemini:private"])
        self.assertEqual(fetch.call_args.args[0], "fake")
        state = json.loads(self.state.read_text())
        self.assertEqual(state["claude:work"]["five_hour_pct"], 42)
        self.assertEqual(state["claude"]["five_hour_pct"], 20)
        self.assertEqual(state["gemini:private"]["supported_windows"], ["five_hour"])

    def test_missing_login_never_falls_back_to_global_cache(self):
        self.select()
        (self.ws / ".claude.json").write_text(json.dumps({"cachedUsageUtilization": {
            "fetchedAtMs": NOW.timestamp() * 1000, "utilization": {"five_hour": {"utilization": 25}},
        }}))
        before = self.state.read_bytes()
        with patch.object(read_quota, "_read_codexbar_claude", side_effect=AssertionError):
            self.read("--source", "claude", expected=1)
        self.assertEqual(before, self.state.read_bytes())

    def test_change_needs_its_own_reading_and_never_rotates(self):
        self.select()
        self.assertFalse(self.resolve()["decision"]["can_start"])
        for pool in ("claude", "gemini"):
            self.read("--source", "manual", "--provider", pool, "--five-hour", "99", "--weekly", "8")
        report = self.resolve()
        self.assertIsNone(report["recommended"])
        self.assertIn("claude:work", lanes.render_markdown(report))
        self.assertIn("gemini:private", lanes.render_markdown(report))
        self.select("second")
        self.assertFalse(self.resolve()["decision"]["can_start"])
        self.config.unlink()
        self.assertTrue(self.resolve()["decision"]["can_start"])

    def test_plan_uses_only_the_selected_account(self):
        self.select()
        units = self.ws / "units.json"
        units.write_text(json.dumps({"version": 1, "units": [
            {"id": "trial", "restricted": False, "size": "s", "lane": MODEL + ":medium"},
        ]}))
        for default, work, status in ((10, None, "operator needed"), (10, 99, "impossible"), (99, 5, "now")):
            with self.subTest(default=default, work=work):
                state = {"claude": fresh_state(NOW.isoformat(), five_hour_pct=default)}
                if work is not None:
                    state["claude:work"] = fresh_state(NOW.isoformat(), five_hour_pct=work)
                self.state.write_text(json.dumps(state))
                result = run_script("plan.py", "--workspace", str(self.ws), "--units", str(units),
                                    "--format", "json", "--now", NOW.isoformat())
                self.assertEqual(result.returncode, 0 if status == "now" else 3, result.stderr)
                row = json.loads(result.stdout)["units"][0]
                self.assertEqual(row["status"], status)
                self.assertEqual(set(row["projected"]), {"claude:work"} if work is not None else set())

    def test_first_unit_needs_a_reading_for_the_selected_account(self):
        self.select()
        data = {"version": 1, "units": [{"id": "trial", "restricted": False, "lane": MODEL + ":medium"}]}
        first, _ = session_audit._night_readiness(self.ws, NOW, data, None, {"ready": True}, [], None)
        self.assertFalse(first["can_start"])
        self.assertIn("quota", first["reason"])

    def test_reservations_calibration_and_panel(self):
        self.select()
        self.read("--source", "manual", "--provider", "anthropic", "--five-hour", "12", "--weekly", "10")
        result = self.resolve(unit="trial", allowed_providers=["claude"])
        self.assertEqual(result["decision"]["selected"]["account"], "claude:work")
        snap = result["pending_unit"]["snapshot"]
        self.assertEqual(set(snap["reservations"]), {"claude:work"})
        self.assertEqual(self.resolve(unit="trial", allowed_providers=["claude"])["decision"]["selected"]["account"],
                         "claude:work")
        self.select("private")
        view = panel.Panel([self.ws]).frame(NOW, 120)
        self.assertIn("claude:private  5h no reading", view)
        self.assertNotIn("12%", view)
        self.assertFalse(self.resolve(allowed_providers=["claude"])["decision"]["can_start"])
        lanes.record_burn(self.state, unit="trial", after_5h=17, after_weekly=12, now=NOW + timedelta(seconds=3))
        state = json.loads(self.state.read_text())
        self.assertEqual(set(state["_calibration"]["pools"]), {"claude:work"})
        self.assertEqual(set(state["_calibration"]["lanes"]), {"claude:work/" + MODEL + "/medium"})
        self.assertEqual(state["claude"]["five_hour_pct"], 20)

    def test_shared_reservations_follow_alias(self):
        self.select()
        self.assertEqual(run_script("shared_quota.py", "enable").returncode, 0)
        self.read("--source", "manual", "--provider", "claude", "--five-hour", "12", "--weekly", "10")
        self.resolve(unit="one", allowed_providers=["claude"])
        other = self.ws / "other"
        (other / ".orchestration").mkdir(parents=True)
        self.assertEqual(shared_quota.others(other, "claude", NOW)["units"], 0)
        (other / ".orchestration/accounts.json").write_bytes(self.config.read_bytes())
        self.assertEqual(shared_quota.others(other, "claude", NOW)["units"], 1)
        shared_quota.reserve(other, "claude", "two", 85, 10, NOW)
        self.assertIn("+85%/10% other projects", panel.Panel([self.ws]).frame(NOW, 120))
        self.assertFalse(self.resolve(allowed_providers=["claude"])["decision"]["can_start"])
        self.select("second")
        self.assertEqual(shared_quota.others(self.ws, "claude", NOW)["units"], 0)

    def test_existing_attempt_cannot_move_to_another_account(self):
        self.resolve(unit="saved", allowed_providers=["claude"])
        self.select()
        self.read("--source", "manual", "--provider", "claude", "--five-hour", "10", "--weekly", "8")
        with self.assertRaisesRegex(ValueError, "identity conflict"):
            self.resolve(unit="saved", allowed_providers=["claude"])

    def test_model_reading_is_private_to_the_selected_login(self):
        self.read("--source", "manual", "--provider", MODEL, "--five-hour", "97", "--weekly", "70")
        self.select()
        self.read("--source", "manual", "--provider", "claude", "--five-hour", "10", "--weekly", "8")
        self.assertTrue(self.resolve(allowed_providers=["claude"])["decision"]["can_start"])
        self.assertNotIn("97%", panel.Panel([self.ws]).frame(NOW, 120))
        self.read("--source", "manual", "--provider", MODEL, "--five-hour", "99", "--weekly", "8")
        self.assertFalse(self.resolve(allowed_providers=["claude"])["decision"]["can_start"])

    def test_duplicate_pool_does_not_choose_a_login(self):
        self.config.write_text('{"version":1,"accounts":{"claude":{"name":"first"},"claude":{"name":"second"}}}')
        with self.assertRaises(ValueError):
            self.resolve()

    def test_codex_seat_named_claude_keeps_its_own_state(self):
        self.select()
        self.read("--source", "manual", "--provider", "codex-claude", "--five-hour", "23", "--weekly", "8")
        self.assertIn("codex-claude", self.resolve()["providers"])

    def test_empty_config_matches_default(self):
        report = self.resolve()
        frame = panel.Panel([self.ws]).frame(NOW, 120)
        self.config.write_text('{"version":1,"accounts":{}}')
        self.assertEqual(json.dumps(self.resolve()), json.dumps(report))
        self.assertEqual(panel.Panel([self.ws]).frame(NOW, 120), frame)

    def test_selected_cache_and_standalone_burn(self):
        self.select()
        (self.home / ".claude.json").write_text(json.dumps({"cachedUsageUtilization": {
            "fetchedAtMs": NOW.timestamp() * 1000, "utilization": {"five_hour": {"utilization": 15}},
        }}))
        reading = self.read("--source", "claude")
        self.assertEqual(reading["provider"], "claude:work")
        self.assertEqual(reading["five_hour_pct"], 15)
        lanes.record_burn(self.state, provider="claude", model=MODEL, effort="medium", unit_size="s",
                          before_5h=15, after_5h=17, now=NOW + timedelta(seconds=2))
        state = json.loads(self.state.read_text())
        self.assertEqual(set(state["_calibration"]["pools"]), {"claude:work"})
        self.assertEqual(state["claude:work"]["five_hour_pct"], 17)
        self.assertEqual(state["claude"]["five_hour_pct"], 20)


class SwitchTests(unittest.TestCase):
    """A unit starts on a spare account when the one in use has no room."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(directory.cleanup)
        self.ws = Path(directory.name).resolve()
        env = patch.dict(os.environ, HOME=str(self.ws), USERPROFILE=str(self.ws),
                         ORCHESTRATION_SHARED_QUOTA=str(self.ws / ".orchestration" / "private" / "shared.json"))
        env.start()
        self.addCleanup(env.stop)
        for args in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q",
                                      "--allow-empty", "-m", "base"]):
            subprocess.run(["git", *args], cwd=self.ws, check=True)
        self.state = self.ws / lanes.WORKSPACE_STATE
        self.state.parent.mkdir()
        self.state.write_text("{}")
        self.usage = {}
        reader = patch.object(read_quota, "read_account", side_effect=self.fake_reading)
        self.reads = reader.start()
        self.addCleanup(reader.stop)

    def fake_reading(self, _ws, key, now):
        if key not in self.usage:
            raise read_quota.QuotaError("no login", kind="unavailable")
        return {**read_quota.read_manual(key.partition(":")[0], five_hour=self.usage[key], weekly=5, now=now),
                "provider": key}

    def use(self, pool, names, *other_lanes):
        model, effort = (MODEL, "medium") if pool == "claude" else ("gemini-4-neon", "high")
        (self.ws / lanes.WORKSPACE_PROFILE).write_text(profile_text(authorized_lane(model, effort, pool), *other_lanes))
        rows = [{"name": name, "home": "~/" + name} for name in names]
        self.state.with_name("accounts.json").write_text(json.dumps(
            {"version": 1, "accounts": {pool: rows[0]}, **({"spares": {pool: rows[1:]}} if rows[1:] else {})}))

    def start(self, uid, *args):
        self.reads.reset_mock()
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            code = unit.main(["start", "--workspace", str(self.ws), "--unit", uid, "--role", "coding",
                              "--unit-size", "s", *args])
        return code, out.getvalue() + err.getvalue()

    def active(self, pool="claude"):
        return accounts.selections(accounts.load(self.ws))[pool]

    def test_full_account_makes_room_for_the_next(self):
        for pool in ("claude", "gemini"):
            with self.subTest(pool=pool):
                self.state.write_text("{}")
                self.use(pool, ["one", "two", "three"])
                self.usage = {f"{pool}:one": 96, f"{pool}:two": 91, f"{pool}:three": 10}
                code, text = self.start(pool)
                self.assertEqual(code, 0, text)
                self.assertIn(f"Switched account: {pool}:one", text)
                self.assertIn(f"Account: {pool}:three", text)
                variable = {"claude": "CLAUDE_CONFIG_DIR", "gemini": "HOME"}[pool]
                self.assertIn(f"Environment: {variable}={shlex.quote(str(self.ws / 'three'))}", text)
                self.assertEqual(self.active(pool), pool + ":three")
                pending = json.loads(self.state.read_text())["_pending"][pool]
                self.assertEqual(pending["pool"], pool + ":three")

    def test_projected_use_counts(self):
        self.use("claude", ["one", "two"])
        self.usage = {"claude:one": 89, "claude:two": 10}
        code, text = self.start("u1")
        self.assertEqual((code, self.active()), (0, "claude:two"), text)

    def test_account_with_room_stays(self):
        self.use("claude", ["one", "two"])
        self.usage = {"claude:one": 20, "claude:two": 0}
        self.assertEqual(self.start("u1")[0], 0)
        self.assertEqual(self.active(), "claude:one")
        self.assertEqual([call.args[1] for call in self.reads.call_args_list], ["claude:one"])
        self.assertEqual(self.start("u2")[0], 0)
        self.reads.assert_not_called()

    def test_nothing_changes_without_room(self):
        self.use("claude", ["one", "two", "gone"])
        self.usage = {"claude:one": 96, "claude:two": 97}
        code, text = self.start("u1")
        self.assertEqual(code, 1)
        self.assertIn("no new reading for claude:gone", text)
        self.assertEqual(self.active(), "claude:one")
        self.start("u2")  # The full accounts were just read.
        self.assertEqual([call.args[1] for call in self.reads.call_args_list], ["claude:gone"])

    def test_no_switch_without_spares_or_for_other_reasons(self):
        self.use("claude", ["one"])
        self.usage = {"claude:one": 96, "claude:two": 1}
        self.assertEqual(self.start("u1")[0], 1)
        self.reads.assert_not_called()
        self.use("claude", ["one", "two"])
        (self.state.parent / "pool-limits.json").write_text(json.dumps(
            {"claude": {"mode": "close", "until": None}}))
        code, text = self.start("u1")
        self.assertEqual(code, 1)
        self.assertIn("no_lane", text)
        self.reads.assert_not_called()
        self.assertEqual(self.active(), "claude:one")

    def test_running_unit_keeps_its_account(self):
        self.use("claude", ["one", "two"])
        self.usage = {"claude:one": 20, "claude:two": 10}
        self.assertEqual(self.start("old")[0], 0)
        accounts.switch(self.ws, "claude", "two")
        code, text = self.start("old")
        self.assertEqual(code, 0, text)
        self.assertIn(f"CLAUDE_CONFIG_DIR={shlex.quote(str(self.ws / 'one'))}", text)
        self.usage["claude:one"] = 24
        with redirect_stdout(StringIO()) as out:
            code = unit.main(["finish", "--workspace", str(self.ws), "--unit", "old", "--result", "accepted",
                              "--no-receipt", "read only"])
        self.assertEqual(code, 0)
        self.assertIn("refreshed quota", out.getvalue())
        self.assertEqual(json.loads(self.state.read_text())["claude:one"]["five_hour_pct"], 24)


if __name__ == "__main__":
    unittest.main()
