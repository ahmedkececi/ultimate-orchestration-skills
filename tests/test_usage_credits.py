from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/uos-benchmarks/scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dashboard
import read_quota
import relay_state as store
import runners
from test_resolve_lanes import make_candidate, resolve_lanes as lanes
import usage_credits

FABLE, OPUS = "claude-fable-5-2", "claude-opus-5-6"


class UsageCreditTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        (self.root / "shop/.orchestration").mkdir(parents=True)
        self.ws = self.root / "shop"
        env = patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "config"), "HOME": str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        self.now = datetime.now(timezone.utc)

    def read(self, plan, fable=None, state=None):
        """The answer of Claude's quota page, as an account in provider-state.json."""
        reset = (self.now + timedelta(days=2)).isoformat()
        scope = {"model": {"id": None, "display_name": "Fable 5.2"}, "surface": None}
        answer = {"five_hour": {"utilization": 10.0, "resets_at": (self.now + timedelta(hours=2)).isoformat()},
                  "seven_day": {"utilization": 20.0, "resets_at": reset}, "seven_day_opus": None,
                  "limits": [{"kind": "session", "percent": 10, "scope": None}, {"kind": "weekly_all", "percent": 20, "scope": None},
                             *([{"kind": "weekly_scoped", "percent": fable, "resets_at": reset, "scope": scope}] if fable is not None else [])]}
        parsed = read_quota._parse_claude_utilization(answer, self.now)
        stamp = lanes.format_iso_precise(self.now)
        reading = dict(parsed, source="claude", provider="claude", origin="oauth_api", plan=plan, source_time=stamp, observed_at=stamp,
                       stale=False)
        return read_quota.apply_reading({} if state is None else state, reading)

    def lanes(self, state):
        states, _ = lanes.parse_provider_state(json.loads(json.dumps(state)), self.now, 60)
        found = lanes.resolve_lanes(
            [make_candidate(FABLE, pool="claude", family="claude", coding=90), make_candidate(OPUS, pool="claude", family="claude", coding=80)],
            states, role="coding", now=self.now)
        return found

    def test_an_own_week_is_read_and_replaces_the_need_for_credits(self):
        state = self.read("max", 61.5)
        self.assertEqual(state["claude"]["models"]["fable"]["pct"], 61.5)
        self.assertFalse(usage_credits.needed(state["claude"], FABLE))
        states, _ = lanes.parse_provider_state(state, self.now, 60)
        self.assertEqual((states["claude"]["weekly_pct"], states["claude#fable"]["weekly_pct"]), (20.0, 61.5))
        self.assertFalse(states["claude#fable"]["quota_unknown"])
        full = self.read("max", 97)["claude"]
        self.assertEqual(store._quota(store.quota_entries({"claude": full}, "claude", FABLE), "claude", self.now)[0], 97)
        self.assertEqual(store._quota(store.quota_entries({"claude": full}, "claude", OPUS), "claude", self.now)[0], 20)
        window = dashboard.read_window(usage_credits.model_entry(full, "fable"), "weekly", self.now)
        self.assertEqual(window["pct"], 97)
        # A smaller plan later has no such week any more.
        self.assertEqual(self.read("pro", state={"claude": full})["claude"]["models"], {})

    def test_only_a_plan_without_an_own_week_bills_the_model(self):
        for plan, fable, needed in (("pro", None, True), ("team", None, True), ("max", None, False), ("pro", 5, False), (None, None, False)):
            entry = self.read(plan, fable)["claude"]
            self.assertEqual(usage_credits.needed(entry, FABLE), needed, plan)
            self.assertFalse(usage_credits.needed(entry, OPUS))

    def test_the_switch_holds_for_managers(self):
        (self.ws / ".orchestration/provider-state.json").write_text(json.dumps(self.read("pro")), encoding="utf-8")
        accounts = [("claude", None, True)]
        with patch.object(store, "_accounts", return_value=accounts), patch.object(store.shutil, "which", return_value="claude"):
            store.set_credits(self.ws, True)
            store.choose_model(self.ws, "claude", FABLE)
            row = next(row for row in store.candidates(self.ws) if row["pool"] == "claude")
            self.assertEqual((row["model"], row["paid"]), (FABLE, [FABLE]))
            store.set_credits(self.ws, False)
            row = next(row for row in store.candidates(self.ws) if row["pool"] == "claude")
            self.assertEqual((row["model"], row["effort"], row["models"], row["paid"]), (OPUS, "high", [OPUS], [FABLE]))
            with self.assertRaises(store.RelayError):
                store.choose_model(self.ws, "claude", FABLE)
        self.assertFalse(store.snapshot(self.ws)["credits"])

    def test_the_switch_holds_for_workers(self):
        with self.subTest("off"):
            text = json.dumps(self.lanes(self.read("pro")), default=str)
            self.assertIn(lanes.CREDITS_OFF, text)
        usage_credits.allow(True)
        self.assertNotIn(lanes.CREDITS_OFF, json.dumps(self.lanes(self.read("pro")), default=str))
        usage_credits.allow(False)
        self.assertNotIn(lanes.CREDITS_OFF, json.dumps(self.lanes(self.read("max", 30)), default=str))

    def test_a_refusal_for_missing_credits_is_not_an_empty_quota(self):
        result = runners.Result(exit_code=1, stderr="Fable 5 requires usage credits. Switch models to go on.")
        self.assertEqual(runners.classify(result)[0], "config")

    def test_strange_answers_are_ignored(self):
        for limits in (None, 7, {}, [None, 3, {"kind": "weekly_scoped"}, {"kind": "weekly_scoped", "scope": "x", "percent": 4}]):
            self.assertEqual(usage_credits.model_windows(limits), {})
        usage_credits.path().parent.mkdir(parents=True, exist_ok=True)
        for text in ("", "[]", '{"spend": 1}'):
            usage_credits.path().write_text(text, encoding="utf-8")
            self.assertFalse(usage_credits.allowed())


if __name__ == "__main__":
    unittest.main()
