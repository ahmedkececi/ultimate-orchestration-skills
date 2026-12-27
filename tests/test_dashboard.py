"""The live screen: tabs, accounts, keys, notifications and terminal handling."""

from datetime import timedelta
import io
import json
import os
from pathlib import Path
import signal
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_panel as base  # noqa: E402

import dashboard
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
        self.pools = {"claude": reading(42, 20), "codex-kisisel": reading(78, 55), "codex-is1": reading(97, 60),
                      "codex-is2": reading(35, 40, week="2026-12-21T06:00:00Z"), "codex-is3": reading(20, 22),
                      "gemini": reading(12, 27)}
        base.write(self.state, "provider-state.json", self.pools)
        base.write(self.state, "codex-pool.json", {"thresholds": {"five_hour": 90, "weekly": 90}, "homes": [
            {"name": name, "path": str(self.root / name), "tier": tier, "expires": None}
            for name, tier in (("kisisel", "personal"), ("is1", "business"), ("is2", "business"), ("is3", "business"))]})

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
        self.assertNotIn("is3", text)
        self.assertIn("is2: 60% of the weekly quota is lost in 18h 00m. The manager uses it first.", text)

    def test_provider_tab_lists_each_account_with_its_own_color(self):
        screen = self.screen()
        screen.press("3", NOW)
        text = self.text(screen)
        for name in ("kisisel", "is1", "is2", "is3"):
            self.assertIn(name, text)
        self.assertRegex(text, r"is1 .*full")
        self.assertRegex(text, r"is2 .*next")
        self.assertIn("is1 opens in 3h 00m. Next: is2.", text)
        colors = [account["color"] for account in screen.data["groups"]["codex"]]
        self.assertEqual(len(set(colors)), 4)
        self.pools["codex-is1"] = reading(1, 60)
        base.write(self.state, "provider-state.json", self.pools)
        screen.update(NOW)
        self.assertEqual([account["color"] for account in screen.data["groups"]["codex"]], colors)

    def test_an_account_with_a_running_unit_is_in_use(self):
        unit.append_event(self.ws / unit.LOG, "u1", "started", time="2026-12-20T11:49:00Z", target="api",
                          lane={"model": "gpt-6.3-astra", "effort": "high", "pool": "codex", "runner": "codex"},
                          account="codex-is3", role="coding", base="a" * 40, owned=["src"])
        screen = self.screen()
        self.assertIn("now * is3", self.text(screen))
        screen.press("3", NOW)
        text = self.text(screen)
        self.assertRegex(text, r"is3 .*in use")
        self.assertRegex(text, r"u1 +Astra 6.3 - is3 .*11m")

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

    def test_pace_needs_ten_minutes_and_ends_before_the_window(self):
        for name in ("codex-is1", "codex-is2", "codex-is3"):
            del self.pools[name]
        self.pools["codex-kisisel"] = reading(40, 5, at="2026-12-20T11:27:00Z")
        base.write(self.state, "provider-state.json", self.pools)
        screen = self.screen()
        self.assertNotIn("At this pace", self.text(screen))
        self.pools["codex-kisisel"] = reading(70, 6)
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

    def test_spend_tab(self):
        screen = self.screen()
        screen.go("spend")
        self.assertIn("Adding up the logs", self.text(screen))
        screen.report = {"today": "2026-12-20", "days": 30, "unpriced": {"odd": 5}, "unread": 0, "sessions": [], "entries": [
            ["2026-12-20", "claude", "", "claude-opus-5-6", 3.0, 10], ["2026-12-15", "codex", "is1", "gpt-6.3-astra", 1000.0, 10]]}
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
        for uid, seat in (("payment-provider-test", "codex-kisisel"), ("u2", "codex-is2")):
            unit.append_event(self.ws / unit.LOG, uid, "started", time="2026-12-20T11:49:00Z", target="api",
                              lane={"model": "gpt-6.3-astra", "effort": "high", "pool": "codex", "runner": "codex"},
                              account=seat, role="coding", base="a" * 40, owned=["src"])
        screen = self.screen()
        for columns in (88, 70):
            text = self.text(screen, columns)
            self.assertIn("payment-provider-test", text)
            self.assertRegex(text, r"payment-provider-test +(Astra 6.3 - )?kisisel ")
            self.assertNotIn("~", text)
        text = self.text(screen, 60)
        self.assertRegex(text, r"payment-provi.*~ +kisisel|payment-provider-test +kisisel")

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
            send.assert_called_once_with("UOS · alpha", "u2 is done: rejected")
            self.log_unit("u3", "accepted")
            self.log_unit("u4", "accepted")
            screen.update(NOW)
            send.assert_called_with("UOS", "2 done")
        self.assertTrue(dashboard.load_settings()["notify"])
        with patch.object(notify, "send", return_value=False):
            other = self.screen()
            other.press("n", NOW)
            other.press("n", NOW)
        self.assertFalse(other.settings["notify"])
        self.assertEqual(other.message, "This system has no notifier.")

    def test_notification_text_is_never_part_of_a_script(self):
        text = '"; touch /tmp/x; $(id)'
        argv, _ = notify.command("UOS", text, "darwin")
        self.assertEqual(argv[-2:], ["UOS", text])
        argv, env = notify.command("UOS", text, "win32")
        self.assertNotIn(text, " ".join(argv))
        self.assertEqual(env["UOS_NOTIFY_BODY"], text)
        with patch.object(notify.shutil, "which", return_value=None):
            self.assertIsNone(notify.command("UOS", text, "linux"))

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

    def test_refresh_reads_every_listed_account(self):
        with patch.object(unit, "refresh_quota", side_effect=lambda ws, key: key != "codex-is1") as read:
            self.assertEqual(dashboard.refresh([self.ws]), ["codex-is1"])
        self.assertEqual({call.args[1] for call in read.call_args_list}, set(self.pools))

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
