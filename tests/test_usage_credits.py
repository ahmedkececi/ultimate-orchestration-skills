from datetime import datetime, timedelta, timezone
from itertools import product
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/qb-benchmarks/scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import live_quota
import read_quota
import relay_state as store
import runners
from test_resolve_lanes import make_candidate, resolve_lanes as lanes
import usage_credits

FABLE, OPUS = "claude-fable-5-2", "claude-opus-5-6"
LOGIN = "claude||"


def row(percent, name="Fable", **fields):
    """A row as Claude's usage page sends it. Real answers were published for Max, Ultra and Team accounts."""
    return {"kind": "weekly_scoped", "group": "weekly", "percent": percent, "severity": "normal", "is_active": False,
            "scope": {"model": {"id": None, "display_name": name}, "surface": None}, **fields}


class UsageCreditTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.ws = self.root / "shop"
        (self.ws / ".orchestration").mkdir(parents=True)
        env = patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "config"), "HOME": str(self.root),
                                      "USERPROFILE": str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        self.now = datetime.now(timezone.utc).replace(microsecond=0)

    def page(self, *rows, credits=False, drop=()):
        five, week = ((self.now + timedelta(hours=hours)).isoformat() for hours in (2, 50))
        limits = [{"kind": "session", "group": "session", "percent": 10, "resets_at": five, "scope": None, "is_active": True},
                  {"kind": "weekly_all", "group": "weekly", "percent": 20, "resets_at": week, "scope": None, "is_active": False},
                  *(dict({"resets_at": week}, **item) for item in rows)]
        page = {"five_hour": {"utilization": 10.0, "resets_at": five}, "seven_day": {"utilization": 20.0, "resets_at": week},
                "seven_day_opus": None, "seven_day_sonnet": None, "limits": limits,
                "extra_usage": {"is_enabled": credits, "monthly_limit": None, "used_credits": None, "utilization": None}}
        return {key: value for key, value in page.items() if key not in drop}

    def read(self, page, plan="max", ago=0):
        """The real reader with this answer from the network."""
        now = self.now - timedelta(minutes=ago)
        with patch.object(read_quota, "_fetch_claude_live", return_value=(page, None, None)), \
                patch.object(read_quota, "_read_claude_token", return_value=("sample", plan, None), create=True):
            parsed = read_quota._parse_claude_utilization(page, now)
        stamp = lanes.format_iso_precise(now)
        return dict({key: parsed[key] for key in ("five_hour_pct", "weekly_pct", "five_hour_resets_at", "weekly_resets_at",
                                                  "resets_at", "extra_windows")},
                    **parsed["answer"], source="claude", provider="claude", origin="oauth_api", plan=plan, source_time=stamp,
                    observed_at=stamp, stale=False)

    def entry(self, *args, state=None, **kwargs):
        return read_quota.apply_reading(state or {}, self.read(*args, **kwargs))["claude"]

    def cover(self, *args, **kwargs):
        return usage_credits.cover(self.entry(*args, **kwargs), FABLE)

    def test_only_claudes_own_row_decides_never_the_name_of_the_plan(self):
        for plan, credits in product(("pro", "max", "ultra", "team", "enterprise", "free", "new_plan", None), (False, True)):
            with self.subTest(plan=plan, credits=credits):
                self.assertEqual(self.cover(self.page(credits=credits), plan), "credits")
                for used in (0, 0.4, 44, 100):
                    self.assertEqual(self.cover(self.page(row(used), credits=credits), plan), "plan")

    def test_published_answers(self):
        """Rows from public reports: unused, used, full, without most fields and with the exact percentage."""
        for item, pct in ((row(0, percent_precise=0), 0), (row(56, is_active=True), 56), (row(100, severity="critical"), 100),
                          (row(1, percent_precise=1.4), 1.4),
                          ({"kind": "weekly_scoped", "percent": 85, "scope": {"model": {"display_name": "Fable"}}}, 85),
                          ({"kind": "weekly_scoped", "percent": 9, "scope": {"model": {"id": "claude-fable-5-2", "display_name": None}}}, 9),
                          (row(30, "Claude Fable 5.2"), 30), (row(101), 100)):
            with self.subTest(item=item):
                entry = self.entry(self.page(item))
                self.assertEqual((usage_credits.cover(entry, FABLE), entry["models"]["fable"]["pct"]), ("plan", pct))
        # Rows for an app and rows of other kinds say nothing about a model.
        for item in ({"kind": "weekly_scoped", "percent": 9, "scope": {"model": None, "surface": "fable"}}, row(9, kind="weekly_all"),
                     row(9, "Opus"), {"kind": "weekly_scoped", "percent": 9, "scope": None}, None, 7):
            self.assertEqual(self.cover(dict(self.page(), limits=[item])), "credits")

    def test_without_a_full_answer_nothing_is_assumed(self):
        for page in (self.page(row(5), drop=["limits"]), dict(self.page(), limits=None)):
            self.assertEqual(self.cover(page), "unknown")
        self.assertEqual(usage_credits.cover({"plan": "max", "weekly_pct": 3}, FABLE), "unknown")
        self.assertEqual(self.cover(self.page(row(5)), ago=100), "plan")
        self.assertEqual(self.cover(self.page(row(5)), ago=130), "unknown")  # An old answer is no proof any more.
        self.assertEqual(self.cover(self.page(), ago=600), "credits")
        self.assertEqual(self.cover(self.page(row(5)), ago=-30), "unknown")  # A clock that was wrong.

    def test_a_new_model_needs_proof_and_the_known_ones_do_not(self):
        entry = self.entry(self.page(row(12, "Quill")))
        for model, by in (("claude-quill-1", "plan"), ("claude-other-1", "credits"), (FABLE, "credits"), ("claude-mythos-5", "credits"),
                          (OPUS, None), ("claude-sonnet-5-6", None), ("claude-haiku-5-5", None), ("claude-3-5-sonnet-latest", None),
                          ("sample-model", None)):
            self.assertEqual(usage_credits.cover(entry, model), by, model)

    def test_a_smaller_plan_takes_the_model_away_at_the_next_answer(self):
        state = {"claude": self.entry(self.page(row(40)), ago=20)}
        self.assertEqual(usage_credits.cover(state["claude"], FABLE), "plan")
        self.assertEqual(self.cover(self.page(), "pro", state=state), "credits")
        # An answer that arrives late does not bring it back.
        late = read_quota.apply_reading({"claude": self.entry(self.page(), "pro")}, self.read(self.page(row(40)), ago=20))
        self.assertEqual(usage_credits.cover(late["claude"], FABLE), "credits")

    def heard(self, fable=None, **windows):
        ends = self.now.timestamp() + 180000
        names = {"five_hour": 0.11, "seven_day": 0.21, **({"seven_day_overage_included": fable} if fable is not None else {})}
        live_quota.hear_claude({"unifiedWindows": {name: {"utilization": used, "resetsAt": ends} for name, used in names.items()}},
                               LOGIN, lambda: LOGIN)
        return live_quota.heard(LOGIN)

    def test_claude_code_names_the_share_with_each_answer(self):
        live_quota.publish(LOGIN, self.read(self.page(row(44)), ago=5))
        found = self.heard(0.52)
        self.assertEqual((found["five_hour_pct"], found["models"]["fable"]["pct"]), (11, 52))
        entry = read_quota.apply_reading({}, found)["claude"]
        self.assertEqual(store._quota(store.quota_entries({"claude": entry}, "claude", FABLE), "claude", self.now)[0], 52)
        self.assertEqual(store._quota(store.quota_entries({"claude": entry}, "claude", OPUS), "claude", self.now)[0], 21)

    def test_partial_numbers_never_prove_or_renew_anything(self):
        self.assertEqual(usage_credits.cover(self.heard(0.52), FABLE), "unknown")
        # The full answer was asked for before that and arrives after it.
        found = live_quota.publish(LOGIN, self.read(self.page(), "pro", ago=1))
        self.assertEqual((found["five_hour_pct"], usage_credits.cover(found, FABLE)), (11, "credits"))
        self.assertEqual(usage_credits.cover(self.heard(0.52), FABLE), "credits")
        live_quota._write("reading|" + LOGIN, self.read(self.page(row(44)), ago=119))
        found = self.heard(0.52)
        self.assertEqual(usage_credits.cover(found, FABLE), "plan")
        self.assertEqual(usage_credits.cover(found, FABLE, self.now + timedelta(minutes=5)), "unknown")

    def test_the_full_answer_is_asked_for_again_in_time(self):
        for rows, ago, due in (([row(1)], 10, False), ([row(1)], 16, True), ([], 50, False), ([], 61, True)):
            self.assertEqual(usage_credits.ask(self.read(self.page(*rows), ago=ago)), due)
            live_quota._write("reading|" + LOGIN, self.read(self.page(*rows), ago=ago))
            live_quota._write(LOGIN, {"tried": 5})
            self.heard()
            self.assertEqual(live_quota._read(LOGIN)["tried"] == 5, due)  # Otherwise the partial answer counts as a question.
        self.assertTrue(usage_credits.ask({}))

    def row_of(self, entry):
        (self.ws / ".orchestration/provider-state.json").write_text(json.dumps({"claude": entry}), encoding="utf-8")
        with patch.object(store, "_accounts", return_value=[("claude", None, True)]), \
                patch.object(store.shutil, "which", return_value="claude"):
            return next(row for row in store.candidates(self.ws) if row["pool"] == "claude")

    def test_managers(self):
        with patch.object(store, "_accounts", return_value=[("claude", None, True)]), \
                patch.object(store.shutil, "which", return_value="claude"):
            found = self.row_of(self.entry(self.page(row(44))))
            self.assertEqual((found["models"], found["paid"], found["unsure"]), ([OPUS, FABLE], [], []))
            store.choose_model(self.ws, "claude", FABLE)
            self.assertEqual((self.row_of(self.entry(self.page(row(44))))["model"], self.row_of(self.entry(self.page(row(44))))["pct"]), (FABLE, 44))
            for page, paid, unsure in ((self.page(), [FABLE], []), (self.page(drop=["limits"]), [], [FABLE])):
                found = self.row_of(self.entry(page))
                self.assertEqual((found["model"], found["effort"], found["models"], found["paid"], found["unsure"]),
                                 (OPUS, "high", [OPUS], paid, unsure))
                with self.assertRaises(store.RelayError):
                    store.choose_model(self.ws, "claude", FABLE)
                # Another change of the same account keeps the wish for Fable.
                store.switch(self.ws, "claude", True)
            self.assertEqual(self.row_of(self.entry(self.page(row(44))))["model"], FABLE)
            store.set_credits(self.ws, True)
            self.assertEqual(self.row_of(self.entry(self.page()))["models"], [OPUS, FABLE])

    def test_workers(self):
        def excluded(entry):
            states, _ = lanes.parse_provider_state(json.loads(json.dumps({"claude": entry})), self.now, 60)
            found = lanes.resolve_lanes([make_candidate(FABLE, coding=90), make_candidate(OPUS, coding=80)], states,
                                        role="coding", now=self.now)
            text = json.dumps(found, default=str)
            return lanes.CREDITS_OFF in text, lanes.CREDITS_UNKNOWN in text, "claude#fable" in states
        self.assertEqual(excluded(self.entry(self.page(row(30)))), (False, False, True))
        self.assertEqual(excluded(self.entry(self.page())), (True, False, False))
        self.assertEqual(excluded(self.entry(self.page(drop=["limits"]))), (False, True, False))
        usage_credits.allow(True)
        self.assertEqual(excluded(self.entry(self.page()))[:2], (False, False))

    def test_a_turn_stops_as_soon_as_claude_spends_credits(self):
        # Recorded from Claude Code 2.1.358 in print mode with an invented Pro account. It asked nobody.
        info = {"status": "rejected", "resetsAt": 1799008659, "rateLimitType": "seven_day", "overageStatus": "allowed",
                "isUsingOverage": True, "overageInUse": True, "unifiedWindows": {}}
        script = "import json,time;print(json.dumps({'type':'rate_limit_event','rate_limit_info':%r}),flush=True);time.sleep(%d)"
        run = lambda info, wait: runners.run(runners.Command([sys.executable, "-c", script % (info, wait)], None, b"", self.root, "claude"),
                                             timeout=30)
        result = run(info, 25)
        self.assertEqual((result.reason, runners.classify(result)[0]), ("credits", "quota"))
        self.assertLess(result.seconds, 15)
        self.assertEqual(run(dict(info, isUsingOverage=False), 0).reason, "exited")
        usage_credits.allow(True)
        self.assertEqual(run(info, 0).reason, "exited")

    def test_an_account_that_could_go_on_with_credits_keeps_five_percent(self):
        store._path(self.ws, "limits.json").parent.mkdir(parents=True, exist_ok=True)
        store._path(self.ws, "limits.json").write_text(json.dumps({"claude": {"limit": 0, "target": ""}}), encoding="utf-8")
        for credits, allow, limit in ((False, False, 0), (True, False, 5), (True, True, 0)):
            self.row_of(self.entry(self.page(credits=credits)))
            usage_credits.allow(allow)
            self.assertEqual(store.handover_limits(self.ws)["claude"]["limit"], limit)
            self.assertEqual(store.handover_limits(self.ws, saved=True)["claude"]["limit"], 0)

    def test_a_refusal_for_missing_credits_is_not_an_empty_quota(self):
        for text in ("Fable 5 requires usage credits. Switch models to go on.", "credits_required"):
            self.assertEqual(runners.classify(runners.Result(exit_code=1, stderr=text))[0], "config")

    def test_the_switch_is_off_until_the_user_turns_it_on(self):
        usage_credits.path().parent.mkdir(parents=True, exist_ok=True)
        for text in ("", "[]", '{"spend": 1}', '{"spend": "true"}'):
            usage_credits.path().write_text(text, encoding="utf-8")
            self.assertFalse(usage_credits.allowed())


if __name__ == "__main__":
    unittest.main()
