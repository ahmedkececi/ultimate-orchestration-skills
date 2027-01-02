"""Phase-two seat tests using only fake Codex and local quota files."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import unittest

import _test_env  # noqa: F401

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

import test_codex_pool as fixtures


class SeatQuotaTests(unittest.TestCase):
    setUp = fixtures.CodexPoolTests.setUp
    _setup_pool = fixtures.CodexPoolTests._setup_pool
    _run = fixtures.CodexPoolTests._run
    _env = fixtures.CodexPoolTests._env
    _reserve_work_unit = fixtures.CodexPoolTests._reserve_work_unit

    def write_shared_quota(self, five_hour, weekly):
        self.state_file.write_text(json.dumps({"codex": {
            "status": "up",
            "five_hour_pct": five_hour,
            "weekly_pct": weekly,
            "observed_at": datetime.now(timezone.utc).isoformat(),
        }}), encoding="utf-8")

    def write_codex_log(self, home_name, *, reset, age_minutes=2):
        sessions = self.root / "homes" / home_name / "sessions"
        sessions.mkdir()
        now = datetime.now(timezone.utc).replace(microsecond=0)
        reset_time = now + timedelta(minutes=-1 if reset else 10)
        window = {"used_percent": 0, "resets_at": int(reset_time.timestamp())}
        source_time = (now - timedelta(minutes=age_minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        event = {
            "timestamp": source_time,
            "type": "event_msg",
            "payload": {"type": "token_count", "rate_limits": {
                "account_id": "synthetic-account",
                "primary": {**window, "window_minutes": 300},
                "secondary": {**window, "window_minutes": 10080},
            }},
        }
        (sessions / "synthetic.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")
        return source_time

    def test_unknown_and_partial_seats_do_not_outrank_measured_zero(self):
        self._setup_pool([
            {"name": "a-unread"},
            {"name": "b-partial", "quota": (0, None)},
            {"name": "c-zero", "quota": (0, 0)},
        ])
        proc = self._run("select", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["name"], "c-zero")
        status = self._run("status", "--json")
        by_name = {entry["name"]: entry for entry in json.loads(status.stdout)}
        self.assertIn("5h quota unknown", by_name["a-unread"]["reasons"])
        self.assertIn("weekly quota unknown", by_name["b-partial"]["reasons"])

    def test_real_reader_reset_windows_block_normal_execution(self):
        self._setup_pool([{"name": "reset"}])
        self.write_codex_log("reset", reset=True)
        proc = self._run("run", "--home", "reset", "--", "exec", "job", env={"CODEX_POOL_READ_QUOTA": ""})
        self.assertEqual(proc.returncode, 5, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertIn("5h quota unknown", proc.stderr)
        self.assertIn("weekly quota unknown", proc.stderr)

    def test_idle_codex_log_before_reset_is_eligible(self):
        self._setup_pool([{"name": "idle"}])
        self.write_codex_log("idle", reset=False, age_minutes=10)
        selected = self._run("select", "--json", env={"CODEX_POOL_READ_QUOTA": ""})
        self.assertEqual(selected.returncode, 0, selected.stderr)
        self.assertEqual(json.loads(selected.stdout)["account"], "codex-idle")
        proc = self._run("run", "--home", "idle", "--", "exec", "job", env={"CODEX_POOL_READ_QUOTA": ""})
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_future_dated_codex_log_blocks_normal_execution(self):
        self._setup_pool([{"name": "future"}])
        self.write_codex_log("future", reset=False, age_minutes=-2)
        proc = self._run("run", "--home", "future", "--", "exec", "job", env={"CODEX_POOL_READ_QUOTA": ""})
        self.assertEqual(proc.returncode, 5, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertIn("quota stale", proc.stderr)

    def test_probe_is_fixed_and_cannot_run_arbitrary_work(self):
        self._setup_pool([{"name": "new"}, {"name": "busy-quota", "quota": (99, None)}])
        blocked = self._run("run", "--home", "new", "--", "exec", "job")
        self.assertEqual(blocked.returncode, 5, blocked.stderr)
        self.assertEqual(blocked.stdout, "")
        attempted = self._run("probe", "--home", "new", "--", "exec", "job")
        self.assertEqual(attempted.returncode, 2, attempted.stderr)
        probe = self._run("probe", "--home", "new", input_text="synthetic user input")
        self.assertEqual(probe.returncode, 0, probe.stderr)
        payload = json.loads(probe.stdout)
        self.assertEqual(Path(payload["home"]).name, "new")
        self.assertEqual(payload["args"], ["exec", "--sandbox", "read-only", "--skip-git-repo-check", "--", "Reply with exactly OK."])
        self.assertEqual(payload["probe_stdin"], "")
        self.assertFalse(Path(payload["cwd"]).exists())
        full = self._run("probe", "--home", "busy-quota")
        self.assertEqual(full.returncode, 5, full.stderr)
        self.assertEqual(full.stdout, "")

    def test_bundled_quota_write_preserves_named_seat_and_source_time(self):
        self._setup_pool([{"name": "Named.1"}])
        self.write_shared_quota(10, 10)
        shared = json.loads(self.state_file.read_text(encoding="utf-8"))["codex"]
        source_time = self.write_codex_log("Named.1", reset=False)
        selected = self._run("select", "--json", env={"CODEX_POOL_READ_QUOTA": ""})
        self.assertEqual(selected.returncode, 0, selected.stderr)
        self.assertEqual(json.loads(selected.stdout)["account"], "codex-named.1")
        proc = self._run("run", "--home", "Named.1", "--", "exec", "job", env={"CODEX_POOL_READ_QUOTA": ""})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        state = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.assertEqual(state["codex"], shared)
        self.assertEqual(state["codex-named.1"]["account"], "synthetic-account")
        self.assertEqual(state["codex-named.1"]["source_time"], source_time)
        self.assertEqual(state["codex-named.1"]["five_hour_pct"], 0)

    def test_shared_capacity_and_named_home_have_separate_limits(self):
        self._setup_pool([
            {"name": "full", "quota": (99, 0)},
            {"name": "healthy", "quota": (1, 2)},
        ])
        self.write_shared_quota(10, 10)
        full = self._run("run", "--home", "full", "--", "exec", "job")
        self.assertEqual(full.returncode, 5, full.stderr)
        self.assertEqual(full.stdout, "")
        self.write_shared_quota(10, 99)
        blocked = self._run("run", "--home", "healthy", "--", "exec", "job")
        self.assertEqual(blocked.returncode, 5, blocked.stderr)
        self.assertEqual(blocked.stdout, "")
        self.assertIn("shared codex quota", blocked.stderr)

        self.write_shared_quota(10, 10)
        selected = self._run("select", "--json")
        self.assertEqual(selected.returncode, 0, selected.stderr)
        self.assertEqual(json.loads(selected.stdout)["account"], "codex-healthy")
        ok = self._run("run", "--home", "healthy", "--", "exec", "job")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(Path(json.loads(ok.stdout)["home"]).name, "healthy")

    def test_run_rechecks_shared_quota_after_home_lock(self):
        self._setup_pool([{"name": "healthy", "quota": (1, 2)}])
        self.write_shared_quota(10, 10)
        blocked = self._run(
            "run", "--home", "healthy", "--", "exec", "job",
            env={"POOL_TEST_FILL_SHARED_AFTER_HOME_LOCK": str(self.state_file)},
        )
        self.assertEqual(blocked.returncode, 5, blocked.stderr)
        self.assertEqual(blocked.stdout, "")
        self.assertIn("shared codex quota", blocked.stderr)
        self.assertFalse((self.root / "homes" / "healthy" / fixtures.codex_pool.BUSY_FILENAME).exists())

    def test_run_projects_matching_pending_unit_against_shared_quota(self):
        self._setup_pool([{"name": "work", "quota": (10, 10)}])
        self.write_shared_quota(82, 10)
        self._reserve_work_unit(10)
        state = json.loads(self.state_file.read_bytes())
        state["codex"]["five_hour_pct"] = 87
        self.state_file.write_text(json.dumps(state), encoding="utf-8")

        proc = self._run("run", "--home", "work", "--", *fixtures.WORKER_ARGS)

        self.assertEqual(proc.returncode, fixtures.codex_pool.EXIT_NO_SEAT, proc.stderr)
        self.assertIn("shared codex projected 5h at/above threshold (94% >= 90%)", proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(json.loads(self.state_file.read_bytes()), state)

    def test_weekly_move_threshold_blocks_direct_run(self):
        self._setup_pool([{"name": "weekly", "quota": (0, 90)}])
        blocked = self._run("run", "--home", "weekly", "--", "exec", "job")
        self.assertEqual(blocked.returncode, 5, blocked.stderr)
        self.assertIn("weekly at/above", blocked.stderr)


if __name__ == "__main__":
    unittest.main()
