"""Weekly expiry ties, short waits and review capacity in the start decision."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from unittest.mock import patch

import _test_env  # noqa: F401

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_decision import ASTRA, OPUS, label  # noqa: E402
from test_difficulty import NOW, TABLE, RoutingCase  # noqa: E402
from test_resolve_lanes import resolve_lanes as r  # noqa: E402


class ExpiryTests(RoutingCase):
    def setUp(self):
        super().setUp()
        self.measure((TABLE[0], (*TABLE[3][:4], 92, *TABLE[3][5:])))
        self.usage(claude=10, codex=20, gemini=None)

    def reading(self, pool, **changes):
        state = self.state()
        state[pool].update(changes)
        self.put("provider-state.json", state)

    def expires(self, hours=48, weekly=75, **changes):
        self.reading("codex", weekly_pct=weekly, weekly_resets_at=(NOW + timedelta(hours=hours)).isoformat(),
                     **changes)

    def test_expiry_preserves_other_slots_and_ready(self):
        rows = [dict(model=p, effort="high", pool=p, account=None, reason_codes=["ready"])
                for p in ("codex", "claude", "gemini")]
        states = {p: {"observations": {"weekly": {"pct": 30, "resets_at": (NOW + timedelta(hours=h)).isoformat()}}}
                  for p, h in (("codex", 90), ("gemini", 10))}
        r._prefer_expiring(rows, states, {}, NOW, lambda row: None if row["pool"] == "claude" else 1)
        self.assertEqual([row["pool"] for row in rows], ["gemini", "claude", "codex"])
        self.assertEqual(rows[0]["reason_codes"], ["ready", "expires_soon"])

    def test_equivalent_startable_lane_moves_up_and_reports_prior_order(self):
        self.expires()
        report = self.resolve()
        self.assertEqual([label(row) for row in report["ranked"]], [ASTRA, OPUS])
        self.assertEqual([label(row) for row in report["order_without_expiry"]], [OPUS, ASTRA])
        row, decision = report["ranked"][0], report["decision"]
        self.assertIn("expires_soon", row["reason_codes"])
        self.assertIn("ready", decision["reason_codes"])
        self.assertIn("expires_soon", decision["reason_codes"])
        self.assertEqual(row["reason"], decision["reason"])
        self.assertIn(row["reason"], r.render_markdown(report))
        self.assertTrue(decision["can_start"])
        requested = self.resolve(candidate=OPUS)["decision"]
        self.assertEqual(label(requested["selected"]), OPUS)
        self.assertNotIn("expires_soon", requested["reason_codes"])

    def test_automatic_choice_with_a_brief_keeps_expiry_reason(self):
        import unit
        now = datetime.now(timezone.utc)
        self.reading("claude", observed_at=now.isoformat())
        self.reading("codex", observed_at=now.isoformat(), weekly_resets_at=(now + timedelta(hours=1)).isoformat())
        self.put("brief.md", "Goal: test\nSTATUS:\nRESULT:\nEVIDENCE:\nNOT DONE:\n")
        with patch.object(unit.receipt, "git", return_value=str(self.ws).encode()), \
                patch.object(unit.receipt, "commit", return_value="a" * 40):
            self.assertEqual(unit.main(["start", "--workspace", str(self.ws), "--role", "coding", "--unit", "a",
                                        "--unit-size", "xs", "--brief", ".orchestration/brief.md"]), 0)
        chosen = unit.load_units(self.ws / unit.LOG)["a"]["choice"]["chosen"]
        self.assertEqual(label(chosen), ASTRA)
        self.assertIn("expires_soon", chosen["reason_codes"])

    def test_expiry_needs_room_and_a_fresh_nearby_reset(self):
        for hours, weekly, extra in ((49, 75, {}), (48, 75.01, {}), (-1, 50, {}), (48, None, {}),
                                     (48, 50, {"observed_at": (NOW - timedelta(minutes=6)).isoformat()}),
                                     (48, 50, {"five_hour_pct": 90}), (48, 50, {"five_hour_pct": 95})):
            with self.subTest(hours=hours, weekly=weekly, extra=extra):
                self.expires(hours, weekly, **{"observed_at": NOW.isoformat(), "five_hour_pct": 20, **extra})
                report = self.resolve()
                self.assertEqual(label(report["recommended"]), OPUS)
                self.assertNotIn("expires_soon", report["decision"]["reason_codes"])
        self.expires(weekly=50, five_hour_pct=89)
        self.assertEqual(label(self.resolve(unit_size="m")["recommended"]), OPUS)

    def test_expiry_respects_quality_protection_and_permissions(self):
        self.expires()
        for mode in ("protect", "close"):
            self.put("pool-limits.json", {"codex": {"mode": mode, "until": None}})
            self.assertEqual(label(self.resolve()["recommended"]), OPUS)
        self.put("pool-limits.json", {})
        self.assertEqual(label(self.resolve(restricted_data=True)["recommended"]), OPUS)
        self.measure((TABLE[0], TABLE[3]))
        self.assertEqual(label(self.resolve()["recommended"]), OPUS)

    def test_short_wait_names_the_lane_without_changing_dispatch(self):
        reset = (NOW + timedelta(minutes=10)).isoformat()
        for pct, size in ((90, None), (95, None), (84, "m"), (94, "m")):
            with self.subTest(pct=pct, size=size):
                self.reading("claude", five_hour_pct=pct, five_hour_resets_at=reset)
                automatic = self.resolve(unit_size=size)["decision"]
                self.assertEqual((automatic["wait_seconds"], label(automatic["wait_lane"])), (600, OPUS))
                requested = self.resolve(candidate=OPUS, unit_size=size)["decision"]
                self.assertEqual(requested["wait_seconds"], 600)
                self.assertFalse(requested["can_start"])

    def test_short_wait_needs_only_a_five_hour_block(self):
        for seconds, weekly in ((601, 10), (300, 90), (300, None)):
            self.reading("claude", five_hour_pct=95, weekly_pct=weekly,
                         five_hour_resets_at=(NOW + timedelta(seconds=seconds)).isoformat())
            self.assertNotIn("wait_seconds", self.resolve(candidate=OPUS)["decision"])
        self.reading("claude", five_hour_pct=90, weekly_pct=10,
                     five_hour_resets_at=(NOW + timedelta(minutes=1)).isoformat())
        self.put("pool-limits.json", {"claude": {"mode": "protect", "until": None}})
        self.assertNotIn("wait_seconds", self.resolve(candidate=OPUS)["decision"])

    def test_high_stakes_names_a_startable_reviewer_or_warns(self):
        decision = self.resolve(candidate=OPUS, high_stakes=True, unit_size="s")["decision"]
        self.assertEqual(label(decision["review_lane"]), ASTRA)
        self.assertTrue(decision["can_start"])
        self.reading("codex", five_hour_pct=89.9)
        decision = self.resolve(candidate=OPUS, high_stakes=True, unit_size="s")["decision"]
        self.assertIsNone(decision["review_lane"])
        self.assertIn("no_review_capacity", decision["warning_codes"])
        self.assertTrue(decision["can_start"])
