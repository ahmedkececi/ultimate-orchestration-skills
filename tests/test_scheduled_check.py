"""Offline scheduled health checks and the next session's notice."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_session_audit import VALID_LANES_BLOCK, run_cli
import notify
import session_audit as audit
import shared_quota


class ScheduledCheckTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(folder.cleanup)
        self.ws = Path(folder.name)
        self.orch = self.ws / ".orchestration"
        self.orch.mkdir()
        self.result = self.orch / "scheduled-check.json"
        self.shared = self.ws / "private" / "shared.json"
        env = patch.dict(os.environ, ORCHESTRATION_SHARED_QUOTA=str(self.shared),
                         GIT_CEILING_DIRECTORIES=str(self.ws.parent), ORCHESTRATION_NO_UPDATE_CHECK="0")
        env.start()
        self.addCleanup(env.stop)
        (self.ws / audit.PROFILE_REL).write_text(VALID_LANES_BLOCK, encoding="utf-8")
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.quota()

    def quota(self, **pending):
        pool = {"five_hour_pct": 10, "weekly_pct": 10, "observed_at": self.now.isoformat()}
        data = {"codex": pool, "_pending": pending}
        (self.ws / audit.WORKSPACE_STATE).write_text(json.dumps(data), encoding="utf-8")

    def scheduled(self, *args, code=4):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), patch.object(audit, "datetime", wraps=datetime) as clock, \
                patch.object(audit.check_updates, "fetch_latest_release") as fetch:
            clock.now.return_value = self.now
            status = audit.main(["--workspace", str(self.ws), "--scheduled", *args])
            fetch.assert_not_called()
        self.assertEqual(status, code, err.getvalue() + out.getvalue())
        return out.getvalue()

    def test_expiry_is_not_a_blocker(self):
        result = {"advisory": False, "warnings": [], "candidate": {"reasons": []},
                  "decision": {"reason_codes": ["ready", "expires_soon"]}}
        with patch.object(audit, "resolve_from_paths", return_value=result):
            self.assertIsNone(audit.check_lanes(self.ws, self.now, scheduled=True)["error"])

    def test_isolated_cli_and_failed_check(self):
        result = run_cli(self.ws, "--scheduled", "--format", "json", env_extra={"PATH": os.defpath})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["problems"], {})
        self.assertEqual(json.loads(self.result.read_bytes())["problems"], {})
        self.result.write_bytes(b"{")
        self.scheduled(code=1)
        self.assertEqual(self.result.read_bytes(), b"{")
        self.assertEqual(run_cli(self.ws, "--no-update-check").returncode, 0)
        self.assertEqual(run_cli(self.ws / "missing", "--scheduled").returncode, 1)
        self.assertFalse((self.ws / "missing").exists())

    def test_no_session_writes_or_shared_pruning(self):
        self.shared.parent.mkdir(mode=0o700)
        shared_quota._save(self.shared, {"version": 1, "salt": "a" * 32, "aliases": {}, "reservations": {}})
        shared_quota.reserve(self.ws, "codex", "old", 10, 10, self.now - timedelta(days=3))
        stamp = self.ws / audit.SESSION_STAMP_REL
        stamp.write_text(json.dumps({"head": "a" * 40}), encoding="utf-8")
        before = {p: p.read_bytes() for p in self.ws.rglob("*") if p.is_file()}
        with patch.object(audit, "write_session_stamp") as write:
            self.scheduled(code=0)
            write.assert_not_called()
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        self.assertFalse((self.orch / "update-check.json").exists())
        self.assertFalse((self.orch / ".manager-lock.json.lock").exists())
        self.scheduled("--record-closing", "5", code=1)
        self.assertFalse((self.ws / audit.CLOSING_REL).exists())

    def test_age_boundaries_use_pending_creation_time_without_pruning(self):
        def unit(hours):
            return {"created_at": (self.now - timedelta(hours=hours)).isoformat(),
                    "pool": "codex", "model": "gpt-6.2-sol", "effort": "high", "unit_size": "xs"}

        self.quota(exact=unit(24), open=unit(25), stale=unit(48),
                   finished={**unit(26), "finished_at": self.now.isoformat()})
        original = (self.ws / audit.WORKSPACE_STATE).read_bytes()
        output = self.scheduled("--prune-pending", "--format", "json")
        problems = json.loads(output)["problems"]
        self.assertEqual(problems["units open over 24h"], 2)
        self.assertEqual(problems["stale reservations"], 1)
        self.assertEqual((self.ws / audit.WORKSPACE_STATE).read_bytes(), original)
        self.assertFalse((self.ws / audit.PENDING_BACKUPS_REL).exists())

    @patch.object(notify, "send", return_value=True)
    def test_idle_or_reset_quota_only_blocks_live_dispatch(self, send):
        path = self.ws / audit.WORKSPACE_STATE
        state = json.loads(path.read_bytes())
        observed = self.now
        state["codex"]["five_hour_resets_at"] = (observed + timedelta(minutes=2)).isoformat()
        path.write_text(json.dumps(state), encoding="utf-8")
        for age in (timedelta(minutes=2), timedelta(days=7)):
            with self.subTest(age=age):
                self.now = observed + age
                self.assertTrue(audit.check_lanes(self.ws, self.now)["error"])
                self.assertEqual(self.scheduled("--notify", code=0), "")
                send.assert_not_called()
                self.assertFalse(json.loads(self.result.read_bytes())["unseen"])

    def test_idle_quota_keeps_lane_and_seat_checks(self):
        self.now += timedelta(days=1)
        profile = self.ws / audit.PROFILE_REL
        profile.write_text(VALID_LANES_BLOCK.replace("gpt-6.2-sol", "gpt-unmeasured"), encoding="utf-8")
        self.assertIn("unmeasured lanes: 1", self.scheduled("--dry-run"))
        profile.write_text(VALID_LANES_BLOCK.replace("codex exec", "codex_pool.py exec"), encoding="utf-8")
        config = self.orch / "codex-pool.json"
        home = {"name": "Work", "path": str(self.ws / "home"), "tier": "business", "expires": "2000-01-01"}
        pool = {"thresholds": {"five_hour": 90, "weekly": 90}, "homes": [home]}
        for data in ("{", json.dumps(pool)):
            config.write_text(data, encoding="utf-8")
            self.assertEqual(self.scheduled("--dry-run"), "lane errors: 1\n")
        home.pop("expires")
        config.write_text(json.dumps(pool), encoding="utf-8")
        self.scheduled(code=0)

    @patch.object(notify, "send", return_value=True)
    def test_weekly_reminders_allow_startup_jitter_and_a_short_week(self, send):
        (self.ws / audit.CHECKPOINT_REL).write_text("x" * 301, encoding="utf-8")
        start = datetime(2026, 1, 5, 9, microsecond=400000).astimezone(timezone.utc)
        self.now = start
        self.quota()
        self.scheduled("--notify")
        first = self.result.read_bytes()
        for early in (timedelta(milliseconds=150), timedelta(hours=1)):
            with self.subTest(early=early):
                self.result.write_bytes(first)
                self.now = start + timedelta(days=7) - early
                self.quota()
                send.reset_mock()
                self.scheduled("--notify")
                send.assert_called_once_with("Quebee", "context warnings: 1")

    @patch.object(notify, "send", return_value=True)
    def test_kind_changes_recovery_and_independent_weekly_reminders(self, send):
        def check(days, expected):
            self.now += timedelta(days=days)
            send.reset_mock()
            output = self.scheduled("--notify", code=4 if archive.exists() or checkpoint.exists() else 0)
            if expected:
                send.assert_called_once_with("Quebee", expected)
            else:
                send.assert_not_called()
                self.assertEqual(output, "")
            self.assertNotIn("private-name", output + self.result.read_text(encoding="utf-8"))

        archive = self.orch / "private-name.md"
        checkpoint = self.ws / audit.CHECKPOINT_REL
        check(0, None)
        archive.write_text(".orchestration/archive/private-name.md", encoding="utf-8")
        check(0, "context errors: 1")
        archive.write_text(".orchestration/archive/private-name.md .orchestration/archive/other.md", encoding="utf-8")
        check(1, None)
        checkpoint.write_text("x" * 301, encoding="utf-8")
        check(1, "context warnings: 1")
        check(4, None)
        check(1, "context errors: 2")
        archive.unlink()
        check(1, "context errors: 0")
        check(1, "context warnings: 1")
        checkpoint.unlink()
        check(0, "context warnings: 0")
        check(8, None)

    @patch.object(notify, "send", return_value=False)
    def test_only_session_start_consumes_an_open_notice(self, send):
        path = self.ws / audit.CHECKPOINT_REL
        path.write_text("x" * 301, encoding="utf-8")
        self.scheduled("--notify")
        send.assert_called_once()
        self.scheduled()
        for option in ("--dry-run", "--no-stamp"):
            self.assertNotIn("Scheduled check", run_cli(self.ws, "--no-update-check", option).stdout)
        first = run_cli(self.ws, "--no-update-check")
        self.assertIn("Scheduled check: context warnings: 1", first.stdout)
        self.scheduled()
        self.assertNotIn("Scheduled check", run_cli(self.ws, "--no-update-check").stdout)
        path.unlink()
        self.scheduled(code=0)
        path.write_text("x" * 301, encoding="utf-8")
        self.scheduled()
        for expected in ({"context warnings": 1}, None):
            result = run_cli(self.ws, "--no-update-check", "--format", "json")
            self.assertEqual(json.loads(result.stdout).get("scheduled_check"), expected)

    def test_preview_and_unsafe_result_do_not_write(self):
        (self.ws / audit.PROFILE_REL).write_text("no lanes", encoding="utf-8")
        with patch.object(notify, "send") as send:
            self.scheduled("--notify", "--dry-run")
            send.assert_not_called()
        self.assertFalse(self.result.exists())
        self.result.mkdir()
        self.scheduled(code=1)


if __name__ == "__main__":
    unittest.main()
