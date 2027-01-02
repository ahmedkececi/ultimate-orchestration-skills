"""Tests for read_quota.py using temporary Codex homes and workspaces only (never the real ~/.codex)."""

from http.client import BadStatusLine, IncompleteRead
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
import re
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch
import urllib.error

import _test_env  # noqa: F401

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_resolve_lanes import SCRIPTS_DIR, resolve_lanes  # noqa: F401  (adds SCRIPTS_DIR to sys.path)

import read_quota  # noqa: E402

SCRIPT = SCRIPTS_DIR / "read_quota.py"
NOW = "2026-11-23T14:00:00Z"
FIVE_RESET = 1795453698  # 2026-11-23T17:08:18Z, after NOW
WEEK_RESET = 1795635272  # 2026-11-25T19:34:32Z, after NOW
RESET_WARNING = f"five_hour window reset at {NOW}; percentage is unknown until refreshed."


def event(timestamp, *, limit_id="codex", primary=(300, 2.0, FIVE_RESET), secondary=(10080, 90.0, WEEK_RESET)):
    limits = {"limit_id": limit_id}
    for name, spec in (("primary", primary), ("secondary", secondary)):
        if spec is not None:
            limits[name] = {"window_minutes": spec[0], "used_percent": spec[1], "resets_at": spec[2]}
    return {"timestamp": timestamp, "type": "event_msg", "payload": {"type": "token_count", "rate_limits": limits}}


def write_log(home, relpath, events, mtime=None):
    path = Path(home) / "sessions" / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(e if isinstance(e, str) else json.dumps(e) for e in events) + "\n", encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _symlink_or_skip(test_case, link_path, target_path, *, is_dir=False):
    try:
        os.symlink(str(target_path), str(link_path), target_is_directory=is_dir)
    except (OSError, NotImplementedError) as exc:
        if sys.platform == "win32":
            test_case.skipTest(f"Symlink creation unavailable on Windows runner: {exc}")
        raise


def run(*args, env=None):
    run_env = None
    if env is not None:
        run_env = {**os.environ, **env}
    return subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=run_env,
    )


class ClaudeWindowTests(unittest.TestCase):
    def test_context_names_the_part_in_use(self):
        for text, size in (("**Tokens:** 5k / 1m (1%)\\n **Tokens:** 41.8k / 400k (10%)", 400_000), ("**Tokens:** 5k / 1m (1%)", 1_000_000),
                           ("**Tokens:** 900 / 200.5K (0%)", 200_500), ("Unknown command", None), ("", None)):
            with patch.object(read_quota.subprocess, "Popen") as run:
                child = run.return_value.__enter__.return_value
                child.communicate.return_value = f"## Context Usage\n\n{text}  \n".encode(), None
                self.assertEqual(read_quota.claude_window("/logins/work", "claude-opus-5-6", pause=0), size)
                child.kill.assert_called_once()
            self.assertEqual(run.call_args.kwargs["env"]["CLAUDE_CONFIG_DIR"], "/logins/work")


class ReadQuotaTests(unittest.TestCase):
    def test_legacy_reset_cannot_preserve_a_weekly_counter(self):
        old = {"weekly_pct": 20, "resets_at": "2026-11-23T15:00:00Z"}
        new = {"source": "codex", "observed_at": NOW, "weekly_pct": None}
        self.assertFalse(read_quota._keep_window(old, new, "weekly"))
        resolve_lanes.preserve_window_metadata(old, "weekly")
        self.assertIsNone(old["weekly_resets_at"])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "codex"
        self.ws = Path(self._tmp.name) / "ws"
        (self.ws / ".orchestration").mkdir(parents=True)
        self.state = self.ws / ".orchestration" / "provider-state.json"

    def read_json_output(self, *extra):
        result = run("--codex-home", str(self.home), "--format", "json", "--now", NOW, *extra)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_parses_last_codex_record_and_reports_both_times(self):
        write_log(
            self.home,
            "2026/11/23/a.jsonl",
            [
                event("2026-11-23T10:00:00.000Z", primary=(300, 50.0, FIVE_RESET)),
                "not json {\"rate_limits\"",
                event("2026-11-23T11:00:00.000Z", limit_id="other", primary=(300, 99.0, FIVE_RESET)),
                event("2026-11-23T12:09:25.934Z"),
                {"timestamp": "2026-11-23T12:10:00Z", "payload": {"rate_limits": None}},
            ],
        )
        reading = self.read_json_output()
        self.assertEqual(reading["five_hour_pct"], 2.0)
        self.assertEqual(reading["weekly_pct"], 90.0)
        self.assertEqual(reading["source_time"], "2026-11-23T12:09:25.934000Z")
        self.assertEqual(reading["observed_at"], NOW)
        self.assertEqual(reading["five_hour_resets_at"], "2026-11-23T17:08:18Z")
        self.assertEqual(reading["resets_at"], "2026-11-23T17:08:18Z")

    def test_windows_match_by_minutes_not_position(self):
        write_log(
            self.home,
            "a.jsonl",
            [event("2026-11-23T12:00:00Z", primary=(10080, 77.0, WEEK_RESET), secondary=(300, 11.0, FIVE_RESET))],
        )
        reading = self.read_json_output()
        self.assertEqual(reading["five_hour_pct"], 11.0)
        self.assertEqual(reading["weekly_pct"], 77.0)

    def test_large_unrelated_log_rows_do_not_hide_account_or_usage(self):
        meta = {"type": "session_meta", "payload": {"account_id": "sample"}}
        output = {"timestamp": NOW, "type": "response_item", "payload": {"error": "ü" * 150000}}
        path = write_log(self.home, "a.jsonl", [meta, output, event(NOW)])
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes().replace(b"\n", b"\r\n"))
        with patch.object(read_quota.json, "loads", wraps=json.loads) as loads:
            reading = read_quota.read_codex(self.home, resolve_lanes.parse_iso_utc(NOW), explicit_codex_home=True)
        self.assertEqual(loads.call_count, 2)
        self.assertEqual((reading["account"], reading["five_hour_pct"]), ("sample", 2))

    def test_a_huge_log_is_read_at_its_start_and_end(self):
        meta = {"type": "session_meta", "payload": {"account_id": "sample"}}
        filler = [{"timestamp": NOW, "type": "response_item", "payload": "x" * 50}] * 40
        early = event("2026-11-23T11:00:00Z", primary=(300, 40.0, FIVE_RESET))
        for rows, pct in (([meta, *filler, early, *filler, event(NOW), *filler[:3]], 2),
                          ([meta, *filler, early, *filler], 40)):  # Nothing at the end, so all is read.
            path = write_log(self.home, "a.jsonl", rows)
            for end in range(600, 720):  # The end can begin anywhere in a row, also exactly between two.
                with patch.multiple(read_quota, LOG_START=100, LOG_END=end):
                    reading = read_quota.read_codex(self.home, resolve_lanes.parse_iso_utc(NOW), explicit_codex_home=True)
                self.assertEqual((reading["account"], reading["five_hour_pct"]), ("sample", pct))
        self.assertGreater(path.stat().st_size, 5000)

    def test_newest_file_wins_and_older_file_is_fallback(self):
        write_log(self.home, "old.jsonl", [event("2026-11-22T12:00:00Z", primary=(300, 40.0, FIVE_RESET))], mtime=1_000_000)
        write_log(self.home, "new.jsonl", [event("2026-11-23T12:00:00Z", primary=(300, 6.0, FIVE_RESET))], mtime=2_000_000)
        self.assertEqual(self.read_json_output()["five_hour_pct"], 6.0)
        write_log(self.home, "newest.jsonl", [{"type": "session_meta"}], mtime=3_000_000)
        self.assertEqual(self.read_json_output()["five_hour_pct"], 6.0)

    def test_expired_codex_window_estimates_zero_without_clearing_weekly_limit(self):
        write_log(self.home, "a.jsonl", [event("2026-11-23T01:00:00Z", primary=(300, 88.0, 1795400000))])
        reading = self.read_json_output()
        self.assertEqual(reading["five_hour_pct"], 0)
        self.assertEqual(reading["weekly_pct"], 90.0)
        self.assertEqual(reading["resets_at"], "2026-11-25T19:34:32Z")
        self.assertTrue(reading["warnings"])

    def test_reset_is_not_a_measurement_and_cannot_hide_a_live_limit(self):
        reset = int(resolve_lanes.parse_iso_utc(NOW).timestamp())
        write_log(self.home, "a.jsonl", [event("2026-11-23T13:00:00Z", primary=(300, 88, reset))])
        reading = self.read_json_output()
        self.assertEqual(reading["five_hour_pct"], 0)
        self.assertIn("assuming 0%", reading["warnings"][0])
        self.assertIsNone(read_quota.apply_reading({}, reading)["codex"]["five_hour_pct"])
        active = {"five_hour_pct": 97, "five_hour_resets_at": "2026-11-23T15:00:00Z",
                  "observed_at": "2026-11-23T12:59:00Z"}
        read_quota.apply_reading({"codex": active}, reading)
        self.assertEqual((active["five_hour_pct"], active["weekly_pct"]), (97, 90))
        weekly = {"weekly_pct": 99, "weekly_resets_at": "2026-11-24T14:00:00Z"}
        partial = dict(reading, weekly_pct=None, weekly_resets_at=None)
        read_quota.apply_reading({"codex": weekly}, partial)
        self.assertEqual(weekly["weekly_pct"], 99)

    def test_codex_reset_requires_a_real_boundary_after_the_observation(self):
        reset = int(resolve_lanes.parse_iso_utc(NOW).timestamp()) - 60
        write_log(self.home, "a.jsonl", [event(NOW, primary=(300, 96, reset))])
        self.assertEqual(self.read_json_output()["five_hour_pct"], 96)
        write_log(self.home, "a.jsonl", [event("2026-11-23T06:00:00Z", primary=(300, 96, None))])
        self.assertIsNone(self.read_json_output()["five_hour_pct"])

    def test_quota_refusal_beats_an_older_verified_reading_until_recovery(self):
        now = resolve_lanes.parse_iso_utc(NOW)
        self.home.mkdir()
        (self.home / "auth.json").write_text('{"account_id":"sample"}')
        usage = event("2026-11-23T13:00:00Z")
        usage["payload"]["account_id"] = "sample"
        failure = {"type": "event_msg", "timestamp": "2026-11-23T13:59:00Z",
                   "payload": {"type": "error", "codex_error_info": "usage_limit_exceeded"}}
        write_log(self.home, "a.jsonl", [usage, failure])
        with self.assertRaises(read_quota.QuotaError) as caught:
            read_quota.read_codex(self.home, now, explicit_codex_home=True)
        self.assertEqual(caught.exception.kind, "quota")
        write_log(self.home, "a.jsonl", [failure, dict(usage, timestamp=NOW)])
        self.assertEqual(read_quota.read_codex(self.home, now, explicit_codex_home=True)["five_hour_pct"], 2)
        unrelated = dict(failure, payload={"type": "error", "message": "HTTP 429", "account_id": "other"})
        write_log(self.home, "a.jsonl", [usage, unrelated])
        self.assertEqual(read_quota.read_codex(self.home, now)["account"], "sample")

    def test_codexbar_assumption_is_limited_to_the_passed_window(self):
        cache = Path(self._tmp.name) / "cache.json"
        row = {"updatedAt": "2026-11-23T13:55:00Z",
               "primaryWindow": {"usedPercent": 99, "resetAt": NOW, "limitWindowSeconds": 18000},
               "secondaryWindow": {"usedPercent": 96, "resetAt": "2026-11-24T13:55:00Z", "limitWindowSeconds": 604800}}
        cache.write_text(json.dumps({"snapshots": {"sample": row}}))
        reading = read_quota.read_codex(self.home, resolve_lanes.parse_iso_utc(NOW),
                                        account="sample", codexbar_cache=cache)
        self.assertEqual((reading["five_hour_pct"], reading["weekly_pct"]), (0, 96))

    def test_expired_manual_windows_are_unknown_on_write(self):
        self.state.write_text("{}")
        result = run("--source", "manual", "--provider", "codex", "--five-hour", "20", "--weekly", "98",
                     "--five-hour-resets", NOW, "--weekly-resets", NOW, "--now", NOW,
                     "--workspace", str(self.ws), "--write", "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        reading = json.loads(result.stdout)
        state = json.loads(self.state.read_text())["codex"]
        for entry in (reading, state):
            self.assertIsNone(entry["five_hour_pct"])
            self.assertIsNone(entry["weekly_pct"])
            self.assertIsNone(entry["resets_at"])
        self.assertEqual(reading["warnings"], [RESET_WARNING, RESET_WARNING.replace("five_hour", "weekly")])

    def test_default_output_is_one_line(self):
        write_log(self.home, "a.jsonl", [event("2026-11-23T12:09:25Z")])
        result = run("--codex-home", str(self.home), "--now", NOW)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stdout.strip().splitlines()), 1)
        self.assertIn("5h 2%", result.stdout)
        self.assertIn("weekly 90%", result.stdout)

    def test_write_updates_only_codex_fields_and_keeps_everything_else(self):
        write_log(self.home, "a.jsonl", [event("2026-11-23T12:09:25Z")])
        original = {
            "claude": {"status": "up", "five_hour_pct": 10, "observed_at": "2026-11-23T13:59:00Z"},
            "codex": {
                "status": "up",
                "down_until": None,
                "limit": None,
                "five_hour_pct": 70,
                "weekly_pct": 80,
                "resets_at": None,
                "observed_at": "2026-11-20T00:00:00Z",
                "note": "manual hint · codex log 2026-11-20T00:00:00Z · plan plus",
            },
            "_calibration": {"version": 1, "lanes": {"x": {"samples": 3}}},
        }
        self.state.write_text(json.dumps(original), encoding="utf-8")
        result = run("--codex-home", str(self.home), "--workspace", str(self.ws), "--write", "--now", NOW)
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(state["claude"], original["claude"])
        self.assertEqual(state["_calibration"], original["_calibration"])
        codex = state["codex"]
        self.assertEqual(codex["five_hour_pct"], 2.0)
        self.assertEqual(codex["weekly_pct"], 90.0)
        self.assertEqual(codex["resets_at"], "2026-11-23T17:08:18Z")
        self.assertEqual(codex["observed_at"], NOW)
        self.assertEqual(codex["status"], "up")
        self.assertEqual(codex["note"], "manual hint · plan plus · codex log 2026-11-23T12:09:25Z")
        # Second run replaces the fragment instead of stacking it.
        run("--codex-home", str(self.home), "--workspace", str(self.ws), "--write", "--now", NOW)
        again = json.loads(self.state.read_text(encoding="utf-8"))["codex"]["note"]
        self.assertEqual(again.count("codex log "), 1)

    def test_write_creates_codex_entry_when_missing(self):
        write_log(self.home, "a.jsonl", [event("2026-11-23T12:09:25Z")])
        self.state.write_text(json.dumps({"claude": {"status": "up"}}), encoding="utf-8")
        result = run("--codex-home", str(self.home), "--workspace", str(self.ws), "--write", "--now", NOW)
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(state["codex"]["status"], "up")
        self.assertEqual(state["codex"]["note"], "codex log 2026-11-23T12:09:25Z")
        self.assertEqual(state["claude"], {"status": "up"})

    def test_written_reading_is_fresh_for_the_resolver(self):
        write_log(self.home, "a.jsonl", [event("2026-11-20T12:00:00Z")])
        self.state.write_text("{}", encoding="utf-8")
        run("--codex-home", str(self.home), "--workspace", str(self.ws), "--write", "--now", NOW)
        raw = json.loads(self.state.read_text(encoding="utf-8"))
        states, _warnings = resolve_lanes.parse_provider_state(raw, resolve_lanes.parse_iso_utc(NOW), 5)
        self.assertFalse(states["codex"]["stale"])

    def test_write_without_existing_file_exits_1_and_creates_nothing(self):
        write_log(self.home, "a.jsonl", [event("2026-11-23T12:09:25Z")])
        result = run("--codex-home", str(self.home), "--workspace", str(self.ws), "--write", "--now", NOW)
        self.assertEqual(result.returncode, 1)
        self.assertIn("does not exist", result.stderr)
        self.assertFalse(self.state.exists())

    def test_write_refuses_symlinked_state_file(self):
        write_log(self.home, "a.jsonl", [event("2026-11-23T12:09:25Z")])
        target = Path(self._tmp.name) / "real.json"
        target.write_text("{}", encoding="utf-8")
        _symlink_or_skip(self, self.state, target)
        result = run("--codex-home", str(self.home), "--workspace", str(self.ws), "--write", "--now", NOW)
        self.assertEqual(result.returncode, 1)
        self.assertIn("symlink", result.stderr)
        self.assertEqual(target.read_text(encoding="utf-8"), "{}")

    def test_missing_record_exits_1_and_leaves_file_untouched(self):
        write_log(self.home, "a.jsonl", [event("2026-11-23T12:09:25Z", limit_id="other")])
        before = json.dumps({"codex": {"status": "up", "five_hour_pct": 5}})
        self.state.write_text(before, encoding="utf-8")
        result = run("--codex-home", str(self.home), "--workspace", str(self.ws), "--write", "--now", NOW)
        self.assertEqual(result.returncode, 1)
        self.assertIn("rate_limits", result.stderr)
        self.assertEqual(self.state.read_text(encoding="utf-8"), before)

    def test_missing_sessions_directory_exits_1(self):
        result = run("--codex-home", str(self.home), "--now", NOW)
        self.assertEqual(result.returncode, 1)
        self.assertIn("sessions", result.stderr)

    def test_isolated_help_exits_0(self):
        result = run("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ChatGPT web", result.stdout)

    def test_merge_note_helper(self):
        self.assertEqual(read_quota.merge_note(None, "T"), "codex log T")
        self.assertEqual(read_quota.merge_note("a · codex log X", "T"), "a · codex log T")

    def test_parallel_sessions_prefers_newest_rate_limits_timestamp_over_mtime(self):
        # Log A has a newer file mtime (e.g., a later non-rate-limit event),
        # while parallel Log B has a genuinely newer rate_limits timestamp.
        write_log(
            self.home,
            "parallel_newer_event.jsonl",
            [
                event(
                    "2026-11-23T12:15:00Z",
                    primary=(300, 14.0, FIVE_RESET),
                    secondary=(10080, 92.0, WEEK_RESET),
                )
            ],
            mtime=1700000100,
        )
        write_log(
            self.home,
            "newer_mtime_older_limit.jsonl",
            [
                event(
                    "2026-11-23T12:05:00Z",
                    primary=(300, 2.0, FIVE_RESET),
                    secondary=(10080, 88.0, WEEK_RESET),
                ),
                {"timestamp": "2026-11-23T12:20:00Z", "type": "other"},
            ],
            mtime=1700000200,
        )
        result = run("--codex-home", str(self.home), "--format", "json", "--now", NOW)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["source_time"], "2026-11-23T12:15:00Z")
        self.assertEqual(data["five_hour_pct"], 14.0)
        self.assertEqual(data["weekly_pct"], 92.0)

    def test_manual_write_updates_pool_preserves_other_keys_and_is_fresh(self):
        original = {
            "codex": {"status": "up", "five_hour_pct": 12, "observed_at": "2026-11-23T13:55:00Z"},
            "claude": {"status": "up", "five_hour_pct": 10, "weekly_pct": 20, "observed_at": None},
            "_calibration": {"version": 1, "lanes": {}},
            "_pending": {"u1": {"pool": "claude", "model": "claude-opus-5-5", "effort": "medium", "unit_size": "m", "five_hour_pct": 34.0, "weekly_pct": 40.0, "observed_at": "2026-11-23T13:50:00Z"}},
        }
        self.state.write_text(json.dumps(original), encoding="utf-8")
        res = run(
            "--source", "manual",
            "--provider", "anthropic",
            "--five-hour", "68",
            "--weekly", "45.5",
            "--five-hour-resets", "2026-11-23T18:00:00Z",
            "--weekly-resets", "2026-11-28T00:00:00Z",
            "--note", "from /usage",
            "--workspace", str(self.ws),
            "--now", NOW,
            "--write",
            "--format", "json",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        reading = json.loads(res.stdout)
        self.assertEqual(reading["source"], "manual")
        self.assertEqual(reading["provider"], "claude")
        self.assertEqual(reading["five_hour_pct"], 68.0)
        self.assertEqual(reading["weekly_pct"], 45.5)
        self.assertEqual(reading["resets_at"], "2026-11-23T18:00:00Z")
        self.assertEqual(reading["observed_at"], NOW)

        updated = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(updated["codex"], original["codex"])
        self.assertEqual(updated["_calibration"], original["_calibration"])
        self.assertEqual(updated["_pending"], original["_pending"])
        self.assertEqual(updated["claude"]["five_hour_pct"], 68.0)
        self.assertEqual(updated["claude"]["weekly_pct"], 45.5)
        self.assertEqual(updated["claude"]["resets_at"], "2026-11-23T18:00:00Z")
        self.assertEqual(updated["claude"]["observed_at"], NOW)
        self.assertEqual(updated["claude"]["note"], "from /usage")

        states, warnings = resolve_lanes.parse_provider_state(updated, resolve_lanes.parse_iso_utc(NOW), 5)
        self.assertFalse(states["claude"]["stale"])
        self.assertEqual(warnings, [])

    def test_manual_text_output_and_validation_errors(self):
        ok = run(
            "--source", "manual",
            "--provider", "claude",
            "--five-hour", "34",
            "--weekly", "40",
            "--now", NOW,
        )
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn("claude (manual): 5h 34%", ok.stdout)
        self.assertIn("weekly 40%", ok.stdout)

        for bad_args in (
            ("--source", "manual", "--provider", "claude", "--five-hour", "-1", "--now", NOW),
            ("--source", "manual", "--provider", "claude", "--weekly", "101", "--now", NOW),
            ("--source", "manual", "--provider", "claude", "--five-hour", "nan", "--now", NOW),
            ("--source", "manual", "--provider", "claude", "--five-hour", "20", "--five-hour-resets", "not-iso", "--now", NOW),
            ("--source", "manual", "--provider", "_calibration", "--five-hour", "20", "--now", NOW),
            ("--source", "manual", "--provider", "_pending", "--five-hour", "20", "--now", NOW),
            ("--source", "manual", "--five-hour", "20", "--now", NOW),
            ("--source", "manual", "--provider", "claude", "--now", NOW),
            ("--source", "codex", "--provider", "claude", "--five-hour", "20", "--now", NOW),
            ("--source", "manual", "--codex-home", str(self.home), "--provider", "claude", "--five-hour", "20", "--now", NOW),
        ):
            with self.subTest(bad_args=bad_args):
                res = run(*bad_args)
                self.assertNotEqual(res.returncode, 0, f"Expected failure for {bad_args}")

    def test_manual_write_refuses_missing_state_and_symlink(self):
        missing = run(
            "--source", "manual", "--provider", "claude", "--five-hour", "34", "--weekly", "40",
            "--workspace", str(self.ws), "--now", NOW, "--write",
        )
        self.assertEqual(missing.returncode, 1)
        self.assertFalse(self.state.exists())

        target = Path(self._tmp.name) / "real-manual.json"
        target.write_text("{}", encoding="utf-8")
        _symlink_or_skip(self, self.state, target)
        sym = run(
            "--source", "manual", "--provider", "claude", "--five-hour", "34", "--weekly", "40",
            "--workspace", str(self.ws), "--now", NOW, "--write",
        )
        self.assertEqual(sym.returncode, 1)
        self.assertIn("symlink", sym.stderr.lower())
        self.assertEqual(target.read_text(encoding="utf-8"), "{}")


class CodexParserRegressionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "codex"
        self.now_dt = resolve_lanes.parse_iso_utc(NOW)

    def test_bug1_ignores_response_item_and_non_token_count_spoofing(self):
        write_log(
            self.home,
            "spoof.jsonl",
            [
                event("2026-11-23T12:00:00Z", primary=(300, 22.0, FIVE_RESET), secondary=(10080, 44.0, WEEK_RESET)),
                {
                    "timestamp": "2026-11-23T12:05:00Z",
                    "type": "response_item",
                    "payload": {
                        "type": "function_call_output",
                        "rate_limits": {
                            "limit_id": "codex",
                            "primary": {"window_minutes": 300, "used_percent": 99.0, "resets_at": FIVE_RESET},
                        },
                    },
                },
                {
                    "timestamp": "2026-11-23T12:06:00Z",
                    "type": "event_msg",
                    "payload": {
                        "type": "agent_message",
                        "rate_limits": {
                            "limit_id": "codex",
                            "primary": {"window_minutes": 300, "used_percent": 98.0, "resets_at": FIVE_RESET},
                        },
                    },
                },
            ],
        )
        res = run("--codex-home", str(self.home), "--format", "json", "--now", NOW)
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["five_hour_pct"], 22.0)
        self.assertEqual(data["weekly_pct"], 44.0)
        self.assertEqual(data["source_time"], "2026-11-23T12:00:00Z")

    def test_bug2_accepts_null_and_missing_limit_id_while_ignoring_other_buckets(self):
        missing_id_event = {
            "timestamp": "2026-11-23T12:10:00Z",
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "rate_limits": {
                    "primary": {"window_minutes": 300, "used_percent": 17.5, "resets_at": FIVE_RESET},
                    "secondary": {"window_minutes": 10080, "used_percent": 52.0, "resets_at": WEEK_RESET},
                },
            },
        }
        write_log(
            self.home,
            "a.jsonl",
            [
                event("2026-11-23T12:05:00Z", limit_id=None, primary=(300, 12.0, FIVE_RESET)),
                missing_id_event,
                event("2026-11-23T12:15:00Z", limit_id="spark", primary=(300, 99.0, FIVE_RESET)),
            ],
        )
        res = run("--codex-home", str(self.home), "--format", "json", "--now", NOW)
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["five_hour_pct"], 17.5)
        self.assertEqual(data["weekly_pct"], 52.0)

        # Also test explicit limit_id: None alone
        home2 = Path(self._tmp.name) / "codex2"
        write_log(home2, "b.jsonl", [event("2026-11-23T12:05:00Z", limit_id=None, primary=(300, 31.0, FIVE_RESET))])
        res2 = run("--codex-home", str(home2), "--format", "json", "--now", NOW)
        self.assertEqual(res2.returncode, 0, res2.stderr)
        self.assertEqual(json.loads(res2.stdout)["five_hour_pct"], 31.0)

    def test_bug3_empty_latest_measurement_does_not_resurrect_older_reading(self):
        # Within same log: valid older record followed by newer empty rate_limits record.
        write_log(
            self.home,
            "same.jsonl",
            [
                event("2026-11-23T11:00:00Z", primary=(300, 30.0, FIVE_RESET), secondary=(10080, 40.0, WEEK_RESET)),
                event("2026-11-23T12:00:00Z", primary=None, secondary=None),
            ],
        )
        same_res = run("--codex-home", str(self.home), "--format", "json", "--now", NOW)
        self.assertEqual(same_res.returncode, 1)
        self.assertIn("empty or unreadable", same_res.stderr)

        # Across two logs: older log valid, newer log has empty/unreadable windows.
        home2 = Path(self._tmp.name) / "codex_two_logs"
        write_log(
            home2,
            "old.jsonl",
            [event("2026-11-23T11:00:00Z", primary=(300, 40.0, FIVE_RESET), secondary=(10080, 60.0, WEEK_RESET))],
            mtime=1_700_000_100,
        )
        write_log(
            home2,
            "new.jsonl",
            [
                {
                    "timestamp": "2026-11-23T12:30:00Z",
                    "type": "event_msg",
                    "payload": {
                        "type": "token_count",
                        "rate_limits": {
                            "limit_id": "codex",
                            "primary": {"window_minutes": 300, "used_percent": "bad", "resets_at": FIVE_RESET},
                        },
                    },
                }
            ],
            mtime=1_700_000_200,
        )
        two_res = run("--codex-home", str(home2), "--format", "json", "--now", NOW)
        self.assertEqual(two_res.returncode, 1)
        self.assertIn("refusing to resurrect older logs", two_res.stderr)

        # Meanwhile, rate_limits: null and partial truncated JSON do NOT hide valid measurements.
        home3 = Path(self._tmp.name) / "codex_null_partial"
        p = write_log(
            home3,
            "partial.jsonl",
            [
                event("2026-11-23T12:00:00Z", primary=(300, 33.0, FIVE_RESET)),
                {"timestamp": "2026-11-23T12:05:00Z", "type": "event_msg", "payload": {"type": "token_count", "rate_limits": None}},
                '{"timestamp": "2026-11-23T12:06:00Z", "type": "event_msg", "payload": {"rate_limits":',
            ],
        )
        self.assertTrue(p.exists())
        partial_res = run("--codex-home", str(home3), "--format", "json", "--now", NOW)
        self.assertEqual(partial_res.returncode, 0, partial_res.stderr)
        self.assertEqual(json.loads(partial_res.stdout)["five_hour_pct"], 33.0)

    def test_bug4_missing_or_invalid_timestamp_never_falls_back_to_mtime(self):
        undated = event("2026-11-23T12:00:00Z", primary=(300, 55.0, FIVE_RESET))
        del undated["timestamp"]
        bad_ts = event("not-an-iso-timestamp", primary=(300, 56.0, FIVE_RESET))
        write_log(self.home, "only_undated.jsonl", [undated, bad_ts], mtime=1_795_442_000)
        res = run("--codex-home", str(self.home), "--format", "json", "--now", NOW)
        self.assertEqual(res.returncode, 1)
        self.assertIn("timestamp", res.stderr.lower())

        # Undated event in newer-mtime file must NOT beat an older-mtime dated event.
        home2 = Path(self._tmp.name) / "codex_dated_wins"
        write_log(
            home2,
            "dated.jsonl",
            [event("2026-11-23T11:00:00Z", primary=(300, 25.0, FIVE_RESET))],
            mtime=1_700_000_100,
        )
        write_log(
            home2,
            "undated_newer_mtime.jsonl",
            [undated],
            mtime=1_795_442_300,
        )
        res2 = run("--codex-home", str(home2), "--format", "json", "--now", NOW)
        self.assertEqual(res2.returncode, 0, res2.stderr)
        data = json.loads(res2.stdout)
        self.assertEqual(data["five_hour_pct"], 25.0)
        self.assertEqual(data["source_time"], "2026-11-23T11:00:00Z")
        self.assertTrue(any("missing or invalid timestamp" in w for w in data["warnings"]))

    def test_bug5_compares_up_to_40_parallel_sessions(self):
        self.assertEqual(read_quota.MAX_RECORDS_COMPARED, 40)
        # 12 parallel logs: first 11 by mtime have older timestamps; 12th by mtime has newest timestamp.
        for i in range(11):
            write_log(
                self.home,
                f"s_{i:02d}.jsonl",
                [event(f"2026-11-23T12:{i:02d}:00Z", primary=(300, 10.0 + i, FIVE_RESET))],
                mtime=1_700_001_000 + i * 10,
            )
        write_log(
            self.home,
            "s_newest_event_older_mtime.jsonl",
            [event("2026-11-23T13:30:00Z", primary=(300, 67.0, FIVE_RESET))],
            mtime=1_700_000_500,
        )
        res = run("--codex-home", str(self.home), "--format", "json", "--now", NOW)
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["five_hour_pct"], 67.0)
        self.assertEqual(data["source_time"], "2026-11-23T13:30:00Z")

    def test_bug6_codex_account_filter_and_codexbar_cache_guards(self):
        env = patch.dict(os.environ, CODEX_HOME=str(self.home))
        env.start()
        self.addCleanup(env.stop)
        # Multi-account session logs require --codex-account.
        ev_a = event("2026-11-23T12:00:00Z", primary=(300, 15.0, FIVE_RESET))
        ev_a["payload"]["rate_limits"]["account_id"] = "acct-a"
        ev_b = event("2026-11-23T12:10:00Z", primary=(300, 82.0, FIVE_RESET))
        ev_b["payload"]["rate_limits"]["account_id"] = "acct-b"
        write_log(self.home, "a.jsonl", [ev_a])
        write_log(self.home, "b.jsonl", [ev_b])

        ambiguous = run("--codex-home", str(self.home), "--format", "json", "--now", NOW)
        self.assertEqual(ambiguous.returncode, 1)
        self.assertIn("--codex-account", ambiguous.stderr)

        pick_a = run("--codex-home", str(self.home), "--codex-account", "acct-a", "--format", "json", "--now", NOW)
        self.assertEqual(pick_a.returncode, 0, pick_a.stderr)
        self.assertEqual(json.loads(pick_a.stdout)["five_hour_pct"], 15.0)

        missing = run("--codex-home", str(self.home), "--codex-account", "acct-missing", "--format", "json", "--now", NOW)
        self.assertEqual(missing.returncode, 1)
        self.assertIn("unscoped session fallback refused", missing.stderr)

        # CodexBar Windows/Linux snapshots cache with multiple accounts + sentinel guard.
        cb_win = Path(self._tmp.name) / "snapshots.json"
        cb_win.write_text(
            json.dumps(
                {
                    "snapshots": {
                        "one": {
                            "updatedAt": "2026-11-23T13:55:00Z",
                            "plan": "pro",
                            "primaryWindow": {
                                "usedPercent": 19,
                                "resetAt": "2026-11-23T17:08:18Z",
                                "limitWindowSeconds": 18000,
                            },
                            "secondaryWindow": {
                                "usedPercent": 41,
                                "resetAt": "2026-11-25T19:34:32Z",
                                "limitWindowSeconds": 604800,
                            },
                        },
                        "two": {
                            "updatedAt": "2026-11-23T13:55:00Z",
                            "limitReached": True,
                            "primaryWindow": {
                                "usedPercent": 100,
                                "resetAt": "2026-11-23T17:08:18Z",
                                "limitWindowSeconds": 18000,
                            },
                        },
                    }
                }
            ),
            encoding="utf-8",
        )
        cb_multi = run("--source", "codex", "--codexbar-cache", str(cb_win), "--format", "json", "--now", NOW)
        self.assertEqual(cb_multi.returncode, 1)
        self.assertIn("--codex-account", cb_multi.stderr)

        cb_one = run(
            "--source", "codex", "--codexbar-cache", str(cb_win), "--codex-account", "one", "--format", "json", "--now", NOW
        )
        self.assertEqual(cb_one.returncode, 0, cb_one.stderr)
        one_data = json.loads(cb_one.stdout)
        self.assertEqual(one_data["origin"], "codexbar_cache")
        self.assertEqual(one_data["five_hour_pct"], 19.0)
        self.assertEqual(one_data["weekly_pct"], 41.0)
        self.assertEqual(one_data["account"], "one")

        cb_sentinel = run(
            "--source", "codex", "--codexbar-cache", str(cb_win), "--codex-account", "two", "--format", "json", "--now", NOW
        )
        self.assertEqual(cb_sentinel.returncode, 1)
        self.assertIn("limitReached", cb_sentinel.stderr)

        # CodexBar macOS Swift format (Core Data reference epoch 2001-01-01).
        now_ts = self.now_dt.timestamp()
        cb_swift = Path(self._tmp.name) / "swift-snapshots.json"
        cb_swift.write_text(
            json.dumps(
                {
                    "version": 1,
                    "records": [
                        {
                            "id": "mac1",
                            "snapshot": {
                                "updatedAt": now_ts - 60 - read_quota.SWIFT_REF_EPOCH,
                                "primary": {
                                    "usedPercent": 28,
                                    "windowMinutes": 300,
                                    "resetsAt": now_ts + 3600 - read_quota.SWIFT_REF_EPOCH,
                                },
                                "secondary": {
                                    "usedPercent": 63,
                                    "windowMinutes": 10080,
                                    "resetsAt": now_ts + 86400 - read_quota.SWIFT_REF_EPOCH,
                                },
                            },
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        unconfirmed = run("--source", "codex", "--codexbar-cache", str(cb_swift), "--format", "json", "--now", NOW)
        self.assertEqual(unconfirmed.returncode, 1)
        self.assertIn("not confirmed as the signed-in Codex account", unconfirmed.stderr)
        swift_res = run("--source", "codex", "--codexbar-cache", str(cb_swift), "--codex-account", "mac1",
                        "--format", "json", "--now", NOW)
        self.assertEqual(swift_res.returncode, 0, swift_res.stderr)
        swift_data = json.loads(swift_res.stdout)
        self.assertEqual(swift_data["five_hour_pct"], 28.0)
        self.assertEqual(swift_data["weekly_pct"], 63.0)
        self.assertFalse(swift_data["stale"])


class ClaudeQuotaTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.now_dt = resolve_lanes.parse_iso_utc(NOW)
        self.now_ts = int(self.now_dt.timestamp())
        self.cred_path = self.root / ".credentials.json"
        self.claude_json = self.root / ".claude.json"
        self.codexbar_cache = self.root / "codexbar-claude.json"
        self.secret_token = "sk-ant-oat01-SUPER-SECRET-TOKEN-DO-NOT-LEAK-98765"

    def _write_creds(self, *, token=None, expires_ms=None, plan="max"):
        payload = {
            "claudeAiOauth": {
                "accessToken": token if token is not None else self.secret_token,
                "expiresAt": expires_ms if expires_ms is not None else (self.now_ts + 3600) * 1000,
                "subscriptionType": plan,
            }
        }
        self.cred_path.write_text(json.dumps(payload), encoding="utf-8")

    def _mock_response(self, body_dict, status=200):
        resp = MagicMock()
        resp.status = status
        resp.read.return_value = json.dumps(body_dict).encode("utf-8")
        resp.__enter__.return_value = resp
        resp.__exit__.return_value = False
        return resp

    def test_explicit_login_only_uses_its_cache_or_an_explicit_cache(self):
        work = self.root / "work"
        work.mkdir()

        def cache(path, pct):
            path.write_text(json.dumps({"cachedUsageUtilization": {
                "fetchedAtMs": self.now_ts * 1000, "utilization": {"five_hour": {"utilization": pct}},
            }}))

        cache(self.claude_json, 15)
        self.codexbar_cache.write_text(json.dumps({"providers": {"claude": {
            "updatedAt": NOW, "primaryWindow": {"usedPercent": 18},
        }}}))
        with patch.dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root), CLAUDE_CONFIG_DIR=""), \
                patch.object(read_quota, "_read_claude_keychain_block", return_value={}), \
                patch.object(read_quota, "_codexbar_claude_paths", return_value=[self.codexbar_cache]):
            self.assertEqual(read_quota.read_claude(self.now_dt)["five_hour_pct"], 15)
            for env, options in (({"CLAUDE_CONFIG_DIR": str(work)}, {}),
                                 ({}, {"credentials_path": work / ".credentials.json"})):
                with self.subTest(env=env, options=options), patch.dict(os.environ, env):
                    with self.assertRaises(read_quota.QuotaError):
                        read_quota.read_claude(self.now_dt, **options)
                    cache(work / ".claude.json", 42)
                    self.assertEqual(read_quota.read_claude(self.now_dt, **options)["five_hour_pct"], 42)
                    explicit = read_quota.read_claude(self.now_dt, named_account=True,
                                                      claude_json_path=self.claude_json, **options)
                    self.assertEqual(explicit["five_hour_pct"], 15)
                    (work / ".claude.json").unlink()
                    explicit = read_quota.read_claude(self.now_dt, named_account=True,
                                                      codexbar_cache_path=self.codexbar_cache, **options)
                    self.assertEqual(explicit["five_hour_pct"], 18)
            self.claude_json.unlink()
            self.assertEqual(read_quota.read_claude(self.now_dt)["five_hour_pct"], 18)

    def test_expired_observation_extra_window_uses_same_warning(self):
        observation = json.dumps({"epoch": self.now_ts, "five": 23, "seven": 11,
            "seven_day_opus": {"utilization": 98, "resets_at": NOW},
        })
        parsed, error = read_quota._read_claude_observation(observation, self.now_dt)
        self.assertIsNone(error)
        self.assertIsNone(parsed["extra_windows"]["seven_day_opus"]["pct"])
        self.assertIn(RESET_WARNING.replace("five_hour", "seven_day_opus"), parsed["warnings"])

    def test_claude_oauth_live_success_extra_windows_no_token_leak_and_write_permissions(self):
        self._write_creds()
        live_payload = {
            "five_hour": {"utilization": 24.5, "resets_at": "2026-11-23T18:00:00Z"},
            "seven_day": {"utilization": 41.0, "resets_at": "2026-11-28T00:00:00Z"},
            "seven_day_sonnet": {"utilization": 12.5, "resets_at": "2026-11-28T00:00:00Z"},
            "seven_day_opus": {"utilization": 8.0, "resets_at": "2026-11-27T12:00:00Z"},
        }
        seen_req = {}

        def fake_open(req, timeout=None):
            seen_req["url"] = req.full_url
            seen_req["auth"] = req.get_header("Authorization")
            seen_req["beta"] = req.get_header("Anthropic-beta")
            seen_req["timeout"] = timeout
            return self._mock_response(live_payload)

        opener = MagicMock()
        opener.open.side_effect = fake_open

        reading = read_quota.read_claude(
            self.now_dt,
            credentials_path=self.cred_path,
            claude_json_path=self.claude_json,
            codexbar_cache_path=self.codexbar_cache,
            http_opener=opener,
        )
        self.assertEqual(seen_req["url"], "https://api.anthropic.com/api/oauth/usage")
        self.assertEqual(seen_req["auth"], f"Bearer {self.secret_token}")
        self.assertEqual(seen_req["beta"], "oauth-2025-04-20")
        self.assertLessEqual(seen_req["timeout"], 5.0)

        self.assertEqual(reading["origin"], "oauth_api")
        self.assertEqual(reading["plan"], "max")
        self.assertEqual(reading["five_hour_pct"], 24.5)
        self.assertEqual(reading["weekly_pct"], 41.0)
        self.assertEqual(reading["extra_windows"]["seven_day_sonnet"]["pct"], 12.5)
        self.assertEqual(reading["extra_windows"]["seven_day_opus"]["pct"], 8.0)

        text_out = read_quota.render_text(reading)
        json_out = json.dumps(reading)
        self.assertIn("seven_day_sonnet 12.5%", text_out)
        self.assertIn("seven_day_opus 8%", text_out)
        self.assertNotIn(self.secret_token, text_out)
        self.assertNotIn(self.secret_token, json_out)

        # Verify atomic write preserves existing file mode (no 0600 downgrade).
        ws = self.root / "ws"
        (ws / ".orchestration").mkdir(parents=True)
        state_file = ws / ".orchestration" / "provider-state.json"
        state_file.write_text(json.dumps({"claude": {"status": "up"}}), encoding="utf-8")
        if os.name != "nt":
            os.chmod(state_file, 0o644)
        state = read_quota.load_state(state_file)
        resolve_lanes._write_json_atomic(state_file, read_quota.apply_reading(state, reading))
        updated = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(updated["claude"]["five_hour_pct"], 24.5)
        self.assertEqual(updated["claude"]["weekly_pct"], 41.0)
        self.assertIn("seven_day_sonnet 12.5%", updated["claude"]["note"])
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(state_file.stat().st_mode), 0o644)

    def test_claude_oauth_429_vs_100_noredirect_and_no_token_leak(self):
        self._write_creds()
        # 1. Verify NoRedirect refuses to follow redirects.
        handler = read_quota.NoRedirect()
        self.assertIsNone(handler.redirect_request(None, None, 302, "Found", {}, "https://evil.invalid/steal"))

        with patch.object(read_quota.urllib.request, "build_opener") as build_opener:
            build_opener.return_value.open.side_effect = urllib.error.HTTPError(
                read_quota.CLAUDE_USAGE_URL, 302, "Found", {}, None
            )
            with self.assertRaises(read_quota.QuotaError) as ctx_302:
                read_quota.read_claude(
                    self.now_dt,
                    credentials_path=self.cred_path,
                    claude_json_path=self.claude_json,
                    codexbar_cache_path=self.codexbar_cache,
                )
            self.assertEqual(ctx_302.exception.kind, "redirect_blocked")
            self.assertIn("302", str(ctx_302.exception))
            self.assertNotIn(self.secret_token, str(ctx_302.exception))
            self.assertIsInstance(build_opener.call_args.args[0], read_quota.NoRedirect)

        # 2. HTTP 429 on usage endpoint MUST be distinguished from 100% quota utilization.
        opener_429 = MagicMock()
        opener_429.open.side_effect = urllib.error.HTTPError(
            read_quota.CLAUDE_USAGE_URL, 429, "Too Many Requests", {}, None
        )
        with self.assertRaises(read_quota.QuotaError) as ctx_429:
            read_quota.read_claude(
                self.now_dt,
                credentials_path=self.cred_path,
                claude_json_path=self.claude_json,
                codexbar_cache_path=self.codexbar_cache,
                http_opener=opener_429,
            )
        self.assertEqual(ctx_429.exception.kind, "rate_limited")
        self.assertIn("429", str(ctx_429.exception))
        self.assertIn("NOT 100%", str(ctx_429.exception))
        self.assertNotIn(self.secret_token, str(ctx_429.exception))

        # 3. Network error that happens to include token string still scrubs it.
        opener_net = MagicMock()
        opener_net.open.side_effect = urllib.error.URLError(f"boom {self.secret_token}")
        with self.assertRaises(read_quota.QuotaError) as ctx_net:
            read_quota.read_claude(
                self.now_dt,
                credentials_path=self.cred_path,
                claude_json_path=self.claude_json,
                codexbar_cache_path=self.codexbar_cache,
                http_opener=opener_net,
            )
        self.assertNotIn(self.secret_token, str(ctx_net.exception))

        # 4. Expired credentials & malformed shapes do not crash.
        self._write_creds(expires_ms=(self.now_ts - 60) * 1000)
        tok, _plan, reason = read_quota._claude_token_and_plan(self.cred_path, self.now_dt)
        self.assertIsNone(tok)
        self.assertIn("expired", reason.lower())

        for bad_json in ("[]", '{"claudeAiOauth": []}', '{"claudeAiOauth": 7}', "{invalid"):
            self.cred_path.write_text(bad_json, encoding="utf-8")
            self.assertEqual(read_quota._read_claude_oauth_block(self.cred_path), {})

        # 5. CLAUDE_CONFIG_DIR resolution.
        cfg_dir = self.root / "cfg_claude"
        cfg_dir.mkdir()
        with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(cfg_dir)}):
            self.assertEqual(read_quota._resolve_claude_credentials_path(), cfg_dir / ".credentials.json")

    def test_an_expired_claude_sign_in_is_told_apart(self):
        options = dict(credentials_path=self.cred_path, claude_json_path=self.claude_json)

        def kind():
            with self.assertRaises(read_quota.QuotaError) as caught:
                read_quota.read_claude(self.now_dt, **options)
            return caught.exception.kind

        self.assertEqual(kind(), "auth_missing")
        self._write_creds(expires_ms=(self.now_ts - 60) * 1000)
        self.assertEqual(kind(), "auth_expired")
        self.claude_json.write_text(json.dumps({"cachedUsageUtilization": {
            "fetchedAtMs": (self.now_ts - 9 * 3600) * 1000, "utilization": {"five_hour": {"utilization": 7}}}}))
        reading = read_quota.read_claude(self.now_dt, **options)
        self.assertEqual((reading["origin"], reading["sign_in"]), ("claude_json_cache", "expired"))
        with patch.object(read_quota, "_renew_claude_login") as renew:
            named = read_quota._read_claude_account(self.root, self.now_dt)
            self.assertEqual(named["sign_in"], "not_renewed")
            self.claude_json.unlink()
            with self.assertRaises(read_quota.QuotaError) as caught:
                read_quota._read_claude_account(self.root, self.now_dt)
        self.assertEqual((caught.exception.kind, renew.call_count), ("auth_not_renewed", 2))
        self._write_creds()
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = self._mock_response({"five_hour": {"utilization": 8}})
        self.assertNotIn("sign_in", read_quota.read_claude(self.now_dt, http_opener=opener, **options))

    def test_claude_keychain_fallback_only_for_the_default_macos_login(self):
        self._write_creds()
        secret = self.cred_path.read_bytes()
        self.cred_path.unlink()
        opener = MagicMock()
        opener.open.side_effect = lambda *_args, **_kwargs: self._mock_response(
            {"five_hour": {"utilization": 24.5, "resets_at": "2026-11-23T18:00:00Z"}}
        )

        def read(platform, *, returncode=0, stdout=secret, error=None, cfg="", **kwargs):
            done = read_quota.subprocess.CompletedProcess([], returncode, stdout, b"")
            with patch.object(read_quota.sys, "platform", platform), \
                    patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": cfg}), \
                    patch.object(read_quota.Path, "home", return_value=self.root), \
                    patch.object(read_quota.subprocess, "run", side_effect=error, return_value=done) as tool:
                try:
                    reading = read_quota.read_claude(
                        self.now_dt, claude_json_path=self.claude_json,
                        codexbar_cache_path=self.codexbar_cache, http_opener=opener, **kwargs,
                    )
                except read_quota.QuotaError as exc:
                    self.assertNotIn(self.secret_token, str(exc))
                    reading = None
            return reading, tool

        reading, tool = read("darwin")
        self.assertEqual((reading["origin"], reading["five_hour_pct"], reading["plan"]), ("oauth_api", 24.5, "max"))
        self.assertNotIn(self.secret_token, json.dumps(reading))
        self.assertNotIn(self.secret_token, repr(tool.call_args))
        self.assertEqual(tool.call_args.args[0][0], "/usr/bin/security")

        for failure in ({"returncode": 44, "stdout": b""}, {"stdout": b"\xff"}, {"stdout": b"[]"},
                        {"error": read_quota.subprocess.TimeoutExpired("security", 1)}, {"error": FileNotFoundError()}):
            with self.subTest(failure=failure):
                self.assertIsNone(read("darwin", **failure)[0])

        for label, platform, kwargs in (
            ("other platform", "linux", {}),
            ("explicit path", "darwin", {"credentials_path": self.cred_path}),
            ("custom config", "darwin", {"cfg": str(self.root / "work")}),
        ):
            with self.subTest(label):
                reading, tool = read(platform, **kwargs)
                self.assertIsNone(reading)
                tool.assert_not_called()

        (self.root / ".claude").mkdir()
        (self.root / ".claude" / ".credentials.json").write_bytes(secret)
        reading, tool = read("darwin")
        self.assertEqual(reading["origin"], "oauth_api")
        tool.assert_not_called()

    def test_claude_observation_inline_and_file_and_all_zero_rejection(self):
        # All-zero inline JSON MUST be rejected as unreadable.
        all_zero = json.dumps({"epoch": self.now_ts - 30, "five": 0, "seven": 0})
        res_zero = run(
            "--source", "claude",
            "--claude-credentials", str(self.cred_path),
            "--claude-observation", all_zero,
            "--claude-json", str(self.claude_json),
            "--codexbar-cache", str(self.codexbar_cache),
            "--format", "json",
            "--now", NOW,
        )
        self.assertEqual(res_zero.returncode, 1)
        self.assertIn("all-zero", res_zero.stderr)

        # Partial zero (five=0, seven=22) is valid!
        valid_inline = json.dumps({"epoch": self.now_ts - 60, "five": 0, "seven": 22})
        res_inline = run(
            "--source", "claude",
            "--claude-credentials", str(self.cred_path),
            "--claude-observation", valid_inline,
            "--claude-json", str(self.claude_json),
            "--codexbar-cache", str(self.codexbar_cache),
            "--format", "json",
            "--now", NOW,
        )
        self.assertEqual(res_inline.returncode, 0, res_inline.stderr)
        data = json.loads(res_inline.stdout)
        self.assertEqual(data["origin"], "observation")
        self.assertEqual(data["five_hour_pct"], 0.0)
        self.assertEqual(data["weekly_pct"], 22.0)

        # File path observation with resets and extra windows.
        obs_file = self.root / "obs.json"
        obs_file.write_text(
            json.dumps(
                {
                    "epoch": self.now_ts - 120,
                    "five": 18.5,
                    "seven": 35.0,
                    "five_reset": self.now_ts + 7200,
                    "seven_reset": self.now_ts + 200000,
                    "seven_day_opus": {"utilization": 9.0, "resets_at": "2026-11-28T00:00:00Z"},
                }
            ),
            encoding="utf-8",
        )
        res_file = run(
            "--source", "claude",
            "--claude-credentials", str(self.cred_path),
            "--claude-observation", str(obs_file),
            "--claude-json", str(self.claude_json),
            "--codexbar-cache", str(self.codexbar_cache),
            "--format", "json",
            "--now", NOW,
        )
        self.assertEqual(res_file.returncode, 0, res_file.stderr)
        fdata = json.loads(res_file.stdout)
        self.assertEqual(fdata["five_hour_pct"], 18.5)
        self.assertEqual(fdata["weekly_pct"], 35.0)
        self.assertEqual(fdata["extra_windows"]["seven_day_opus"]["pct"], 9.0)

        # Stale, future, and incomplete observations rejected.
        for bad_obs in (
            {"epoch": self.now_ts - 46 * 60, "five": 10, "seven": 20},
            {"epoch": self.now_ts + 60, "five": 10, "seven": 20},
            {"epoch": self.now_ts, "five": 10},
        ):
            parsed, err = read_quota._read_claude_observation(json.dumps(bad_obs), self.now_dt)
            self.assertIsNone(parsed)
            self.assertTrue(err)

    def test_claude_json_cache_fallback_and_extra_windows(self):
        self.claude_json.write_text(
            json.dumps(
                {
                    "cachedUsageUtilization": {
                        "fetchedAtMs": (self.now_ts - 600) * 1000,
                        "utilization": {
                            "five_hour": {"utilization": 33.0, "resets_at": "2026-11-23T18:00:00Z"},
                            "seven_day": {"utilization": 54.0, "resets_at": "2026-11-28T00:00:00Z"},
                            "seven_day_sonnet": {"utilization": 15.0, "resets_at": "2026-11-28T00:00:00Z"},
                        },
                    }
                }
            ),
            encoding="utf-8",
        )
        # All-zero observation is rejected, falling through cleanly to ~/.claude.json!
        res = run(
            "--source", "claude",
            "--claude-credentials", str(self.cred_path),
            "--claude-observation", json.dumps({"epoch": self.now_ts, "five": 0, "seven": 0}),
            "--claude-json", str(self.claude_json),
            "--codexbar-cache", str(self.codexbar_cache),
            "--format", "json",
            "--now", NOW,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["origin"], "claude_json_cache")
        self.assertEqual(data["five_hour_pct"], 33.0)
        self.assertEqual(data["weekly_pct"], 54.0)
        self.assertEqual(data["extra_windows"]["seven_day_sonnet"]["pct"], 15.0)
        self.assertFalse(data["stale"])

        # Stale cache (>45 min) sets stale=True and warns.
        self.claude_json.write_text(
            json.dumps(
                {
                    "cachedUsageUtilization": {
                        "fetchedAtMs": (self.now_ts - 3600) * 1000,
                        "utilization": {
                            "five_hour": {"utilization": 33.0, "resets_at": "2026-11-23T18:00:00Z"},
                        },
                    }
                }
            ),
            encoding="utf-8",
        )
        stale_res = run(
            "--source", "claude",
            "--claude-credentials", str(self.cred_path),
            "--claude-json", str(self.claude_json),
            "--codexbar-cache", str(self.codexbar_cache),
            "--format", "json",
            "--now", NOW,
        )
        self.assertEqual(stale_res.returncode, 0, stale_res.stderr)
        sdata = json.loads(stale_res.stdout)
        self.assertTrue(sdata["stale"])
        self.assertTrue(any("stale" in w.lower() for w in sdata["warnings"]))

    def test_claude_codexbar_cache_fallback(self):
        self.codexbar_cache.write_text(
            json.dumps(
                {
                    "providers": {
                        "claude": {
                            "updatedAt": "2026-11-23T13:50:00Z",
                            "plan": "pro",
                            "primaryWindow": {"usedPercent": 42, "resetAt": "2026-11-23T18:00:00Z"},
                            "secondaryWindow": {"usedPercent": 61, "resetAt": "2026-11-28T00:00:00Z"},
                            "extraWindows": {
                                "seven_day_opus": {"usedPercent": 7.5, "resetAt": "2026-11-28T00:00:00Z"}
                            },
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        res = run(
            "--source", "claude",
            "--claude-credentials", str(self.cred_path),
            "--claude-json", str(self.claude_json),
            "--codexbar-cache", str(self.codexbar_cache),
            "--format", "json",
            "--now", NOW,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["origin"], "codexbar_cache")
        self.assertEqual(data["plan"], "pro")
        self.assertEqual(data["five_hour_pct"], 42.0)
        self.assertEqual(data["weekly_pct"], 61.0)
        self.assertEqual(data["extra_windows"]["seven_day_opus"]["pct"], 7.5)


class AccountReaderTests(unittest.TestCase):
    def test_acp_reads_only_gemini_and_uses_the_same_reset_checks(self):
        text = """### Quota
- **Gemini Models**
  - Weekly Limit Remaining: 88% (resets 2026-11-28 05:30 +05:30)
  - Five Hour Limit Remaining: 96% (resets 2026-11-23 17:00 +03)
- **Claude and GPT models**
  - Weekly Limit Remaining: 9% (resets 2026-11-28 05:30 +05:30)
"""
        now = resolve_lanes.parse_iso_utc(NOW)
        result = self.agy_usage(.97, NOW, "2026-11-28T00:00:00Z")
        with patch.object(read_quota, "find_agy", return_value="agy"), \
                patch.object(read_quota.subprocess, "run", return_value=result):
            expected = read_quota.read_antigravity_usage(Path("."), now)
        expected["weekly_pct"] = 12
        self.assertEqual(read_quota.parse_agy_usage(text, now), expected)
        full = re.sub(r"\d+% \(resets [^)]*\)", "100%", text)  # A window without use names no time.
        reading = read_quota.parse_agy_usage(full, now)
        self.assertEqual((reading["five_hour_pct"], reading["weekly_pct"], reading["resets_at"]), (0, 0, None))
        for old, new in (("88%", "101%"), ("+03", "+26"), ("Gemini", "Other"), ("Five Hour", "Weekly"),
                         ("Weekly Limit", "Daily Limit"), ("88%", "-1%")):
            with self.subTest(new=new), self.assertRaises(ValueError):
                read_quota.parse_agy_usage(text.replace(old, new), now)


    def test_agy_usage_discards_expired_windows(self):
        future = "2026-11-28T00:00:00Z"
        for left, five_reset, week_reset in ((0.02, NOW, future), (0.8, NOW, NOW), (0.8, future, NOW)):
            with self.subTest(left=left, five=five_reset, week=week_reset):
                result = self.agy_usage(left, five_reset, week_reset)
                with patch.object(read_quota, "find_agy", return_value="agy"), \
                        patch.object(read_quota.subprocess, "run", return_value=result):
                    reading = read_quota.read_antigravity_usage(Path("."), resolve_lanes.parse_iso_utc(NOW))
                state = read_quota.apply_reading({}, reading)["gemini"]
                expected = (None if five_reset == NOW else 20, None if week_reset == NOW else 30)
                for entry in (reading, state):
                    self.assertEqual((entry["five_hour_pct"], entry["weekly_pct"]), expected)
                    self.assertEqual(entry["resets_at"], future if future in (five_reset, week_reset) else None)
                for pct, warning in zip(expected, (RESET_WARNING, RESET_WARNING.replace("five_hour", "weekly"))):
                    if pct is None:
                        self.assertIn(warning, reading["warnings"])
                if five_reset == NOW:
                    self.assertIsNone(reading["pools"][0]["used_pct"])
                    self.assertIn("unknown", read_quota.render_text(reading))

    def agy_usage(self, left, five_reset, week_reset, returncode=0):
        buckets = [{"id": name, "remaining_fraction": fraction, "reset_time": reset}
                   for name, fraction, reset in (("gemini-5h", left, five_reset), ("gemini-weekly", 0.7, week_reset))]
        body = {"command": {"data": {"groups": [{"buckets": buckets}]}}}
        return subprocess.CompletedProcess(["agy"], returncode, json.dumps(body).encode())

    def test_failed_agy_usage_does_not_supply_quota(self):
        result = self.agy_usage(0.8, NOW, NOW, returncode=1)
        with patch.object(read_quota, "find_agy", return_value="agy"), \
                patch.object(read_quota.subprocess, "run", return_value=result):
            with self.assertRaises(read_quota.QuotaError):
                read_quota.read_antigravity_usage(Path("."), resolve_lanes.parse_iso_utc(NOW))

    def test_expired_rpc_window_is_unknown_in_pool_output(self):
        pool = {"pool": "gemini", "used_pct": 98, "remaining_fraction": 0.02, "reset_time": NOW, "models": []}
        with patch.object(read_quota, "find_antigravity_hub", return_value={}), \
                patch.object(read_quota, "fetch_antigravity_status"), \
                patch.object(read_quota, "extract_antigravity_pools", return_value=[pool]):
            reading = read_quota.read_antigravity(Path("."), resolve_lanes.parse_iso_utc(NOW))
        self.assertIsNone(reading["five_hour_pct"])
        self.assertEqual(reading["warnings"], [RESET_WARNING])
        self.assertIsNone(reading["pools"][0]["used_pct"])
        self.assertIn("unknown", read_quota.render_text(reading))

    def test_cli_paths_take_precedence_over_listed_homes(self):
        with tempfile.TemporaryDirectory() as folder:
            ws = Path(folder)
            config = ws / ".orchestration" / "accounts.json"
            config.parent.mkdir()
            config.write_text(json.dumps({"version": 1, "accounts": {
                "claude": {"name": "work", "home": "work"}, "gemini": {"name": "private", "home": "private"},
            }}))
            creds = ws / "override" / ".credentials.json"
            daemon = ws / "daemon"
            sources = (
                ("claude", "--claude-credentials", creds),
                ("antigravity", "--antigravity-daemon-dir", daemon),
            )
            for provider, flag, path in sources:
                for source in (provider, "all"):
                    with self.subTest(source=source, flag=flag), \
                            patch.object(read_quota, "read_claude", return_value={"provider": "claude", "warnings": []}) as claude, \
                            patch.object(read_quota, "read_gemini_login", return_value={"provider": "gemini", "warnings": []}) as gemini, \
                            patch.object(read_quota, "read_antigravity_usage", return_value={"provider": "gemini", "warnings": []}), \
                            patch.object(sys, "stdout", io.StringIO()):
                        args = ["--source", source, flag, str(path), "--workspace", str(ws),
                                "--format", "json", "--now", NOW]
                        if source == "all":
                            args += ["--codex-home", str(ws / "empty")]
                        code = read_quota.main(args)
                        self.assertEqual(code, 0)
                        if provider == "claude":
                            self.assertEqual(claude.call_args.kwargs["credentials_path"], str(path))
                        else:
                            gemini.assert_called_once_with(resolve_lanes.parse_iso_utc(NOW), str(path))


class AntigravityAndAllSourceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        (self.ws / ".orchestration").mkdir(parents=True)
        self.state = self.ws / ".orchestration" / "provider-state.json"
        self.daemon_dir = self.root / "daemon"
        self.daemon_dir.mkdir()
        self.secrets = {
            "name": "Secret Operator Name",
            "email": "secret.operator@example.invalid",
            "profilePictureUrl": "https://img.example.invalid/secret-avatar.png",
            "avatar": "https://img.example.invalid/secret-avatar-2.png",
            "csrf": "csrf-secret-token-xyz-999",
        }
        self.rpc_seen = {}

        secrets = self.secrets
        seen = self.rpc_seen

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(length)
                seen["path"] = self.path
                seen["connect"] = self.headers.get("Connect-Protocol-Version")
                seen["csrf"] = self.headers.get("x-codeium-csrf-token")
                if self.headers.get("x-codeium-csrf-token") != secrets["csrf"]:
                    self.send_response(403)
                    self.end_headers()
                    self.wfile.write(b"{}")
                    return
                body = {
                    "userStatus": {
                        "name": secrets["name"],
                        "email": secrets["email"],
                        "profilePictureUrl": secrets["profilePictureUrl"],
                        "avatar": secrets["avatar"],
                        "cascadeModelConfigData": {
                            "clientModelConfigs": [
                                {
                                    "modelId": "gemini-4-neon-high",
                                    "quotaInfo": {
                                        "remainingFraction": 0.58368784,
                                        "resetTime": "2026-11-23T19:23:27Z",
                                    },
                                },
                                {
                                    "modelId": "gemini-4-hydrogen-low",
                                    "quotaInfo": {
                                        "remainingFraction": 0.85,
                                        "resetTime": "2026-11-23T20:00:00Z",
                                    },
                                },
                                {
                                    "modelId": "claude-opus-5-5-high",
                                    "quotaInfo": {
                                        "remainingFraction": 0.75,
                                        "resetTime": "2026-11-23T21:37:35Z",
                                    },
                                },
                                {
                                    "modelId": "claude-sonnet-5-5-low",
                                    "quotaInfo": {
                                        "remainingFraction": 0.90,
                                        "resetTime": "2026-11-23T22:00:00Z",
                                    },
                                },
                            ]
                        },
                    }
                }
                raw = json.dumps(body).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

        (self.daemon_dir / "hub_111.json").write_text(
            json.dumps({"pid": os.getpid(), "httpPort": self.port, "csrfToken": self.secrets["csrf"]}),
            encoding="utf-8",
        )

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def _assert_no_leaks(self, text):
        for label, value in (
            ("name", self.secrets["name"]),
            ("email", self.secrets["email"]),
            ("profilePictureUrl", self.secrets["profilePictureUrl"]),
            ("avatar", self.secrets["avatar"]),
            ("csrf", self.secrets["csrf"]),
            ("port", str(self.port)),
        ):
            self.assertNotIn(value, text, f"Leaked sensitive field {label!r} in output!")

    def test_antigravity_hub_selection_prefers_live_pid_then_newest_mtime(self):
        d = self.root / "hubs"
        d.mkdir()
        h1 = d / "hub_1.json"
        h2 = d / "hub_2.json"
        h3 = d / "hub_3.json"
        h1.write_text(json.dumps({"pid": 1, "httpPort": 1111, "csrfToken": "old"}), encoding="utf-8")
        h2.write_text(json.dumps({"pid": 2, "httpPort": 2222, "csrfToken": "live"}), encoding="utf-8")
        h3.write_text(json.dumps({"pid": 3, "httpPort": 3333, "csrfToken": "dead-newest"}), encoding="utf-8")
        os.utime(h1, (1000, 1000))
        os.utime(h2, (2000, 2000))
        os.utime(h3, (3000, 3000))

        self.assertEqual(read_quota.find_antigravity_hub(d, is_alive=lambda pid: pid == 2)["csrfToken"], "live")
        self.assertEqual(read_quota.find_antigravity_hub(d, is_alive=lambda _pid: False)["csrfToken"], "dead-newest")
        self.assertIsNone(read_quota.find_antigravity_hub(self.root / "nonexistent"))

    def test_antigravity_rpc_extracts_pools_strips_pii_and_writes_state(self):
        res = run(
            "--source", "antigravity",
            "--antigravity-daemon-dir", str(self.daemon_dir),
            "--format", "json",
            "--now", NOW,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self._assert_no_leaks(res.stdout + res.stderr)
        self.assertEqual(self.rpc_seen["path"], read_quota.ANTIGRAVITY_RPC_PATH)
        self.assertEqual(self.rpc_seen["connect"], "1")
        self.assertEqual(self.rpc_seen["csrf"], self.secrets["csrf"])

        data = json.loads(res.stdout)
        self.assertEqual([p["pool"] for p in data["pools"]], ["claude-agy", "gemini"])
        gemini = next(p for p in data["pools"] if p["pool"] == "gemini")
        claude_agy = next(p for p in data["pools"] if p["pool"] == "claude-agy")
        # Lowest remainingFraction wins per pool!
        self.assertAlmostEqual(gemini["remaining_fraction"], 0.58368784)
        self.assertEqual(gemini["used_pct"], 41.6)
        self.assertEqual(gemini["reset_time"], "2026-11-23T19:23:27Z")
        self.assertEqual(claude_agy["remaining_fraction"], 0.75)
        self.assertEqual(claude_agy["used_pct"], 25.0)

        # Text output also leaks nothing and works with GEMINI_DAEMON_DIR env var.
        txt = run("--source", "antigravity", "--now", NOW, env={"GEMINI_DAEMON_DIR": str(self.daemon_dir)})
        self.assertEqual(txt.returncode, 0, txt.stderr)
        self._assert_no_leaks(txt.stdout + txt.stderr)
        self.assertIn("gemini 41.6% used", txt.stdout)
        self.assertIn("claude-agy 25% used", txt.stdout)

        # --write preserves existing weekly_pct when present.
        self.state.write_text(json.dumps({"gemini": {"status": "up", "weekly_pct": 37}}), encoding="utf-8")
        wr1 = run(
            "--source", "antigravity",
            "--antigravity-daemon-dir", str(self.daemon_dir),
            "--workspace", str(self.ws),
            "--write",
            "--now", NOW,
        )
        self.assertEqual(wr1.returncode, 0, wr1.stderr)
        self._assert_no_leaks(wr1.stdout + wr1.stderr)
        s1 = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(s1["gemini"]["five_hour_pct"], 41.6)
        self.assertEqual(s1["gemini"]["weekly_pct"], 37.0)
        self.assertEqual(s1["gemini"]["supported_windows"], ["five_hour"])
        self.assertEqual(s1["gemini"]["resets_at"], "2026-11-23T19:23:27Z")
        self.assertEqual(s1["gemini"]["observed_at"], NOW)

        # The RPC has a single window, so --write leaves the missing week unknown.
        self.state.write_text(json.dumps({"gemini": {"status": "up", "weekly_pct": None}}), encoding="utf-8")
        wr2 = run(
            "--source", "antigravity",
            "--antigravity-daemon-dir", str(self.daemon_dir),
            "--workspace", str(self.ws),
            "--write",
            "--now", NOW,
        )
        self.assertEqual(wr2.returncode, 0, wr2.stderr)
        s2 = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(s2["gemini"]["five_hour_pct"], 41.6)
        self.assertIsNone(s2["gemini"]["weekly_pct"])
        self.assertEqual(s2["gemini"]["supported_windows"], ["five_hour"])

        # Wrong CSRF token (HTTP 403) must fail cleanly without leaking port or token!
        bad_dir = self.root / "bad_csrf_daemon"
        bad_dir.mkdir()
        (bad_dir / "hub_222.json").write_text(
            json.dumps({"pid": os.getpid(), "httpPort": self.port, "csrfToken": "wrong-csrf-secret-888"}),
            encoding="utf-8",
        )
        bad_res = run("--source", "antigravity", "--antigravity-daemon-dir", str(bad_dir), "--now", NOW)
        self.assertEqual(bad_res.returncode, 1)
        self.assertIn("HTTP 403", bad_res.stderr)
        self.assertNotIn(str(self.port), bad_res.stderr)
        self.assertNotIn("wrong-csrf-secret-888", bad_res.stderr)

    def test_source_all_runs_independently_handles_partial_failure_and_writes_atomically(self):
        codex_home = self.root / "codex_all"
        write_log(codex_home, "a.jsonl", [event("2026-11-23T12:00:00Z", primary=(300, 14.0, FIVE_RESET), secondary=(10080, 55.0, WEEK_RESET))])
        now_ts = int(resolve_lanes.parse_iso_utc(NOW).timestamp())
        claude_obs = json.dumps({"epoch": now_ts - 30, "five": 21.0, "seven": 43.0})
        missing_file = self.root / "does-not-exist.json"

        self.state.write_text(json.dumps({"gemini": {"status": "up", "weekly_pct": 29}}), encoding="utf-8")
        if os.name != "nt":
            os.chmod(self.state, 0o644)

        # All 3 succeed -> all 3 written atomically!
        all_ok = run(
            "--source", "all",
            "--codex-home", str(codex_home),
            "--claude-credentials", str(missing_file),
            "--claude-observation", claude_obs,
            "--claude-json", str(missing_file),
            "--codexbar-cache", str(missing_file),
            "--antigravity-daemon-dir", str(self.daemon_dir),
            "--workspace", str(self.ws),
            "--write",
            "--format", "json",
            "--now", NOW,
        )
        self.assertEqual(all_ok.returncode, 0, all_ok.stderr)
        self._assert_no_leaks(all_ok.stdout + all_ok.stderr)
        summary = json.loads(all_ok.stdout)
        self.assertTrue(summary["sources"]["codex"]["ok"])
        self.assertTrue(summary["sources"]["claude"]["ok"])
        self.assertTrue(summary["sources"]["antigravity"]["ok"])
        self.assertEqual(summary["written_pools"], ["codex", "claude", "gemini"])

        disk = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(disk["codex"]["five_hour_pct"], 14.0)
        self.assertEqual(disk["claude"]["five_hour_pct"], 21.0)
        self.assertEqual(disk["gemini"]["five_hour_pct"], 41.6)
        self.assertEqual(disk["gemini"]["weekly_pct"], 29.0)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o644)

        # Partial failure: codex succeeds, claude & antigravity fail -> exit 0, codex updated, failures reported cleanly!
        partial = run(
            "--source", "all",
            "--codex-home", str(codex_home),
            "--claude-credentials", str(missing_file),
            "--claude-json", str(missing_file),
            "--codexbar-cache", str(missing_file),
            "--antigravity-daemon-dir", str(self.root / "missing_daemon"),
            "--workspace", str(self.ws),
            "--write",
            "--now", NOW,
        )
        self.assertEqual(partial.returncode, 0, partial.stderr)
        self.assertIn("codex: 5h 14%", partial.stdout)
        self.assertIn("claude: unavailable", partial.stdout)
        self.assertIn("antigravity: unavailable", partial.stdout)

        # Total failure: all 3 fail -> exit 1 and state file left untouched.
        before_bytes = self.state.read_bytes()
        total_fail = run(
            "--source", "all",
            "--codex-home", str(self.root / "no_codex"),
            "--claude-credentials", str(missing_file),
            "--claude-json", str(missing_file),
            "--codexbar-cache", str(missing_file),
            "--antigravity-daemon-dir", str(self.root / "missing_daemon"),
            "--workspace", str(self.ws),
            "--write",
            "--format", "json",
            "--now", NOW,
        )
        self.assertEqual(total_fail.returncode, 1)
        self.assertEqual(self.state.read_bytes(), before_bytes)
        fail_json = json.loads(total_fail.stdout)
        self.assertFalse(any(v["ok"] for v in fail_json["sources"].values()))


class MalformedHttpTests(unittest.TestCase):
    """http.client errors are not OSErrors, so each source must translate them."""

    def test_oversized_integer_is_not_a_number(self):
        self.assertIsNone(read_quota._finite_number(10**400))

    def test_protocol_errors_do_not_escape(self):
        for error in (BadStatusLine("garbage"), IncompleteRead(b"")):
            opener = MagicMock()
            opener.open.side_effect = error
            with self.subTest(error=type(error).__name__):
                with self.assertRaises(read_quota.QuotaError) as caught:
                    read_quota.fetch_antigravity_status({"httpPort": 1, "csrfToken": "t"}, http_opener=opener)
                self.assertEqual(caught.exception.kind, "rpc_unreachable")
                data, kind, _reason = read_quota._fetch_claude_live("token", http_opener=opener)
                self.assertIsNone(data)
                self.assertEqual(kind, "network_error")


if __name__ == "__main__":
    unittest.main()
