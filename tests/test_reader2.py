"""Phase 2 reader regressions using synthetic observations and isolated state."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from test_read_quota import FIVE_RESET, NOW, WEEK_RESET, event, read_quota, run, write_log
from test_resolve_lanes import authorized_lane, profile_text, resolve_lanes


class ReaderStateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "codex"
        self.ws = Path(tmp.name) / "workspace"
        (self.ws / ".orchestration").mkdir(parents=True)
        self.state = self.ws / ".orchestration" / "provider-state.json"

    def candidate(self, model, pool, now=NOW, **options):
        profile = self.ws / resolve_lanes.WORKSPACE_PROFILE
        profile.write_text(profile_text(authorized_lane(model, "high", pool)), encoding="utf-8")
        result = resolve_lanes.resolve_from_paths(
            workspace=self.ws, now=resolve_lanes.parse_iso_utc(now),
            candidate=f"{model}:high", unit_size="m", **options,
        )
        return result["candidate"]

    def test_partial_manual_write_preserves_either_window_and_its_legacy_time(self):
        earlier = "2026-11-23T13:58:00Z"
        for flag, changed, preserved in (
            ("--five-hour", "five_hour", "weekly"),
            ("--weekly", "weekly", "five_hour"),
        ):
            with self.subTest(flag=flag):
                self.state.write_text(json.dumps({
                    "codex": {
                        "status": "up",
                        f"{preserved}_pct": 99,
                        "observed_at": earlier,
                        "local_setting": {"keep": True},
                    },
                    "_private": {"keep": True},
                }), encoding="utf-8")
                result = run("--source", "manual", "--provider", "codex", flag, "11",
                             "--write", "--workspace", str(self.ws), "--now", NOW)
                self.assertEqual(result.returncode, 0, result.stderr)
                state = json.loads(self.state.read_text(encoding="utf-8"))
                pool = state["codex"]
                self.assertEqual(pool[f"{preserved}_pct"], 99)
                self.assertEqual(pool[f"{preserved}_observed_at"], earlier)
                self.assertEqual(pool[f"{preserved}_source_time"], earlier)
                self.assertEqual(pool[f"{changed}_pct"], 11)
                self.assertEqual(pool[f"{changed}_observed_at"], NOW)
                self.assertEqual(pool["local_setting"], {"keep": True})
                self.assertEqual(state["_private"], {"keep": True})
                self.assertFalse(self.candidate("gpt-6.2-sol", "codex")["dispatch_ok"])

    def test_manual_unknown_zero_and_omitted_are_distinct(self):
        self.state.write_text(json.dumps({"codex": {"five_hour_pct": 99, "weekly_pct": 88}}),
                              encoding="utf-8")
        base = ("--source", "manual", "--provider", "codex",
                "--write", "--workspace", str(self.ws), "--now", NOW)
        zero = run(*base, "--five-hour", "0")
        self.assertEqual(zero.returncode, 0, zero.stderr)
        pool = json.loads(self.state.read_text(encoding="utf-8"))["codex"]
        self.assertEqual(pool["five_hour_pct"], 0)
        self.assertEqual(pool["weekly_pct"], 88)
        self.assertIsNone(pool["weekly_observed_at"])

        clear = run(*base, "--five-hour", "unknown")
        self.assertEqual(clear.returncode, 0, clear.stderr)
        pool = json.loads(self.state.read_text(encoding="utf-8"))["codex"]
        self.assertIsNone(pool["five_hour_pct"])
        self.assertEqual(pool["weekly_pct"], 88)
        self.assertIsNone(pool["weekly_observed_at"])

    def test_reset_codex_windows_remain_unknown_on_write(self):
        write_log(self.home, "expired.jsonl", [
            event("2026-11-23T12:09:25Z", primary=(300, 99, FIVE_RESET), secondary=(10080, 82, WEEK_RESET)),
        ])
        self.state.write_text(json.dumps({"codex": {"five_hour_pct": 8, "weekly_pct": 12}}),
                              encoding="utf-8")
        after_resets = "2026-11-26T00:00:00Z"
        result = run("--codex-home", str(self.home), "--format", "json", "--write",
                     "--workspace", str(self.ws), "--now", after_resets)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("percentage is unknown", result.stderr)
        pool = json.loads(self.state.read_text(encoding="utf-8"))["codex"]
        self.assertIsNone(pool["five_hour_pct"])
        self.assertIsNone(pool["weekly_pct"])
        self.assertEqual(pool["five_hour_resets_at"], "2026-11-23T17:08:18Z")
        self.assertEqual(pool["weekly_resets_at"], "2026-11-25T19:34:32Z")
        self.assertFalse(self.candidate("gpt-6.2-sol", "codex", now=after_resets)["dispatch_ok"])

    def test_codex_session_log_write_preserves_future_source_staleness(self):
        for source_time, future in (
            ("2026-11-23T14:00:01Z", True),
            (NOW, False),
            ("2026-11-23T13:50:00Z", False),
        ):
            with self.subTest(source_time=source_time):
                write_log(self.home, "session.jsonl", [
                    event(source_time, primary=(300, 10, FIVE_RESET), secondary=(10080, 10, WEEK_RESET)),
                ])
                self.state.write_text("{}", encoding="utf-8")
                result = run("--codex-home", str(self.home), "--format", "json", "--write",
                             "--workspace", str(self.ws), "--now", NOW)
                self.assertEqual(result.returncode, 0, result.stderr)
                reading = json.loads(result.stdout)
                self.assertEqual(reading["origin"], "session_log")
                self.assertEqual(reading["observed_at"], NOW)
                self.assertEqual(reading["source_time"], source_time)
                self.assertIs(reading.get("stale", False), future)
                if future:
                    self.assertIn("source_time is in the future", " ".join(reading["warnings"]))
                    self.assertIn("source_time is in the future", result.stderr)
                else:
                    self.assertEqual(reading["warnings"], [])
                pool = json.loads(self.state.read_text(encoding="utf-8"))["codex"]
                self.assertEqual(pool["source_time"], source_time)
                self.assertIs(pool["source_stale"], future)
                for window in ("five_hour", "weekly"):
                    self.assertIs(pool[f"{window}_source_stale"], future)
                self.assertIs(self.candidate("gpt-6.2-sol", "codex")["dispatch_ok"], not future)

    def test_repeated_claude_cache_reads_preserve_stale_source_across_manual_patch(self):
        cache = self.ws / "claude-cache.json"
        measured = datetime(2026, 11, 23, 13, tzinfo=timezone.utc)
        cache.write_text(json.dumps({
            "cachedUsageUtilization": {
                "fetchedAtMs": measured.timestamp() * 1000,
                "utilization": {"five_hour": {"utilization": 34}, "seven_day": {"utilization": 41}},
            },
        }), encoding="utf-8")
        self.state.write_text("{}", encoding="utf-8")
        for hour in (14, 15):
            now = measured.replace(hour=hour)
            timestamp = read_quota.format_iso_utc(now)
            result = run("--source", "claude", "--claude-credentials", str(self.ws / "no-credentials"),
                         "--claude-json", str(cache), "--format", "json", "--write",
                         "--workspace", str(self.ws), "--now", timestamp)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)["stale"])
            pool = json.loads(self.state.read_text(encoding="utf-8"))["claude"]
            self.assertEqual(pool["observed_at"], timestamp)
            self.assertEqual(pool["source_time"], "2026-11-23T13:00:00Z")
            self.assertTrue(pool["source_stale"])
            self.assertEqual(pool["weekly_source_time"], "2026-11-23T13:00:00Z")
            self.assertTrue(pool["weekly_source_stale"])
            self.assertFalse(self.candidate("claude-opus-5-5", "claude", now=timestamp)["dispatch_ok"])
        patch_time = read_quota.format_iso_utc(now + timedelta(minutes=1))
        partial = run("--source", "manual", "--provider", "claude", "--five-hour", "10",
                      "--write", "--workspace", str(self.ws), "--now", patch_time)
        self.assertEqual(partial.returncode, 0, partial.stderr)
        pool = json.loads(self.state.read_text(encoding="utf-8"))["claude"]
        self.assertFalse(pool["five_hour_source_stale"])
        self.assertTrue(pool["weekly_source_stale"])
        self.assertEqual(pool["weekly_observed_at"], timestamp)

    def test_older_claude_cache_cannot_reopen_weekly_stop(self):
        cache = self.ws / "claude.json"
        now = resolve_lanes.parse_iso_utc(NOW)
        cache.write_text(json.dumps({"cachedUsageUtilization": {
            "fetchedAtMs": (now - timedelta(minutes=1)).timestamp() * 1000,
            "utilization": {"five_hour": {"utilization": 10}, "seven_day": {"utilization": 10}},
        }}), encoding="utf-8")
        state = read_quota.apply_reading({}, read_quota.read_manual("claude", five_hour=10, weekly=99, now=now))
        self.state.write_text(json.dumps(state), encoding="utf-8")
        original = self.state.read_bytes()
        for source in ("claude", "all"):
            with self.subTest(source=source):
                missing = str(self.ws / "absent")
                extra = ("--codex-home", missing, "--antigravity-daemon-dir", missing) if source == "all" else ()
                result = run("--source", source, "--claude-json", str(cache), "--claude-credentials", missing,
                             "--codexbar-cache", missing, "--write", "--workspace", str(self.ws), "--format", "json",
                             "--now", read_quota.format_iso_utc(now + timedelta(seconds=30)), *extra)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("kept existing", result.stderr)
                self.assertEqual(self.state.read_bytes(), original)
                self.assertFalse(self.candidate("claude-opus-5-5", "claude")["dispatch_ok"])

    def test_out_of_order_writes_compare_each_window_and_allow_newer_updates(self):
        now = resolve_lanes.parse_iso_utc(NOW)

        def update(state, seconds, **options):
            reading = read_quota.read_manual("claude", now=now + timedelta(seconds=seconds), **options)
            read_quota.apply_reading(state, reading)
            return state["claude"]

        for order in ((0, 60), (60, 0)):
            state = {}
            readings = {0: {"five_hour": 11, "weekly": 10}, 60: {"weekly": 99}}
            for t in order:
                pool = update(state, t, **readings[t])
            self.assertEqual((pool["five_hour_pct"], pool["weekly_pct"]), (11, 99))
            self.assertEqual(update(state, 60, weekly=12)["weekly_pct"], 99)
            self.assertEqual(update(state, 61, weekly=12)["weekly_pct"], 12)

    def test_antigravity_preserves_historical_week_without_synthesizing_an_observation(self):
        now = datetime(2026, 11, 23, 14, tzinfo=timezone.utc)
        with patch.object(read_quota, "find_antigravity_hub", return_value={"synthetic": True}), \
             patch.object(read_quota, "fetch_antigravity_status"), \
             patch.object(read_quota, "extract_antigravity_pools", return_value=[
                 {"pool": "gemini", "used_pct": 22.0, "remaining_fraction": 0.78, "reset_time": None},
             ]):
            reading = read_quota.read_antigravity(self.ws, now)
        earlier = "2026-11-13T14:00:00Z"
        state = read_quota.apply_reading({"gemini": {"weekly_pct": 99, "observed_at": earlier}}, reading)
        self.assertEqual(state["gemini"]["supported_windows"], ["five_hour"])
        self.assertEqual(state["gemini"]["weekly_pct"], 99)
        self.assertEqual(state["gemini"]["weekly_observed_at"], earlier)
        self.assertEqual(state["gemini"]["weekly_source_time"], earlier)
        self.assertEqual(state["gemini"]["five_hour_observed_at"], NOW)
        self.state.write_text(json.dumps(state), encoding="utf-8")
        candidate = self.candidate("gemini-4-neon", "gemini")
        self.assertTrue(candidate["dispatch_ok"])
        self.assertIsNone(candidate["projected_weekly_pct"])
        new = read_quota.apply_reading({}, reading)["gemini"]
        self.assertIsNone(new.get("weekly_pct"))
        self.assertNotIn("weekly_observed_at", new)

    def test_named_codex_pool_write_preserves_account_identity_and_shared_pool(self):
        shared = {"five_hour_pct": 10, "weekly_pct": 10, "observed_at": NOW}
        seat_key = "codex-Test.Seat"
        self.state.write_text(json.dumps({"codex": shared, seat_key: {"label": "keep"}}), encoding="utf-8")
        observation = event(NOW, primary=(300, 99, FIVE_RESET))
        observation["payload"]["account_id"] = "acct-test"
        write_log(self.home, "seat.jsonl", [observation])
        result = run("--source", "codex", "--codex-home", str(self.home),
                     "--codex-account", "acct-test", "--codex-pool", seat_key, "--format", "json",
                     "--write", "--workspace", str(self.ws), "--now", NOW)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["provider"], seat_key.lower())
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(state["codex"], shared)
        self.assertEqual(state[seat_key]["account"], "acct-test")
        self.assertEqual(state[seat_key]["five_hour_pct"], 99)
        self.assertEqual(state[seat_key]["label"], "keep")
        self.assertTrue(self.candidate("gpt-6.2-sol", "codex")["dispatch_ok"])
        self.assertFalse(self.candidate("gpt-6.2-sol", "codex", account=seat_key)["dispatch_ok"])

    def test_account_rebinding_uses_its_own_measurement_and_stops_with_open_units(self):
        seat = "codex-work"
        model = "gpt-6.2-sol"
        self.state.write_text("{}", encoding="utf-8")

        def refresh(account, timestamp, pct):
            row = event(timestamp, primary=(300, pct, FIVE_RESET), secondary=(10080, 10, WEEK_RESET))
            row["payload"]["account_id"] = account
            write_log(self.home, account + ".jsonl", [row])
            (self.home / "auth.json").write_text(json.dumps({"tokens": {"account_id": account}}), encoding="utf-8")
            return run("--source", "codex", "--codex-home", str(self.home), "--codex-pool", seat,
                       "--workspace", str(self.ws), "--write", "--now", NOW, "--format", "json")

        newer, older = "2026-11-23T13:59:00Z", "2026-11-23T13:58:30Z"
        self.assertEqual(refresh("alpha", newer, 10).returncode, 0)
        self.assertTrue(self.candidate(model, "codex", account=seat, unit="held")["dispatch_ok"])
        before = self.state.read_bytes()
        denied = refresh("beta", older, 87)
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn("outstanding reservations", denied.stderr)
        self.assertEqual(self.state.read_bytes(), before)
        resolve_lanes.cancel_unit(self.state, unit="held", now=resolve_lanes.parse_iso_utc(NOW))
        resolve_lanes.record_burn(self.state, provider=seat, model=model, effort="high", unit_size="m",
                                  before_5h=9, after_5h=10, now=NOW)
        self.assertIn(seat, json.loads(self.state.read_bytes())["_calibration"]["pools"])

        self.assertEqual(refresh("beta", older, 87).returncode, 0)
        state = json.loads(self.state.read_bytes())
        self.assertEqual(state[seat]["account"], "beta")
        self.assertNotIn(seat, state["_calibration"]["pools"])
        self.assertNotIn(f"{seat}/{model}/high", state["_calibration"]["lanes"])
        beta = self.candidate(model, "codex", account=seat)
        self.assertEqual(beta["projected_five_hour_pct"], 94)
        self.assertFalse(beta["dispatch_ok"])
        self.assertEqual(refresh("alpha", newer, 10).returncode, 0)
        self.assertTrue(self.candidate(model, "codex", account=seat)["dispatch_ok"])

    def test_older_identified_reading_cannot_reuse_anonymous_quota(self):
        seat = "codex-work"
        self.state.write_text(json.dumps({seat: {"five_hour_pct": 10, "weekly_pct": 10, "observed_at": NOW}}),
                              encoding="utf-8")
        row = event("2026-11-23T13:59:00Z", primary=(300, 87, FIVE_RESET))
        row["payload"]["account_id"] = "beta"
        write_log(self.home, "beta.jsonl", [row])
        before = self.state.read_bytes()
        result = run("--codex-home", str(self.home), "--codex-pool", seat, "--workspace", str(self.ws),
                     "--write", "--now", NOW, "--format", "json")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Cannot attribute", result.stderr)
        self.assertEqual(self.state.read_bytes(), before)

    def test_unlabelled_session_cannot_rebind_an_existing_account(self):
        write_log(self.home, "unlabelled.jsonl", [event(NOW)])
        auth = self.home / "auth.json"
        args = ("--codex-home", str(self.home), "--codex-pool", "codex-work",
                "--workspace", str(self.ws), "--write", "--now", NOW, "--format", "json")
        auth.write_text(json.dumps({"tokens": {"account_id": "alpha"}}), encoding="utf-8")
        self.state.write_text("{}", encoding="utf-8")
        first = run(*args)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertTrue(json.loads(first.stdout)["account_inferred"])
        before = self.state.read_bytes()
        auth.write_text(json.dumps({"tokens": {"account_id": "beta"}}), encoding="utf-8")
        switched = run(*args)
        self.assertNotEqual(switched.returncode, 0)
        self.assertIn("Cannot verify", switched.stderr)
        self.assertEqual(self.state.read_bytes(), before)

    def test_explicit_codex_home_rejects_previous_accounts_logs(self):
        observation = event(NOW)
        observation["payload"]["account_id"] = "acct-previous"
        write_log(self.home, "old-account.jsonl", [observation])
        (self.home / "auth.json").write_text(json.dumps({"tokens": {"account_id": "acct-current"}}),
                                            encoding="utf-8")
        result = run("--codex-home", str(self.home), "--format", "json", "--now", NOW)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("unscoped session fallback refused", result.stderr)

    def test_codex_json_error_distinguishes_first_use_from_an_unmatched_account(self):
        args = ("--codex-home", str(self.home), "--codex-account", "acct-selected",
                "--format", "json", "--now", NOW)
        no_logs = run(*args)
        self.assertEqual(no_logs.returncode, 1, no_logs.stdout)
        self.assertEqual(json.loads(no_logs.stdout)["error_kind"], "quota_unavailable")

        corrupt = write_log(self.home, "truncated.jsonl", ['{"type": "event_msg", "payload": {"rate_limits":'])
        unreadable = run(*args)
        self.assertEqual(unreadable.returncode, 1, unreadable.stdout)
        self.assertEqual(json.loads(unreadable.stdout)["error_kind"], "invalid_measurement")
        corrupt.unlink()

        write_log(self.home, "unscoped.jsonl", [event(NOW)])
        unmatched = run(*args)
        self.assertEqual(unmatched.returncode, 1, unmatched.stdout)
        self.assertEqual(json.loads(unmatched.stdout)["error_kind"], "account_not_found")


def antigravity_status(*configs):
    return {"userStatus": {"cascadeModelConfigData": {"clientModelConfigs": list(configs)}}}


def antigravity_model(model_id, remaining_fraction, **quota_fields):
    return {
        "modelId": model_id,
        "quotaInfo": {"remainingFraction": remaining_fraction, **quota_fields},
    }


class AntigravityPoolTests(unittest.TestCase):
    def test_unrelated_model_has_its_own_pool_in_cli_output(self):
        gemini_reset = "2026-11-23T19:00:00Z"
        unrelated_reset = "2026-11-23T15:00:00Z"
        status = antigravity_status(
            antigravity_model("gemini-4-neon-high", 0.9, resetTime=gemini_reset),
            antigravity_model("gpt-oss-120b", 0.01, resetTime=unrelated_reset),
        )
        with patch.object(read_quota, "find_antigravity_hub", return_value={"synthetic": True}), \
             patch.object(read_quota, "fetch_antigravity_status", return_value=status):
            args = ["--source", "antigravity", "--now", NOW]
            with redirect_stdout(StringIO()) as json_output:
                self.assertEqual(read_quota.main([*args, "--format", "json"]), 0)
            with redirect_stdout(StringIO()) as text_output:
                self.assertEqual(read_quota.main(args), 0)

        reading = json.loads(json_output.getvalue())
        pools = {p["pool"]: p for p in reading["pools"]}
        self.assertEqual(pools["gemini"]["used_pct"], 10.0)
        self.assertEqual(pools["gemini"]["models"], ["gemini-4-neon-high"])
        self.assertEqual(pools["unmapped:gpt-oss-120b"]["used_pct"], 99.0)
        self.assertEqual(pools["unmapped:gpt-oss-120b"]["reset_time"], unrelated_reset)
        self.assertEqual(reading["five_hour_pct"], 10.0)
        self.assertEqual(reading["five_hour_resets_at"], gemini_reset)
        self.assertEqual(reading["resets_at"], gemini_reset)
        self.assertIn("gemini 10% used", text_output.getvalue())
        self.assertIn("unmapped:gpt-oss-120b 99% used", text_output.getvalue())
        state = read_quota.apply_reading({}, reading)
        self.assertEqual(set(state), {"gemini"})
        self.assertEqual(state["gemini"]["five_hour_pct"], 10.0)
        self.assertEqual(state["gemini"]["resets_at"], gemini_reset)

    def test_provider_pool_ids_group_models_across_config_and_quota_info(self):
        first = {**antigravity_model("gemini-4-neon-high", 0.9), "poolId": " GEMINI "}
        second = antigravity_model("custom-shared", 0.6, quotaGroup="gemini")
        third = antigravity_model("gemini-other", 0.01, bucketId="distinct-bucket")
        pools = {p["pool"]: p for p in read_quota.extract_antigravity_pools(antigravity_status(first, second, third))}
        self.assertEqual(pools["gemini"]["models"], ["gemini-4-neon-high", "custom-shared"])
        self.assertEqual(pools["gemini"]["remaining_fraction"], 0.6)
        self.assertEqual(pools["gemini"]["used_pct"], 40.0)
        self.assertEqual(pools["distinct-bucket"]["models"], ["gemini-other"])

    def test_known_gemini_models_still_share_a_pool(self):
        status = antigravity_status(
            antigravity_model("gemini-4-neon-high", 0.9),
            antigravity_model("gemini-4-hydrogen-high", 0.7),
            antigravity_model("hydrogen-low", 0.8),
        )
        gemini, = read_quota.extract_antigravity_pools(status)
        self.assertEqual(gemini["pool"], "gemini")
        self.assertEqual(gemini["models"], ["gemini-4-neon-high", "gemini-4-hydrogen-high", "hydrogen-low"])
        self.assertEqual(gemini["remaining_fraction"], 0.7)
        self.assertEqual(gemini["used_pct"], 30.0)

    def test_pool_map_groups_verified_shared_models(self):
        status = antigravity_status(
            antigravity_model("gemini-4-neon-high", 0.9),
            antigravity_model("custom-shared", 0.4),
        )
        pool_map = {"custom-shared": "gemini"}
        gemini, = read_quota.extract_antigravity_pools(status, pool_map=pool_map)
        self.assertEqual(gemini["models"], ["gemini-4-neon-high", "custom-shared"])
        self.assertEqual(gemini["used_pct"], 60.0)
        with patch.object(read_quota, "find_antigravity_hub", return_value={"synthetic": True}), \
             patch.object(read_quota, "fetch_antigravity_status", return_value=status):
            reading = read_quota.read_antigravity(Path("unused"), read_quota.parse_iso_utc(NOW), pool_map=pool_map)
        self.assertEqual(reading["five_hour_pct"], 60.0)

    def test_unrelated_only_reading_refuses_to_overwrite_gemini(self):
        status = antigravity_status(
            antigravity_model("experimental-foo-1", 0.01, poolId="gemini\nclaude-agy"),
            antigravity_model("gpt-oss-120b", 0.5, quotaPool={"name": "gemini"}),
        )
        with patch.object(read_quota, "find_antigravity_hub", return_value={"synthetic": True}), \
             patch.object(read_quota, "fetch_antigravity_status", return_value=status):
            reading = read_quota.read_antigravity(Path("unused"), read_quota.parse_iso_utc(NOW))
        self.assertIsNone(reading["five_hour_pct"])
        self.assertIsNone(reading["five_hour_resets_at"])
        self.assertIsNone(reading["resets_at"])
        self.assertEqual([p["pool"] for p in reading["pools"]], ["unmapped:experimental-foo-1", "unmapped:gpt-oss-120b"])
        state = {"gemini": {"five_hour_pct": 22.0, "resets_at": "2026-11-23T19:00:00Z"}}
        before = json.dumps(state)
        with self.assertRaisesRegex(read_quota.QuotaError, "no gemini pool"):
            read_quota.apply_reading(state, reading)
        self.assertEqual(json.dumps(state), before)
