"""The live screen: tabs, accounts, keys, notifications and terminal handling."""

from datetime import timedelta
import io
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_panel as base  # noqa: E402

import dashboard
import live_quota
import notify
import panel
import shared_quota
import unit

NOW = base.NOW


def reading(five, weekly, reset="2026-12-20T15:00:00Z", week="2026-12-24T12:00:00Z", at=base.READ):
    return {"status": "up", "observed_at": at, "five_hour_pct": five, "five_hour_resets_at": reset,
            "weekly_pct": weekly, "weekly_resets_at": week}


class DashboardTests(unittest.TestCase):
    setUp_panel = base.PanelTests.setUp
    log_unit = base.PanelTests.log_unit
    proof = base.PanelTests.proof

    def setUp(self):
        self.setUp_panel()
        env = patch.dict(os.environ, XDG_CONFIG_HOME=str(self.root / "config"))
        env.start()
        self.addCleanup(env.stop)
        self.pools = {"claude": reading(42, 20), "codex-private": reading(78, 55), "codex-pc1": reading(97, 60),
                      "codex-pc2": reading(35, 40, week="2026-12-21T06:00:00Z"), "codex-pc3": reading(20, 22),
                      "gemini": reading(12, 27)}
        base.write(self.state, "provider-state.json", self.pools)
        base.write(self.state, "codex-pool.json", {"thresholds": {"five_hour": 90, "weekly": 90}, "homes": [
            {"name": name, "path": str(self.root / name), "tier": tier, "expires": None}
            for name, tier in (("private", "personal"), ("pc1", "business"), ("pc2", "business"), ("pc3", "business"))]})

    def screen(self, lang="en", **options):
        screen = dashboard.Dashboard([self.ws], lang, "", True)
        screen.update(options.pop("now", NOW))
        self.assertFalse(screen.broken)
        return screen

    def text(self, screen, columns=88, height=60, now=NOW):
        rows = screen.paint(now, columns, height)
        for row in rows:
            self.assertLessEqual(dashboard.width_of(row), columns, row)
        return "\n".join(rows)

    def test_general_tab_joins_the_accounts_of_a_provider(self):
        text = self.text(self.screen())
        self.assertIn("1 General    2 Claude 1    3 Codex 4    4 Gemini 1    5 Units    6 Spend", text)
        self.assertIn("All good. 5 of 6 accounts have room.", text)
        self.assertRegex(text, r"Codex .* 58% .* 44%")  # (78 + 97 + 35 + 20) / 4
        self.assertIn("4 accounts together · 1 full".replace("·", "-"), text)
        self.assertNotIn("pc3", text)
        self.assertIn("pc2: 60% of the weekly quota is lost in 18h 00m. The manager uses it first.", text)

    def test_provider_tab_lists_each_account_with_its_own_color(self):
        screen = self.screen()
        screen.press("3", NOW)
        text = self.text(screen)
        for name in ("private", "pc1", "pc2", "pc3"):
            self.assertIn(name, text)
        self.assertRegex(text, r"pc1 .*full")
        self.assertRegex(text, r"pc2 .*next")
        self.assertIn("pc1 opens in 3h 00m. Next: pc2.", text)
        colors = [account["color"] for account in screen.data["groups"]["codex"]]
        self.assertEqual(len(set(colors)), 4)
        self.pools["codex-pc1"] = reading(1, 60)
        base.write(self.state, "provider-state.json", self.pools)
        screen.update(NOW)
        self.assertEqual([account["color"] for account in screen.data["groups"]["codex"]], colors)

    def test_an_account_with_a_running_unit_is_in_use(self):
        unit.append_event(self.ws / unit.LOG, "u1", "started", time="2026-12-20T11:49:00Z", target="api",
                          lane={"model": "gpt-6.3-astra", "effort": "high", "pool": "codex", "runner": "codex"},
                          account="codex-pc3", role="coding", base="a" * 40, owned=["src"])
        screen = self.screen()
        self.assertIn("now * pc3", self.text(screen))
        screen.press("3", NOW)
        text = self.text(screen)
        self.assertRegex(text, r"pc3 .*in use")
        self.assertRegex(text, r"u1 +Astra 6.3 - pc3 .*11m")

    def test_old_and_missing_readings(self):
        self.pools["gemini"] = {"status": "up"}
        base.write(self.state, "provider-state.json", self.pools)
        later = NOW + timedelta(hours=1)
        text = self.text(self.screen(now=later), now=later)
        self.assertIn("The readings are old. Press r to read the quota.", text)
        self.assertIn("read 1h 03m ago", text)
        self.assertIn("no reading", text)
        reset = NOW + timedelta(hours=4)
        found = dashboard.read_window(self.pools["claude"], "five_hour", reset)
        self.assertEqual((found["pct"], found["reset"]), (0.0, None))

    def test_codex_reset_estimate_does_not_clear_a_later_counter(self):
        entry = dict(reading(None, 97, reset="2026-12-20T11:59:00Z"), origin="session_log")
        self.assertEqual(dashboard.read_window(entry, "five_hour", NOW)["pct"], 0)
        self.assertEqual(dashboard.read_window(entry, "weekly", NOW)["pct"], 97)
        cached = dict(entry, origin="codexbar_cache")
        self.assertEqual(dashboard.read_window(cached, "five_hour", NOW, "codex")["pct"], 0)
        self.assertIsNone(dashboard.read_window(cached, "five_hour", NOW, "claude")["pct"])
        entry.update(five_hour_pct=96, source_time=NOW.isoformat())
        self.assertEqual(dashboard.read_window(entry, "five_hour", NOW)["pct"], 96)

    def test_pace_needs_ten_minutes_and_ends_before_the_window(self):
        for name in ("codex-pc1", "codex-pc2", "codex-pc3"):
            del self.pools[name]
        self.pools["codex-private"] = reading(40, 5, at="2026-12-20T11:27:00Z")
        base.write(self.state, "provider-state.json", self.pools)
        screen = self.screen()
        self.assertNotIn("At this pace", self.text(screen))
        self.pools["codex-private"] = reading(70, 6)
        base.write(self.state, "provider-state.json", self.pools)
        screen.update(NOW)
        self.assertIn("At this pace Codex lasts 30m.", self.text(screen))

    def test_unit_page_shows_files_proof_and_cost(self):
        self.log_unit("u1", "accepted")
        self.proof("u1")
        screen = self.screen()
        screen.costs = {self.ws: {"u1": {"usd": 1.4, "tokens": 1200000, "shared": False}}}
        screen.go("jobs")
        self.assertIn("$1.40", self.text(screen))
        files = [("src/a.py", "48", "12"), ("src/new.py", "", "")]
        with patch.object(dashboard, "job_details", return_value=(files, dashboard.job_details(screen.data["jobs"][0])[1])):
            screen.press("enter", NOW)
        text = self.text(screen)
        for part in ("1.2M tokens", "+48 -12", "src/new.py", "new", "v test", "proven", "esc back"):
            self.assertIn(part, text)
        screen.press("esc", NOW)
        self.assertIn("Done today", self.text(screen))

    def reserve(self, uid, **fields):
        unit.append_event(self.ws / unit.LOG, uid, "started", time="2026-12-20T11:49:00Z", target="api",
                          lane={"model": "gpt-6.3-astra", "effort": "high", "pool": "codex", "runner": "codex"},
                          account="codex-pc3", role="coding", base="a" * 40, owned=["src"], reservation_only=True, **fields)

    def test_each_stage_has_its_own_place(self):
        base.write(self.state, "target-rejects.json", {"db": {"status": "PARKED", "events": [], "rejects": [
            {"type": "scope", "date": "2026-12-20", "unit": "old", "reason": "Two ways to migrate"}]}})
        self.reserve("held")
        screen = self.screen()
        self.assertNotIn("in use", self.text(screen))
        screen.go("jobs")
        text = self.text(screen)
        self.assertIn("Nothing here now.", text)
        self.assertRegex(text, r"Reserved -+ 1 [\s\S]*held +start not confirmed")
        self.reserve("begun")
        unit.append_event(self.ws / unit.LOG, "begun", "launched", time=base.READ)
        self.log_unit("finished")
        self.reserve("risky", high_stakes=True)
        unit.append_event(self.ws / unit.LOG, "risky", "finished", time=base.READ)
        self.log_unit("good", "accepted")
        screen.update(NOW)
        self.assertEqual([(item["kind"], item["id"]) for item in screen.data["jobs"]], [
            ("running", "begun"), ("reserved", "held"), ("check", "finished"), ("review", "risky"), ("waiting", "db"),
            ("done", "good")])
        self.assertEqual((NOW - screen.data["jobs"][0]["start"]).total_seconds(), 180)
        self.text(screen)
        screen.pick = [target[1][1] for target in screen.targets].index("db")
        screen.press("enter", NOW)
        self.assertIn("Two ways to migrate", self.text(screen))

    def test_unit_page_explains_the_unit_and_cuts_long_lists(self):
        choice = {"chosen": {"model": "gpt-6.3-astra", "effort": "high", "pool": "codex", "score": 88, "headroom": 61.0,
                             "reason_codes": ["expires_soon"]},
                  "others": [{"model": "demo", "effort": "low", "pool": "claude", "score": 80, "headroom": 9.0,
                              "reason_codes": ["deprioritized"]}]}
        self.reserve("u1", choice=choice, brief="brief.md", notes=[f"note {n}" for n in range(17)])
        (self.ws / "brief.md").write_text("Goal: Faster search", encoding="utf-8")
        unit.append_event(self.ws / unit.LOG, "u1", "finished", time=base.READ)
        unit.append_event(self.ws / unit.LOG, "u1", "review", time=base.READ, review={
            "model": "claude-opus-5-6", "effort": "high", "family": "claude", "scope": "pass", "quality": "fail",
            "fingerprints": {}, "note": "Test the empty case"})
        before = base.tree(self.ws)
        for lang, words in (("en", ("Goal: Faster search", "Score 88, 61% quota left.", "Equal in quality",
                                    "Not chosen: demo:low (claude).", "claude-opus-5-6:high  scope passed, quality failed",
                                    "2 more", "Next command")),
                            ("tr", ("Faster search", "Puan 88", "Kalite", "2 tane daha", "Sonraki komut"))):
            screen = self.screen(lang)
            screen.ascii = False
            screen.go("jobs")
            self.text(screen)
            files = [(f"src/{n}.py", "1", "0") for n in range(17)]
            with patch.object(dashboard, "job_details", return_value=(files, None)):
                screen.press("enter", NOW)
            text = self.text(screen, height=90)
            for word in (*words, "Test the empty case", "src/14.py", "note 14", "git diff " + "a" * 40):
                self.assertIn(word, text)
            for word in ("src/15.py", "note 15"):
                self.assertNotIn(word, text)
        self.assertEqual(base.tree(self.ws), before)
        self.assertEqual(dashboard.choice_lines({"chosen": 7}, "en"), [])

    def test_accepted_without_review_does_not_say_review_due(self):
        for state, fields in (("waived", {"review_waived": "checked"}), ("not-reviewed", {"review_mode": "off"})):
            with self.subTest(state=state):
                (self.ws / unit.LOG).unlink(missing_ok=True)
                self.reserve("u1", high_stakes=True)
                unit.append_event(self.ws / unit.LOG, "u1", "result", time=base.READ, result="accepted", **fields)
                screen = self.screen()
                screen.go("jobs")
                self.text(screen)
                with patch.object(unit, "unit_changes", return_value=({}, {})):
                    screen.press("enter", NOW)
                text = self.text(screen)
                self.assertIn(screen.t(state), text)
                self.assertNotIn("review due", text)

    def test_weekly_quota_per_day(self):
        text = self.text(self.screen())
        self.assertIn("18% a day until the reset", text)  # (90 - 20) / 4 days
        self.assertIn("about", text)
        screen = self.screen()
        groups = screen.data["groups"]
        self.assertEqual(dashboard.daily(groups["claude"], NOW), ("per day", 17.5))
        soon = [account for account in groups["codex"] if account["name"] == "pc2"]
        self.assertEqual(dashboard.daily(soon, NOW), ("per rest", 50))  # Not 67% a day for the last 18 hours.
        self.assertEqual(dashboard.daily(groups["codex"], NOW), ("per group", (8.75 + 7.5 + 50 + 17) / 4))
        soon[0]["flag"] = "closed"
        self.assertIsNone(dashboard.daily(soon, NOW))
        self.assertIsNone(dashboard.daily(groups["claude"], NOW + timedelta(days=5)))
        groups["claude"][0]["windows"]["weekly"]["age"] = dashboard.OLD + 1
        self.assertIsNone(dashboard.daily(groups["claude"], NOW))

    def test_budgets_and_queue(self):
        self.assertNotIn("Queue", self.text(self.screen()))
        rows = [{"pool": "lab", "name": "lab", "spent": 27.0, "limit": 50.0, "unit": "USD", "pct": 54.0, "period": "total"},
                {"pool": "words", "name": "words", "spent": 23000, "limit": 25000, "unit": "tokens", "pct": 92.0,
                 "period": "2026-12"}]
        base.write(self.state, "work-queue.json", {"units": [{"unit": f"next-{n}", "after": ["x"]} for n in range(6)]})
        with patch.object(unit.connect_ai, "budgets", return_value=rows), \
                patch.object(unit.connect_ai, "load", return_value={"lab": {"auto_name": "lab"}, "words": {"auto_name": "words"}}):
            screen, turkish = self.screen(), self.screen("tr")
        text = self.text(screen)
        for part in ("27 / 50 USD, 54%  in total", "23K / 25K tokens, 92%", "next-3  after x", "2 more"):
            self.assertIn(part, text)
        self.assertIn("27 / 50 USD, %54", self.text(turkish))
        self.assertNotIn("next-4", text)
        self.assertEqual([row[-2][1] for row in screen.budget_rows(20)],
                         [dashboard.COLORS["white"], dashboard.COLORS["red"]])
        self.text(screen, 60)
        for name in ("work-queue.json", "ai-connections.json"):
            (self.state / name).write_text("{", encoding="utf-8")
        text = self.text(self.screen())
        self.assertIn("The API budgets cannot be read.", text)
        self.assertIn("The queue cannot be read.", text)

    def test_large_amounts_are_short(self):
        for lang, tokens, money in (("en", "1.6M / 2M", "9,999.50 / 12.5K USD"), ("tr", "1,6M / 2M", "9.999,50 / 12,5K USD")):
            screen = self.screen(lang)
            row = {"label": "lab", "pct": 82.0, "period": "total"}
            screen.data["budgets"] = [{**row, "spent": 1640000, "limit": 2000000, "unit": "tokens"},
                                      {**row, "spent": 9999.5, "limit": 12500.0, "unit": "USD"}]
            text = self.text(screen)
            self.assertIn(tokens, text)
            self.assertIn(money, text)
        self.assertEqual([self.screen().usd(value) for value in (1.4, 1003, 9999, 12500)], ["$1.40", "$1,003", "$9,999", "$12.5K"])

    def test_connections_have_the_name_of_their_ai(self):
        base.write(self.state, "ai-connections.json", {
            "lab": base.connection(name="Night shift for all shop"), "spare": base.connection("claude-opus-5-6")})
        base.write(self.state, "provider-state.json", {**self.pools, "spare": reading(30, 10)})
        for uid, pool, finish in (("u1", "lab", None), ("u2", "spare", None), ("u3", "lab", base.READ)):
            path, lane = self.ws / unit.LOG, {"model": "demo", "effort": "high", "pool": pool, "runner": "claude"}
            unit.append_event(path, uid, "started", time="2026-12-20T11:49:00Z", target="api", lane=lane, account=pool,
                              role="coding", base="a" * 40, owned=["src"], choice={"chosen": {}, "others": [
                                  {"model": "demo", "effort": "low", "pool": "spare", "reason_codes": ["deprioritized"]}]})
            if finish:
                unit.append_event(path, uid, "finished", time=finish)
        before = base.tree(self.ws)
        screen = self.screen()
        self.assertEqual([account["name"] for account in screen.data["groups"]["other"]], ["Claude-1"])
        text = self.text(screen, 110)
        self.assertRegex(text, r"u1 +demo - Night shift for all shop ")
        self.assertRegex(text, r"u2 +demo - Claude-1 ")
        screen.go("jobs")
        self.assertRegex(self.text(screen, 110), r"u3 .*demo - Night shift for all shop")
        screen.pick = [target[1][1] for target in screen.targets].index("u3")
        screen.press("enter", NOW)
        text = self.text(screen, 110)
        self.assertIn("demo - Night shift for all shop", text)
        self.assertIn("Not chosen: demo:low (Claude-1).", text)
        self.assertEqual(base.tree(self.ws), before)
        (self.state / "ai-connections.json").write_text("{", encoding="utf-8")
        self.assertIn("spare", [account["name"] for account in self.screen().data["groups"]["other"]])

    def test_a_connection_name_does_not_hide_the_model_or_the_state(self):
        base.write(self.state, "ai-connections.json", {"lab": base.connection(name="Night shift for all shop")})
        lane = {"model": "claude-opus-5-6", "effort": "high", "pool": "lab", "runner": "claude"}
        for uid in ("checkout-page", "ended", "risky"):
            unit.append_event(self.ws / unit.LOG, uid, "started", time="2026-12-20T11:49:00Z", target="api", lane=lane,
                              account="lab", role="coding", base="a" * 40, owned=["src"], high_stakes=uid == "risky")
            if uid != "checkout-page":
                unit.append_event(self.ws / unit.LOG, uid, "finished", time=base.READ)
        screen = self.screen()
        screen.costs = {self.ws: {"ended": {"usd": 1.4, "tokens": 1200, "shared": False}}}
        text = self.text(screen, 80)
        for uid in ("checkout-page", "ended", "risky"):
            self.assertRegex(text, uid + r" .*Night shift")
        screen.go("jobs")
        text = self.text(screen, 80)
        for row in (r"checkout-page +Opus 5.6 - Night shift", r"ended .*waiting for the result.*Opus 5.6  \$1.40 - Night",
                    r"risky .*review due  Opus 5.6 - Night"):
            self.assertRegex(text, row)
        screen.pick = [target[1][1] for target in screen.targets].index("risky")
        screen.press("enter", NOW)
        text = self.text(screen, 60)
        for part in ("Opus 5.6 - Night shift for all shop", "review due", "took"):
            self.assertIn(part, text)

    def test_an_expired_sign_in_explains_an_old_reading(self):
        later = NOW + timedelta(hours=1)
        login = live_quota.login_name("claude")
        live_quota.publish(login, {"source_time": base.READ})
        self.assertNotIn("expired", self.text(self.screen(now=later), now=later))
        with patch.object(live_quota.time, "time", return_value=later.timestamp()):
            live_quota.note(login, None, sign_in="expired")
        self.assertNotIn("expired", self.text(self.screen()))  # The reading is still fresh.
        for tab in ("1", "2"):
            screen = self.screen(now=later)
            screen.press(tab, later)
            text = " ".join(self.text(screen, now=later).split())
            self.assertIn("The terminal sign-in of Claude has expired", text)
            self.assertIn("send a short message", text)
        self.assertIn("Terminalde “claude” yazıp", " ".join(self.screen("tr", now=later).reasons("claude")))
        self.pools["claude"] = reading(1, 2, at=(later + timedelta(minutes=1)).isoformat())
        base.write(self.state, "provider-state.json", self.pools)
        after = later + timedelta(hours=1)
        self.assertEqual(self.screen(now=after).reasons("claude"), [])  # Renewed since then.

    def test_an_unanswered_question_explains_an_old_reading_of_codex_and_gemini(self):
        later = NOW + timedelta(hours=1)
        for provider, command in (("gemini", "agy login"), ("codex", "codex login")):
            self.pools[provider] = reading(5, 5)
        base.write(self.state, "provider-state.json", self.pools)
        (self.state / "codex-pool.json").unlink()
        base.write(self.state, "project-profile.md", "")
        with patch.object(dashboard.unit, "login_of", side_effect=lambda ws, key: f"{key.partition(':')[0]}|x|"):
            for provider, command in (("gemini", "agy login"), ("codex", "codex login")):
                with self.subTest(provider):
                    account = {"provider": provider, "key": provider, "windows": self.screen().data["groups"][provider][0]["windows"]}
                    with patch.object(dashboard, "age_of", return_value=3600), patch.object(
                            dashboard, "newest", return_value=NOW.timestamp()):
                        self.assertIsNone(dashboard.why_old(account, self.ws))
                        with patch.object(live_quota.time, "time", return_value=later.timestamp()):
                            live_quota.note(f"{provider}|x|", None)
                        self.assertEqual(dashboard.why_old(account, self.ws), "no answer " + provider)
                        for words in (dashboard.EN, dashboard.TR):
                            self.assertIn(command, words["no answer " + provider])
                        live_quota.note(f"{provider}|x|", [1, 2])
                        self.assertIsNone(dashboard.why_old(account, self.ws))

    def test_old_codex_rows_without_a_list_are_explained_and_offered(self):
        (self.state / "codex-pool.json").unlink()
        base.write(self.state, "project-profile.md", "")
        before = (self.state / "provider-state.json").read_bytes()
        later = NOW + timedelta(days=8)
        found = [{"pool": "codex", "name": name, "folder": str(self.root / name), "own": name != "main", "tier": "personal"}
                 for name in ("main", "pc1", "pc2")]
        with patch.object(dashboard.logins, "find", return_value=found):
            self.assertEqual(self.screen().reasons("codex"), [])  # Another tool can keep these rows fresh.
            screen = self.screen(now=later)
            text = " ".join(self.text(screen, now=later).split())
            self.assertIn("Quebee cannot read pc1, pc2, pc3, private again", text)
            self.assertIn("Signed in on this computer: main, pc1, pc2.", text)
            self.assertIn("“Codex hesaplarımı bu projeye ekle”", " ".join(self.screen("tr", now=later).reasons("codex")))
        with patch.object(dashboard.logins, "find", return_value=found[:1]):
            self.assertEqual(len(self.screen(now=later).reasons("codex")), 1)  # Nothing to add.
        self.assertFalse((self.state / "codex-pool.json").exists())
        self.assertEqual((self.state / "provider-state.json").read_bytes(), before)

    def test_an_old_row_that_left_the_codex_list_is_explained(self):
        self.pools["codex-former"] = reading(5, 5)
        base.write(self.state, "provider-state.json", self.pools)
        reasons = self.screen(now=NOW + timedelta(days=8)).reasons("codex")
        self.assertEqual(reasons, ["Quebee does not read former again, because it is not on this project's list of Codex accounts."])

    def test_a_connection_is_not_a_codex_seat(self):
        base.write(self.state, "ai-connections.json", {"codex-gateway": base.connection(name="Office gateway")})
        base.write(self.state, "provider-state.json", {**self.pools, "codex-gateway": reading(30, 10)})
        base.write(self.ws, dashboard.LIMITS_FILE, {"codex": {"mode": "close", "until": None}})
        unit.append_event(self.ws / unit.LOG, "u1", "started", time="2026-12-20T11:49:00Z", target="api",
                          lane={"model": "demo", "effort": "high", "pool": "codex-gateway", "runner": "codex"},
                          account="codex-gateway", role="coding", base="a" * 40, owned=["src"])
        screen = self.screen()
        groups = screen.data["groups"]
        self.assertEqual({account["name"] for account in groups["codex"]}, {"pc1", "pc2", "pc3", "private"})
        self.assertEqual([(account["name"], account["flag"]) for account in groups["other"]], [("Office gateway", "")])
        self.assertEqual([(item["provider"], item["connection"]) for item in screen.data["jobs"]], [("other", "Office gateway")])
        frame = panel.Panel([self.ws]).frame(NOW, 100)
        self.assertNotRegex(frame, r"Office gateway.*closed")
        self.assertRegex(frame, r"codex-pc1.*closed")

    def test_a_long_connection_name_fits_in_the_budget_row(self):
        screen = self.screen()
        screen.data["budgets"] = [{"label": "Night shift for all shop", "spent": 27, "limit": 50, "unit": "USD", "pct": 54,
                                   "period": "total"}]
        for columns in (60, 88):
            self.assertIn("Night shift for all shop ", self.text(screen, columns))

    def test_a_notice_for_each_unit_here(self):
        screen = self.screen()
        screen.settings["notify"] = True

        def notices():
            with patch.object(notify, "send") as send:
                screen.update(NOW)
            for call in send.call_args_list:
                self.assertEqual(call.kwargs["cwd"], self.ws)
            return [call.args for call in send.call_args_list]

        self.log_unit("private-name", "rejected")
        self.assertEqual(notices(), [("Quebee · alpha", "private-name is done: rejected")])
        self.log_unit("u3", "accepted")
        self.log_unit("u4", "accepted")
        base.write(self.state, "target-rejects.json", {"db": {"status": "PARKED", "rejects": [], "events": []}})
        self.assertEqual(notices(), [("Quebee · alpha", "db is waiting for you"), ("Quebee · alpha", "u3 is done: accepted  stale"),
                                     ("Quebee · alpha", "u4 is done: accepted  stale")])
        self.log_unit("u5")
        self.assertEqual(notices(), [("Quebee · alpha", "u5 is done: To be checked")])
        unit.append_event(self.ws / unit.LOG, "u5", "note", high_stakes=True)  # Another list, but no news.
        self.assertEqual(notices(), [])
        unit.append_event(self.ws / unit.LOG, "u5", "result", time=base.READ, result="rejected")
        self.assertEqual(notices(), [("Quebee · alpha", "u5 is done: rejected")])

    @unittest.skipIf(os.name == "nt", "the command is for a POSIX shell")
    def test_the_next_command_can_be_copied_from_the_screen(self):
        words = ["git", "diff", "a" * 40, "--", "src/ölçüm.py", "src/it's " + "ğ" * 90 + "/x.py", "docs"]
        self.reserve("u1")
        screen = self.screen()
        screen.go("jobs")
        self.text(screen)
        screen.press("enter", NOW)
        screen.opened[3]["next"] = shlex.join(words)
        for columns in (40, 60, 88, 130):
            for color in ("", "256"):
                screen.color = color
                rows = [re.sub(r"\x1b\[[0-9;]*[mK]", "", row) for row in screen.paint(NOW, columns, 90)]
                copied = rows[next(i for i, row in enumerate(rows) if "Next command" in row) + 1:-2]
                for row in copied:
                    self.assertLessEqual(dashboard.width_of(row), columns)
                command = "\n".join(copied).replace("git diff", "printf '%s\\n' git diff", 1)
                done = subprocess.run(["sh", "-c", command], capture_output=True, check=True)
                self.assertEqual(done.stdout.decode().splitlines(), words, (columns, color))

    def test_spend_tab(self):
        screen = self.screen()
        screen.go("spend")
        self.assertIn("Adding up the logs", self.text(screen))
        screen.report = {"today": "2026-12-20", "days": 30, "unpriced": {"odd": 5}, "unread": 0, "sessions": [], "entries": [
            ["2026-12-20", "claude", "", "claude-opus-5-6", 3.0, 10], ["2026-12-15", "codex", "pc1", "gpt-6.3-astra", 1000.0, 10]]}
        text = self.text(screen)
        for part in ("Today $3.00", "Last 7 days $1,003", "Opus 5.6", "Astra 6.3", "Without a price, left out: odd"):
            self.assertIn(part, text)
        screen.press("d", NOW)
        self.assertNotIn("Astra 6.3", self.text(screen))

    def test_sizes_languages_and_scrolling(self):
        for number in range(12):
            self.log_unit(f"unit-{number}", "accepted")
        for lang in ("en", "tr"):
            screen = self.screen(lang)
            for tab in screen.tabs():
                screen.go(tab)
                for columns, height in ((40, 10), (60, 24), (88, 40), (200, 60)):
                    self.assertLessEqual(len(self.text(screen, columns, height).split("\n")), height)
        screen.go("jobs")
        for _ in range(11):
            self.text(screen, 80, 16)
            screen.press("down", NOW)
        self.assertIn("unit-9", self.text(screen, 80, 16))
        self.assertTrue(self.text(screen, 80, 16).isascii() or screen.lang == "tr")

    def test_long_names_are_not_cut_without_a_mark(self):
        for uid, seat in (("payment-provider-test", "codex-private"), ("u2", "codex-pc2")):
            unit.append_event(self.ws / unit.LOG, uid, "started", time="2026-12-20T11:49:00Z", target="api",
                              lane={"model": "gpt-6.3-astra", "effort": "high", "pool": "codex", "runner": "codex"},
                              account=seat, role="coding", base="a" * 40, owned=["src"])
        screen = self.screen()
        for columns in (88, 70):
            text = self.text(screen, columns)
            self.assertIn("payment-provider-test", text)
            self.assertRegex(text, r"payment-provider-test +(Astra 6.3 - )?private ")
            self.assertNotIn("~", text)
        text = self.text(screen, 60)
        self.assertRegex(text, r"payment-provi.*~ +private|payment-provider-test +private")

    def test_words_exist_in_both_languages(self):
        self.assertEqual(dashboard.EN.keys(), dashboard.TR.keys())
        for key, text in dashboard.EN.items():
            self.assertEqual(sorted(dashboard.re.findall(r"{\w+}", text)),
                             sorted(dashboard.re.findall(r"{\w+}", dashboard.TR[key])), key)

    def test_notifications_are_off_until_the_user_turns_them_on(self):
        screen = self.screen()
        with patch.object(notify, "send", return_value=True) as send:
            self.log_unit("u1", "accepted")
            screen.update(NOW)
            send.assert_not_called()
            screen.press("n", NOW)
            send.reset_mock()
            screen.update(NOW)
            send.assert_not_called()
            self.log_unit("u2", "rejected")
            screen.update(NOW)
            send.assert_called_once_with("Quebee · alpha", "u2 is done: rejected", cwd=self.ws)
            self.log_unit("u3", "accepted")
            self.log_unit("u4", "accepted")
            screen.update(NOW)
            send.assert_called_with("Quebee · alpha", "u4 is done: accepted  stale", cwd=self.ws)
        self.assertTrue(dashboard.load_settings()["notify"])
        with patch.object(notify, "send", return_value=False):
            other = self.screen()
            other.press("n", NOW)
            other.press("n", NOW)
        self.assertFalse(other.settings["notify"])
        self.assertEqual(other.message, "This system has no notifier.")

    def test_notification_text_is_never_part_of_a_script(self):
        text = '"; touch /tmp/x; $(id)'
        argv, _ = notify.command("Quebee", text, "darwin")
        self.assertEqual(argv[-2:], ["Quebee", text])
        argv, env = notify.command("Quebee", text, "win32")
        self.assertNotIn(text, " ".join(argv))
        self.assertEqual(env["QUEBEE_NOTIFY_BODY"], text)
        with patch.object(notify.shutil, "which", return_value=None):
            self.assertIsNone(notify.command("Quebee", text, "linux"))

    def test_while_you_were_away(self):
        self.log_unit("u1", "accepted")
        base.write(self.state, "target-rejects.json", {"db": {"status": "PARKED", "rejects": [], "events": []}})
        self.assertEqual(self.screen().away, "")
        digest = shared_quota._digest(str(self.ws))
        dashboard.save_settings({"notify": False, "seen": {digest: "2026-12-20T03:00:00Z"}})
        screen = self.screen()
        self.assertEqual(screen.away, "While you were away: 1 done, 1 waiting for you.")
        screen.press("down", NOW)
        self.assertEqual(screen.away, "")
        dashboard.save_settings({"notify": False, "seen": {digest: "2026-12-20T11:58:00Z"}})
        self.assertEqual(self.screen().away, "")

    def test_bad_state_keeps_the_last_good_screen(self):
        screen = self.screen()
        (self.state / "provider-state.json").write_text("{", encoding="utf-8")
        screen.update(NOW)
        text = self.text(screen)
        self.assertIn("Invalid state. This is the last good screen.", text)
        self.assertIn("Codex", text)

    def test_the_screen_changes_no_project_file(self):
        self.log_unit("u1", "accepted")
        before = base.tree(self.ws)
        screen = self.screen()
        for key in ("2", "3", "right", "left", "5", "enter", "esc", "6", "d", "w"):
            screen.press(key, NOW)
            self.text(screen)
        self.assertEqual(base.tree(self.ws), before)

    def test_gemini_uses_the_paced_reader_while_paused_or_hidden(self):
        screen = self.screen()
        screen.watch.used = {"gemini||"}
        with patch.object(dashboard.live_quota, "Gemini") as client, patch.dict(os.environ, GEMINI_DAEMON_DIR=""):
            for looking in (True, False):
                screen.next_quota = 100
                client.paused.return_value = looking
                screen.check_gemini(looking)
                self.assertEqual(screen.next_quota, 0)
            client.assert_not_called()

    def test_refresh_reads_every_listed_account(self):
        def read(ws, key, ask, now):
            if key == "codex-pc1":
                raise unit.read_quota.QuotaError("no answer")

        with patch.object(unit, "keep_fresh", side_effect=read) as fresh:
            self.assertEqual(dashboard.refresh([self.ws]), ["codex-pc1"])
        self.assertEqual({call.args[1] for call in fresh.call_args_list}, set(self.pools))
        self.assertTrue(all(call.kwargs == {"ask": True, "now": True} for call in fresh.call_args_list))

    def test_local_refresh_only_reads_local_files(self):
        with patch.object(unit, "refresh_quota") as live, patch.object(unit, "keep_fresh") as local:
            self.assertEqual(dashboard.refresh([self.ws], ask=False), [])
            live.assert_not_called()
            self.assertEqual({call.args[1] for call in local.call_args_list}, set(self.pools))
            self.assertTrue(all(call.kwargs["ask"] is False for call in local.call_args_list))

    def test_local_refresh_does_not_ask_unlisted_accounts(self):
        login = dict(pool="codex", folder=str(self.root / "spare"), own=True, name="spare")
        with patch.object(dashboard, "listed_keys", return_value=[]), patch.object(dashboard, "watched", return_value=[]), \
                patch.object(dashboard.logins, "find", return_value=[login]), \
                patch.object(dashboard.logins, "read_paced", return_value={}) as ask, patch("sys.stdout", io.StringIO()):
            dashboard.main(["--refresh", "--local", "--unlisted", "--workspace", str(self.root)])
            ask.assert_not_called()

    def test_colors_for_terminals_without_true_color(self):
        self.assertEqual(dashboard.nearest((255, 0, 0)), 196)
        self.assertEqual(dashboard.nearest((18, 21, 27)), 233)
        self.assertEqual(dashboard.color_mode(False, {"TERM_PROGRAM": "Apple_Terminal"}, False), "256")
        self.assertEqual(dashboard.color_mode(False, {"COLORTERM": "truecolor"}, False), "true")
        self.assertEqual(dashboard.color_mode(False, {"NO_COLOR": "1", "COLORTERM": "truecolor"}, False), "")
        self.assertEqual(dashboard.color_mode(False, {"NO_COLOR": ""}, True), "true")

    def test_keys(self):
        for raw, key in ((b"", "q"), (b"\r", "enter"), (b"j", "j")):
            with patch("sys.stdin"), patch("os.name", "posix"), patch("select.select", return_value=([1], [], [])), \
                    patch("os.read", return_value=raw):
                self.assertEqual(dashboard.read_key(0), key)
        with patch("sys.stdin"), patch("os.name", "posix"), patch("select.select", return_value=([1], [], [])), \
                patch("os.read", side_effect=[b"\x1b", b"[C"]):
            self.assertEqual(dashboard.read_key(0), "right")
        with patch("sys.stdin"), patch("os.name", "posix"), patch("os.read", return_value=b"\x1b"), \
                patch("select.select", side_effect=[([1], [], []), ([], [], [])]):
            self.assertEqual(dashboard.read_key(0), "esc")

    def test_todo_keys_add_and_confirm_only_the_selected_item(self):
        import todo

        todo.add(self.ws, "First")
        todo.add(self.ws, "Second")
        screen = self.screen()
        self.assertIn("To do", self.text(screen))
        screen.press("t", NOW)
        self.text(screen, 60)
        screen.press("down", NOW)
        screen.press("enter", NOW)
        self.assertIn("Start this now?", self.text(screen, 60))
        screen.press("n", NOW)
        self.assertEqual(todo.items(self.ws)[1]["state"], "ready")
        with patch("todo.installed_clients", return_value=[]):
            screen.press("enter", NOW)
            screen.press("y", NOW)
        self.assertEqual(todo.items(self.ws)[1]["state"], "in_progress")
        self.assertIn("asked for", self.text(screen))
        screen.press("d", NOW)
        self.text(screen)
        screen.press("x", NOW)
        self.assertIn("Drop this item?", self.text(screen))
        screen.press("y", NOW)
        screen.press("a", NOW)
        for key in ("q", "ğ", "x", "\x7f", "enter"):
            screen.press(key, NOW)
        self.assertEqual([(r["text"], r["state"]) for r in todo.items(self.ws)],
                         [("First", "parked"), ("Second", "done"), ("qğ", "ready")])
        screen.press("esc", NOW)
        self.assertEqual(screen.tab, "general")

    def test_a_turkish_letter_is_one_key(self):
        with patch("sys.stdin"), patch("os.name", "posix"), patch("select.select", return_value=([1], [], [])), \
                patch("os.read", side_effect=[b"\xc4", b"\x9f"]):
            self.assertEqual(dashboard.read_key(0), "ğ")

    def test_terminal_cleanup(self):
        old = signal.getsignal(signal.SIGTERM)
        for event in ("q", KeyboardInterrupt(), RuntimeError("error"), "terminate"):
            output = io.StringIO()

            def key(timeout):
                if event == "terminate":
                    signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
                if isinstance(event, BaseException):
                    raise event
                return event

            with patch("sys.stdout", output), patch.object(output, "isatty", return_value=True), \
                    patch("sys.stdin", io.StringIO()), patch.dict(os.environ, {"NO_COLOR": "1"}), \
                    patch.object(dashboard.Dashboard, "start"), patch.object(dashboard, "read_key", key):
                args = ["--workspace", str(self.ws)]
                if isinstance(event, RuntimeError):
                    with self.assertRaises(RuntimeError):
                        panel.main(args)
                else:
                    panel.main(args)
            self.assertEqual(signal.getsignal(signal.SIGTERM), old)
            self.assertIn("\x1b[?1049h\x1b[?25l", output.getvalue())
            self.assertTrue(output.getvalue().endswith("\x1b[?25h\x1b[?1049l"))
            self.assertNotRegex(output.getvalue(), r"\x1b\[[0-9;]*m")
        self.assertIn(shared_quota._digest(str(self.ws)), json.loads(dashboard.settings_path().read_text())["seen"])


if __name__ == "__main__":
    unittest.main()
