"""Routing changes shown before a benchmark import."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_resolve_lanes import authorized_lane, fresh_state, profile_text  # noqa: E402
from test_updater import refresh, resolve_lanes, run_script, sample_measurement  # noqa: E402
import connect_ai  # noqa: E402
import shared_quota  # noqa: E402


def score(model="gpt-6.2-sol", **options):
    return sample_measurement(model=model, metric="coding", unit="points", **options)


class ImportPreviewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = Path(folder.name)
        self.output = self.ws / refresh.DESTINATION
        self.output.parent.mkdir()
        self.profile = self.ws / resolve_lanes.WORKSPACE_PROFILE
        self.profile.write_text(profile_text(
            authorized_lane("gpt-6.2-sol", "high", "codex", restricted_data=True),
            authorized_lane("claude-opus-5-6", "medium", "claude", restricted_data=True),
            authorized_lane("gemini-4-neon", "high", "gemini"),
        ), encoding="utf-8")
        now = datetime.now(timezone.utc).isoformat()
        state = {pool: fresh_state(now, five_hour_pct=pct, weekly_pct=10)
                 for pool, pct in (("codex", 84), ("claude", 10), ("gemini", 10))}
        (self.ws / resolve_lanes.WORKSPACE_STATE).write_text(json.dumps(state), encoding="utf-8")

    def command(self, *args, rows=None):
        source = json.dumps({"measurements": rows}) if rows else ""
        return run_script("refresh.py", "--workspace", str(self.ws), *args, stdin_text=source)

    def files(self):
        return {p.name: p.read_bytes() for p in self.output.parent.iterdir()}

    def test_preview_shows_every_decision_without_writing(self):
        before = self.files()
        result = self.command("--preview", rows=[score()])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.files(), before)
        for role in resolve_lanes.ROLES:
            for mode in ("off", "on"):
                self.assertIn(f"{role} (restricted {mode})", result.stdout)
        self.assertIn("claude-opus-5-6:medium@claude -> gpt-6.2-sol:high@codex", result.stdout)
        self.assertIn("scored 3 -> 1, startable 2 -> 0", result.stdout)
        self.assertIn("scored 2 -> 1, startable 1 -> 0", result.stdout)
        self.assertIn("--accept-loss", result.stdout + result.stderr)
        self.assertIn("## Live workspace measurements", result.stdout)

    def test_one_busy_lane_blocks_the_import_unless_accepted(self):
        before = self.files()
        result = self.command(rows=[score()])
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertEqual(self.files(), before)
        self.assertIn("workspace scores exist for 1 of 3 lanes", result.stderr)
        self.assertIn("--accept-loss", result.stderr)
        accepted = self.command("--accept-loss", rows=[score()])
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertIn("startable 2 -> 0", accepted.stdout)
        self.assertNotIn("reasoning", accepted.stdout)
        self.assertLessEqual(len(accepted.stdout.splitlines()), 12)
        self.assertEqual(refresh.read_previous(self.output)[1]["measurements"], [score()])
        again = self.command(rows=[score()])
        self.assertEqual(again.returncode, 0, again.stderr)

    def test_named_accounts_protect_the_last_start(self):
        state = self.ws / resolve_lanes.WORKSPACE_STATE
        now = datetime.now(timezone.utc).isoformat()
        state.write_text(json.dumps({"claude:work": fresh_state(now, five_hour_pct=10, weekly_pct=10),
                                     "gemini:private": fresh_state(now, five_hour_pct=10, weekly_pct=90)}))
        state.with_name("accounts.json").write_text(json.dumps({"version": 1, "accounts": {
            "claude": {"name": "work"}, "gemini": {"name": "private"},
        }}))
        before = self.files()
        rows = [score("gemini-4-neon")]
        preview = self.command("--preview", rows=rows)
        result = self.command(rows=rows)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn("startable 1 -> 0", preview.stdout.splitlines()[0])
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertEqual(self.files(), before)

    def test_preview_uses_connection_card_and_budget(self):
        model = "lab-model"
        self.profile.write_text(profile_text(dict(authorized_lane(model, "high", "lab"), runner="codex")))
        card = dict(runner="codex", base_url="http://127.0.0.1:9876", key_env=None, models=[model],
                    limit="money", monthly_usd=1, input_usd=10, output_usd=20,
                    data_class="publishable", trials={})
        card["trials"][model] = dict(passed=True, date="2026-11-21", digest=connect_ai.digest(card))
        (self.ws / ".orchestration/ai-connections.json").write_text(json.dumps({"lab": card}))
        data = refresh.normalize({"models": [
            {"model": model, "provider": "lab", "released": "2026-11-20", "url": "https://example.invalid"},
        ], "measurements": [score(model)]})
        self.output.write_text(refresh.render(refresh.BASELINE.read_text(encoding="utf-8"), data, None), encoding="utf-8")
        ledger = self.ws / ".orchestration/ai-spend.json"
        before = self.files()
        preview = self.command("--preview", rows=[score(model, value=80)])
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn("startable 1 -> 1", preview.stdout.splitlines()[0])
        self.assertEqual(self.files(), before)
        saved = self.command(rows=[score(model, value=80)])
        self.assertEqual(saved.returncode, 0, saved.stderr)
        report = resolve_lanes.resolve_from_paths(workspace=self.ws, unit_size="m")
        self.assertEqual(sum(resolve_lanes.dispatch_ok(row) for row in report["ranked"]), 1)
        ledger.write_text(json.dumps({datetime.now(timezone.utc).strftime("%Y-%m"): {"lab": "1"}}))
        preview = self.command("--preview", rows=[score(model, value=85)])
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn("startable 0 -> 0", preview.stdout)

    def test_preview_counts_its_shared_reservation_once(self):
        self.profile.write_text(profile_text(authorized_lane("claude-opus-5-6", "medium", "claude")))
        now = datetime.now(timezone.utc)
        state = self.ws / resolve_lanes.WORKSPACE_STATE
        state.write_text(json.dumps({"claude": fresh_state(now.isoformat(), five_hour_pct=72, weekly_pct=10)}))
        store = self.ws / "private" / "shared.json"
        with patch.dict(os.environ, ORCHESTRATION_SHARED_QUOTA=str(store)):
            enabled = run_script("shared_quota.py", "enable")
            self.assertEqual(enabled.returncode, 0, enabled.stderr)
            reserved = resolve_lanes.resolve_from_paths(workspace=self.ws, unit="u1", unit_size="m")
            self.assertTrue(reserved["decision"]["reserved"])
            before = self.files(), store.read_bytes()
            rows = [score("claude-opus-5-6", effort="medium")]
            preview = self.command("--preview", rows=rows)
            self.assertEqual(preview.returncode, 0, preview.stderr)
            self.assertIn("startable 1 -> 1", preview.stdout.splitlines()[0])
            self.assertEqual((self.files(), store.read_bytes()), before)
            saved = self.command(rows=rows)
            self.assertEqual(saved.returncode, 0, saved.stderr)
            report = resolve_lanes.resolve_from_paths(workspace=self.ws, unit_size="m")
            self.assertEqual(sum(resolve_lanes.dispatch_ok(row) for row in report["ranked"]), 1)
            other = self.ws / "other"
            other.mkdir()
            shared_quota.reserve(other, "claude", "u2", 8.4, 2, now)
            preview = self.command("--preview", rows=rows)
            self.assertEqual(preview.returncode, 0, preview.stderr)
            self.assertIn("startable 0 -> 0", preview.stdout)

    def test_preview_with_prices_does_not_create_a_lock(self):
        path = self.ws / refresh.PRICE_FILE
        path.write_text(json.dumps({"checked": "2026-11-20", "unit": refresh.PRICE_UNIT,
                                    "sources": ["https://example.com/prices"], "models": {}}))
        before = self.files()
        preview = self.command("--preview", rows=[score()])
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertEqual(self.files(), before)

    def test_last_known_quota_still_detects_loss_after_an_hour(self):
        path = self.ws / resolve_lanes.WORKSPACE_STATE
        state = json.loads(path.read_text(encoding="utf-8"))
        earlier = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        for entry in state.values():
            entry["source_time"] = earlier
        path.write_text(json.dumps(state), encoding="utf-8")
        before = self.files()
        preview = self.command("--preview", rows=[score()])
        result = self.command(rows=[score()])
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertEqual(self.files(), before)
        self.assertIn("startable 2 -> 0", preview.stdout)
        self.assertIn("workspace scores exist for 1 of 3 lanes", result.stderr)
        self.assertIn("--accept-loss", result.stderr)

    def test_only_restricted_work_loses_its_last_start(self):
        result = self.command(rows=[score(), score("gemini-4-neon")])
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn("coding (restricted on)", result.stderr)
        self.assertIn("workspace scores exist for 1 of 2 lanes", result.stderr)
        self.assertFalse(self.output.exists())

    def test_all_ten_changes_fit_with_the_import_summary_and_notices(self):
        roles = resolve_lanes.ROLES
        self.profile.write_text(profile_text(
            authorized_lane("gpt-6.2-sol", "high", "codex", roles=roles, restricted_data=True),
            authorized_lane("gemini-4-neon", "high", "gemini", roles=roles, restricted_data=True),
        ), encoding="utf-8")
        rows = [sample_measurement(model="gemini-4-neon", metric=role, unit="points") for role in roles]
        result = self.command(rows=rows + [sample_measurement(), score(effort="low")])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count("scored 2 -> 1"), 10)
        self.assertLessEqual(len((result.stdout + result.stderr).splitlines()), 12)

    def test_losing_all_scores_also_blocks_with_no_quota(self):
        self.profile.write_text(profile_text(authorized_lane("gpt-test", "high", "codex")), encoding="utf-8")
        (self.ws / resolve_lanes.WORKSPACE_STATE).unlink()
        first = self.command(rows=[score("gpt-test")])
        self.assertEqual(first.returncode, 0, first.stderr)
        before = self.files()
        result = self.command(rows=[score("gpt-test", cohort="other")])
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn("scored 1 -> 0", result.stderr)
        self.assertIn("cohort", result.stderr)
        self.assertEqual(self.files(), before)

    def old_snapshot(self):
        baseline = refresh.BASELINE.read_text(encoding="utf-8")
        old = baseline.replace("51.1 | 76 | 78", "51.1 | 100 | 78")
        self.assertNotEqual(old, baseline)
        data = refresh.normalize({"measurements": [sample_measurement()]})
        self.output.write_text(refresh.render(old, data, None), encoding="utf-8")

    def test_compare_identifies_changed_decisions_and_score_rows(self):
        self.old_snapshot()
        before = self.files()
        result = self.command("--compare-reference")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.files(), before)
        self.assertIn("coding (restricted off)", result.stdout)
        self.assertIn("coding (restricted on)", result.stdout)
        self.assertIn("gpt-6.2-sol:high@codex -> claude-opus-5-6:medium@claude", result.stdout)
        self.assertIn("gpt-6.2-sol:high@codex coding 100 -> 76", result.stdout)
        self.assertNotIn("review (restricted", result.stdout)

    def test_review_points_to_the_changed_reference_column(self):
        self.profile.write_text(profile_text(
            authorized_lane("gpt-6.2-sol", "high", "codex", roles=("review",)),
            authorized_lane("claude-opus-5-6", "medium", "claude", roles=("review",)),
        ), encoding="utf-8")
        old = refresh.BASELINE.read_text(encoding="utf-8").replace("76 | 78 | 57 | 77", "76 | 78 | 99 | 77")
        self.output.write_text(refresh.render(old, refresh.normalize({}), None), encoding="utf-8")
        result = self.command("--compare-reference")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("review (restricted off)", result.stdout)
        self.assertIn("gpt-6.2-sol:high@codex accuracy 99 -> 57", result.stdout)

    def test_replace_backs_up_original_and_keeps_workspace_section(self):
        self.old_snapshot()
        original = self.output.read_bytes()
        result = self.command("--use-installed-reference")
        self.assertEqual(result.returncode, 0, result.stderr)
        backups = list(self.output.parent.glob(self.output.name + "*.bak"))
        self.assertEqual([path.read_bytes() for path in backups], [original])
        baseline, _, tail = self.output.read_text(encoding="utf-8").partition(refresh.DELIMITER)
        self.assertEqual(baseline.rstrip(), refresh.BASELINE.read_text(encoding="utf-8").rstrip())
        self.assertEqual(tail, original.decode().replace("\r\n", "\n").partition(refresh.DELIMITER)[2])
        before = self.files()
        same = self.command("--compare-reference")
        self.assertEqual(same.returncode, 0, same.stderr)
        self.assertIn("No routing changes", same.stdout)
        self.assertEqual(self.files(), before)
