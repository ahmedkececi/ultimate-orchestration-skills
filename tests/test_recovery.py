"""Exercise recovery across local quota reader, router, and audit entry points."""

from datetime import timedelta
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import _test_env  # noqa: F401

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_resolve_lanes import SCRIPTS_DIR, authorized_lane, profile_text, resolve_lanes

import manager_lock
import session_audit


START = resolve_lanes.parse_iso_utc("2026-12-20T12:00:00Z")
SOL = "gpt-6.2-sol"
OPUS = "claude-opus-5-6"


def utc(value):
    return resolve_lanes.format_iso_utc(value)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workspace = Path(directory.name)
        self.state_path = self.workspace / resolve_lanes.WORKSPACE_STATE
        self.state_path.parent.mkdir()
        (self.workspace / resolve_lanes.WORKSPACE_PROFILE).write_text(
            profile_text(
                authorized_lane(SOL, "high", "codex"),
                authorized_lane(OPUS, "high", "claude", roles=("coding", "review")),
            ),
            encoding="utf-8",
        )
        self.state_path.write_text(json.dumps({"codex": {"status": "up", "local": {"keep": True}}}),
                                   encoding="utf-8")

    def options(self, now):
        return ("--workspace", str(self.workspace), "--now", utc(now), "--format", "json")

    def run_script(self, script, now, *options):
        return subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPTS_DIR / script), *self.options(now), *options],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )

    def result(self, proc):
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def state(self):
        return json.loads(self.state_path.read_bytes())

    def observe(self, pool, five_hour, weekly, now):
        self.result(self.run_script(
            "read_quota.py", now, "--source", "manual", "--provider", pool,
            "--five-hour", str(five_hour), "--weekly", str(weekly),
            "--five-hour-resets", utc(START + timedelta(hours=4)),
            "--weekly-resets", utc(START + timedelta(days=6)), "--write",
        ))

    def route(self, model, unit, now):
        return self.result(self.run_script(
            "resolve_lanes.py", now, "--candidate", f"{model}:high", "--unit-size", "m", "--unit", unit,
        ))

    def finish(self, unit, now):
        return self.run_script("resolve_lanes.py", now, "--record-burn", "--unit", unit)

    def interrupted_finish(self, unit, now):
        # Terminate with the writer's process lock held, just before replacement.
        child = (
            "import os, sys\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import resolve_lanes\n"
            "resolve_lanes._write_json_atomic = lambda path, data: os._exit(75)\n"
            "sys.exit(resolve_lanes.main(sys.argv[2:]))\n"
        )
        return subprocess.run(
            [sys.executable, "-I", "-B", "-c", child, str(SCRIPTS_DIR),
             *self.options(now), "--record-burn", "--unit", unit],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )

    def test_interrupted_completion_recovers_without_duplicate_tasks_or_burn_samples(self):
        initial_measurement = START - timedelta(minutes=4)
        self.observe("codex", 10, 20, initial_measurement)
        self.observe("claude", 20, 30, initial_measurement)
        code, claim = manager_lock.claim_lock(self.workspace, who="recovery-test", now=START)
        self.assertEqual(code, 0)
        startup = session_audit.run_audit(self.workspace, now=START, check_update=False, write_stamp=False)
        self.assertTrue(startup["lock"]["active"])
        self.assertTrue(startup["quota"]["exists"])
        self.assertEqual(startup["quota"]["kept"], [])

        first = self.route(SOL, "task-a", START)["pending_unit"]
        self.assertTrue(first["stored"])
        second_start = START + timedelta(seconds=1)
        second = self.route(OPUS, "task-b", second_start)["pending_unit"]
        self.assertTrue(second["stored"])
        snapshots = self.state()["_pending"]
        self.assertEqual(snapshots["task-a"]["created_at"], utc(START))
        self.assertEqual(snapshots["task-b"]["created_at"], utc(second_start))
        self.assertEqual(snapshots["task-a"]["observed_at"], utc(initial_measurement))
        self.assertEqual(snapshots["task-a"], first["snapshot"])
        self.assertEqual(snapshots["task-b"], second["snapshot"])

        refreshed = START + timedelta(minutes=1)
        self.observe("codex", 12, 21, refreshed)
        self.observe("claude", 23, 32, refreshed)
        self.assertEqual(self.state()["_pending"], snapshots)

        first_result = self.result(self.finish("task-a", refreshed + timedelta(seconds=1)))
        self.assertTrue(first_result["pending_cleared"])
        self.assertEqual(first_result["deltas"], {"five_hour_pct": 2, "weekly_pct": 1})
        self.assertEqual(self.state()["_pending"], {"task-b": snapshots["task-b"]})

        interrupted_at = refreshed + timedelta(seconds=2)
        before_interruption = self.state_path.read_bytes()
        interrupted = self.interrupted_finish("task-b", interrupted_at)
        self.assertEqual(interrupted.returncode, 75, interrupted.stderr)
        self.assertEqual(self.state_path.read_bytes(), before_interruption)

        resumed_at = refreshed + timedelta(seconds=3)
        reopen = session_audit.run_audit(self.workspace, now=resumed_at, check_update=False, write_stamp=False)
        self.assertTrue(reopen["lock"]["active"])
        self.assertEqual(reopen["quota"]["kept"], ["task-b"])
        resumed = self.route(OPUS, "task-b", resumed_at)
        self.assertTrue(resumed["pending_unit"]["reused"])
        self.assertEqual(resumed["pending_unit"]["snapshot"], snapshots["task-b"])
        self.assertFalse(resumed["candidate"]["dispatch_ok"])
        self.assertEqual(self.state_path.read_bytes(), before_interruption)

        second_result = self.result(self.finish("task-b", resumed_at))
        self.assertTrue(second_result["pending_cleared"])
        self.assertEqual(second_result["deltas"], {"five_hour_pct": 3, "weekly_pct": 2})
        stable_state = self.state_path.read_bytes()
        replay = self.finish("task-b", resumed_at)
        self.assertNotEqual(replay.returncode, 0)
        self.assertIn("No pending burn snapshot", replay.stderr)
        self.assertEqual(self.state_path.read_bytes(), stable_state)

        state = self.state()
        self.assertNotIn("_pending", state)
        self.assertEqual(state["_finished_units"], {"task-a": "completed", "task-b": "completed"})
        for model, unit in ((SOL, "task-a"), (OPUS, "task-b")):
            replay_open = self.run_script(
                "resolve_lanes.py", resumed_at, "--candidate", f"{model}:high", "--unit-size", "m", "--unit", unit,
            )
            self.assertNotEqual(replay_open.returncode, 0)
            self.assertIn("terminal status", replay_open.stderr)
            self.assertEqual(self.state_path.read_bytes(), stable_state)
        self.assertEqual(state["codex"]["local"], {"keep": True})
        for pool, completion in (("codex", first_result), ("claude", second_result)):
            with self.subTest(pool=pool):
                self.assertEqual(state[pool]["five_hour_source_time"], utc(refreshed))
                self.assertEqual(state[pool]["weekly_source_time"], utc(refreshed))
                self.assertEqual(state["_calibration"]["pools"][pool]["samples"], 1)
                self.assertEqual(state["_calibration"]["lanes"][completion["lane_key"]]["samples"], 1)

        review = self.result(self.run_script(
            "resolve_lanes.py", resumed_at, "--role", "review", "--author-family", "openai",
            "--candidate", f"{OPUS}:high", "--unit-size", "m",
        ))
        self.assertTrue(review["candidate"]["dispatch_ok"])
        self.assertEqual(review["candidate"]["family"], "claude")
        self.assertEqual(review["recommended"]["family"], "claude")
        self.assertFalse(review["recommended"]["same_family"])

        cleanup = session_audit.inspect_or_prune_pending(
            self.workspace, now=START + timedelta(days=3), prune=True,
        )
        self.assertEqual(cleanup["kept"], [])
        self.assertEqual(cleanup["pruned"], 0)
        self.assertIsNone(cleanup["backup"])
        self.assertEqual(self.state_path.read_bytes(), stable_state)
        code, released = manager_lock.release_lock(self.workspace, token=claim["token"], now=resumed_at)
        self.assertEqual(code, 0)
        self.assertTrue(released["released"])
