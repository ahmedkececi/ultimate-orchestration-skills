"""Regression tests for ownership, state transactions and dispatch gates."""

import json
import multiprocessing
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/qb-benchmarks/scripts"
PROFILE = ROOT / "skills/qb-sol/project-profile.example.md"
sys.path.insert(0, str(SCRIPTS))

import manager_lock
import resolve_lanes as lanes

NOW = lanes.parse_iso_utc("2026-12-20T12:00:00Z")
SOL = "gpt-6.2-sol:high"


def resolve(ws, **options):
    options.setdefault("profile_path", PROFILE)
    return lanes.resolve_from_paths(workspace=ws, candidate=SOL, unit_size="m", now=NOW, **options)


def race_worker(ws, action, name, ready, resume, results):
    """Pause A after reading. Resume when B encounters contention or finishes."""
    module = manager_lock if action == "claim" else lanes
    write = module._write_json_atomic

    def paused_write(*args):
        if name == "A":
            ready.set()
            if not resume.wait(15):
                raise TimeoutError("No competing writer")
        write(*args)

    def run():
        if action == "claim":
            return manager_lock.claim_lock(ws, who=name, now=NOW)[0]
        return resolve(ws, unit=name)["pending_unit"]["stored"]

    with patch.object(module, "_write_json_atomic", paused_write):
        if name == "A":
            results.put(run())
            return
        try:
            # Observe a failed nonblocking acquisition without sleeping or
            # requiring both writers to enter the critical section.
            if "state_lock" in sys.modules:
                import state_lock
                attempt = state_lock._try_lock

                def observed(fd):
                    acquired = attempt(fd)
                    if not acquired:
                        resume.set()
                    return acquired

                with patch.object(state_lock, "_try_lock", observed):
                    results.put(run())
            else:
                results.put(run())
        finally:
            resume.set()


class PhaseOneTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name)
        self.path = self.ws / lanes.WORKSPACE_STATE
        self.path.parent.mkdir()
        self.state = {"codex": {"status": "up", "five_hour_pct": 10, "weekly_pct": 10,
                                "observed_at": lanes.format_iso_utc(NOW)}}
        self.path.write_text(json.dumps(self.state), encoding="utf-8")

    def race(self, action):
        ctx = multiprocessing.get_context("spawn")
        ready, resume, results = ctx.Event(), ctx.Event(), ctx.Queue()
        processes = []
        try:
            for name in ("A", "B"):
                proc = ctx.Process(target=race_worker, args=(self.ws, action, name, ready, resume, results))
                proc.start()
                processes.append(proc)
                if name == "A":
                    self.assertTrue(ready.wait(15))
            for proc in processes:
                proc.join(20)
                self.assertEqual(proc.exitcode, 0)
            return sorted(results.get(timeout=3) for _ in processes)
        finally:
            resume.set()
            for proc in processes:
                if proc.is_alive():
                    proc.terminate()
                proc.join()
            results.close()

    def test_single_owner_across_processes(self):
        self.assertEqual(self.race("claim"), [0, 2])
        self.assertEqual(manager_lock.get_status(self.ws, now=NOW)["lock"]["holder"], "A")

    def test_concurrent_pending_snapshots_survive(self):
        self.assertEqual(self.race("pending"), [True, True])
        state = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(set(state["_pending"]), {"A", "B"})

    def test_advisory_candidate_and_unavailable_cohort_do_not_write(self):
        before = self.path.read_bytes()
        for opts in ({"profile_path": None}, {"cohort": "no-matched-data"}):
            with self.subTest(opts=opts):
                report = resolve(self.ws, unit="blocked", **opts)
                self.assertFalse(report["dispatch_ok"])
                self.assertFalse(report["candidate"]["dispatch_ok"])
                self.assertFalse(report["pending_unit"]["stored"])
                self.assertEqual(self.path.read_bytes(), before)

    def test_stale_model_cannot_cancel_fresh_pool_projection_or_inverse(self):
        for stale, fresh in (("codex", "gpt-6.2-sol"), ("gpt-6.2-sol", "codex")):
            for usage, expected in ((89, 96), (84, 91)):
                with self.subTest(stale=stale, usage=usage):
                    state = {fresh: dict(self.state["codex"], five_hour_pct=usage),
                             stale: dict(self.state["codex"], observed_at="2026-12-20T11:53:00Z")}
                    self.path.write_text(json.dumps(state), encoding="utf-8")
                    report = resolve(self.ws, unit="blocked", allowed_providers=["codex"])
                    self.assertEqual(report["candidate"]["projected_five_hour_pct"], expected)
                    self.assertFalse(report["candidate"]["dispatch_ok"])
                    self.assertFalse(report["dispatch_ok"])
                    self.assertFalse(report["pending_unit"]["stored"])

    def test_replaced_owner_cannot_renew_or_release(self):
        old = manager_lock.claim_lock(self.ws, who="A", now=NOW)[1]["token"]
        manager_lock.claim_lock(self.ws, who="B", now=NOW, force=True)
        for operation in (manager_lock.heartbeat_lock, manager_lock.release_lock):
            self.assertEqual(operation(self.ws, token=old, now=NOW)[0], 2)
        self.assertEqual(manager_lock.get_status(self.ws, now=NOW)["lock"]["holder"], "B")

    def test_quota_refresh_merges_pending_created_during_collection(self):
        import read_quota
        for source in ("manual", "all"):
            with self.subTest(source=source):
                self.path.write_text(json.dumps(self.state), encoding="utf-8")
                reading = read_quota.read_manual("codex", five_hour=22, weekly=15, now=NOW)

                def collect(*args, **kwargs):
                    self.assertTrue(resolve(self.ws, unit="during")["pending_unit"]["stored"])
                    if source == "manual":
                        return reading
                    return {"sources": {"codex": {"ok": True, "reading": reading},
                                        "claude": {"ok": False}, "antigravity": {"ok": False}},
                            "written_pools": [], "warnings": []}

                args = ["--write", "--workspace", str(self.ws), "--source", source, "--format", "json"]
                if source == "manual":
                    args.extend(["--provider", "codex", "--five-hour", "22", "--weekly", "15"])
                with patch.object(read_quota, "read_" + source, collect), patch("builtins.print"):
                    self.assertEqual(read_quota.main(args), 0)
                state = json.loads(self.path.read_text(encoding="utf-8"))
                self.assertEqual(state["codex"]["five_hour_pct"], 22)
                self.assertEqual(state["_pending"]["during"]["five_hour_pct"], 10)

    def test_failed_write_releases_mutex_and_preserves_state(self):
        before = self.path.read_bytes()
        with patch.object(lanes.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                resolve(self.ws, unit="first")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertTrue(resolve(self.ws, unit="second")["pending_unit"]["stored"])

    def test_stale_data_is_not_dispatchable_even_below_move_threshold(self):
        self.state["codex"]["observed_at"] = "2026-12-20T11:54:59Z"
        self.path.write_text(json.dumps(self.state), encoding="utf-8")
        report = resolve(self.ws, unit="blocked", allowed_providers=["codex"])
        self.assertFalse(report["dispatch_ok"])
        self.assertFalse(report["candidate"]["dispatch_ok"])
        self.assertFalse(report["pending_unit"]["stored"])

    def test_sidecar_symlink_refused(self):
        sibling = self.path.with_name("." + self.path.name + ".lock")
        try:
            sibling.symlink_to(self.path)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        with self.assertRaisesRegex(OSError, "symlink"):
            resolve(self.ws, unit="blocked")
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), self.state)
