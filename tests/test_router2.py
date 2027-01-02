"""Phase two regressions at the resolver's path and CLI entry points."""

from datetime import timedelta
from itertools import product
import json
from pathlib import Path
import sys
import tempfile
import unittest

import _test_env  # noqa: F401

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_resolve_lanes import authorized_lane, make_candidate, profile_text, resolve_lanes as lanes, run_script

import refresh


NOW = lanes.parse_iso_utc("2026-12-20T12:00:00Z")
SOL = "gpt-6.2-sol"
OPUS = "claude-opus-5-6"
NEON = "gemini-4-neon"


def timestamp(age=0):
    return lanes.format_iso_utc(NOW - timedelta(seconds=age))


def reading(five, weekly, **metadata):
    return {"five_hour_pct": five, "weekly_pct": weekly, "observed_at": timestamp(), **metadata}


class ResolverPhaseTwoTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workspace = Path(directory.name)
        self.state_path = self.workspace / lanes.WORKSPACE_STATE
        self.state_path.parent.mkdir()
        self.profile_path = self.workspace / lanes.WORKSPACE_PROFILE
        self.profile_path.write_text(profile_text(authorized_lane(SOL, "high", "codex")), encoding="utf-8")

    def resolve(self, state, **options):
        if state is not None:
            self.state_path.write_text(json.dumps(state), encoding="utf-8")
        options.setdefault("candidate", f"{SOL}:high")
        options.setdefault("unit_size", "m")
        return lanes.resolve_from_paths(workspace=self.workspace, now=NOW, **options)

    def test_05_dispatch_at_five_minute_freshness_boundary(self):
        for age in (299, 300, 301):
            with self.subTest(age=age):
                report = self.resolve({"codex": reading(99, 0, observed_at=timestamp(age))}, unit="threshold")
                self.assertFalse(report["candidate"]["dispatch_ok"])
                self.assertFalse(report["pending_unit"]["stored"])
                self.assertEqual(report["providers"]["codex"]["stale"], age == 301)

    def test_06_missing_unknown_partial_and_zero_quota_are_distinct(self):
        for state in (None, {"codex": reading(None, None)}, {"codex": reading(0, None)},
                      {"codex-test": reading(0, 0)}):
            with self.subTest(state=state):
                report = self.resolve(state, unit="unknown")
                self.assertFalse(report["candidate"]["dispatch_ok"])
                self.assertFalse(report["dispatch_ok"])
                self.assertFalse(report["pending_unit"]["stored"])
                self.assertTrue(report["candidate"]["reasons"])
        report = self.resolve({"codex": reading(0, 0)}, unit="zero")
        self.assertTrue(report["candidate"]["dispatch_ok"])
        self.assertTrue(report["pending_unit"]["stored"])
        self.assertEqual(report["candidate"]["projected_five_hour_pct"], 7)

    def test_07_fresh_stop_survives_other_stale_window(self):
        for valid, stale in (("five_hour", "weekly"), ("weekly", "five_hour")):
            with self.subTest(valid=valid):
                state = reading(0, 0, **{
                    f"{valid}_pct": 99,
                    f"{valid}_observed_at": timestamp(),
                    f"{stale}_observed_at": timestamp(301),
                })
                report = self.resolve({"codex": state})
                self.assertTrue(report["providers"]["codex"]["stale"])
                self.assertTrue(report["providers"]["codex"]["excluded"])
                self.assertTrue(any(f"{valid}_pct=99" in reason for reason in report["candidate"]["reasons"]))

    def test_07_record_burn_does_not_renew_untouched_window(self):
        state = {"codex": reading(10, 10, observed_at=timestamp(301), five_hour_source_time=timestamp(600))}
        self.state_path.write_text(json.dumps(state), encoding="utf-8")
        lanes.record_burn(self.state_path, provider="codex", model=SOL, effort="high", unit_size="m",
                          before_5h=10, after_5h=11, now=NOW)
        updated = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertEqual(updated["codex"]["observed_at"], timestamp())
        self.assertEqual(updated["codex"]["five_hour_source_time"], timestamp())
        self.assertEqual(updated["codex"]["weekly_source_time"], timestamp(301))
        report = self.resolve(None)
        self.assertTrue(report["providers"]["codex"]["stale"])
        self.assertEqual(report["providers"]["codex"]["five_hour_usable_pct"], 11)
        self.assertIsNone(report["providers"]["codex"]["weekly_usable_pct"])
        self.assertFalse(report["candidate"]["dispatch_ok"])

    def test_codex_session_log_future_source_blocks_dispatch(self):
        for source_age in (-1, 0, 600):
            with self.subTest(source_age=source_age):
                state = reading(10, 10, origin="session_log", source_time=timestamp(source_age),
                                five_hour_resets_at=timestamp(-3600), weekly_resets_at=timestamp(-86400))
                report = self.resolve({"codex": state})
                provider = report["providers"]["codex"]
                self.assertIs(provider["stale"], source_age < 0)
                self.assertIs(report["candidate"]["dispatch_ok"], source_age >= 0)
                self.assertIs(report["dispatch_ok"], source_age >= 0)
                for window in ("five_hour", "weekly"):
                    if source_age < 0:
                        self.assertIsNone(provider[f"{window}_usable_pct"])
                        self.assertIn(f"{window} state is stale (source_time is in the future)",
                                      provider["reasons"])
                    else:
                        self.assertEqual(provider[f"{window}_usable_pct"], 10)

    def test_08_rereading_stale_cache_cannot_renew_source_time(self):
        self.profile_path.write_text(profile_text(authorized_lane(OPUS, "high", "claude")), encoding="utf-8")
        for reread_age in (20, 0):
            for source_age, source_stale in ((3600, False), (60, True)):
                with self.subTest(reread_age=reread_age, source_age=source_age, source_stale=source_stale):
                    cache = reading(30, 30, origin="claude_json_cache", observed_at=timestamp(reread_age),
                                    source_time=timestamp(source_age), source_stale=source_stale)
                    report = self.resolve({"claude": cache}, candidate=f"{OPUS}:high", unit="cache")
                    self.assertTrue(report["providers"]["claude"]["stale"])
                    self.assertFalse(report["candidate"]["dispatch_ok"])
                    self.assertFalse(report["pending_unit"]["stored"])

    def test_shared_latencies_keeps_known_quota_tie_separate_from_unknown(self):
        candidates = [
            make_candidate("a-slow", pool="codex", family="openai", coding=90, latency_s=20),
            make_candidate("z-fast", pool="codex", family="openai", coding=90, latency_s=10),
            make_candidate("a-unknown", pool="gemini", family="google", coding=90, latency_s=None),
        ]
        # All three lanes are stale, so they tie on headroom as well as score.
        states, _ = lanes.parse_provider_state({
            "codex": reading(10, 10, observed_at=timestamp(301)),
            "gemini": reading(10, None, observed_at=timestamp(301)),
        }, NOW, 5)
        report = lanes.resolve_lanes(candidates, states, state_loaded=True)
        self.assertEqual([row["quota_unknown"] for row in report["ranked"]], [False, False, True])
        self.assertEqual([row["model"] for row in report["ranked"]], ["z-fast", "a-slow", "a-unknown"])

    def test_17_unsupported_weekly_counter_neither_stops_nor_projects(self):
        self.profile_path.write_text(profile_text(authorized_lane(NEON, "high", "gemini")), encoding="utf-8")
        state = reading(0, 99, supported_windows=["five_hour"], weekly_observed_at=timestamp(10 * 86400))
        report = self.resolve({"gemini": state}, candidate=f"{NEON}:high", unit="one-window")
        self.assertTrue(report["candidate"]["dispatch_ok"])
        self.assertIsNone(report["candidate"]["projected_weekly_pct"])
        self.assertIsNone(report["pending_unit"]["snapshot"]["weekly_pct"])

    def test_19_selected_account_and_shared_pool_both_constrain_dispatch(self):
        state = {"codex": reading(10, 10), "codex-test": reading(99, 10), "codex-ok": reading(0, 0)}
        self.assertTrue(self.resolve(state)["candidate"]["dispatch_ok"])
        for selection in ("codex-test", "codex-absent"):
            with self.subTest(selection=selection):
                report = self.resolve(state, account=selection, unit="disallowed")
                self.assertFalse(report["candidate"]["dispatch_ok"])
                self.assertFalse(report["pending_unit"]["stored"])
        report = self.resolve(state, account="codex-ok", unit="allowed")
        self.assertTrue(report["candidate"]["dispatch_ok"])
        self.assertEqual(report["candidate"]["account"], "codex-ok")
        self.assertEqual(report["candidate"]["projected_five_hour_pct"], 17)
        self.assertEqual(report["pending_unit"]["snapshot"]["pool"], "codex-ok")
        del state["codex"]
        self.assertTrue(self.resolve(state, account="codex-ok")["candidate"]["dispatch_ok"])
        self.assertFalse(self.resolve(state)["candidate"]["dispatch_ok"])
        state["codex"] = reading(10, 99)
        self.assertFalse(self.resolve(state, account="codex-ok")["candidate"]["dispatch_ok"])

    def test_19_dotted_account_calibration_is_used_for_its_own_projection(self):
        account = "codex-work.1"
        state = {"codex": reading(0, 0), account: reading(80, 0)}
        self.assertTrue(self.resolve(state, account=account, unit="dot-account")["pending_unit"]["stored"])
        self.assertEqual(lanes.parse_pending(json.loads(self.state_path.read_text(encoding="utf-8")))
                         ["dot-account"]["pool"], account)
        lanes.record_burn(self.state_path, provider=account, model=SOL, effort="high", unit_size="m",
                          before_5h=60, after_5h=80, now=NOW)
        report = self.resolve(None, account=account)
        self.assertTrue(report["candidate"]["projected_overflow"])
        self.assertFalse(report["candidate"]["dispatch_ok"])
        self.assertTrue(self.resolve(None)["candidate"]["dispatch_ok"])

    def test_account_unit_burn_calibration_is_used_by_resolver(self):
        account = "codex-work.1"
        state = {"codex": reading(0, 0), account: reading(10, 10)}
        before = self.resolve(state, account=account, unit="account-burn")
        self.assertTrue(before["pending_unit"]["stored"])
        self.assertEqual(before["pending_unit"]["snapshot"]["pool"], account)
        self.assertEqual(before["candidate"]["estimated_burn"]["source"], "cold_start")

        proc = run_script("resolve_lanes.py", "--workspace", str(self.workspace), "--now", timestamp(),
                          "--record-burn", "--unit", "account-burn", "--after-5h", "14",
                          "--after-weekly", "12", "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        burn = json.loads(proc.stdout)
        self.assertEqual(burn["provider"], account)
        self.assertFalse(burn["pending_cleared"])
        self.assertEqual(burn["pending_scopes"], {"codex": ["five_hour", "weekly"]})

        estimate = self.resolve(None, account=account)["candidate"]["estimated_burn"]
        self.assertEqual(estimate["source"], "lane_exact")
        self.assertEqual(estimate["samples"], 1)
        self.assertEqual(estimate["five_hour_pct"], 4)
        self.assertEqual(estimate["weekly_pct"], 2)
        self.assertEqual(self.resolve(None)["candidate"]["estimated_burn"]["source"], "cold_start")

    def write_partner_measurements(self, *model_rows):
        path = self.workspace / lanes.WORKSPACE_MEASUREMENTS
        path.write_text(
            "## Historical routing reference\n\n"
            "| Model | Provider | Coding | Reasoning | Accuracy |\n"
            "| --- | --- | --- | --- | --- |\n"
            + "".join(f"| {model} `high` | {provider} | 85 | 86 | 87 |\n" for model, provider in model_rows),
            encoding="utf-8",
        )

    def test_20_partner_claude_model_is_same_family_as_claude_author(self):
        self.write_partner_measurements((OPUS, "partner"))
        self.profile_path.write_text(
            profile_text(authorized_lane(OPUS, "high", "partner", roles=("review",))), encoding="utf-8"
        )
        report = self.resolve({"partner": reading(0, 0)}, role="review", author_family="claude",
                              candidate=f"{OPUS}:high")
        self.assertEqual(report["candidate"]["family"], "claude")
        self.assertTrue(report["recommended"]["same_family"])

    def test_20_declared_workspace_family_survives_refresh_merge(self):
        model = {"model": "partner/aurora", "provider": "partner", "released": None,
                 "url": "https://example.com/model"}
        first = refresh.normalize({"models": [{**model, "family": "claude"}]})
        later = refresh.normalize({"models": [{**model, "released": "2026-12-20"}]})
        markdown = refresh.render("# Model records", refresh.merge(first, later), None)
        candidate, = lanes.parse_workspace_observations(markdown)
        self.assertEqual(candidate["family"], "claude")
        self.assertEqual(candidate["pool"], "partner")

    def test_20_unrecognized_family_is_not_counted_as_independent_review(self):
        opaque = "partner/aurora"
        self.write_partner_measurements((opaque, "partner"), (SOL, "codex"))
        permitted = authorized_lane(opaque, "high", "partner", roles=("review",))
        sol = authorized_lane(SOL, "high", "codex", roles=("review",))
        self.profile_path.write_text(profile_text(permitted, sol), encoding="utf-8")
        state = {"partner": reading(0, 0), "codex": reading(25, 0)}
        report = self.resolve(state, role="review", author_family="claude", candidate=f"{opaque}:high")
        self.assertEqual(report["recommended"]["model"], SOL)
        self.assertFalse(report["candidate"]["cross_family"])
        self.assertIn("unknown-family", report["candidate"]["flags"])
        self.profile_path.write_text(profile_text({**permitted, "family": "anthropic"}, sol), encoding="utf-8")
        report = self.resolve(state, role="review", author_family="claude", candidate=f"{opaque}:high")
        self.assertEqual(report["candidate"]["family"], "claude")
        self.assertIn("same-family", report["candidate"]["flags"])

    def test_20_ambiguous_candidate_requires_pool_even_if_one_copy_is_blocked(self):
        self.write_partner_measurements((OPUS, "partner"), (OPUS, "claude"))
        self.profile_path.write_text(
            profile_text(authorized_lane(OPUS, "high", "partner"), authorized_lane(OPUS, "high", "claude")),
            encoding="utf-8",
        )
        for partner_usage in (0, 99):
            with self.subTest(partner_usage=partner_usage):
                state = {"partner": reading(partner_usage, 0), "claude": reading(0, 0)}
                report = self.resolve(state, candidate=f"{OPUS}:high", unit="ambiguous")
                self.assertFalse(report["candidate"]["dispatch_ok"])
                self.assertFalse(report["pending_unit"]["stored"])
                self.assertIn("ambiguous", report["candidate"]["flags"])
                markdown = lanes.render_markdown(report)
                self.assertIn("matches pools claude, partner; specify --candidate-pool", markdown)
                self.assertNotIn("not found in measurements", markdown)
        proc = run_script("resolve_lanes.py", "--workspace", str(self.workspace), "--now", timestamp(),
                          "--candidate", f"{OPUS}:high", "--candidate-pool", "claude",
                          "--unit-size", "m", "--unit", "chosen", "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertTrue(report["candidate"]["dispatch_ok"])
        self.assertEqual(report["pending_unit"]["snapshot"]["pool"], "claude")

    def test_quota_matrix_uses_both_observed_and_projected_windows(self):
        model = make_candidate(SOL, pool="codex", family="openai", coding=90)
        profile = lanes.parse_authorized_lanes(profile_text(authorized_lane(SOL, "high", "codex")))
        multipliers = {"xs": 0.25, "s": 0.55, "m": 1.0, "l": 1.9, "xl": 3.2}
        cases = product((0, 80, 89, 90, 94, 95, 99), (0, 88, 90, 95, 99), multipliers)
        for five, weekly, size in cases:
            with self.subTest(five=five, weekly=weekly, size=size):
                states, _ = lanes.parse_provider_state({"codex": reading(five, weekly)}, NOW, 5)
                report = lanes.resolve_lanes([model], states, authorized_lanes=profile,
                                             candidate=f"{SOL}:high", unit_size=size)
                expected = max(round(five + 7 * multipliers[size], 2),
                               round(weekly + 2.8 * multipliers[size], 2)) < 90
                self.assertEqual(report["candidate"]["dispatch_ok"], expected)
