"""Unit tests for throttled, fail-silent update checks (check_updates.py)."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from urllib.error import URLError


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
            os.symlink(outside, orch / "update-check.json")
            bad = check_updates.check_for_updates(tmp, cached_only=True)
            self.assertEqual(bad["status"], "error")
            self.assertFalse(bad["update_available"])


if __name__ == "__main__":
    unittest.main()
