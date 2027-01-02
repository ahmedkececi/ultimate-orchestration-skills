"""Regression tests for audit items 23, 24, 27 (session_audit.py / check_updates.py)."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import _test_env  # noqa: F401


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "qb-benchmarks" / "scripts"
SCRIPT = SCRIPTS_DIR / "session_audit.py"
sys.path.insert(0, str(SCRIPTS_DIR))

import check_updates  # noqa: E402
import reject_tracker  # noqa: E402
import session_audit  # noqa: E402

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_router3 import lanes, route, stamp  # noqa: E402
from test_resolve_lanes import authorized_lane, profile_text  # noqa: E402


NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=timezone.utc)


def run_cli(workspace, *args, env_extra=None):
    cmd = [sys.executable, "-I", "-B", str(SCRIPT), "--workspace", str(workspace), *args]
    env = os.environ.copy()
    env.pop("ORCHESTRATION_NO_UPDATE_CHECK", None)
    # Point git away from any enclosing repository so temp dirs stay non-git.
    env["GIT_CEILING_DIRECTORIES"] = str(Path(workspace).resolve().parent)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env)


def snapshot(directory):
    root = Path(directory)
    result = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        result[rel] = path.read_bytes() if path.is_file() else None
    return result


def _write_state(ws, payload):
    orch = ws / ".orchestration"
    orch.mkdir(exist_ok=True)
    path = orch / "provider-state.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class _NoFetcherMixin:
    """Patch the network fetcher so any call is counted (and never reaches the network)."""

    def setUp(self):
        self.fetch_calls = 0

        def fake_fetch(*_a, **_k):
            self.fetch_calls += 1
            return "99.0.0", "https://github.com/x/y/releases/tag/v99.0.0"

        patcher = mock.patch.object(check_updates, "fetch_latest_release", side_effect=fake_fetch)
        self.fetch_mock = patcher.start()
        self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ, {}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ORCHESTRATION_NO_UPDATE_CHECK", None)


class Item23DryRunNoWrites(_NoFetcherMixin, unittest.TestCase):
    def _workspace(self, tmp):
        ws = Path(tmp)
        _write_state(
            ws,
            {
                "codex": {"status": "up", "five_hour_pct": 12, "weekly_pct": 30},
                "_pending": {"stale-unit": {"created_at": "2020-01-01T00:00:00Z", "provider": "codex"}},
            },
        )
        return ws

    def test_run_audit_dry_run_no_fetch_no_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._workspace(tmp)
            before = snapshot(ws / ".orchestration")
            report = session_audit.run_audit(ws, prune_pending=True, dry_run=True, now=NOW)
            after = snapshot(ws / ".orchestration")
            self.assertEqual(self.fetch_calls, 0)
            self.assertEqual(before, after)
            self.assertFalse((ws / ".orchestration" / "update-check.json").exists())
            self.assertFalse((ws / ".orchestration" / "session-stamp.json").exists())
            self.assertEqual(report["quota"]["stale"], ["stale-unit"])
            self.assertEqual(report["quota"]["pruned"], 0)
            self.assertFalse(report["update"]["checked_network"])

    def test_run_audit_dry_run_reads_existing_cache_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._workspace(tmp)
            cache = ws / ".orchestration" / "update-check.json"
            cache.write_text(
                json.dumps({"latest_version": "99.0.0", "last_attempt_at": "2020-01-01T00:00:00Z"}),
                encoding="utf-8",
            )
            before = snapshot(ws / ".orchestration")
            report = session_audit.run_audit(
                ws, prune_pending=True, dry_run=True, write_stamp=True, now=NOW
            )
            self.assertEqual(self.fetch_calls, 0)
            self.assertEqual(before, snapshot(ws / ".orchestration"))
            self.assertEqual(report["update"]["latest_version"], "99.0.0")
            self.assertEqual(report["update"]["status"], "cached")
            self.assertEqual(report["session_stamp"]["status"], "skipped")

    def test_cli_prune_pending_dry_run_no_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._workspace(tmp)
            before = snapshot(ws / ".orchestration")
            # An unreachable https proxy guarantees no real network even if a fetch were attempted.
            res = run_cli(
                ws, "--prune-pending", "--dry-run", "--format", "json",
                env_extra={"HTTPS_PROXY": "http://127.0.0.1:9", "ORCHESTRATION_UPDATE_INTERVAL_HOURS": "0"},
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            data = json.loads(res.stdout)
            self.assertFalse(data["update"]["checked_network"])
            self.assertEqual(before, snapshot(ws / ".orchestration"))

    def test_help_mentions_preview_behavior(self):
        env = {**os.environ, "COLUMNS": "400"}  # avoid argparse wrapping at hyphens
        res = subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPT), "--help"], capture_output=True, text=True, env=env
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        help_text = " ".join(res.stdout.split())
        self.assertIn("cached update-check.json", help_text)
        self.assertIn("no network fetch", help_text)

    def _main_json(self, ws, *args):
        import contextlib
        import io

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = session_audit.main(["--workspace", str(ws), *args, "--format", "json"])
        return rc, json.loads(buf.getvalue())

    def test_main_prune_pending_dry_run_mocked_fetcher_zero_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._workspace(tmp)
            before = snapshot(ws / ".orchestration")
            rc, data = self._main_json(ws, "--prune-pending", "--dry-run")
            self.assertEqual(rc, 0)
            self.assertEqual(self.fetch_calls, 0)
            self.assertEqual(before, snapshot(ws / ".orchestration"))
            self.assertEqual(data["quota"]["stale"], ["stale-unit"])

    def test_main_dry_run_reads_existing_cache_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._workspace(tmp)
            (ws / ".orchestration" / "update-check.json").write_text(
                json.dumps({"latest_version": "99.0.0", "last_attempt_at": "2020-01-01T00:00:00Z"}),
                encoding="utf-8",
            )
            before = snapshot(ws / ".orchestration")
            rc, data = self._main_json(ws, "--prune-pending", "--dry-run")
            self.assertEqual(rc, 0)
            self.assertEqual(self.fetch_calls, 0)
            self.assertEqual(before, snapshot(ws / ".orchestration"))
            self.assertEqual(data["update"]["latest_version"], "99.0.0")

    def test_main_without_dry_run_does_fetch(self):
        """Sanity check: the mocked fetcher is actually wired (non-preview runs do call it)."""
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._workspace(tmp)
            rc, data = self._main_json(ws, "--no-stamp")
            self.assertEqual(rc, 0)
            self.assertEqual(self.fetch_calls, 1)
            self.assertTrue(data["update"]["checked_network"])

    def test_no_update_check_still_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._workspace(tmp)
            report = session_audit.run_audit(ws, check_update=False, write_stamp=False, now=NOW)
            self.assertEqual(self.fetch_calls, 0)
            self.assertFalse(report["update"]["checked_network"])

    def test_check_updates_cached_only_zero_writes_zero_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / ".orchestration").mkdir()
            calls = []
            res = check_updates.check_for_updates(
                ws, cached_only=True, force=True, now=NOW, fetcher=lambda: calls.append(1)
            )
            self.assertEqual(calls, [])
            self.assertEqual(list((ws / ".orchestration").iterdir()), [])
            self.assertFalse(res["checked_network"])


class Item24HealthUnknown(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {"ORCHESTRATION_NO_UPDATE_CHECK": "1"})
        env.start()
        self.addCleanup(env.stop)

    def _isolated(self, tmp):
        ws = Path(tmp) / "ws"
        ws.mkdir()
        (ws / ".orchestration").mkdir()
        os.environ["GIT_CEILING_DIRECTORIES"] = str(Path(tmp).resolve())
        return ws

    def test_non_git_dir_is_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._isolated(tmp)
            report = session_audit.run_audit(ws, check_update=False, write_stamp=False, now=NOW)
            h = report["health"]
            self.assertFalse(h["git_available"])
            self.assertEqual(h["total_commits"], 0)
            self.assertIsNone(h["product_share_pct"])
            self.assertEqual(h["level"], "UNKNOWN")
            self.assertEqual(h["sample_state"], "no_git")
            text = session_audit.format_text(report)
            health_line = [ln for ln in text.splitlines() if ln.startswith("HEALTH-")][0]
            self.assertNotIn("100", health_line)
            self.assertNotIn("GREEN", health_line)
            self.assertIn("UNKNOWN", health_line)
            json.dumps(report)

    def test_cli_non_git_text_renders(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._isolated(tmp)
            res = run_cli(ws, "--no-update-check", "--no-stamp")
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertNotIn("Traceback", res.stderr)
            self.assertIn("UNKNOWN", res.stdout)
            self.assertNotIn("GREEN", res.stdout)
            res_json = run_cli(ws, "--no-update-check", "--no-stamp", "--format", "json")
            h = json.loads(res_json.stdout)["health"]
            self.assertIsNone(h["product_share_pct"])

    def test_git_repo_zero_commits_is_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._isolated(tmp)
            subprocess.run(["git", "init", "-q"], cwd=ws, check=True)
            report = session_audit.run_audit(ws, check_update=False, write_stamp=False, now=NOW)
            h = report["health"]
            self.assertTrue(h["git_available"])
            self.assertEqual(h["total_commits"], 0)
            self.assertIsNone(h["product_share_pct"])
            self.assertEqual(h["level"], "UNKNOWN")
            self.assertEqual(h["sample_state"], "no_commits")
            session_audit.format_text(report)

    def test_non_git_with_two_rejects_is_red(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._isolated(tmp)
            day = NOW.strftime("%Y-%m-%d")
            for n in (1, 2):
                reject_tracker.record_rejection(
                    ws, target="parser", unit=f"u{n}", reason="bad", reject_type="scope", today=day
                )
            report = session_audit.run_audit(ws, check_update=False, write_stamp=False, now=NOW)
            h = report["health"]
            self.assertFalse(h["git_available"])
            self.assertIsNone(h["product_share_pct"])
            self.assertEqual(h["targets_at_2_rejects"], 1)
            self.assertEqual(h["level"], "RED")
            self.assertIn("RED", session_audit.format_text(report))


class Item27MalformedQuota(unittest.TestCase):
    def _check(self, bad_value, field="five_hour_pct"):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            codex = {"status": "up", "five_hour_pct": 10, "weekly_pct": 20}
            codex[field] = bad_value
            state = {"codex": codex, "claude": {"status": "up", "five_hour_pct": 10, "weekly_pct": 15}}
            orch = ws / ".orchestration"
            orch.mkdir()
            # allow_nan default True -> writes NaN literal for float('nan').
            (orch / "provider-state.json").write_text(json.dumps(state), encoding="utf-8")

            res_json = run_cli(ws, "--no-update-check", "--no-stamp", "--format", "json")
            self.assertEqual(res_json.returncode, 0, res_json.stderr)
            self.assertNotIn("Traceback", res_json.stderr)
            report = json.loads(res_json.stdout)
            for key in ("lock", "context_budget", "health", "targets", "git", "quota"):
                self.assertIn(key, report)
            self.assertIn("claude", report["quota"]["pools"])
            self.assertIn("codex", report["quota"]["pools"])
            self.assertEqual(report["quota"]["pools"]["claude"]["five_hour_pct"], 10)
            self.assertEqual(report["readiness"]["status"], "invalid")
            self.assertFalse(report["readiness"]["ready"])
            errs = report["quota"]["pool_errors"]
            self.assertTrue(any(e["pool"] == "codex" and e["field"] == field for e in errs), errs)
            self.assertIn("codex", report["readiness"]["reason"])
            self.assertIn(field, report["readiness"]["reason"])

            res_txt = run_cli(ws, "--no-update-check", "--no-stamp")
            self.assertEqual(res_txt.returncode, 0, res_txt.stderr)
            self.assertNotIn("Traceback", res_txt.stderr)
            self.assertIn("codex", res_txt.stdout)
            self.assertIn(field, res_txt.stdout)
            self.assertIn("claude=up(5h:10%,wk:15%)", res_txt.stdout)
            self.assertIn("HEALTH-", res_txt.stdout)
            self.assertIn("Manager lock:", res_txt.stdout)
            self.assertIn("Context budget:", res_txt.stdout)

            ready = run_cli(ws, "--no-update-check", "--no-stamp", "--require-ready")
            self.assertEqual(ready.returncode, 1)
            self.assertNotIn("Traceback", ready.stderr)

    def test_string_value(self):
        self._check("not-a-number")

    def test_out_of_range_high(self):
        self._check(150)

    def test_out_of_range_negative(self):
        self._check(-5, field="weekly_pct")

    def test_boolean(self):
        self._check(True)

    def test_nan(self):
        self._check(float("nan"))

    def test_infinity(self):
        self._check(float("inf"), field="weekly_pct")


class ProviderStateReadiness(unittest.TestCase):
    def test_live_timestamp_corruption_blocks_dispatch_and_audit_readiness(self):
        for readings, field in (
            ({"origin": "session_log", "observed_at": stamp(), "source_time": "broken"}, "source_time"),
            ({"observed_at": "broken", "source_time": stamp()}, "observed_at"),
        ):
            with self.subTest(readings=readings), tempfile.TemporaryDirectory() as tmp:
                ws = Path(tmp)
                _write_state(ws, {"codex": {"five_hour_pct": 10, "weekly_pct": 20, **readings}})
                (ws / lanes.WORKSPACE_PROFILE).write_text(
                    profile_text(authorized_lane("gpt-6.2-sol", "high", "codex")), encoding="utf-8",
                )
                routing = route(ws, "a")
                self.assertFalse(routing["candidate"]["dispatch_ok"])
                self.assertIn(f"invalid {field}", " ".join(routing["warnings"]))
                result = run_cli(ws, "--no-update-check", "--no-stamp", "--format", "json", "--require-ready")
                self.assertEqual(result.returncode, 1, result.stderr)
                readiness = json.loads(result.stdout)["readiness"]
                self.assertEqual(readiness["status"], "invalid")
                self.assertIn(field, readiness["reason"])

    def test_nested_pending_timestamp_corruption_blocks_audit_and_resolver(self):
        paths = (
            ("observations", "weekly"),
            ("reservations", "codex", "weekly", "baseline"),
        )
        for fields in paths:
            with self.subTest(fields=fields), tempfile.TemporaryDirectory() as tmp:
                ws = Path(tmp)
                state_path = _write_state(ws, {"codex": {"five_hour_pct": 10, "weekly_pct": 20, "observed_at": stamp()}})
                (ws / lanes.WORKSPACE_PROFILE).write_text(
                    profile_text(authorized_lane("gpt-6.2-sol", "high", "codex")), encoding="utf-8",
                )
                self.assertTrue(route(ws, "a")["pending_unit"]["stored"])
                state = json.loads(state_path.read_bytes())
                nested = state["_pending"]["a"]
                for field in fields:
                    nested = nested.setdefault(field, {})
                if fields[-1] == "baseline":
                    nested["pct"] = 20.0
                nested["source_time"] = "broken"
                _write_state(ws, state)
                label = ".".join(("_pending", "a", *fields, "source_time"))
                with self.assertRaises(ValueError) as raised:
                    lanes.parse_pending(state)
                self.assertIn(label, str(raised.exception))
                result = run_cli(ws, "--no-update-check", "--no-stamp", "--format", "json", "--require-ready")
                self.assertEqual(result.returncode, 1, result.stderr)
                readiness = json.loads(result.stdout)["readiness"]
                self.assertEqual(readiness["status"], "invalid")
                self.assertIn(label, readiness["reason"])

    def test_resolver_rejected_state_blocks_readiness_in_json_and_text(self):
        invalid_states = (
            ({"codex": {"status": "bogus"}}, "unsupported status 'bogus'"),
            ({"codex": {}, "_pending": []}, "'_pending' must be a JSON object"),
            ({"codex": {
                "status": "up", "five_hour_pct": 10, "weekly_pct": 20, "observed_at": stamp(),
            }, "_finished_units": []}, "_finished_units must be a JSON object"),
        )
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            for state, reason in invalid_states:
                with self.subTest(state=state):
                    _write_state(ws, state)
                    flags = ("--no-update-check", "--no-stamp")
                    result = run_cli(ws, *flags, "--format", "json", "--require-ready")
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                    report = json.loads(result.stdout)
                    self.assertEqual(report["readiness"]["status"], "invalid")
                    self.assertFalse(report["readiness"]["ready"])
                    self.assertIn(reason, report["readiness"]["reason"])
                    for key in ("lock", "context_budget", "health", "targets", "git", "quota"):
                        self.assertIn(key, report)
                    self.assertEqual(report["quota"]["pool_errors"], [])

                    result = run_cli(ws, *flags, "--autonomous")
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                    for expected in (reason, "Manager lock:", "Context budget:", "HEALTH-", "Targets:", "Git:"):
                        self.assertIn(expected, result.stdout)

    def test_valid_empty_fresh_and_stale_states_keep_readiness(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _write_state(ws, {})
            report = session_audit.run_audit(ws, dry_run=True, now=NOW)
            self.assertEqual(report["readiness"]["status"], "setup_required")
            self.assertFalse(report["readiness"]["ready"])

            for observed_at in ("2026-12-21T11:59:00Z", "2026-12-21T11:00:00Z"):
                with self.subTest(observed_at=observed_at):
                    _write_state(ws, {"codex": {
                        "status": "up", "five_hour_pct": 10, "weekly_pct": 20, "observed_at": observed_at,
                    }})
                    report = session_audit.run_audit(ws, dry_run=True, now=NOW)
                    self.assertEqual(report["readiness"]["status"], "ready")
                    self.assertTrue(report["readiness"]["ready"])


class PendingPruneValidation(unittest.TestCase):
    flags = ("--prune-pending", "--no-update-check", "--no-stamp", "--format", "json")
    reading = {"status": "up", "five_hour_pct": 10, "weekly_pct": 10, "observed_at": stamp()}
    stale = {"expired": {"created_at": "2020-01-01T00:00:00Z"}}

    def test_prune_repairs_invalid_stale_snapshot_and_rechecks_readiness(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            state_path = _write_state(ws, {"codex": self.reading, "_pending": self.stale})
            original = state_path.read_bytes()
            proc = run_cli(ws, *self.flags, "--require-ready")
            report = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stderr or report["readiness"])
            self.assertEqual(report["readiness"], {"ready": True, "status": "ready", "reason": None})
            self.assertEqual(report["quota"]["pruned"], 1)
            self.assertEqual((ws / report["quota"]["backup"]).read_bytes(), original)
            self.assertEqual(json.loads(state_path.read_bytes()), {
                "codex": self.reading, "_finished_units": {"expired": "expired"},
            })

    def test_prune_preserves_invalid_state_without_creating_a_backup(self):
        cases = (
            ({"_finished_units": []}, "error", "_finished_units"),
            ({"_calibration": []}, "error", "_calibration"),
            ({"codex": {**self.reading, "five_hour_pct": float("nan")}}, "pool_errors", "nan"),
            ({"codex": {**self.reading, "unused": float("nan")}}, "error", "not JSON compliant"),
            ({"codex": {**self.reading, "status": "bogus"}}, "error", "unsupported status"),
            ({"codex": []}, "error", "must be a JSON object"),
            ({"_pending": {**self.stale, "unknown": {"pool": "codex"}}}, "error", "unknown"),
            (None, "error", "Expecting property name"),
        )
        for extra, field, reason in cases:
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as tmp:
                ws = Path(tmp)
                state_path = _write_state(ws, {"codex": self.reading, "_pending": self.stale, **(extra or {})})
                if extra is None:
                    state_path.write_bytes(b"{")
                original = state_path.read_bytes()
                for flags, exit_code in (((), 0), (("--require-ready",), 1), (("--autonomous",), 1)):
                    with self.subTest(flags=flags):
                        proc = run_cli(ws, *self.flags, *flags)
                        self.assertEqual(proc.returncode, exit_code, proc.stderr)
                        report = json.loads(proc.stdout)
                        self.assertEqual(report["readiness"]["status"], "invalid")
                        self.assertFalse(report["readiness"]["ready"])
                        self.assertIn(reason, str(report["quota"][field]))
                        self.assertEqual(report["quota"]["pruned"], 0)
                        self.assertIsNone(report["quota"]["backup"])
                        self.assertEqual(state_path.read_bytes(), original)
                        self.assertEqual(list((ws / session_audit.PENDING_BACKUPS_REL).glob("*")), [])

    def test_pruning_an_overlap_peer_restores_solo_calibration(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            state_path = _write_state(ws, {"codex": self.reading})
            (ws / lanes.WORKSPACE_PROFILE).write_text(
                profile_text(authorized_lane("gpt-6.2-sol", "high", "codex")), encoding="utf-8",
            )
            self.assertTrue(route(ws, "expired", size="xl")["pending_unit"]["stored"])
            self.assertTrue(route(ws, "survivor", size="xs", seconds=60)["pending_unit"]["stored"])
            state = json.loads(state_path.read_bytes())
            self.assertEqual(state["_pending"]["survivor"]["window_overlaps"]["five_hour"]["weight"], 3.45)
            cutoff = 48 * 3600
            state["codex"] = {**self.reading, "five_hour_pct": 15, "weekly_pct": 12, "observed_at": stamp(cutoff)}
            _write_state(ws, state)

            report = session_audit.inspect_or_prune_pending(ws, prune=True, now=lanes.parse_iso_utc(stamp(cutoff)))
            self.assertEqual(report["pruned"], 1)
            self.assertEqual(report["stale"], ["expired"])
            self.assertNotIn("window_overlaps", json.loads(state_path.read_bytes())["_pending"]["survivor"])
            burn = lanes.record_burn(state_path, unit="survivor", now=stamp(cutoff))
            self.assertFalse(burn["pool_only"])
            self.assertTrue(burn["calibration_updated"])
            self.assertEqual(burn["lane_calibration"]["samples"], 1)
            self.assertEqual(burn["pool_calibration"]["five_hour_per_m"], 20.0)


if __name__ == "__main__":
    unittest.main()
