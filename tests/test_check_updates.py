"""Unit tests for throttled, fail-silent update checks (check_updates.py)."""

from datetime import datetime, timedelta, timezone
from email.message import Message
from http.client import BadStatusLine
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from urllib.error import URLError
from urllib.request import HTTPSHandler
from urllib.response import addinfourl


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "update-orchestration-skills" / "scripts"
SCRIPT = SCRIPTS_DIR / "check_updates.py"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import check_updates  # noqa: E402


class CheckUpdatesTests(unittest.TestCase):
    def test_isolated_help_exits_0(self):
        res = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), "--help"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--interval-hours", res.stdout)
        self.assertIn("--autonomous", res.stdout)

    def test_cooldown_prevents_repeated_fetches_and_refreshes_after_interval(self):
        calls = []

        def fake_fetch():
            calls.append(1)
            return ("1.6.0", "https://github.com/ahmedkececi/ultimate-orchestration-skills/releases/tag/v1.6.0")

        t0 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".orchestration").mkdir()

            # 1st check hits fetcher and caches
            r1 = check_updates.check_for_updates(
                tmp, interval_hours=24, installed_version="1.5.0", now=t0, fetcher=fake_fetch
            )
            self.assertTrue(r1["checked_network"])
            self.assertTrue(r1["update_available"])
            self.assertEqual(len(calls), 1)
            self.assertIn("/update-ultimate-orchestration-skills", r1["notice"])

            # 6 hours later -> within 24h cooldown, zero network calls, still surfaces cached notice
            r2 = check_updates.check_for_updates(
                tmp, interval_hours=24, installed_version="1.5.0", now=t0 + timedelta(hours=6), fetcher=fake_fetch
            )
            self.assertFalse(r2["checked_network"])
            self.assertEqual(r2["status"], "cached")
            self.assertTrue(r2["update_available"])
            self.assertEqual(len(calls), 1)

            # Autonomous mode defers to Morning Queue instead of prompting immediate update
            r_auto = check_updates.check_for_updates(
                tmp,
                interval_hours=24,
                installed_version="1.5.0",
                autonomous=True,
                now=t0 + timedelta(hours=6),
                fetcher=fake_fetch,
            )
            self.assertIn("Morning Queue", r_auto["notice"])
            self.assertIn("Do NOT auto-update", r_auto["notice"])
            self.assertEqual(len(calls), 1)

            # 25 hours later -> cooldown expired, fetches again
            r3 = check_updates.check_for_updates(
                tmp, interval_hours=24, installed_version="1.6.0", now=t0 + timedelta(hours=25), fetcher=fake_fetch
            )
            self.assertTrue(r3["checked_network"])
            self.assertFalse(r3["update_available"])
            self.assertIsNone(r3["notice"])
            self.assertEqual(len(calls), 2)

    def test_offline_fails_silently_and_records_cooldown(self):
        calls = []

        def failing_fetch():
            calls.append(1)
            raise URLError("offline")

        t0 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".orchestration").mkdir()
            r1 = check_updates.check_for_updates(
                tmp, interval_hours=24, installed_version="1.5.0", now=t0, fetcher=failing_fetch
            )
            self.assertEqual(r1["status"], "offline")
            self.assertFalse(r1["update_available"])
            self.assertEqual(len(calls), 1)

            # Retry 1 hour later -> skipped due to last_attempt_at cooldown
            r2 = check_updates.check_for_updates(
                tmp, interval_hours=24, installed_version="1.5.0", now=t0 + timedelta(hours=1), fetcher=failing_fetch
            )
            self.assertFalse(r2["checked_network"])
            self.assertEqual(len(calls), 1)

    def test_strict_semver_rejects_prereleases(self):
        self.assertEqual(check_updates.parse_semver("1.6.0"), (1, 6, 0))
        self.assertEqual(check_updates.parse_semver("v2.0.0"), (2, 0, 0))
        for invalid in ("1.6.0-rc1", "2.0.0-beta.1", "v1.0.0-alpha.1", "1.6.0+build.1", "1.6", "", None):
            with self.subTest(raw=invalid):
                self.assertIsNone(check_updates.parse_semver(invalid))

        # Fetcher returning a prerelease version must not advertise an update.
        t0 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".orchestration").mkdir()
            res = check_updates.check_for_updates(
                tmp,
                interval_hours=24,
                installed_version="1.5.0",
                now=t0,
                fetcher=lambda: ("2.0.0-beta.1", "https://github.com/ahmedkececi/ultimate-orchestration-skills/releases/tag/v2.0.0-beta.1"),
            )
            self.assertEqual(res["status"], "offline")
            self.assertFalse(res["update_available"])
            self.assertIsNone(res["notice"])

    def test_clock_skew_future_last_attempt_at_does_not_lock_cooldown(self):
        calls = []

        def fake_fetch():
            calls.append(1)
            return ("2.1.0", "https://github.com/ahmedkececi/ultimate-orchestration-skills/releases/tag/v2.1.0")

        t0 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            orch = Path(tmp) / ".orchestration"
            orch.mkdir()
            (orch / "update-check.json").write_text(
                json.dumps(
                    {
                        "latest_version": "1.5.0",
                        "checked_at": "2099-01-01T00:00:00Z",
                        "last_attempt_at": "2099-01-01T00:00:00Z",
                    }
                ),
                encoding="utf-8",
            )
            res = check_updates.check_for_updates(
                tmp, interval_hours=24, installed_version="2.0.0", now=t0, fetcher=fake_fetch
            )
            self.assertTrue(res["checked_network"])
            self.assertEqual(len(calls), 1)
            self.assertEqual(res["latest_version"], "2.1.0")
            self.assertTrue(res["update_available"])

    def test_malformed_last_attempt_at_and_bad_interval_env_do_not_crash(self):
        calls = []

        def fake_fetch():
            calls.append(1)
            return ("2.0.0", "https://github.com/ahmedkececi/ultimate-orchestration-skills/releases/tag/v2.0.0")

        t0 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            orch = Path(tmp) / ".orchestration"
            orch.mkdir()
            (orch / "update-check.json").write_text(
                json.dumps({"last_attempt_at": "definitely-not-iso"}),
                encoding="utf-8",
            )
            for bad_env in ("inf", "nan", "-5"):
                with self.subTest(env_interval=bad_env):
                    with mock.patch.dict(os.environ, {"ORCHESTRATION_UPDATE_INTERVAL_HOURS": bad_env}):
                        res = check_updates.check_for_updates(
                            tmp, installed_version="1.9.0", now=t0, fetcher=fake_fetch
                        )
                        self.assertEqual(res["interval_hours"], check_updates.DEFAULT_INTERVAL_HOURS)

            for bad_cli in ("inf", "nan", "-1"):
                with self.subTest(cli_interval=bad_cli):
                    cli = subprocess.run(
                        [sys.executable, "-I", "-B", str(SCRIPT), "--workspace", tmp, "--interval-hours", bad_cli],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                    )
                    self.assertEqual(cli.returncode, 2)
                    self.assertIn("ERROR:", cli.stderr)
                    self.assertNotIn("Traceback", cli.stderr)

    def test_no_redirect_rejects_http_redirect_in_fetch_latest_release(self):
        def fake_https_open(self_handler, req):
            headers = Message()
            headers["Location"] = "https://evil.example/releases/latest"
            resp = addinfourl(io.BytesIO(b""), headers, req.full_url, code=302)
            resp.msg = "Found"
            return resp

        with mock.patch.object(HTTPSHandler, "https_open", fake_https_open):
            with self.assertRaises(ValueError) as ctx:
                check_updates.fetch_latest_release()
        self.assertIn("redirect", str(ctx.exception).lower())

    def test_opt_out_env_var_and_symlink_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            orch = Path(tmp) / ".orchestration"
            orch.mkdir()
            env = os.environ.copy()
            env["ORCHESTRATION_NO_UPDATE_CHECK"] = "1"
            res = subprocess.run(
                [sys.executable, "-I", "-B", str(SCRIPT), "--workspace", tmp, "--format", "json"],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            data = json.loads(res.stdout)
            self.assertEqual(data["status"], "disabled")
            self.assertFalse(data["checked_network"])

            outside = Path(tmp) / "outside.json"
            outside.write_text("{}", encoding="utf-8")
            try:
                os.symlink(outside, orch / "update-check.json")
            except (OSError, NotImplementedError) as exc:
                if sys.platform == "win32":
                    self.skipTest(f"Symlink creation unavailable on Windows runner: {exc}")
                raise
            bad = check_updates.check_for_updates(tmp, cached_only=True)
            self.assertEqual(bad["status"], "error")
            self.assertFalse(bad["update_available"])


class UpdateProtocolErrorTests(unittest.TestCase):
    def test_malformed_http_response_is_offline(self):
        def fetch():
            raise BadStatusLine("garbage")

        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ):
            os.environ.pop("ORCHESTRATION_NO_UPDATE_CHECK", None)
            (Path(tmp) / ".orchestration").mkdir()
            report = check_updates.check_for_updates(tmp, fetcher=fetch)
        self.assertEqual(report["status"], "offline")

    def test_undecodable_cache_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / ".orchestration" / "update-check.json"
            cache.parent.mkdir()
            cache.write_bytes(b'{"a":"\xe9"}')
            self.assertEqual(check_updates.check_for_updates(tmp, cached_only=True)["status"], "uncached")


if __name__ == "__main__":
    unittest.main()
