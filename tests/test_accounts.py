"""Project account selection with fake homes and clients."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile
import unittest
from unittest.mock import patch

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_resolve_lanes import authorized_lane, fresh_state, profile_text, resolve_lanes as lanes, run_script  # noqa: E402
import panel
import read_quota
import session_audit
import shared_quota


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
        self.cli("set", "--pool", "gemini", "--name", "other", "--home", "dir", success=False)
        self.cli("set", "--pool", "codex", "--name", "other", success=False)
        self.assertEqual(self.config.read_bytes(), saved)
        self.cli("unset", "--pool", "claude")
        self.assertEqual(json.loads(self.config.read_text())["accounts"], {"gemini": {"name": "private"}})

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
