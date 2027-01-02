"""Pending task cleanup keeps observation age separate from attempt age."""

from datetime import timedelta
import json
import multiprocessing
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_resolve_lanes import resolve_lanes

import session_audit
import state_lock


START = resolve_lanes.parse_iso_utc("2026-12-20T12:00:00Z")


def utc(value):
    return resolve_lanes.format_iso_utc(value)


def append_pending_as_prune_waits(path, ready, proceed):
    with state_lock.state_lock(path):
        state = json.loads(path.read_bytes())
        ready.set()
        if not proceed.wait(10):
            raise TimeoutError("Pruning never waited for the state writer.")
        state["_pending"]["concurrent"] = {
            "created_at": utc(START + timedelta(hours=49)),
            "opaque": {"keep": True},
        }
        resolve_lanes._write_json_atomic(path, state)


class PendingAgeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workspace = Path(directory.name)
        self.path = self.workspace / resolve_lanes.WORKSPACE_STATE
        self.path.parent.mkdir()

    def write_pending(self, pending):
        data = {"codex": {"status": "up", "local": {"keep": True}}, "_pending": pending}
        original = (json.dumps(data, indent=2) + "\n").encode("utf-8")
        self.path.write_bytes(original)
        return original

    def audit(self, age, **kwargs):
        return session_audit.inspect_or_prune_pending(self.workspace, now=START + age, **kwargs)

    def test_created_at_uses_48_hour_boundary_independent_of_quota_observation(self):
        original = self.write_pending({
            "task": {
                "created_at": utc(START),
                "observed_at": utc(START - timedelta(minutes=4)),
                "future_field": {"keep": True},
            },
            "boundary": {"created_at": utc(START), "observed_at": utc(START)},
            "later": {"created_at": utc(START + timedelta(seconds=1)), "observed_at": utc(START)},
        })
        early = self.audit(timedelta(hours=47, minutes=57), prune=True)
        self.assertEqual(early["kept"], ["boundary", "later", "task"])
        self.assertEqual(early["pruned"], 0)
        self.assertIsNone(early["backup"])
        self.assertEqual(self.path.read_bytes(), original)

        exact = self.audit(timedelta(hours=48), prune=True, dry_run=True)
        self.assertEqual(exact["stale"], ["boundary", "task"])
        self.assertEqual(exact["kept"], ["later"])
        self.assertEqual(exact["pruned"], 0)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertFalse((self.workspace / session_audit.PENDING_BACKUPS_REL).exists())

        later = self.audit(timedelta(hours=48, seconds=1), prune=True)
        self.assertEqual(later["stale"], ["boundary", "later", "task"])
        self.assertEqual(later["pruned"], 3)
        self.assertEqual((self.workspace / later["backup"]).read_bytes(), original)
        after = json.loads(self.path.read_bytes())
        self.assertNotIn("_pending", after)
        self.assertEqual(after["_finished_units"], {"boundary": "expired", "later": "expired", "task": "expired"})

    def test_missing_invalid_and_future_task_times_are_preserved(self):
        original = self.write_pending({
            "legacy": {"observed_at": "2020-01-01T00:00:00Z", "future_field": [1, "x"]},
            "recorded-only": {"recorded_at": "2020-01-01T00:00:00Z"},
            "malformed": {"created_at": "invalid", "observed_at": utc(START)},
            "future": {"created_at": utc(START + timedelta(days=4)), "observed_at": utc(START)},
        })
        report = self.audit(timedelta(days=3), prune=True)
        self.assertEqual(report["kept"], ["future", "legacy", "malformed", "recorded-only"])
        self.assertEqual(report["unknown_age"], report["kept"])
        self.assertEqual(report["stale"], [])
        self.assertEqual(report["pruned"], 0)
        self.assertIsNone(report["backup"])
        self.assertEqual(self.path.read_bytes(), original)

    def test_prune_backup_survives_failed_replacement_and_restores_state(self):
        original = self.write_pending({
            "stale": {"created_at": utc(START), "observed_at": utc(START), "opaque": [1, 2]},
            "kept": {"created_at": utc(START + timedelta(hours=5)), "opaque": {"keep": True}},
        })
        age = timedelta(hours=50)
        with patch.object(session_audit, "_write_json_atomic", side_effect=OSError("interrupted replacement")):
            with self.assertRaisesRegex(OSError, "interrupted replacement"):
                self.audit(age, prune=True)
        self.assertEqual(self.path.read_bytes(), original)

        backup_dir = self.workspace / session_audit.PENDING_BACKUPS_REL
        backups = list(backup_dir.iterdir())
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)

        retry = self.audit(age, prune=True)
        self.assertEqual(retry["pruned"], 1)
        self.assertEqual(retry["backup"], backups[0].relative_to(self.workspace).as_posix())
        self.assertEqual(json.loads(self.path.read_bytes())["_pending"], {
            "kept": {"created_at": utc(START + timedelta(hours=5)), "opaque": {"keep": True}},
        })

        with session_audit.state_lock(self.path):
            session_audit._write_json_atomic(self.path, json.loads(backups[0].read_bytes()))
        self.assertEqual(json.loads(self.path.read_bytes()), json.loads(original))
        self.assertEqual(self.audit(timedelta(hours=47))["kept"], ["kept", "stale"])

    def test_prune_reads_latest_state_after_waiting_for_a_concurrent_writer(self):
        self.write_pending({"stale": {"created_at": utc(START), "observed_at": utc(START)}})
        context = multiprocessing.get_context("spawn")
        ready, proceed = context.Event(), context.Event()
        writer = context.Process(target=append_pending_as_prune_waits, args=(self.path, ready, proceed))
        writer.start()
        try:
            self.assertTrue(ready.wait(10))
            try_lock = state_lock._try_lock

            def signal_contention(fd):
                acquired = try_lock(fd)
                if not acquired:
                    proceed.set()
                return acquired

            with patch.object(state_lock, "_try_lock", side_effect=signal_contention):
                audit = self.audit(timedelta(hours=50), prune=True)
            self.assertTrue(proceed.is_set())
            self.assertEqual(audit["kept"], ["concurrent"])
            self.assertEqual(audit["pruned"], 1)
            self.assertEqual(json.loads(self.path.read_bytes())["_pending"], {
                "concurrent": {"created_at": utc(START + timedelta(hours=49)), "opaque": {"keep": True}},
            })
            backup = json.loads((self.workspace / audit["backup"]).read_bytes())
            self.assertEqual(sorted(backup["_pending"]), ["concurrent", "stale"])
        finally:
            proceed.set()
            writer.join(10)
            if writer.is_alive():
                writer.terminate()
                writer.join()
        self.assertEqual(writer.exitcode, 0)
