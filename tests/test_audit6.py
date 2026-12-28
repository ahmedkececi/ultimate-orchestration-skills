"""Regressions: unit claims, quota evidence, target names, hook coverage, ledger cleanup and installer safety."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import patch

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

import test_codex_pool as pool_tests  # noqa: E402
import test_router3 as router3  # noqa: E402
from test_codex_pool import WORKER_ARGS, codex_pool  # noqa: E402
from test_resolve_lanes import (  # noqa: E402
    SCRIPTS_DIR, authorized_lane, fresh_state, profile_text, resolve_lanes, run_script,
)

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "skills/uos-memory/scripts"))

import brief_lint  # noqa: E402
import catalogs  # noqa: E402
import check_updates  # noqa: E402
import extract_transcripts  # noqa: E402
import json_query  # noqa: E402
import manager_lock  # noqa: E402
import markdown_blocks  # noqa: E402
import orchestration_hook  # noqa: E402
import read_quota  # noqa: E402
import records_commit_guard  # noqa: E402
import refresh  # noqa: E402
import reject_tracker  # noqa: E402
import session_audit  # noqa: E402
from state_lock import file_mutex  # noqa: E402

NOW = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
MODEL = "gpt-6.2-sol"
CONTRACT = "STATUS: done\nRESULT: x\nEVIDENCE: y\nNOT DONE: z\n"
POSIX = os.name == "posix"


def iso(seconds=0):
    return (NOW + timedelta(seconds=seconds)).isoformat()


class Workspace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name).resolve()
        self.orch = self.ws / ".orchestration"
        self.orch.mkdir()


class UnitClaimTests(pool_tests.CodexPoolTests):
    # Only the shared fixtures are needed here.
    def _pending(self, unit="trial"):
        return json.loads(self.state_file.read_bytes())["_pending"][unit]

    def test_a_started_unit_cannot_start_again(self):
        self._setup_pool([{"name": "work", "quota": (10, 10)}])
        self._reserve_work_unit(10)
        codex_pool._mark_unit_started(self.ws, "trial")
        with self.assertRaises(codex_pool.PoolError):
            codex_pool._mark_unit_started(self.ws, "trial")
        proc = self._run("run", "--home", "work", "--unit", "trial", "--", *WORKER_ARGS)
        self.assertEqual(proc.returncode, 5, proc.stderr)
        self.assertIn("already started", proc.stderr)
        with self.assertRaisesRegex(ValueError, "was started"):
            resolve_lanes.cancel_unit(self.state_file, unit="trial", unstarted=True)

    def test_a_worker_that_cannot_start_returns_its_claim(self):
        self._setup_pool([{"name": "work", "quota": (10, 10)}])
        self._reserve_work_unit(10)
        popen = subprocess.Popen

        def refuse_worker(command, *args, **kwargs):
            if "synthetic" in command:
                raise OSError("no exec")
            return popen(command, *args, **kwargs)

        argv = ["--workspace", str(self.ws), "--bin", self.fake_bin, "--today", pool_tests.TODAY,
                "run", "--home", "work", "--unit", "trial", "--", *WORKER_ARGS]
        with patch.dict(os.environ, self._env()), patch.object(codex_pool.subprocess, "Popen", refuse_worker), \
                patch("sys.stderr"):
            self.assertEqual(codex_pool.main(argv), 126)
        self.assertNotIn("started_at", self._pending())
        self.assertNotIn("finished_at", self._pending())

    @unittest.skipUnless(POSIX, "needs SIGKILL")
    def test_killing_the_launcher_does_not_free_the_unit_or_the_seat(self):
        self._setup_pool([{"name": "work", "quota": (10, 10)}])
        self._reserve_work_unit(10)
        command = [sys.executable, "-I", "-B", str(pool_tests.SCRIPT), "--workspace", str(self.ws), "--bin",
                   self.fake_bin, "--today", pool_tests.TODAY, "run", "--home", "work", "--unit", "trial", "--"]
        with subprocess.Popen(command + [*WORKER_ARGS, "--echo-stdin"], env=self._env(), stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True) as launcher:
            self.assertTrue(launcher.stdout.readline())
            # The worker can print before the launcher has recorded its PID.
            busy, deadline = self.root / "homes/work" / codex_pool.BUSY_FILENAME, time.monotonic() + 10
            while "worker_pid" not in busy.read_text(encoding="utf-8") and time.monotonic() < deadline:
                time.sleep(0.01)
            launcher.kill()
            launcher.wait(10)
            proc = self._run("run", "--home", "work", "--unit", "trial", "--", *WORKER_ARGS)
            self.assertEqual(proc.returncode, 5, proc.stderr)
            self.assertTrue(codex_pool.check_busy(self.root / "homes/work")[0])

    def test_a_seat_stays_busy_while_only_the_worker_lives(self):
        self._setup_pool([{"name": "work", "quota": (10, 10)}])
        home = self.root / "homes/work"
        record = {"pid": 111}
        self.assertEqual(codex_pool.acquire_lock(home, record, is_alive=lambda pid: True), (True, None))
        self.assertIsNone(codex_pool._record_worker(home, record, 222))
        self.assertEqual(codex_pool.check_busy(home, is_alive=lambda pid: pid == 222), (True, None))
        self.assertEqual(codex_pool.acquire_lock(home, {"pid": 3}, is_alive=lambda pid: pid == 222), (False, "busy"))
        self.assertEqual(codex_pool.check_busy(home, is_alive=lambda pid: False), (False, None))

    def test_a_reading_stored_during_the_check_blocks_the_launch(self):
        self._setup_pool([{"name": "work", "quota": (10, 10)}])
        self._reserve_work_unit(10)
        read_home_quota = codex_pool.read_home_quota
        calls = []

        def read_then_store(*args, **kwargs):
            quota = read_home_quota(*args, **kwargs)
            calls.append(quota)
            if len(calls) == 2:  # The launch check, after the seat was selected.
                state = json.loads(self.state_file.read_bytes())
                reading = read_quota.read_manual("codex", five_hour=99, weekly=10, now=datetime.now(timezone.utc))
                self.state_file.write_text(json.dumps(read_quota.apply_reading(state, reading)), encoding="utf-8")
            return quota

        argv = ["--workspace", str(self.ws), "--bin", self.fake_bin, "--today", pool_tests.TODAY,
                "run", "--home", "work", "--unit", "trial", "--", *WORKER_ARGS]
        held = []
        evaluate = codex_pool.evaluate_seat

        def evaluate_locked(*args, **kwargs):
            if kwargs.get("launch"):
                with self.assertRaises(TimeoutError):
                    with file_mutex(self.state_file.with_name(f".{self.state_file.name}.lock"), timeout_sec=0):
                        pass
                held.append(True)
            return evaluate(*args, **kwargs)

        with patch.dict(os.environ, self._env()), patch.object(codex_pool, "read_home_quota", read_then_store), \
                patch.object(codex_pool, "evaluate_seat", evaluate_locked), patch("sys.stderr"):
            self.assertEqual(codex_pool.main(argv), 5)
        self.assertEqual(held, [True])
        self.assertNotIn("started_at", self._pending())

    def test_the_audit_asks_the_launcher_about_seats(self):
        today = datetime.now().date()
        for expires, limit, passes in (
            (today + timedelta(days=9), 90, True), (today - timedelta(days=1), 90, False),
            (today + timedelta(days=9), 50, False),
        ):
            with self.subTest(expires=expires, limit=limit):
                self._setup_pool([{"name": "work", "quota": (60, 10), "expires": expires.isoformat()}],
                                 thresholds={"five_hour": limit, "weekly": 90})
                lane = {**authorized_lane(MODEL, "high", "codex"), "runner": "codex_pool.py run"}
                (self.ws / ".orchestration/project-profile.md").write_text(profile_text(lane), encoding="utf-8")
                self.state_file.write_text(json.dumps({"codex-work": {
                    "five_hour_pct": 60, "weekly_pct": 10, "observed_at": datetime.now(timezone.utc).isoformat(),
                }}), encoding="utf-8")
                error = session_audit.check_lanes(
                    self.ws, datetime.now(timezone.utc), {"codex-work": {}})["error"]
                self.assertEqual(error is None, passes, error)

    def test_a_lost_completion_is_reported_with_the_repair_command(self):
        self._setup_pool([{"name": "work", "quota": (10, 10)}])
        self._reserve_work_unit(10)
        with patch.object(codex_pool, "state_lock", side_effect=TimeoutError("locked")), \
                patch("sys.stderr") as err:
            codex_pool._mark_unit_finished(self.ws, "trial")
        text = "".join(str(call.args[0]) for call in err.write.call_args_list)
        self.assertIn("--finish-unit trial --finished-at", text)

    def test_a_launch_without_model_or_effort_takes_no_reservation(self):
        self._setup_pool([{"name": "work", "quota": (10, 10)}])
        self._reserve_work_unit(10)
        for args in (("exec", "--", "x"), ("exec", "-m", MODEL, "--", "x")):
            with self.subTest(args=args):
                proc = self._run("run", "--home", "work", "--unit", "trial", "--", *args)
                self.assertEqual(proc.returncode, 5, proc.stderr)
                self.assertNotIn("started_at", self._pending())


for _name in [name for name in dir(pool_tests.CodexPoolTests) if name.startswith("test_")]:
    setattr(UnitClaimTests, _name, None)  # Inherited cases already run in their own file.


class QuotaEvidenceTests(Workspace):
    def _state(self):
        return json.loads((self.ws / resolve_lanes.WORKSPACE_STATE).read_bytes())

    def test_a_reading_from_before_completion_in_the_same_second_releases_nothing(self):
        path = self.ws / resolve_lanes.WORKSPACE_STATE
        path.write_text(json.dumps({"codex": fresh_state(iso())}), encoding="utf-8")
        (self.ws / resolve_lanes.WORKSPACE_PROFILE).write_text(
            profile_text(authorized_lane(MODEL, "high", "codex")), encoding="utf-8")
        resolve_lanes.resolve_from_paths(
            workspace=self.ws, now=NOW, candidate=f"{MODEL}:high", unit_size="m", unit="a")
        finished = resolve_lanes.mark_unit_finished(path, unit="a", now=NOW + timedelta(seconds=60.9))
        self.assertEqual(resolve_lanes.parse_iso_utc(finished["finished_at"]), NOW + timedelta(seconds=60.9))

    def test_a_reading_from_after_completion_in_the_same_second_counts(self):
        from test_router3 import ResolverPhaseThreeTests, route
        case = ResolverPhaseThreeTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        route(case.workspace, "a")
        resolve_lanes.mark_unit_finished(case.path, unit="a", now=NOW + timedelta(seconds=5.35))
        reading = read_quota.read_manual("codex", five_hour=16, weekly=12, now=NOW + timedelta(seconds=5.7))
        case.put(read_quota.apply_reading(case.state(), reading))
        burn = resolve_lanes.record_burn(case.path, unit="a", now=NOW + timedelta(seconds=6))
        self.assertTrue(burn["pending_cleared"], burn["warnings"])

    def test_the_last_log_event_of_a_finished_codex_worker_closes_its_unit(self):
        from test_router3 import ResolverPhaseThreeTests, route
        # (last event, read) relative to the gate; the worker ends after 60 seconds.
        for event, read, cleared in ((58, 61, True), (58, 59, False), (-30, 61, False), (61, 62, True)):
            with self.subTest(event=event, read=read):
                case = ResolverPhaseThreeTests()
                case.setUp()
                self.addCleanup(case.doCleanups)
                route(case.workspace, "a")
                resolve_lanes.mark_unit_finished(case.path, unit="a", now=NOW + timedelta(seconds=60))
                state = case.state()
                state["codex"].update({
                    "five_hour_pct": 16, "weekly_pct": 12, "origin": "session_log",
                    "source_time": iso(event), "observed_at": iso(read),
                })
                case.put(state)
                burn = resolve_lanes.record_burn(case.path, unit="a", now=NOW + timedelta(seconds=63))
                self.assertEqual(burn["pending_cleared"], cleared, burn["warnings"])

    def test_reserved_quota_counts_in_the_ranking_without_a_unit_size(self):
        self.assertEqual(resolve_lanes._effective_headroom(
            {"unit_size": None, "headroom": 80.0, "projected_headroom_pct": 20.0}), 20.0)
        self.assertEqual(resolve_lanes._effective_headroom({"headroom": 80.0}), 80.0)

    def test_a_drop_below_the_units_own_baseline_is_a_reset(self):
        from test_router3 import ResolverPhaseThreeTests, route, stamp
        for end, status in ((5, "skipped"), (20, "skipped"), (35, "learned")):
            with self.subTest(end=end):
                case = ResolverPhaseThreeTests()
                case.setUp()
                self.addCleanup(case.doCleanups)
                route(case.workspace, "a")
                case.update(30, 11, seconds=10)
                route(case.workspace, "b", seconds=10)
                case.update(32, 12, seconds=20)
                resolve_lanes.record_burn(case.path, unit="a", now=stamp(20))
                case.update(end, 13, seconds=30)
                burn = resolve_lanes.record_burn(case.path, unit="b", now=stamp(30))
                self.assertEqual(burn["window_status"]["five_hour"], status)

    def test_a_reset_seen_by_one_unit_counts_for_the_whole_group(self):
        from test_router3 import ResolverPhaseThreeTests, route, stamp
        for readings, status in (((15, 20, 22), "learned"), ((30, 20, 22), "skipped")):
            with self.subTest(readings=readings):
                case = ResolverPhaseThreeTests()
                case.setUp()
                self.addCleanup(case.doCleanups)
                for unit in "abc":
                    route(case.workspace, unit)
                for unit, seconds, pct in zip("abc", (10, 20, 30), readings):
                    case.update(pct, 12, seconds=seconds)
                    burn = resolve_lanes.record_burn(case.path, unit=unit, now=stamp(seconds))
                self.assertEqual(burn["window_status"], {"five_hour": status, "weekly": "learned"})

    def _codex_home(self, *events):
        home = self.ws / "home"
        (home / "sessions").mkdir(parents=True, exist_ok=True)
        (home / "sessions/a.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
        return home

    @staticmethod
    def _tokens(seconds, reset=None, **extra):
        windows = {name: {"used_percent": 10, "window_minutes": minutes, **({"resets_at": reset} if reset else {})}
                   for name, minutes in (("primary", 300), ("secondary", 10080))}
        return {"type": "event_msg", "timestamp": iso(seconds),
                "payload": {"type": "token_count", "rate_limits": {**windows, **extra}}}

    def test_a_counter_without_reset_time_expires_with_its_window(self):
        for hours, five, week in ((1, 10, 10), (6, None, 10), (24 * 8, None, None)):
            with self.subTest(hours=hours):
                home = self._codex_home(self._tokens(-hours * 3600))
                reading = read_quota.read_codex(codex_home=home, now=NOW)
                self.assertEqual((reading["five_hour_pct"], reading["weekly_pct"]), (five, week))

    def test_the_resolver_expires_a_log_counter_with_its_window(self):
        entry = {"origin": "session_log", "five_hour_pct": 10, "weekly_pct": 10, "source_time": iso(-5 * 3600 + 30),
                 "observed_at": iso(), "source_stale": False}
        for seconds, five in ((0, 10), (60, None)):
            states, _ = resolve_lanes.parse_provider_state({"codex": entry}, NOW + timedelta(seconds=seconds), 30)
            self.assertEqual(
                (states["codex"]["five_hour_usable_pct"], states["codex"]["weekly_usable_pct"]), (five, 10))

    def test_session_account_without_a_quota_event_is_conflicting_evidence(self):
        home = self._codex_home(
            self._tokens(-120), {"type": "session_meta", "timestamp": iso(-60), "payload": {"account_id": "B"}})
        with self.assertRaises(read_quota.QuotaError) as caught:
            read_quota.read_codex(codex_home=home, account="A", now=NOW)
        self.assertEqual(caught.exception.kind, "account_not_found")

    def test_codexbar_ignores_other_providers_and_unknown_windows(self):
        def cache(provider, seconds):
            path = self.ws / "bar.json"
            path.write_text(json.dumps({"snapshots": {"a": {
                "provider": provider, "updatedAt": iso(-60),
                "primaryWindow": {"usedPercent": 5, "limitWindowSeconds": seconds, "resetAt": iso(3600)},
                "secondaryWindow": {"usedPercent": 6, "limitWindowSeconds": 604800, "resetAt": iso(86400)},
            }}}), encoding="utf-8")
            return read_quota._read_codexbar_codex([path], NOW, explicit_cache=True)
        self.assertEqual(cache("codex", 18000)["five_hour_pct"], 5)
        self.assertIsNone(cache("codex", 86400)["five_hour_pct"])
        with self.assertRaises(read_quota.QuotaError):
            cache("claude", 18000)

    def test_codexbar_claude_records_follow_the_same_rules(self):
        path = self.ws / "codex-accounts" / "snapshots.json"
        path.parent.mkdir()

        def record(provider, seconds=18000):
            return {**({"provider": provider} if provider else {}), "updatedAt": iso(-60),
                    "primaryWindow": {"usedPercent": 5, "limitWindowSeconds": seconds},
                    "secondaryWindow": {"usedPercent": 6, "limitWindowSeconds": 604800}}

        def read(payload, shared=False):
            path.write_text(json.dumps(payload), encoding="utf-8")
            parsed, _ = read_quota._read_codexbar_claude(path, NOW, shared=shared)
            return parsed and (parsed["five_hour_pct"], parsed["weekly_pct"])

        self.assertEqual(read(record("claude")), (5, 6))
        self.assertEqual(read(record("claude", 86400)), (None, 6))
        self.assertIsNone(read(record("codex")))
        self.assertEqual(read({"snapshots": {"a": record(None)}}), (5, 6))
        # One file for every provider: an unlabelled record is Codex, not also Claude.
        self.assertIsNone(read({"snapshots": {"a": record(None)}}, shared=True))
        self.assertEqual(read({"snapshots": {"a": record("claude")}}, shared=True), (5, 6))

    def test_an_unconfirmed_codexbar_account_is_not_the_login(self):
        path = self.ws / "snapshots.json"
        for seat, accepted in (("A", True), ("B", False)):
            path.write_text(json.dumps({"snapshots": {seat: {
                "updatedAt": iso(-60), "primaryWindow": {"usedPercent": 5}, "secondaryWindow": {"usedPercent": 6},
            }}}), encoding="utf-8")
            with patch.object(read_quota, "_auth_json_account_id", return_value="A"), \
                    patch.object(read_quota, "_codexbar_codex_paths", return_value=[path]):
                if accepted:
                    self.assertEqual(read_quota.read_codex(self.ws, NOW)["account"], "A")
                else:
                    with self.assertRaises(read_quota.QuotaError):
                        read_quota.read_codex(self.ws, NOW)
                self.assertEqual(read_quota.read_codex(self.ws, NOW, account=seat)["account"], seat)

    def test_observation_reads_nested_reset_times(self):
        reading, error = read_quota._read_claude_observation(json.dumps({
            "observed_at": iso(-60), "five_hour": {"utilization": 10, "resets_at": iso(-1)},
            "seven_day": {"utilization": 20, "resets_at": iso(3600)},
        }), NOW)
        self.assertIsNone(error)
        self.assertEqual((reading["five_hour_pct"], reading["weekly_pct"]), (None, 20))
        self.assertEqual(resolve_lanes.parse_iso_utc(reading["weekly_resets_at"]), NOW + timedelta(hours=1))

    def test_burn_refuses_an_effort_that_breaks_the_calibration_key(self):
        path = self.ws / resolve_lanes.WORKSPACE_STATE
        path.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "calibration key"):
            resolve_lanes.record_burn(
                path, provider="codex", model=MODEL, effort="high/", unit_size="m",
                before_5h=1, after_5h=2, before_weekly=1, after_weekly=2, now=NOW)
        self.assertEqual(self._state(), {})

    def test_advisory_ignores_the_project_profile(self):
        (self.ws / resolve_lanes.WORKSPACE_PROFILE).write_text(
            profile_text(authorized_lane(MODEL, "high", "codex")), encoding="utf-8")
        (self.ws / resolve_lanes.WORKSPACE_STATE).write_text(
            json.dumps({"codex": fresh_state(iso())}), encoding="utf-8")
        report = resolve_lanes.resolve_from_paths(workspace=self.ws, now=NOW, advisory=True)
        self.assertTrue(report["advisory"])
        self.assertFalse(report["dispatch_ok"])
        with self.assertRaises(ValueError):
            resolve_lanes.resolve_from_paths(workspace=self.ws, now=NOW, advisory=True, unit="a", unit_size="m")
        self.assertIn('cliParts.push("  --advisory")', (REPO / "docs/index.html").read_text(encoding="utf-8"))

    def test_a_fenced_lane_example_authorizes_nothing(self):
        real = profile_text(authorized_lane(MODEL, "high", "codex"))
        self.assertEqual(len(resolve_lanes.parse_authorized_lanes(real)), 1)
        for fence in ("~~~", "````"):
            example = f"{fence}markdown\n{real}\n{fence}\n"
            self.assertIsNone(resolve_lanes.parse_authorized_lanes(example))
            self.assertEqual(len(resolve_lanes.parse_authorized_lanes(example + real)), 1)


class CatalogTests(unittest.TestCase):
    def test_provider_spellings_are_one_provider(self):
        def data(provider):
            return {"models": [{"model": "m1", "provider": provider, "released": None}],
                    "measurements": [], "benchmark_checks": []}
        for name in ("codex", "Codex", "openai", "openai/codex", "chatgpt"):
            self.assertEqual(refresh.canonical_provider(name), "openai")
            self.assertEqual(len(refresh.merge(data("codex"), data(name))["models"]), 1)
        with self.assertRaisesRegex(ValueError, "Conflicting providers"):
            refresh.merge(data("codex"), data("claude"))

    def test_a_reference_model_is_not_new_in_another_letter_case(self):
        provider = catalogs.registry(REPO)[0]["openai"]
        url = provider["catalogs"][0]
        for model in (MODEL, MODEL.upper()):
            scan = {
                "id": "openai",
                "sources": [{"url": source, "status": "read", "seen": [model]}
                            for source in provider["catalogs"] + provider["release_notes"]],
                "anchors": [{"family": family, "model": name, "released": "2026-11-20", "url": url}
                            for family, name in provider["anchors"].items()],
                "releases": [{"model": model, "family": "sol", "released": "2026-12-01", "url": url}],
            }
            result = catalogs.verify_scan({"checked_on": "2026-12-20", "providers": [scan]}, {"openai": provider})
            self.assertEqual((result["models"], result["audit"]["complete"]), ([], True), model)

    def test_selection_refuses_ids_that_differ_only_in_case(self):
        with self.assertRaises(ValueError):
            refresh.unique_choices(["M1", "m1"])
        self.assertEqual(refresh.unique_choices(["M1", "M2"]), {"M1", "M2"})
        self.assertEqual(catalogs.PROVIDER_ALIASES["codex"], "openai")


class TargetTests(Workspace):
    def _lock(self):
        reject_tracker.set_lock_status(self.ws, target="billing", status="LOCKED")

    def test_every_markdown_form_names_the_same_target(self):
        self._lock()
        plan = self.ws / "plan.md"
        for line in ("Target: billing", "**Target: billing**", "**Target:** billing", "- **Target**: `billing`",
                     "> Target: billing", "### Target: billing", "1. Target: Billing.", "- [ ] Target: BILLING", "Target: billing (retry 2)", "Target: “billing”"):
            with self.subTest(line=line):
                plan.write_text(line + "\n" + CONTRACT, encoding="utf-8")
                self.assertFalse(session_audit.validate_autonomous_plan(self.ws, plan)["valid"])
                self.assertFalse(brief_lint.lint_brief(plan.read_text(encoding="utf-8"), runner="codex", workspace=self.ws)["ok"])
        self.assertTrue(brief_lint.lint_brief("Target: other\n" + CONTRACT, runner="codex", workspace=self.ws)["ok"])

    def test_punctuation_after_a_mark_does_not_hide_the_name_or_the_date(self):
        for line in ("Target: `billing`.", "Target: **billing**.", "**Target: billing**.", 'Target: "billing".',
                     "Target: “billing”", "Target: ‘billing’,"):
            value, = reject_tracker.extract_field_values([line], ("Target",))
            self.assertEqual(reject_tracker.plain_target(value).rstrip("."), "billing", line)
        reject_tracker.set_lock_status(self.ws, target="billing", status="LOCKED", today="2026-12-20")
        reject_tracker.approve_target(self.ws, target="billing", approval_date="2026-12-20")
        for date in ("2026-12-20", "`2026-12-20`", "**2026-12-20**.", "2026-12-20."):
            brief = f"Target: `billing`.\nOperator approval: {date}\n"
            self.assertEqual(brief_lint.structural_errors(brief, self.ws), [], date)
        self.assertTrue(brief_lint.structural_errors("Target: `billing`.\nOperator approval: `soon`\n", self.ws))

    def test_status_finds_a_target_in_any_letter_case(self):
        reject_tracker.set_lock_status(self.ws, target="Billing", status="LOCKED")
        proc = run_script("reject_tracker.py", "--workspace", str(self.ws), "status", "--target", "billing")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("LOCKED", proc.stdout)

    def test_reopen_keeps_the_count_of_an_open_target(self):
        for kind in ("scope", "impl"):
            reject_tracker.record_rejection(
                self.ws, target=kind, unit="1", reason="r", reject_type=kind, evidence="pytest exit 1")
            with self.assertRaisesRegex(ValueError, "already open"):
                reject_tracker.reopen_target(self.ws, target=kind)
        reject_tracker.record_rejection(self.ws, target="Scope", unit="2", reason="r", reject_type="scope")
        entry = reject_tracker.load_registry(self.ws)["scope"]
        self.assertEqual(reject_tracker.evaluate_entry(entry)["status"], "PARKED")
        reject_tracker.approve_target(self.ws, target="scope")
        reject_tracker.reopen_target(self.ws, target="scope")

    def test_return_contract_needs_four_lines(self):
        def ok(text):
            return brief_lint.lint_brief(text, runner="codex", workspace=self.ws)["ok"]
        self.assertTrue(ok(CONTRACT))
        self.assertTrue(ok("```text\n  **STATUS:** a\n- RESULT: b\n1. EVIDENCE: c\n`NOT DONE:` d\n```\n"))
        for bad in (CONTRACT.replace("EVIDENCE", "NO EVIDENCE"), CONTRACT.replace("\n", " ")):
            self.assertFalse(ok(bad))

    def test_template_acceptance_heading_counts_as_a_threshold(self):
        head = "Target: x\nStop condition: s\n" + CONTRACT
        for text, warned in (
            ("Acceptance checks and exact commands (with numeric threshold): 5 tests pass", False),
            ("Acceptance:\n- 5 tests pass", False), ("Acceptance:\n1. tests pass", True), ("Acceptance: all", True),
        ):
            with self.subTest(text=text):
                warnings = brief_lint.lint_brief(head + text, runner="codex", workspace=self.ws)["warnings"]
                self.assertEqual(any("threshold" in item for item in warnings), warned)

    @unittest.skipUnless(hasattr(time, "tzset"), "needs tzset")
    def test_health_uses_the_local_days_of_the_registry(self):
        self.addCleanup(time.tzset)
        with patch.dict(os.environ, TZ="UTC-9"):
            time.tzset()
            now = datetime(2026, 12, 20, 22, 30, tzinfo=timezone.utc)
            for unit in ("1", "2"):
                reject_tracker.record_rejection(
                    self.ws, target="t", unit=unit, reason="r", reject_type="scope", today="2026-12-21")
            health = session_audit.compute_health_window(
                self.ws, session_audit.DEFAULT_BACKLOG_REL, None, reject_tracker.load_registry(self.ws), now=now)
        self.assertEqual((health["targets_at_2_rejects"], health["level"]), (1, "RED"))


class HookTests(Workspace):
    def setUp(self):
        super().setUp()
        env = patch.dict(os.environ, ORCHESTRATION_ENFORCE_LANE_GATE="1")
        env.start()
        self.addCleanup(env.stop)
        for name in ("ORCHESTRATION_ALLOW_PUSH", "ORCHESTRATION_ALLOW_HOOK_EDIT"):
            os.environ.pop(name, None)

    def _shell(self, command, cwd=None):
        return orchestration_hook.evaluate_pre_tool_use(
            {"cwd": str(cwd or self.ws), "tool_name": "Bash", "tool_input": {"command": command}})[0]

    def _agent(self, prompt, cwd=None):
        return orchestration_hook.evaluate_pre_tool_use(
            {"cwd": str(cwd or self.ws), "tool_name": "Agent", "tool_input": {"prompt": prompt}})[0]

    def test_a_referenced_brief_is_checked_from_any_directory(self):
        reject_tracker.set_lock_status(self.ws, target="billing", status="LOCKED")
        (self.ws / ".git").mkdir()
        (self.ws / "src").mkdir()
        for name in ("brief.md", "brief-ölçüm.md"):
            (self.ws / name).write_text("Target: billing\n" + CONTRACT, encoding="utf-8")
            for end in ("", ".", "...", "!", ", then stop"):
                self.assertEqual(self._agent(f"LANE: 20%\nFollow {name}{end}"), "deny", name + end)
        self.assertEqual(self._agent(f"LANE: 20%\nUse {self.ws / 'brief.md'}", self.ws / "src"), "deny")
        (self.ws / "brief.md").write_bytes("Target: x\nRésumé\n".encode("cp1252"))
        self.assertEqual(self._agent("LANE: 20%\nUse brief.md"), "deny")

    def test_the_brief_is_read_from_the_workers_directory(self):
        reject_tracker.set_lock_status(self.ws, target="billing", status="LOCKED")
        (self.ws / "src").mkdir()
        (self.ws / "src/brief.md").write_text("Target: billing\n" + CONTRACT, encoding="utf-8")
        (self.ws / "brief.md").write_text("Target: open\n" + CONTRACT, encoding="utf-8")
        text = "'LANE: 20%\nRead brief.md'"
        for command, expected in (
            (f"codex exec {text}", "allow"), (f"cd src && codex exec {text}", "deny"),
            (f"cd src\ncodex exec {text}", "deny"), (f"cd src; codex exec {text}", "deny"),
            (f"codex -C src exec {text}", "deny"), (f"codex exec --cd=src {text}", "deny"),
            (f"python3 scripts/codex_pool.py run -- exec -C src {text}", "deny"),
            (f"cd src && cd .. && codex exec {text}", "allow"),
        ):
            with self.subTest(command=command):
                self.assertEqual(self._shell(command), expected)

    def test_shell_details_do_not_hide_protected_paths(self):
        for name in (".claude", "secrets", "config"):
            (self.ws / name).mkdir()
        for command, expected in (
            ("grep -etoken .env", "deny"), ("grep -rnetoken .env", "deny"), ("rg -n -eTODO .env.local", "deny"),
            ("grep --file=patterns.txt .env", "deny"), ("bash -c -- 'cat .env'", "deny"),
            ("sed -i --file=edit.sed .claude/settings.json", "deny"),
            ("bash -c 'cat ./.claude/settings.json'", "allow"), ("sh -c 'cat /repo/.codex/hooks.json'", "allow"),
            ("bash -c 'rm ./.claude/settings.json'", "deny"), ("grep -e.env README.md", "allow"), ("grep -A3 x README.md", "allow"), ("grep -f.env README.md", "deny"),
            ("cp config/settings.json .claude/", "deny"), ("cp config/settings.json .claude", "deny"),
            ("cp -t .claude config/settings.json", "deny"), ("mv config/settings.json .claude/", "deny"),
            ("cp config/notes.md .claude/", "allow"), ("cp .claude/settings.json config/", "allow"),
            ("git -C .claude rm settings.json", "deny"), ("git -C config rm settings.json", "allow"),
            ("find . -name .env", "allow"), ("find . -name .env -exec cat {} +", "deny"),
            ("find . -name .env | xargs cat", "deny"), ("rm -rf .claude", "deny"), ("rm -rf config", "ask"),
            ("bash -o pipefail -c 'git push origin main'", "ask"), ("bash -euo pipefail -c 'cat .env'", "deny"),
            ("bash -o pipefail -c 'ls'", "allow"),
        ):
            with self.subTest(command=command):
                self.assertEqual(self._shell(command), expected)
        for folder, command, expected in (
            (".claude", "rm settings.json", "deny"), (".claude", "cat settings.json", "allow"),
            ("secrets", "cat token.txt", "deny"), ("config", "cat token.txt", "allow"),
            ("secrets", "cat ../config/x", "allow"),
        ):
            with self.subTest(folder=folder, command=command):
                self.assertEqual(self._shell(command, self.ws / folder), expected)

    def test_lane_needs_a_number(self):
        for quota, expected in (("unknown", "deny"), ("?%", "deny"), ("20%", "allow"), ("%20", "allow")):
            self.assertEqual(self._agent(f"LANE: codex {quota}\nReview"), expected, quota)

    def test_pool_launches_are_found_by_subcommand(self):
        script = "python3 -I -B scripts/codex_pool.py"
        for command, expected in (
            (f"{script} --workspace . --bin codex run -- exec x", "deny"),
            (f"{script} --workspace=. run -- exec x --help", "deny"),
            ("python.exe scripts/codex_pool.py run -- exec x", "deny"),
            ("python3.12 scripts/codex_pool.py run -- exec x", "deny"),
            ("codex.exe exec x", "deny"), ("agy.exe -p x", "deny"),
            (f"{script} run --help", "allow"), (f"{script} probe --home run", "allow"),
        ):
            with self.subTest(command=command):
                self.assertEqual(self._shell(command), expected)

    def test_program_spellings_do_not_change_the_verdict(self):
        for command, expected in (
            ("GIT push origin main", "ask"), ("git.exe push origin main", "ask"),
            ("bash.exe -c 'git push origin main'", "ask"), ("bash.exe -c 'cat .env'", "deny"),
            ("cat data/tmp/../pii/users.csv", "deny"), ("cat data/tmp/users.csv", "allow"),
            ("grep --regexp=.env README.md", "allow"), ("grep --regexp=x .env", "deny"),
            ("bash -c 'cat .claude/settings.json'", "allow"),
            ("bash -c 'echo x > .claude/settings.json'", "deny"),
            ("bash -c 'f=.claude/settings.json; echo x > $f'", "deny"),
            ("bash -c 'rm .claude/settings.json'", "deny"),
        ):
            with self.subTest(command=command):
                self.assertEqual(self._shell(command), expected)

    @unittest.skipUnless(POSIX, "needs symlinks")
    def test_a_symlinked_orchestration_folder_is_not_read(self):
        outside = self.ws / "outside"
        self.orch.rename(outside)
        (outside / "orchestration-checkpoint.md").write_text(
            "- **AUTONOMOUS ACTIVE** · push `branch-only`\n", encoding="utf-8")
        self.orch.symlink_to(outside)
        self.assertIsNone(orchestration_hook.build_session_summary(self.ws))
        self.assertEqual(
            self._shell("ORCHESTRATION_ALLOW_PUSH=1 git push -u origin autonomous/20261222-0700"), "ask")


class RecordsTests(Workspace):
    def _git(self, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                              cwd=self.ws, check=True, capture_output=True).stdout

    def _repo(self):
        self._git("init", "-q")
        profile = self.ws / session_audit.PROFILE_REL
        profile.write_text("| Task backlog | `README.md` |\n", encoding="utf-8")
        (self.ws / "README.md").write_text("a\n", encoding="utf-8")
        self._git("add", str(profile), "README.md")
        self._git("commit", "-qm", "base")
        session_audit.write_session_stamp(self.ws, datetime.now(timezone.utc))
        for text in ("b\n", "c\n"):
            (self.ws / "README.md").write_text(text, encoding="utf-8")
            self._git("add", "README.md")
            if text == "b\n":
                self._git("commit", "-qm", "records")
        return profile

    def test_the_staged_profile_decides(self):
        profile = self._repo()
        self.assertEqual(records_commit_guard.check_records_commit(self.ws, env={})[0], 1)
        profile.write_text("| Task backlog | `TODO.md` |\n", encoding="utf-8")
        self.assertEqual(records_commit_guard.check_records_commit(self.ws, env={})[0], 1)

    def test_a_plain_backlog_path_wins_over_a_remark(self):
        for cell, expected in (
            ("docs/TODO.md (see `§0`)", "docs/TODO.md"), ("docs/TODO.md (was `docs/old.md`)", "docs/TODO.md"),
            ("`docs/my todo.md`", "docs/my todo.md"), ("*(optional, e.g. `docs/a.md`)*", "docs/a.md"),
        ):
            backlog, _ = session_audit.discover_configured_docs(self.ws, profile_text=f"| Task backlog | {cell} |\n")
            self.assertEqual(backlog.as_posix(), expected)

    def test_memory_audit_files_are_local(self):
        self.assertTrue(session_audit._is_tracked_local_or_secret(".orchestration/memory-audit/state/p.json"))
        for suffix in orchestration_hook.ALLOWED_ENV_SUFFIXES:
            self.assertFalse(session_audit._is_tracked_local_or_secret(".env" + suffix))

    def test_an_aborted_reason_leaves_the_ledger_as_it_was(self):
        self._repo()
        ledger = self.ws / records_commit_guard.LEDGER_REL
        for data in (b"work\n", b"work", b"", None):
            with self.subTest(data=data):
                if data is None:
                    ledger.unlink()
                    self._git("rm", "-q", "--cached", str(ledger))
                else:
                    ledger.write_bytes(data)
                    self._git("add", str(ledger))
                before = records_commit_guard._staged_ledger(self.ws)
                allowed = records_commit_guard.check_records_commit(self.ws, env={"RECORDS_COMMIT_REASON": "x"})
                self.assertEqual(allowed[0], 0)
                records_commit_guard.check_records_commit(self.ws, env={})
                self.assertEqual(ledger.read_bytes() if ledger.exists() else None, data)
                self.assertEqual(records_commit_guard._staged_ledger(self.ws), before)

    def test_backlog_and_archive_names_need_no_special_form(self):
        profile = self.ws / session_audit.PROFILE_REL
        for value in ("`docs/TODO.md`", "docs/TODO.md", "**docs/TODO.md**", "[list](docs/TODO.md)"):
            profile.write_text(f"| Task backlog | {value} |\n", encoding="utf-8")
            self.assertEqual(session_audit.discover_configured_docs(self.ws)[0].as_posix(), "docs/TODO.md", value)
        (self.orch / "archive").mkdir()
        for name in ("closed.md", "ölçüm.md", "closed-items-ş.md", "closed items.md"):
            link = f".orchestration/archive/{name}"
            (self.ws / session_audit.CHECKPOINT_REL).write_text(f"See `{link}`.", encoding="utf-8")
            for exists in (False, True):
                if exists:
                    (self.ws / link).write_text("x", encoding="utf-8")
                over = session_audit.check_context_budget(self.ws, session_audit.DEFAULT_BACKLOG_REL, None)["over"]
                self.assertEqual(any("missing archive target" in item for item in over), not exists, name)

    def test_pruning_stops_when_the_state_changed_meanwhile(self):
        path = self.ws / resolve_lanes.WORKSPACE_STATE
        (self.ws / resolve_lanes.WORKSPACE_PROFILE).write_text(
            profile_text(authorized_lane(MODEL, "high", "codex")), encoding="utf-8")
        path.write_text(json.dumps({"codex": fresh_state(iso())}), encoding="utf-8")
        resolve_lanes.resolve_from_paths(workspace=self.ws, now=NOW, unit_size="m", unit="first")
        newer = json.dumps({"codex": fresh_state(iso(30))}).encode()
        original = session_audit._write_pending_backup

        def backup(*args):
            path.write_bytes(newer)
            return original(*args)

        with patch.object(session_audit, "_write_pending_backup", backup):
            report = session_audit.inspect_or_prune_pending(
                self.ws, prune=True, now=NOW + timedelta(hours=1), max_age_hours=0.01)
        self.assertEqual((report["pruned"], report["backup"]), (0, None))
        self.assertIn("changed during pruning", report["error"])
        self.assertEqual(path.read_bytes(), newer)


class SmallToolTests(Workspace):
    def test_an_old_claim_path_never_names_a_new_claim(self):
        names = [manager_lock._write_claim_file(self.ws, "sol", NOW, "t") for _ in range(2)]
        (self.ws / manager_lock.CLAIMS_DIR / names[0]).unlink()
        self.assertNotIn(manager_lock._write_claim_file(self.ws, "sol", NOW, "t"), names)

    def test_parallel_update_checks_make_one_request(self):
        started, finish = Event(), Event()

        def slow():
            started.set()
            finish.wait(10)
            raise OSError("offline")

        def check(fetch, **options):
            return check_updates.check_for_updates(
                self.ws, installed_version="1.0.0", interval_hours=24, fetcher=fetch, **options)

        with patch.dict(os.environ, ORCHESTRATION_NO_UPDATE_CHECK="0"), ThreadPoolExecutor() as executor:
            first = executor.submit(check, slow)
            self.assertTrue(started.wait(5))
            try:
                self.assertFalse(check(lambda: ("2.0.0", "u"))["checked_network"])
                self.assertEqual(check(lambda: ("2.0.0", "u"), force=True)["status"], "checked")
            finally:
                finish.set()
            self.assertEqual(first.result()["status"], "offline")
            self.assertEqual(check(slow, cached_only=True)["latest_version"], "2.0.0")

    def test_a_slow_check_does_not_replace_a_newer_result(self):
        def check(when, fetch):
            return check_updates.check_for_updates(
                self.ws, installed_version="1.0.0", interval_hours=24, now=when, force=True, fetcher=fetch)

        def slow():
            check(NOW + timedelta(milliseconds=200), lambda: ("2.2.0", "u"))
            return "2.1.0", "u"

        with patch.dict(os.environ, ORCHESTRATION_NO_UPDATE_CHECK="0"):
            check(NOW, slow)
            cached = check_updates.check_for_updates(self.ws, now=NOW, cached_only=True)
        self.assertEqual(cached["latest_version"], "2.2.0")

    def test_an_empty_id_field_is_a_field(self):
        records = [{"": "a", "id": "b"}, {"": "b", "id": "a"}]
        self.assertEqual(json_query.query_value(records, id_field="", id_val="a"), records[:1])
        self.assertEqual(json_query.query_value(records, id_val="a"), records[1:])

    def _scan(self, *options):
        args = extract_transcripts.build_parser().parse_args(
            ["--projects-dir", str(self.ws), "--out-dir", str(self.ws / "out"), "--project=p", *options])
        return Path(extract_transcripts.extract_project(args)["summary_path"])

    @staticmethod
    def _row(number, uid=False):
        return json.dumps({"type": "user", "timestamp": "2026-12-20T12:00:00Z",
                           "message": {"content": f"Message {number}"}, **({"uuid": str(number)} if uid else {})}) + "\n"

    def test_reviewed_messages_without_ids_stay_reviewed(self):
        (self.ws / "p").mkdir()
        log = self.ws / "p/s.jsonl"
        log.write_text(self._row(1), encoding="utf-8")
        extract_transcripts.close_run(self._scan("--since", "2026-12-19"))
        with log.open("a", encoding="utf-8") as handle:
            handle.write(self._row(2))
        extract_transcripts.close_run(self._scan("--since", "2026-12-19"))
        summary = self._scan()
        self.assertNotIn("USER:", summary.read_text(encoding="utf-8"))
        extract_transcripts.close_run(summary)
        with log.open("a", encoding="utf-8") as handle:
            handle.write(self._row(2))  # The same text in the same second is still a new message.
        self.assertEqual(self._scan().read_text(encoding="utf-8").count("USER: Message 2"), 1)

    def test_a_file_truncated_in_place_gets_its_new_position(self):
        older = {"mtime": 5, "ino": 7, "offset": 792, "scanned_at": 10}
        newer = {"mtime": 5, "ino": 7, "offset": 105, "scanned_at": 11}
        for previous, pending in ((older, newer), (newer, older)):
            merged = extract_transcripts.merge_cursor_files({"s": previous}, {"s": pending})
            self.assertEqual(merged["s"]["offset"], 105)

    def test_a_late_close_keeps_the_newer_scan_of_a_replaced_file(self):
        old = {"offset": 90, "ino": 1, "mtime": 5, "scanned_at": 10}
        new = {"offset": 10, "ino": 2, "mtime": 4, "scanned_at": 20}
        merge = extract_transcripts.merge_cursor_files
        self.assertEqual(merge({"a": old}, {"a": new}), {"a": new})
        self.assertEqual(merge({"a": new}, {"a": old}), {"a": new})


@unittest.skipUnless(POSIX and shutil.which("sh"), "needs a POSIX shell")
class InstallerTests(Workspace):
    def _install(self, dest, *options):
        return subprocess.run(["sh", str(REPO / "install.sh"), "--dir", str(dest), "--source", str(REPO),
                               "--skills", "uos-memory", *options], capture_output=True, text=True)

    def test_a_symlinked_skill_can_be_rolled_back(self):
        dest = self.ws / "skills"
        dest.mkdir()
        (self.ws / "local").mkdir()
        (self.ws / "local/SKILL.md").write_text("mine", encoding="utf-8")
        (dest / "uos-memory").symlink_to("../local")
        self.assertEqual(self._install(dest).returncode, 0)
        result = self._install(dest, "--rollback", "uos-memory")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((dest / "uos-memory").is_symlink())
        self.assertEqual((dest / "uos-memory/SKILL.md").read_text(encoding="utf-8"), "mine")

    def test_an_empty_option_value_is_refused(self):
        for option in ("--client", "--preset", "--skills", "--dir", "--source"):
            result = subprocess.run(["sh", str(REPO / "install.sh"), "--dry-run", option, ""],
                                    cwd=self.ws, capture_output=True, text=True)
            self.assertEqual(result.returncode, 1, option)
            self.assertIn(f"{option} requires a value", result.stderr)

    def test_letter_case_of_the_path_does_not_hide_a_backup(self):
        dest = self.ws / "skills"
        (dest / "uos-memory").mkdir(parents=True)
        (dest / "uos-memory/SKILL.md").write_text("mine", encoding="utf-8")
        if not (self.ws / "Skills").exists():
            self.skipTest("needs a case-insensitive filesystem")
        self.assertEqual(self._install(dest).returncode, 0)
        result = self._install(self.ws / "Skills", "--rollback", "uos-memory")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((dest / "uos-memory/SKILL.md").read_text(encoding="utf-8"), "mine")

    def test_newlines_and_an_empty_rollback_name_are_refused(self):
        (self.ws / "x").mkdir()
        (self.ws / "x\n").mkdir()
        (self.ws / "link").symlink_to("x\n")
        for dest in ("x\n", "link", "link/new"):
            self.assertEqual(self._install(self.ws / dest).returncode, 1, repr(dest))
        self.assertEqual(list((self.ws / "x").iterdir()), [])
        self.assertEqual(self._install(self.ws / "x", "--rollback", "").returncode, 1)

    def test_an_interrupted_lock_is_released_and_clock_changes_keep_the_order(self):
        from test_install_transactions import InstallerTransactionTests
        case = InstallerTransactionTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.inject("mkdir", '[ "${2##*/}" = .lock ]',
                    shlex.quote(shutil.which("mkdir")) + ' "$@" || exit 1\nkill -TERM "$PPID"\nexit 0')
        self.assertEqual(case.update(case.alpha, injected=True).returncode, 143)
        (case.bin / "mkdir").unlink()
        for number, stamp in enumerate(("131100", "131100", "131000")):
            case.inject("date", "true", f"echo 20261220T{stamp}Z\nexit 0")
            (case.source / "skills/first/SKILL.md").write_text(f"v{number}", encoding="utf-8")
            result = case.update(case.alpha, injected=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(case.run_installer(case.alpha, "--rollback", "first").returncode, 0)
        self.assertEqual(case.marker(case.alpha, "first"), "v1")


class NeonRoundThreeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name).resolve()
        for folder in (".orchestration", ".claude", "secrets", "sub"):
            (self.ws / folder).mkdir()

    def _decide(self, command, cwd="", tool="Bash"):
        args = {"command": command} if tool == "Bash" else command
        with patch.dict(os.environ):
            os.environ.pop("ORCHESTRATION_ALLOW_HOOK_EDIT", None)
            return orchestration_hook.evaluate_pre_tool_use(
                {"cwd": str(self.ws / cwd), "tool_name": tool, "tool_input": args})[0]

    def test_a_directory_change_stays_in_its_own_shell(self):
        remove = "rm settings.json"
        for inner in ("(cd .. && ls)", "bash -c 'cd ..'", "x=$(cd ..; pwd)", "x=`cd ..`", "cd .. | cat", "((cd ..))"):
            self.assertEqual(self._decide(f"cd .claude; {inner}; {remove}"), "deny", inner)
        for command in (f"cd sub; cd ../.claude; cd ..; cd -; {remove}", f"pushd .claude; {remove}",
                        f"cd .claude; pushd ..; popd; {remove}", f"(cd .claude; {remove})", f"env -C .claude {remove}",
                        f"sudo --chdir=.claude {remove}", f"cd .claude; {{ cd ../sub; cd -; }}; {remove}"):
            self.assertEqual(self._decide(command), "deny", command)
        for command in (f"(cd .claude); {remove}", f"cd .claude; eval 'cd ..'; {remove}", f"pushd .claude; popd; {remove}"):
            self.assertEqual(self._decide(command), "allow", command)
        self.assertEqual(self._decide("(cd .. && ls) && cat token.txt", "secrets"), "deny")
        self.assertEqual(orchestration_hook._worker_directories("(cd sub && true) && codex exec hi"), [""])
        self.assertEqual(orchestration_hook._worker_directories("cd $X; cd sub; codex exec hi"), [None])

    def test_combined_short_options_are_read_like_separate_ones(self):
        for command in ("grep -nf .env README.md", "rg -nf .env x", "sed -nf .env x", "jq -rf .env x", "jq -e . .env",
                        "rg -g .env token", "grep -r --include .env token", "grep -ne token .env"):
            self.assertEqual(self._decide(command), "deny", command)
        for command in ("grep -ne .env README.md", "grep -nm 1 .env README.md", "grep -nf patterns.txt README.md",
                        "rg -g '!.env' token"):
            self.assertEqual(self._decide(command), "allow", command)
        for flags in ("-Ei", "-Ei ''", "-ri.bak", "-ni", "-I ''", "--in-place=.bak"):
            self.assertEqual(self._decide(f"sed {flags} s/a/b/ .claude/settings.json"), "deny", flags)
        self.assertEqual(self._decide("sed -nE s/a/b/p .claude/settings.json"), "allow")

    def test_a_search_without_a_path_covers_the_current_directory(self):
        for command in ("rg token", "grep -rn token", "ls -la"):
            self.assertEqual(self._decide(command, "secrets"), "deny", command)
            self.assertEqual(self._decide(command, "sub"), "allow", command)
            self.assertEqual(self._decide(f"cd secrets && {command}"), "deny", command)
        self.assertEqual(self._decide({"pattern": "token"}, "secrets", "Grep"), "deny")
        self.assertEqual(self._decide({"pattern": "token"}, "sub", "Grep"), "allow")

    def test_a_read_only_target_can_end_with_a_full_stop(self):
        for value in ("none.", "None", "`none`.", "yok."):
            self.assertIn(reject_tracker.plain_target(value).lower(), ("none", "yok"), value)

    def test_the_audit_sees_seat_outages_and_shared_thresholds(self):
        from test_codex_pool import CodexPoolTests, WORKER_ARGS
        from test_resolve_lanes import authorized_lane, profile_text
        case = CodexPoolTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        now = datetime.now(timezone.utc)
        entry = {"status": "up", "five_hour_pct": 10, "weekly_pct": 10, "observed_at": now.isoformat()}
        down = {**entry, "status": "down", "down_until": (now + timedelta(hours=1)).isoformat()}
        (case.ws / ".orchestration/project-profile.md").write_text(profile_text(
            {**authorized_lane("gpt-6.2-sol", "high", "codex"), "runner": "codex_pool.py run"}), encoding="utf-8")
        for threshold, state, accepted in (
            (90, {"codex": entry, "codex-work": entry}, True),
            (90, {"codex": entry}, True),
            (90, {"codex": entry, "codex-work": down}, False),
            (50, {"codex": {**entry, "five_hour_pct": 60}}, False),
        ):
            with self.subTest(threshold=threshold, state=state), \
                    patch.dict(os.environ, {"CODEX_POOL_READ_QUOTA": str(case.fake_rq)}):
                case._setup_pool([{"name": "work", "quota": (10, 10)}], thresholds={"five_hour": threshold, "weekly": 90})
                case.state_file.write_text(json.dumps(state), encoding="utf-8")
                lanes = session_audit.check_lanes(case.ws, now, state)
                self.assertEqual(lanes["error"] is None, accepted, lanes)
                self.assertEqual(case._run("run", "--", *WORKER_ARGS).returncode == 0, accepted)


class RoundHelpers(unittest.TestCase):
    CONTRACT = "\nSTATUS: a\nRESULT: b\nEVIDENCE: c\nNOT DONE: d\n"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name).resolve()
        for folder in (".orchestration", ".claude", "secrets", "sub"):
            (self.ws / folder).mkdir()

    def _decide(self, command, cwd="", gate=False):
        with patch.dict(os.environ):
            os.environ.pop("ORCHESTRATION_ALLOW_HOOK_EDIT", None)
            os.environ["ORCHESTRATION_ENFORCE_LANE_GATE"] = "1" if gate else "0"
            return orchestration_hook.evaluate_pre_tool_use(
                {"cwd": str(self.ws / cwd), "tool_name": "Bash", "tool_input": {"command": command}})[0]

    def _router_case(self):
        from test_router3 import ResolverPhaseThreeTests
        case = ResolverPhaseThreeTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        return case


class RoundFourTests(RoundHelpers):
    def test_background_jobs_and_pipelines_keep_the_shells_directory(self):
        for inner in ("cd .. && true & wait", "{ cd ..; true; } & wait", "true | cd ..", "{ cd ..; true; } | cat",
                      "true |\n cd ..", "if true; then cd ..; fi | cat"):
            self.assertEqual(self._decide(f"cd .claude; {inner}; rm settings.json"), "deny", inner)
        for inner in ("cd .. && true", "{ cd ..; }", "if true; then cd ..; fi", "true | true; cd .."):
            self.assertEqual(self._decide(f"cd .claude; {inner}; rm settings.json"), "allow", inner)
        for command in ("env -C .claude bash -c 'rm settings.json'", "sudo --chdir=secrets sh -c 'cat token.txt'",
                        "env -S '-C .claude rm settings.json'", "git -C sub -C ../.claude rm settings.json"):
            self.assertEqual(self._decide(command), "deny", command)

    def test_briefs_are_read_where_the_shell_or_the_worker_opens_them(self):
        reject_tracker.set_lock_status(self.ws, target="billing", status="LOCKED")
        (self.ws / "sub/brief.md").write_text("Target: billing" + self.CONTRACT, encoding="utf-8")
        (self.ws / "brief.md").write_text("Target: none" + self.CONTRACT, encoding="utf-8")
        lane = "LANE: codex 5h 20%"
        for command, verdict in (
            (f"cd sub; codex exec -C .. '{lane}' < brief.md", "deny"),
            (f"codex exec -C sub '{lane}' < brief.md", "allow"),
            (f"cat brief.md | codex exec -C sub '{lane}'", "allow"),
            (f'cd sub; codex exec -C .. "{lane} $(cat brief.md)"', "deny"),
            (f"echo '{lane} Read brief.md' | codex exec -C sub -", "deny"),
            (f"codex exec -C sub - <<EOF\n{lane}\nRead brief.md\nEOF", "deny"),
            (f"codex exec '{lane} Read sub/brief.md then run tests'", "deny"),
            (f"codex exec '{lane} Read brief.md then run tests'", "allow"),
            (f"agy --brief sub/brief.md -p '{lane}'", "deny"),
        ):
            self.assertEqual(self._decide(command, gate=True), verdict, command)
        (self.ws / "brief-link.md").symlink_to("brief.md")
        self.assertEqual(self._decide(f"codex exec '{lane} Read brief-link.md'", gate=True), "deny")
        for prefix in ("- ### ", "- > ", "> 1. [ ] "):
            errors = brief_lint.structural_errors(prefix + "Target: billing" + self.CONTRACT, workspace=self.ws)
            self.assertTrue(errors, prefix)
        started = time.monotonic()
        reject_tracker.extract_field_values(["- " * 5000 + "x", "-" + " " * 5000 + "x"], ("Target",))
        self.assertLess(time.monotonic() - started, 2)

    def test_searches_without_a_path_and_bsd_sed(self):
        for command in ("grep -rf /tmp/patterns.txt", "rg -f /tmp/patterns.txt", "find -newer /tmp/stamp", "tree -L 2",
                        "rg --type py token"):
            self.assertEqual(self._decide(command, "secrets"), "deny", command)
            self.assertEqual(self._decide(command, "sub"), "allow", command)
        for command in ("sed -i '' 's/secrets/x/' README.md", "sed -Ei .bak 's/a/.env/' README.md"):
            self.assertEqual(self._decide(command), "allow", command)
        self.assertEqual(self._decide("sed -i '' 's/a/b/' .env"), "deny")
        with tempfile.TemporaryDirectory() as tmp:
            for folder in (".git", "secrets"):
                (Path(tmp) / folder).mkdir()
            self.assertEqual(self._decide("cat token.txt", Path(tmp) / "secrets"), "deny")

    def test_an_option_in_place_of_an_installer_value_is_refused(self):
        for option in ("--ref", "--dir", "--source", "--skills", "--client", "--preset"):
            result = subprocess.run(["sh", str(REPO / "install.sh"), "--dry-run", option, "--dry-run"],
                                    cwd=self.ws, capture_output=True, text=True)
            self.assertEqual(result.returncode, 1, option)
            self.assertIn(f"{option} requires a value", result.stderr)

    def test_the_audit_uses_the_launchers_seat_list(self):
        from test_resolve_lanes import authorized_lane, profile_text
        case = pool_tests.CodexPoolTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        now = datetime.now(timezone.utc)
        state = {"codex": {"status": "up", "five_hour_pct": 20, "weekly_pct": 20, "observed_at": now.isoformat()}}
        (case.ws / ".orchestration/project-profile.md").write_text(profile_text(
            {**authorized_lane("gpt-6.2-sol", "high", "codex"), "runner": "codex_pool.py run"}), encoding="utf-8")
        case._setup_pool([{"name": "work", "quota": (20, 20)}])
        case.state_file.write_text(json.dumps(state), encoding="utf-8")
        config = json.loads(case.config_file.read_text(encoding="utf-8"))
        config["thresholds"]["five_hour"] = 15
        other = case.root / "other.json"
        other.write_text(json.dumps(config), encoding="utf-8")
        with patch.dict(os.environ):
            os.environ.pop("CODEX_POOL_CONFIG", None)
            os.environ["CODEX_POOL_READ_QUOTA"] = str(case.fake_rq)
            self.assertIsNone(session_audit.check_lanes(case.ws, now, state)["error"])
            os.environ["CODEX_POOL_CONFIG"] = str(other)
            self.assertIn("threshold", session_audit.check_lanes(case.ws, now, state)["error"])
            os.environ.pop("CODEX_POOL_CONFIG")
            case.config_file.unlink()
            self.assertIn("no seat list", session_audit.check_lanes(case.ws, now, state)["error"])

    def test_an_unstaged_profile_does_not_widen_the_record_files(self):
        subprocess.run(["git", "init", "-q", str(self.ws)], check=True, capture_output=True)
        profile = self.ws / ".orchestration/project-profile.md"
        profile.write_text("| Task backlog | docs/PLAN.md |\n", encoding="utf-8")
        self.assertNotIn("docs/PLAN.md", records_commit_guard.build_record_files(self.ws))
        subprocess.run(["git", "-C", str(self.ws), "add", str(profile)], check=True, capture_output=True)
        self.assertIn("docs/PLAN.md", records_commit_guard.build_record_files(self.ws))

    def test_a_link_names_the_backlog_by_its_destination(self):
        for cell, expected in (("[TODO.md](docs/TODO.md)", "docs/TODO.md"), ("[`A.md`](docs/B.md#now)", "docs/B.md"),
                               ("[x](docs/My%20List.md)", "docs/My List.md"), ("`TASKS.md`", "TASKS.md")):
            found = session_audit._paths_in_cell(cell)
            self.assertEqual(found, [expected], cell)

    def test_seat_choice_counts_reservations_and_needs_a_confirmed_account(self):
        seats = [{"tier": "business", "name": name, "five_hour_pct": pct, "weekly_pct": 5, "five_hour_reserved_pct": held}
                 for name, pct, held in (("a", 75, 13.3), ("b", 80, 0.0))]
        self.assertEqual([seat["name"] for seat in codex_pool.sort_candidates(seats)], ["b", "a"])
        # Quota that is lost within a day goes first, but never before a preferred tier.
        noon = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
        for hours, first in ((23, "a"), (25, "b"), (-1, "b")):
            seats[0]["weekly_resets_at"] = (noon + timedelta(hours=hours)).isoformat()
            self.assertEqual(codex_pool.sort_candidates(seats, noon)[0]["name"], first, hours)
        seats[0].update(tier="personal", weekly_resets_at="2026-12-20T13:00:00Z")
        self.assertEqual(codex_pool.sort_candidates(seats, noon)[0]["name"], "b")
        case = pool_tests.CodexPoolTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case._setup_pool([{"name": "work", "quota": (82, 10)}], thresholds={"five_hour": 85, "weekly": 90})
        self.assertEqual(case._run("select", "--json").returncode, 0)
        case._reserve_work_unit()
        self.assertIn("projected 5h at/above threshold", case._run("select", "--json").stdout)
        home = codex_pool.load_config(case.config_file)["homes"][0]
        case._edit_state(codex_work={"account": "test-a"})
        reasons, _, _ = codex_pool.evaluate_seat(case.ws, {"five_hour": 85, "weekly": 90}, home, {})
        self.assertIn("no reading that confirms its account", " ".join(reasons))

    def test_a_login_change_after_the_quota_read_stops_the_launch(self):
        case = pool_tests.CodexPoolTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case._setup_pool([{"name": "work", "quota": (10, 10)}])
        quota_file = case.root / "homes/work/quota.json"
        quota_file.write_text(json.dumps({**json.loads(quota_file.read_text(encoding="utf-8")), "account": "A"}), encoding="utf-8")
        config = codex_pool.load_config(case.config_file)
        for login, launched in (("A", True), ("B", False)):
            seat = {**config["homes"][0], "reasons": []}
            with patch.object(codex_pool, "_auth_json_account_id", return_value=login):
                code = codex_pool.run_with_candidates([seat], config["thresholds"], case.fake_bin, WORKER_ARGS, case.ws,
                                                      read_quota_override=str(case.fake_rq))
            self.assertEqual(code == 0, launched, seat["reasons"])

    def test_only_authorized_pools_make_a_candidate_ambiguous(self):
        row = {"model": "gpt-6.2-sol", "effort": "high", "deprioritized": False, "stale": False, "quota_unknown": False,
               "account": None, "family": "gpt", "cross_family": False, "score": 1, "pool_state": "up", "headroom": 1,
               "reasons": ["x"]}
        rows = [{**row, "pool": "codex"}, {**row, "pool": "other", "reasons": [resolve_lanes.NOT_AUTHORIZED]}]
        for lanes, flag in (({}, "excluded"), (None, "ambiguous")):
            report = resolve_lanes._evaluate_candidate("gpt-6.2-sol:high", None, [], rows, authorized_lanes=lanes)
            self.assertIn(flag, report["flags"])

    def test_a_late_manual_burn_keeps_the_newer_reading(self):
        from test_router3 import route
        case = self._router_case()
        route(case.workspace, "a")
        state = case.state()
        state["codex"].update({"five_hour_pct": 99, "weekly_pct": 12, "observed_at": iso(60), "source_time": iso(60)})
        case.put(state)
        burn = resolve_lanes.record_burn(case.path, unit="a", before_5h=10, after_5h=11, now=NOW + timedelta(seconds=30))
        self.assertEqual(case.state()["codex"]["five_hour_pct"], 99)
        self.assertTrue(any("newer stored" in warning for warning in burn["warnings"]), burn["warnings"])

    def test_a_started_peer_that_was_cancelled_keeps_the_sample_out_of_the_lane(self):
        from test_router3 import route
        for started in (True, False):
            with self.subTest(started=started):
                case = self._router_case()
                route(case.workspace, "a")
                route(case.workspace, "b", seconds=1)
                state = case.state()
                if started:
                    state["_pending"]["b"]["started_at"] = iso(2)
                case.put(state)
                resolve_lanes.cancel_unit(case.path, unit="b", now=NOW + timedelta(seconds=30))
                state = case.state()
                state["codex"].update({"five_hour_pct": 23, "weekly_pct": 14, "observed_at": iso(60), "source_time": iso(60)})
                case.put(state)
                burn = resolve_lanes.record_burn(case.path, unit="a", finished_at=iso(59), now=NOW + timedelta(seconds=61))
                self.assertEqual(burn["pool_only"], started)

    def test_records_of_another_provider_do_not_hide_the_codex_record(self):
        cache = self.ws / "snapshots.json"
        stamp = NOW.timestamp() - read_quota.SWIFT_REF_EPOCH
        records = [{"id": "default", "provider": provider, "snapshot": {
            "updatedAt": stamp - 60, "primary": {"usedPercent": pct, "windowMinutes": 300, "resetsAt": stamp + 3600}}}
            for provider, pct in (("codex", 25), ("claude", 40))]
        for order in (records, records[::-1]):
            cache.write_text(json.dumps({"version": 1, "records": order}), encoding="utf-8")
            reading = read_quota.read_codex(self.ws / "none", NOW, account="default", codexbar_cache=cache,
                                            codexbar_shared=True)
            self.assertEqual(reading["five_hour_pct"], 25)

    def test_transcripts_keep_markup_and_redact_every_long_number(self):
        def text(content):
            return extract_transcripts._message_text({"message": {"content": content}})
        self.assertEqual(text("<button>Save</button> must stay."), "<button>Save</button> must stay.")
        for noise in ("<task-notification>x", "<bash-stdout>x</bash-stdout>", "</system-reminder> x"):
            self.assertEqual(text(noise), "", noise)
        self.assertEqual(text("customer_123456"), "customer_[REDACTED]")

    def test_locks_updates_and_json_queries_at_their_edges(self):
        start = datetime(2026, 1, 1, 0, 0, 0, 900000, tzinfo=timezone.utc)
        manager_lock.claim_lock(self.ws, who="first", ttl_minutes=1, now=start)
        self.assertEqual(manager_lock.claim_lock(self.ws, who="second", now=start + timedelta(seconds=59.5))[0], 2)
        calls = []

        def check(version="2.0.0"):
            check_updates.check_for_updates(self.ws, installed_version=version, interval_hours=24,
                                            fetcher=lambda: (calls.append(1), ("99.0.0", "x"))[1])

        def slow_version(**_):
            check()
            return "2.0.0"

        with patch.dict(os.environ, {"ORCHESTRATION_NO_UPDATE_CHECK": "0"}), \
                patch.object(check_updates, "read_installed_version", slow_version):
            check(None)
        self.assertEqual(len(calls), 1)
        path = self.ws / "data.json"
        path.write_text('{"a": 1, "a": 2, "b": 3}', encoding="utf-8")
        data = json_query.load_json_file(path)
        self.assertEqual(json_query.resolve_pointer(data, "/b"), 3)
        with self.assertRaisesRegex(json_query.QueryError, "more than one"):
            json_query.resolve_pointer(data, "/a")


class RoundFiveTests(RoundHelpers):
    def _quota(self, seconds, **values):
        return read_quota.read_manual("codex", now=NOW + timedelta(seconds=seconds), **values)

    def test_a_redirection_is_opened_before_env_changes_the_directory(self):
        reject_tracker.set_lock_status(self.ws, target="billing", status="LOCKED")
        (self.ws / "brief.md").write_text("Target: billing" + self.CONTRACT, encoding="utf-8")
        (self.ws / "sub/brief.md").write_text("Target: none" + self.CONTRACT, encoding="utf-8")
        lane = "LANE: codex 5h 20%"
        self.assertEqual(self._decide(f"env -C sub codex exec '{lane}' < brief.md", gate=True), "deny")
        self.assertEqual(self._decide(f"env -C sub codex exec '{lane} Read brief.md'", gate=True), "allow")
        self.assertEqual(self._decide("env -C sub cat < token.txt", "secrets"), "deny")
        self.assertEqual(self._decide("env -C secrets cat < README.md"), "allow")

    def test_a_byte_order_mark_does_not_hide_the_first_line(self):
        reject_tracker.set_lock_status(self.ws, target="billing", status="LOCKED")
        text = "\ufeffTarget: billing" + self.CONTRACT
        self.assertTrue(brief_lint.structural_errors(text, workspace=self.ws))
        (self.ws / "brief.md").write_text(text, encoding="utf-8")
        self.assertEqual(self._decide("codex exec 'LANE: codex 5h 20% Read brief.md'", gate=True), "deny")
        (self.ws / "open.json").write_text('\ufeff{"a": 1}', encoding="utf-8")
        self.assertEqual(json_query.load_json_file(self.ws / "open.json"), {"a": 1})

    def test_an_approval_of_an_earlier_cycle_does_not_count(self):
        def park(day):
            for unit in ("1", "2"):
                reject_tracker.record_rejection(
                    self.ws, target="task", unit=day + unit, reject_type="scope", reason="r", today=day)
        park("2026-12-19")
        reject_tracker.approve_target(self.ws, target="task", approval_date="2026-12-19")
        reject_tracker.reopen_target(self.ws, target="task", approval_date="2026-12-19")
        park("2026-12-20")
        with self.assertRaisesRegex(ValueError, "before the latest"):
            reject_tracker.approve_target(self.ws, target="task", approval_date="2026-12-19")
        entry = {**reject_tracker.load_registry(self.ws)["task"], "operator_approval": "2026-12-19"}
        self.assertTrue(reject_tracker.approval_missing(entry))
        self.assertFalse(reject_tracker.approval_missing({**entry, "operator_approval": "2026-12-20"}))
        self.assertFalse(reject_tracker.approval_missing(None))

    def test_the_audit_judges_a_seat_as_the_launcher_does(self):
        from test_resolve_lanes import authorized_lane, profile_text
        for mode in ("idle", "busy", "unmeasured", "held"):
            with self.subTest(mode=mode):
                case = pool_tests.CodexPoolTests()
                case.setUp()
                self.addCleanup(case.doCleanups)
                quota = None if mode == "unmeasured" else (77, 20)
                case._setup_pool([{"name": "work", "quota": quota, "pid": os.getpid() if mode == "busy" else None}],
                                 thresholds={"five_hour": 80, "weekly": 90})
                (case.ws / ".orchestration/project-profile.md").write_text(profile_text(
                    {**authorized_lane("gpt-6.2-sol", "high", "codex"), "runner": "codex_pool.py run"}), encoding="utf-8")
                now = datetime.now(timezone.utc)
                key = "codex" if mode == "unmeasured" else "codex-work"
                state = {key: {"status": "up", "five_hour_pct": 77, "weekly_pct": 20, "observed_at": now.isoformat()}}
                case.state_file.write_text(json.dumps(state), encoding="utf-8")

                def reserve(unit):
                    report = resolve_lanes.resolve_from_paths(
                        workspace=case.ws, account="codex-work", candidate="gpt-6.2-sol:high", unit_size="xs", unit=unit)
                    self.assertTrue(report["pending_unit"]["stored"])

                if mode == "held":
                    reserve("old")
                with patch.dict(os.environ, {"CODEX_POOL_READ_QUOTA": str(case.fake_rq)}):
                    error = session_audit.check_lanes(case.ws, now, state)["error"]
                unit = []
                if mode in ("idle", "held"):
                    reserve("new")
                    unit = ["--unit", "new"]
                launched = case._run("run", "--unit-size", "xs", *unit, "--", *WORKER_ARGS)
                self.assertEqual(error is None, mode == "idle", error)
                self.assertEqual(launched.returncode == 0, mode == "idle", launched.stderr)

    def test_pruning_learns_the_sample_that_waited_for_the_pruned_unit(self):
        from test_router3 import route
        learned = []
        for prune in (False, True):
            case = self._router_case()
            route(case.workspace, "worked")
            route(case.workspace, "abandoned")
            case.update(14, 12, seconds=60)
            resolve_lanes.record_burn(case.path, unit="worked", now=iso(60))
            later = NOW + timedelta(hours=48)
            if prune:
                session_audit.inspect_or_prune_pending(case.workspace, prune=True, now=later)
            else:
                resolve_lanes.cancel_unit(case.path, unit="abandoned", now=later)
            learned.append(case.state()["_calibration"]["pools"])
        self.assertEqual(learned[0], learned[1])

    def test_the_audit_leaves_the_clock_of_the_update_check_to_it(self):
        status = manager_lock.get_status

        def slow_status(*args, **kwargs):
            check_updates.check_for_updates(self.ws)
            return status(*args, **kwargs)

        with patch.dict(os.environ, {"ORCHESTRATION_NO_UPDATE_CHECK": "0"}), \
                patch.object(manager_lock, "get_status", slow_status), \
                patch.object(check_updates, "fetch_latest_release", return_value=("2.2.0", "x")) as fetch:
            session_audit.run_audit(self.ws)
        self.assertEqual(fetch.call_count, 1)

    def test_quoted_paths_with_spaces_and_sentences_are_told_apart(self):
        (self.ws / "docs").mkdir()
        (self.ws / "docs/brief.md").write_text("x", encoding="utf-8")
        for text, expected in (
            (f'Create "{self.ws}/new dir/some file.py"', [f"{self.ws}/new dir/some file.py"]),
            ('Create "docs/some file.py"', ["docs/some file.py"]),
            ('"Read docs/brief.md then run tests"', ["docs/brief.md"]),
            (f'"{self.ws}/docs/brief.md is the brief"', [f"{self.ws}/docs/brief.md".replace("\\", "/")]),
            ('"Read docs\\brief.md then run tests"', ["docs/brief.md"]),
            ('Create "docs\\some file.py"', ["docs\\some file.py"]),
        ):
            self.assertEqual(brief_lint.extract_brief_paths(text, self.ws), expected, text)

    def test_backlog_and_archive_links_follow_markdown(self):
        (self.ws / "docs").mkdir()
        (self.ws / "docs/My List.md").write_text("x", encoding="utf-8")
        (self.ws / ".orchestration/plan.md").write_text("x", encoding="utf-8")
        for link, expected in (("<docs/My List.md>", "docs/My List.md"), ("../docs/My%20List.md", "docs/My List.md"),
                               ("plan.md", ".orchestration/plan.md"), ("docs/My%20List.md", "docs/My List.md")):
            row = f"| Task backlog | [tasks]({link}) |\n"
            self.assertEqual(session_audit.discover_configured_docs(self.ws, profile_text=row)[0].as_posix(), expected)
        archive = self.ws / ".orchestration/archive"
        archive.mkdir()
        (archive / "Old Notes.md").write_text("x", encoding="utf-8")
        for link, missing in ((".orchestration/archive/Old%20Notes.md", 0), ("<.orchestration/archive/Old Notes.md>", 0),
                              (".orchestration/archive/Gone%20Notes.md", 1)):
            (self.ws / "TODO.md").write_text(f"[history]({link})\n", encoding="utf-8")
            over = session_audit.check_context_budget(self.ws, Path("TODO.md"), None)["over"]
            self.assertEqual(len(over), missing, over)

    def test_custom_elements_stay_and_duplicate_members_are_refused(self):
        for text in ("<user-card> has a bug", "<task-list> x", "<tool-tip> x", "<channel-list> x"):
            self.assertEqual(extract_transcripts._message_text({"message": {"content": text}}), text)
        path = self.ws / "data.json"
        path.write_text('[{"id":"work","id":"other","used":12,"used":98,"free":1}]', encoding="utf-8")
        for args, code in ((["--id", "other"], 2), (["--fields", "used"], 2), ([], 2), (["--fields", "free"], 0),
                           (["--count"], 0)):
            self.assertEqual(json_query.main([str(path), *args]), code, args)

    @unittest.skipIf(os.name == "nt", "install.sh needs a POSIX shell")
    def test_rollback_compares_folders_and_not_spellings(self):
        def install(*args):
            return subprocess.run(["sh", str(REPO / "install.sh"), *args], cwd=self.ws, capture_output=True, text=True)
        for original, alias in (("skills", "Skills"), ("\u00e9quipe", "\u00c9quipe")):
            root = self.ws / original
            (root / "uos-memory").mkdir(parents=True)
            (root / "uos-memory/SKILL.md").write_text("original", encoding="utf-8")
            same = (self.ws / alias).exists()
            done = install("--source", str(REPO), "--skills", "uos-memory", "--dir", str(root))
            self.assertEqual(done.returncode, 0, done.stderr)
            if not same:
                (self.ws / alias).mkdir()
            self.assertEqual(install("--rollback", "--dir", str(self.ws / alias)).returncode == 0, same, alias)

    def test_the_login_is_checked_after_the_wait_for_the_lock(self):
        case = pool_tests.CodexPoolTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case._setup_pool([{"name": "work", "quota": (10, 10)}])
        case._reserve_work_unit(10)
        quota_file = case.root / "homes/work/quota.json"
        quota_file.write_text(json.dumps({**json.loads(quota_file.read_text(encoding="utf-8")), "account": "A"}), encoding="utf-8")
        config = codex_pool.load_config(case.config_file)
        seat = {**config["homes"][0], "reasons": []}
        login = ["A"]
        evaluate = codex_pool.evaluate_seat

        def switch_during_evaluation(*args, **kwargs):
            login[0] = "B"
            return evaluate(*args, **kwargs)

        with patch.object(codex_pool, "_auth_json_account_id", lambda _: login[0]), \
                patch.object(codex_pool, "evaluate_seat", switch_during_evaluation):
            code = codex_pool.run_with_candidates([seat], config["thresholds"], case.fake_bin, WORKER_ARGS, case.ws,
                                                  unit="trial", read_quota_override=str(case.fake_rq))
        self.assertIsNone(code)
        self.assertIn("login changed", " ".join(seat["reasons"]))
        self.assertNotIn("started_at", json.loads(case.state_file.read_text(encoding="utf-8"))["_pending"]["trial"])

    def test_an_unknown_login_does_not_confirm_a_snapshot(self):
        cache = self.ws / "bar.json"
        cache.write_text(json.dumps({"snapshots": {"B": {
            "updatedAt": iso(0), "primaryWindow": {"usedPercent": 8}, "secondaryWindow": {"usedPercent": 7}}}}), encoding="utf-8")
        with self.assertRaisesRegex(read_quota.QuotaError, "--codex-account B"):
            read_quota.read_codex(self.ws, NOW, codexbar_cache=cache)
        self.assertEqual(read_quota.read_codex(self.ws, NOW, account="B", codexbar_cache=cache)["account"], "B")

    def test_lane_examples_in_lists_and_quotes_authorize_nothing(self):
        from test_resolve_lanes import authorized_lane, profile_text
        profile = profile_text(authorized_lane("gpt-6.2-sol", "high", "codex"))
        block = profile[profile.index("<!--"):]
        for indent in ("", "  ", "    ", "\t"):
            nested = "".join(indent + line for line in f"~~~~markdown\n{block}~~~~\n".splitlines(True))
            self.assertIsNone(resolve_lanes.parse_authorized_lanes("- Sample\n\n" + nested), repr(indent))
        self.assertIsNone(resolve_lanes.parse_authorized_lanes("- ~~~~markdown\n" + block + "~~~~\n"))
        self.assertTrue(resolve_lanes.parse_authorized_lanes("- ```sh\n  ls\n  ```\n\n" + profile))

    def test_quota_readings_keep_the_newest_evidence(self):
        state = read_quota.apply_reading({}, self._quota(0, five_hour=10, weekly=15, five_hour_resets=iso(60)))
        read_quota.apply_reading(state, self._quota(80, weekly=16, five_hour_resets=iso(18060)))
        self.assertEqual(state["codex"]["five_hour_resets_at"], "2026-12-20T12:01:00Z")
        reading = self._quota(0.1, five_hour=10, five_hour_resets=(NOW + timedelta(seconds=0.9)).isoformat())
        self.assertGreater(reading["five_hour_resets_at"], reading["observed_at"])
        state, source = {}, (NOW + timedelta(seconds=58)).isoformat()
        for seconds in (61, 59):
            read_quota.apply_reading(state, {**self._quota(seconds, five_hour=16), "source_time": source,
                                             "origin": "session_log"})
        self.assertTrue(state["codex"]["five_hour_observed_at"].startswith("2026-12-20T12:01:01"))

    def test_an_equal_time_manual_burn_keeps_the_higher_reading(self):
        for seconds, expected in ((31, 11), (30, 99), (29, 99)):
            case = self._router_case()
            case.put(read_quota.apply_reading({}, self._quota(30, five_hour=99, weekly=12)))
            burn = resolve_lanes.record_burn(case.path, provider="codex", model="gpt-6.2-sol", effort="high",
                                             unit_size="m", before_5h=10, after_5h=11, now=iso(seconds))
            state = case.state()
            self.assertEqual(state["codex"]["five_hour_pct"], expected, seconds)
            self.assertEqual("_calibration" in state, burn["calibration_updated"])

    def test_the_order_of_cancellations_does_not_change_what_a_lane_learns(self):
        from test_router3 import route
        for order in ("cb", "bc"):
            case = self._router_case()
            for index, unit in enumerate("abc"):
                route(case.workspace, unit, seconds=index)
            resolve_lanes.mark_unit_finished(case.path, unit="b", now=iso(10))
            for index, unit in enumerate(order):
                resolve_lanes.cancel_unit(case.path, unit=unit, unstarted=unit == "c", now=iso(11 + index))
            case.update(23, 14, seconds=60)
            self.assertTrue(resolve_lanes.record_burn(case.path, unit="a", finished_at=iso(59), now=iso(61))["pool_only"])

    def test_an_expired_reservation_does_not_hold_the_account(self):
        from test_router3 import route
        case = self._router_case()
        state = case.state()
        state["codex"]["account"] = "A"
        case.put(state)
        route(case.workspace, "old")
        for hours, blocked in ((47, True), (48, False)):
            stamp = (NOW + timedelta(hours=hours)).isoformat()
            reading = {**self._quota(hours * 3600, five_hour=1, weekly=1), "source": "codex", "account": "B",
                       "source_time": stamp}
            if blocked:
                with self.assertRaisesRegex(read_quota.QuotaError, "outstanding"):
                    read_quota.apply_reading(case.state(), reading)
            else:
                self.assertEqual(read_quota.apply_reading(case.state(), reading)["codex"]["account"], "B")

    def test_an_older_catalog_report_does_not_replace_a_newer_one(self):
        from test_updater import catalogs, refresh, sample_check, sample_price, sample_provider
        provider = sample_provider()
        catalogs.register(self.ws, provider)
        report = self.ws / "scan.json"
        for day in ("2026-11-22", "2026-11-21"):
            sources = [{"url": url, "status": "read", "seen": ["grok-4.1"]}
                       for url in provider["catalogs"] + provider["release_notes"]]
            release = {"model": "grok-4.1", "family": "other", "released": "2026-11-20", "url": sources[0]["url"]}
            report.write_text(json.dumps({"checked_on": day, "providers": [
                {"id": "xai", "anchors": [], "sources": sources, "releases": [release]}]}), encoding="utf-8")
            done = subprocess.run(
                [sys.executable, "-I", "-B", refresh.__file__, "--workspace", str(self.ws), "--catalog-report", str(report),
                 "--select", "grok-4.1", "--input", "-"],
                input=json.dumps({"benchmark_checks": [sample_check(check_date=day)], "prices": [sample_price()]}),
                capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
        _, _, audit = refresh.read_previous(self.ws / refresh.DESTINATION)
        self.assertEqual(audit["checked_on"], "2026-11-22")

    def test_a_malformed_read_time_is_reported(self):
        with self.assertRaisesRegex(ValueError, "read_at"):
            resolve_lanes.validate_pending_timestamps({"a": {"observations": {"five_hour": {"read_at": "broken"}}}})


class RoundSixTests(RoundHelpers):
    def _hook(self, command):
        payload = {"tool_name": "Bash", "tool_input": {"command": command}}
        with patch.dict(os.environ, {"ORCHESTRATION_ENFORCE_LANE_GATE": "1"}):
            return orchestration_hook.evaluate_pre_tool_use(payload, self.ws)[0]

    def test_code_blocks_end_with_their_list_item_or_quote(self):
        strip = markdown_blocks.strip_fenced_code_blocks
        for text in (
            "- ~~~sh\n  pytest\n  ~~~\n\nTarget: x", "1. ```\n   a\n   ```\nTarget: x", "> ```\n> a\nTarget: x",
            "> - ~~~\n>   a\n>   ~~~\nTarget: x", "- ~~~sh\n  never closed\nTarget: x", "~~~\na\n~~~\nTarget: x",
            "<!--\n```\n-->\nTarget: x", "text\n2. ~~~\nTarget: x", "- a\n  - ~~~\n    b\n    ~~~\nTarget: x",
            "-\t~~~\n\tb\n\t~~~\nTarget: x",
        ):
            self.assertIn("Target: x", strip(text), text)
        for text in ("~~~\nTarget: x\n~~~", "- ~~~\n  Target: x\n  ~~~", "- ~~~\n\n  Target: x", "```\n- a\nTarget: x\n```",
                     "> ~~~\n> Target: x", "~~~\n    ~~~\nTarget: x"):
            self.assertNotIn("Target: x", strip(text), text)

    def test_a_listed_example_does_not_hide_a_locked_target(self):
        reject_tracker.set_lock_status(self.ws, target="billing", status="LOCKED")
        body = "~~~sh\n  pytest\n  ~~~\n\nTarget: billing\n" + CONTRACT
        for prefix in ("", "- "):
            self.assertFalse(brief_lint.lint_brief(prefix + body, runner="codex", workspace=self.ws)["ok"], prefix)

    def test_a_shell_argument_names_a_brief_with_spaces(self):
        reject_tracker.set_lock_status(self.ws, target="billing", status="LOCKED")
        for name in ("brief-review.md", "brief review.md"):
            (self.ws / name).write_text("Target: billing\n", encoding="utf-8")
            for prompt in (name, f"Read {name} and do it", f"Read ({name})."):
                self.assertEqual(self._hook(f'echo "LANE: codex 10%" && codex exec "{prompt}"'), "deny", prompt)
        self.assertEqual(self._hook('echo "LANE: codex 10%" && codex exec "Read brief other.md"'), "allow")

    def test_help_does_not_start_a_worker(self):
        for command, decision in (
            ("codex exec --help", "allow"), ("codex exec -h", "allow"), ("codex exec -m gpt-6.2-sol --help", "allow"),
            ("codex exec --version", "allow"), ("agy chat --help", "allow"), ("codex exec -- --help", "deny"),
            ("codex exec -m --help work", "deny"), ("agy -p --help", "deny"), ("codex exec work", "deny"),
        ):
            self.assertEqual(self._hook(command), decision, command)

    def test_an_approval_must_follow_the_latest_rejection_in_time(self):
        for days in ((18, 20), (20, 18)):
            with self.subTest(days=days), TemporaryDirectory() as folder:
                for day in days:
                    reject_tracker.record_rejection(folder, target="api", unit=str(day), reject_type="scope",
                                                    reason="wrong scope", today=f"2026-12-{day}")
                with self.assertRaises(ValueError):
                    reject_tracker.approve_target(folder, target="api", approval_date="2026-12-19")
                reject_tracker.approve_target(folder, target="api", approval_date="2026-12-20")

    def test_links_resolve_from_their_document(self):
        folder = self.ws / ".orchestration"
        folder.mkdir(exist_ok=True)
        (folder / "plan.md").write_text("## 0 Current Focus\n", encoding="utf-8")
        (self.ws / "plan.md").write_text("", encoding="utf-8")
        for link in ("./plan.md", "plan.md", "../.orchestration/plan.md"):
            found, _ = session_audit.discover_configured_docs(self.ws, profile_text=f"| Task backlog | [tasks]({link}) |")
            self.assertEqual(found.as_posix(), ".orchestration/plan.md", link)
        backlog = Path(".orchestration/backlog.md")
        for text, missing in (
            ("[n](archive/gone.md)", True), ("[n](./archive/gone.md#part)", True), ("[n]: archive/gone.md", True),
            ("[n](../.orchestration/archive/gone.md)", True), ("[n](.orchestration/archive/gone.md)", True),
            ("[n](archive/)", False), ("`[n](archive/gone.md)`", False), ("[n](https://a.example/archive/gone.md)", False),
        ):
            (self.ws / backlog).write_text(text, encoding="utf-8")
            over = session_audit.check_context_budget(self.ws, backlog, None)["over"]
            self.assertEqual(any("archive/gone.md" in item for item in over), missing, (text, over))

    def test_a_profile_with_only_an_example_fails_the_strict_check(self):
        from test_session_audit import VALID_LANES_BLOCK
        folder = self.ws / ".orchestration"
        folder.mkdir(exist_ok=True)
        block = "".join("  " + line for line in VALID_LANES_BLOCK.splitlines(True))
        for prefix in ("", "- "):
            (folder / "project-profile.md").write_text(f"{prefix}~~~~markdown\n{block}  ~~~~\n", encoding="utf-8")
            over = session_audit.check_context_budget(self.ws, Path("backlog.md"), None)["over"]
            self.assertTrue(any("authorized lane block" in item for item in over), over)

    def test_indented_code_in_a_list_authorizes_nothing(self):
        from test_resolve_lanes import authorized_lane, profile_text
        profile = profile_text(authorized_lane("gpt-6.2-sol", "high", "codex"))
        block = "".join("      " + line for line in profile[profile.index("<!--"):].splitlines(True)).lstrip()
        for prefix in ("      ", "-     ", "1.     ", "> -     "):
            self.assertIsNone(resolve_lanes.parse_authorized_lanes(prefix + block), prefix)

    def test_unquoted_windows_paths_are_checked(self):
        for path in (r".claude\skills\guide.md", r"C:\work\.claude\guide.md", r"docs/x\.claude\guide.md"):
            self.assertFalse(brief_lint.lint_brief(f"Read {path}\n{CONTRACT}", runner="agy", workspace=self.ws)["ok"], path)
        self.assertEqual(brief_lint.extract_brief_paths(r"Match \d+\w and a\nb", self.ws), [])

    def test_bundled_brief_templates_pass_the_linter(self):
        for path in sorted((REPO / "skills").glob("*/workflow-templates.md")):
            for block in re.findall(r"```text\n(.*?)\n```", path.read_text(encoding="utf-8"), re.S)[:2]:
                block = re.sub(r"(?m)^Target: .*", "Target: billing", block)
                self.assertEqual(brief_lint.lint_brief(block, runner="codex", workspace=self.ws)["errors"], [], path)

    def test_no_update_check_without_a_place_to_record_it(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"ORCHESTRATION_NO_UPDATE_CHECK": "0"}):
            calls = []

            def fetch():
                calls.append(1)
                return "99.0.0", "url"

            check_updates.check_for_updates(folder, fetcher=fetch)
            self.assertEqual(calls, [])
            check_updates.check_for_updates(folder, fetcher=fetch, force=True)
            self.assertEqual(calls, [1])

    def test_a_byte_order_mark_does_not_hide_the_first_row(self):
        usage = {"type": "assistant", "message": {"usage": {"input_tokens": 340000}}}
        path = self.ws / "s.jsonl"
        path.write_text("\ufeff" + json.dumps(usage) + "\n", encoding="utf-8")
        self.assertIn("340k", orchestration_hook.build_context_warning({"transcript_path": str(path)}))
        self.assertIsNotNone(extract_transcripts._conversation_row(
            ("\ufeff" + json.dumps({"type": "user", "timestamp": "2026-12-19T01:00:00Z"})).encode("utf-8")))
        shown = ["\ufeff- **AUTONOMOUS ACTIVE**\n", "\ufeff- Closed\n"]
        with patch.object(records_commit_guard, "_run_git", side_effect=shown):
            self.assertTrue(records_commit_guard._closes_autonomous_run(
                ".", [records_commit_guard.CHECKPOINT_REL.as_posix()]))

    def test_a_damaged_message_id_can_be_stored(self):
        ident = extract_transcripts.message_id({"uuid": "a\ud800"}, "f", "user", "t", "x")
        self.assertEqual(ident.encode("utf-8").decode("utf-8"), ident)

    def test_json_query_refuses_numbers_it_cannot_represent(self):
        path = self.ws / "n.json"
        for value, readable in (("1e30", True), ("0.0", True), ("0e9", True), ("-0.0", True), ("1e400", False),
                                ("-1e400", False), ("1e-400", False), ("NaN", False), ("Infinity", False)):
            path.write_text('{"x":' + value + "}", encoding="utf-8")
            if readable:
                json_query.load_json_file(path)
            else:
                with self.assertRaises(json_query.QueryError, msg=value):
                    json_query.load_json_file(path)

    @unittest.skipIf(os.name == "nt", "Windows file names cannot hold a newline")
    def test_the_installer_refuses_a_source_with_a_newline(self):
        done = subprocess.run(["sh", str(REPO / "install.sh"), "--source", f"{REPO}\n", "--skills", "uos-memory",
                               "--dir", str(self.ws / "target")], capture_output=True, text=True)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("newline", done.stderr)

    def _seat(self, **seat):
        from test_resolve_lanes import authorized_lane, profile_text
        case = pool_tests.CodexPoolTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case._setup_pool([{"name": "work", "quota": (10, 10), **seat}])
        (case.ws / ".orchestration/project-profile.md").write_text(profile_text(
            {**authorized_lane("gpt-6.2-sol", "high", "codex"), "runner": "codex_pool.py run"}), encoding="utf-8")
        state = {key: {"status": "up", "five_hour_pct": 10, "weekly_pct": 10,
                       "observed_at": datetime.now(timezone.utc).isoformat()} for key in ("codex", "codex-work")}
        case.state_file.write_text(json.dumps(state), encoding="utf-8")
        with patch.dict(os.environ, {"CODEX_POOL_READ_QUOTA": str(case.fake_rq)}):
            home = case.root / "homes/work"
            before = sorted(home.iterdir())
            error = session_audit.check_lanes(case.ws, datetime.now(timezone.utc), state)["error"]
            self.assertEqual(sorted(home.iterdir()), before)
        return error

    def test_the_audit_checks_the_login_and_writes_nothing(self):
        self.assertIsNone(self._seat())
        self.assertIsNone(self._seat(pid=2147483647))
        self.assertIn("not logged in", self._seat(logged_in=False))
        home = {"path": str(self.ws)}
        for stored, config, signed_out in (
            (None, None, True), ("{}", None, True), ("broken", None, True), ('{"tokens": {"id": "x"}}', None, False),
            (None, 'cli_auth_credentials_store = "keyring"', False), (None, 'cli_auth_credentials_store = "file"', True),
        ):
            for name, text in (("auth.json", stored), ("config.toml", config)):
                (self.ws / name).unlink(missing_ok=True)
                if text is not None:
                    (self.ws / name).write_text(text, encoding="utf-8")
            self.assertEqual(codex_pool.is_signed_out(home), signed_out, (stored, config))

    def test_a_sign_out_during_the_quota_read_stops_the_launch(self):
        case = pool_tests.CodexPoolTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case._setup_pool([{"name": "work", "quota": (10, 10)}])
        case._reserve_work_unit(10)
        original = codex_pool.read_home_quota

        def sign_out(home, **kwargs):
            reading = original(home, **kwargs)
            if (Path(home["path"]) / codex_pool.BUSY_FILENAME).exists():
                (Path(home["path"]) / "logged_in").unlink()
            return reading

        with patch.dict(os.environ, case._env()), patch.object(codex_pool, "read_home_quota", sign_out), \
                patch("sys.stderr"):
            code = codex_pool.main(["--workspace", str(case.ws), "--bin", case.fake_bin, "run", "--unit", "trial",
                                    "--", *WORKER_ARGS])
        self.assertEqual(code, 5)
        self.assertNotIn("started_at", case.state_file.read_text(encoding="utf-8"))

    def test_a_failed_second_login_check_stops_the_launch(self):
        case = pool_tests.CodexPoolTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case._setup_pool([{"name": "work", "quota": (10, 10)}])
        case._reserve_work_unit(10)
        with patch.dict(os.environ, case._env()), patch("sys.stderr"), patch.object(
                codex_pool, "check_login_status", side_effect=[(True, None), (False, "login check failed (timeout)")]):
            code = codex_pool.main(["--workspace", str(case.ws), "--bin", case.fake_bin, "run", "--unit", "trial",
                                    "--", *WORKER_ARGS])
        self.assertEqual(code, 5)
        self.assertNotIn("started_at", case.state_file.read_text(encoding="utf-8"))

    def test_a_delayed_manual_write_keeps_the_binding_time(self):
        for weekly_only in (True, False):
            case = self._router_case()
            old = self._log(case, "A", -30, 10, 2)
            self._save(case, self._log(case, "B", -30, 99, 5))
            values = {"weekly": 15} if weekly_only else {"weekly": 15, "five_hour": 99}
            self._save(case, read_quota.read_manual("codex", **values, now=router3.NOW))
            self._save(case, old)
            self.assertEqual((case.state()["codex"]["account"], case.state()["codex"]["five_hour_pct"]), ("B", 99))

    def test_a_manual_percentage_keeps_a_known_reset(self):
        for seconds, kept in ((30, True), (61, False)):
            case = self._router_case()
            state = read_quota.apply_reading({}, read_quota.read_manual(
                "codex", five_hour=10, weekly=20, five_hour_resets=router3.stamp(60), now=router3.NOW))
            case.put(read_quota.apply_reading(state, read_quota.read_manual(
                "codex", five_hour=11, now=router3.NOW + timedelta(seconds=seconds))))
            self.assertEqual(case.state()["codex"]["five_hour_resets_at"] is not None, kept)
            self.assertEqual(router3.route(case.workspace, None, seconds=62)["candidate"]["dispatch_ok"], not kept)

    def test_a_reading_from_before_the_start_does_not_close_the_unit(self):
        case = self._router_case()
        case.update(10, 10, seconds=0)
        router3.route(case.workspace, "u")
        case.update(13, 11, seconds=10)
        state = case.state()
        state["_pending"]["u"]["started_at"] = router3.stamp(20)
        case.put(state)
        self.assertFalse(resolve_lanes.record_burn(case.path, unit="u", now=router3.stamp(30))["pending_cleared"])
        case.update(14, 12, seconds=40)
        self.assertTrue(resolve_lanes.record_burn(case.path, unit="u", now=router3.stamp(41))["pending_cleared"])

    def test_an_expired_peer_keeps_its_confirmed_weight(self):
        for seconds in (172799, 172800):
            case = self._router_case()
            case.update(10, 10, seconds=0)
            router3.route(case.workspace, "a")
            router3.route(case.workspace, "b", seconds=60)
            resolve_lanes.record_burn(case.path, unit="a", after_weekly=12, now=router3.stamp(120))
            burn = resolve_lanes.record_burn(case.path, unit="b", after_weekly=14, now=router3.stamp(seconds))
            self.assertEqual(burn["pool_calibration"]["weekly_per_m"], 2.0, seconds)

    def test_a_finished_example_does_not_hide_the_real_lanes(self):
        from test_resolve_lanes import authorized_lane, profile_text
        profile = profile_text(authorized_lane("gpt-6.2-sol", "high", "codex"))
        for example in ("> ```sh\n> echo\n\n", "- ```sh\n  echo\n\n", "> ```sh\n"):
            self.assertTrue(resolve_lanes.parse_authorized_lanes(example + profile), example)

    def test_the_brief_search_covers_long_and_marked_names(self):
        reject_tracker.set_lock_status(self.ws, target="billing", status="LOCKED")
        long_name = "brief review of the invoice export and payment history for the billing page.md"
        for name in ("brief review.md", long_name):
            (self.ws / name).write_text("Target: billing\n", encoding="utf-8")
            for prompt in ("{}", "Read **{}**.", "Read _{}_ now"):
                command = f'echo "LANE: codex 10%" && codex exec "{prompt.format(name)}"'
                self.assertEqual(self._hook(command), "deny", command)

    def test_only_the_lane_line_declares_the_quota(self):
        for args, decision in (
            ({"prompt": "LANE: codex unknown", "description": "Aim for 95% coverage"}, "deny"),
            ({"prompt": "LANE: codex 20%", "description": "Review"}, "allow"),
            ({"prompt": "Work", "description": "LANE: codex 20%"}, "allow"),
        ):
            with patch.dict(os.environ, {"ORCHESTRATION_ENFORCE_LANE_GATE": "1"}):
                got = orchestration_hook.evaluate_pre_tool_use({"tool_name": "Agent", "tool_input": args}, self.ws)[0]
            self.assertEqual(got, decision, args)
        for command, decision in (
            ('echo "LANE: codex unknown" && codex exec "Aim for 95% coverage"', "deny"),
            ('echo "LANE: codex 5h 20%, wk 3%" && codex exec "Aim for coverage"', "allow"),
            ("codex exec 'Work\nLANE: codex 20%'", "allow"),
        ):
            self.assertEqual(self._hook(command), decision, command)

    def test_every_task_mark_leaves_the_target_visible(self):
        for mark in " x~-!":
            self.assertEqual(reject_tracker.extract_field_values([f"- [{mark}] Target: billing"], ("Target",)), ["billing"])

    def test_the_audit_follows_the_runners_seat(self):
        from test_resolve_lanes import authorized_lane, profile_text
        for runner, passes in (("codex_pool.py run", True), ("codex_pool.py run --home other", True),
                               ("codex_pool.py run --home work", False), ("Codex_Pool.py run --home=work", False),
                               ("codex_pool.py run --home gone", False)):
            with self.subTest(runner=runner):
                case = pool_tests.CodexPoolTests()
                case.setUp()
                self.addCleanup(case.doCleanups)
                case._setup_pool([{"name": "work", "quota": (10, 10), "pid": os.getpid()},
                                  {"name": "other", "quota": (10, 10)}])
                (case.ws / ".orchestration/project-profile.md").write_text(profile_text(
                    {**authorized_lane("gpt-6.2-sol", "high", "codex"), "runner": runner}), encoding="utf-8")
                now = datetime.now(timezone.utc)
                state = {key: {"status": "up", "five_hour_pct": 10, "weekly_pct": 10, "observed_at": now.isoformat()}
                         for key in ("codex-work", "codex-other")}
                case.state_file.write_text(json.dumps(state), encoding="utf-8")
                with patch.dict(os.environ, {"CODEX_POOL_READ_QUOTA": str(case.fake_rq)}):
                    error = session_audit.check_lanes(case.ws, now, state)["error"]
                self.assertEqual(error is None, passes, error)
                if "work" in runner:
                    self.assertIn("busy", error)

    def test_health_uses_the_latest_rejection_by_date(self):
        for days in (("01", "19"), ("19", "01")):
            with TemporaryDirectory() as folder:
                for day in days:
                    reject_tracker.record_rejection(folder, target="api", unit=day, reason="scope", reject_type="scope",
                                                    today=f"2026-12-{day}")
                health = session_audit.compute_health_window(
                    folder, Path("tasks.md"), None, reject_tracker.load_registry(folder),
                    now=datetime(2026, 12, 21, 12, tzinfo=timezone.utc))
            self.assertEqual(health["level"], "RED", days)

    def test_spaces_after_a_table_row_do_not_hide_the_backlog(self):
        (self.ws / "TODO.md").write_text("x", encoding="utf-8")
        for end in ("", "  ", "\t", "\r"):
            found, _ = session_audit.discover_configured_docs(
                self.ws, profile_text=f"| Task backlog | [Tasks](../TODO.md) |{end}\n| a | b |{end}\n")
            self.assertEqual(found.as_posix(), "TODO.md", repr(end))

    def test_a_users_sentence_about_a_hook_is_kept(self):
        for text, kept in (
            ("SessionStart should be optional.", True), ("Stop hook should not run here.", True),
            ("PreToolUse hook blocked command", False), ("Stop hook feedback:\nx", False), ("PreToolUse hook", False),
            ("PreToolUse:Bash hook error: x", False), ("SessionStart:startup hook success: ok", False),
        ):
            self.assertEqual(bool(extract_transcripts._message_text({"message": {"content": text}})), kept, text)

    def test_pruned_peers_release_one_sample(self):
        found = []
        for prune in (False, True):
            case = self._router_case()
            router3.route(case.workspace, "first")
            case.update(18, 14, seconds=10)
            resolve_lanes.record_burn(case.path, unit="first", now=router3.stamp(10))
            for unit in ("worked", "old1", "old2"):
                router3.route(case.workspace, unit, seconds=20)
            case.update(22, 16, seconds=60)
            resolve_lanes.record_burn(case.path, unit="worked", now=router3.stamp(60))
            later = router3.NOW + timedelta(hours=49)
            if prune:
                session_audit.inspect_or_prune_pending(case.workspace, prune=True, now=later)
            else:
                for unit in ("old1", "old2"):
                    resolve_lanes.cancel_unit(case.path, unit=unit, now=later)
            found.append(case.state()["_calibration"]["pools"]["codex"])
        self.assertEqual(found[0], found[1])

    def _log(self, case, who, seconds, pct, read=None, pool=None):
        from test_read_quota import event, write_log
        entry = event(router3.stamp(seconds), primary=(300, pct, None), secondary=(10080, 10, None))
        entry["payload"]["account_id"] = who
        write_log(case.workspace / who, "one.jsonl", [entry])
        with patch.object(read_quota, "_auth_json_account_id", return_value=who):
            return read_quota.read_codex(case.workspace / who, router3.NOW + timedelta(seconds=seconds if read is None else read),
                                         explicit_codex_home=True, pool=pool)

    def _save(self, case, reading):
        case.put(read_quota.apply_reading(case.state(), reading))

    def test_a_delayed_reading_does_not_restore_the_former_account(self):
        case = self._router_case()
        delayed = self._log(case, "A", 0, 10)
        self._save(case, self._log(case, "B", 5, 99))
        self._save(case, delayed)
        self.assertTrue(delayed["write_skipped"])
        self.assertEqual((case.state()["codex"]["account"], case.state()["codex"]["five_hour_pct"]), ("B", 99))

    def test_a_future_reading_does_not_displace_a_valid_one(self):
        case = self._router_case()
        old = self._log(case, "A", -1, 10)
        for reading in (self._log(case, "A", 0, 99), self._log(case, "A", 10, 15, 1), old):
            self._save(case, reading)
        self.assertEqual(case.state()["codex"]["five_hour_pct"], 99)

    def test_an_expired_unit_teaches_the_next_account_nothing(self):
        case = self._router_case()
        self._save(case, self._log(case, "A", 0, 10))
        for unit in "ab":
            router3.route(case.workspace, unit)
        self._save(case, self._log(case, "A", 60, 11))
        resolve_lanes.record_burn(case.path, unit="a", now=router3.stamp(60))
        self._save(case, self._log(case, "B", 172801, 85))
        resolve_lanes.cancel_unit(case.path, unit="b", unstarted=True, now=router3.stamp(172802))
        self.assertFalse(router3.route(case.workspace, None, seconds=172804)["candidate"]["dispatch_ok"])

    def test_only_the_units_account_can_close_a_shared_reservation_early(self):
        for shared, closed in (("A", False), ("B", True)):
            with self.subTest(shared=shared):
                case = self._router_case()
                self._save(case, self._log(case, shared, -5, 82))
                self._save(case, self._log(case, "B", -5, 10, pool="codex-work"))
                router3.route(case.workspace, "u", account="codex-work")
                resolve_lanes.mark_unit_finished(case.path, unit="u", now=router3.stamp(60))
                self._save(case, self._log(case, "B", 59, 15, 61, "codex-work"))
                self._save(case, self._log(case, shared, 30, 82, 62))
                burn = resolve_lanes.record_burn(case.path, unit="u", now=router3.stamp(63))
                self.assertEqual(not burn["pending_scopes"], closed, burn)

    def test_a_reset_time_alone_does_not_renew_a_percentage(self):
        for read, manual, reset, kept in ((-1, 0, 18000, False), (-1, -1, 17000, False), (-17999, -17000, 0, True)):
            with self.subTest(read=read, manual=manual, reset=reset):
                case = self._router_case()
                case.put({})
                self._save(case, self._log(case, "A", -18000, 10, read))
                self._save(case, read_quota.read_manual("codex", weekly=10, five_hour_resets=router3.stamp(reset),
                                                        now=router3.NOW + timedelta(seconds=manual)))
                self.assertEqual(case.state()["codex"]["five_hour_resets_at"] is not None, kept)

    def test_a_byte_order_mark_does_not_hide_the_logs_account(self):
        from test_read_quota import event, write_log
        meta = json.dumps({"type": "session_meta", "payload": {"account_id": "A"}})
        for prefix in ("", "\ufeff"):
            write_log(self.ws, "one.jsonl", [prefix + meta, event(
                router3.stamp(), primary=(300, 2, None), secondary=(10080, 10, None))])
            with patch.object(read_quota, "_auth_json_account_id", return_value="B"), \
                    self.assertRaises(read_quota.QuotaError):
                read_quota.read_codex(self.ws, router3.NOW, explicit_codex_home=True)

    def test_every_iso_fraction_and_offset_is_read(self):
        for text in ("2026-12-20T11:59:59.1Z", "2026-12-20T11:59:59.100000000Z", "2026-12-20T11:59:59,1+00:00",
                     "2026-12-20T14:59:59.1+0300", "2026-12-20T14:59:59.10+03"):
            self.assertEqual(resolve_lanes.parse_iso_utc(text),
                             datetime(2026, 12, 20, 11, 59, 59, 100000, tzinfo=timezone.utc), text)
            self.assertEqual(extract_transcripts.parse_iso_utc(text), resolve_lanes.parse_iso_utc(text), text)
        self.assertEqual(resolve_lanes.parse_iso_utc("2026-12-20").day, 20)

    def test_an_older_catalog_report_only_fills_gaps(self):
        from test_updater import refresh
        row = {"model": "m", "provider": "xai", "released": "2026-11-21", "url": "https://x.example/a"}
        known = {**{key: [] for key in refresh.KEYS}, "models": [row]}
        older = {**known, "models": [{**row, "released": "2026-11-20", "family": "other"}]}
        merged = refresh.merge(known, older, older=True)["models"][0]
        self.assertEqual((merged["released"], merged["family"]), ("2026-11-21", "other"))
        self.assertEqual(refresh.merge(known, older)["models"][0]["released"], "2026-11-20")


if __name__ == "__main__":
    unittest.main()
