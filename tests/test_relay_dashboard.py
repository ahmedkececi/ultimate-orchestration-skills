"""Managers in the terminal, using the private store and fake accounts."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "qb-benchmarks" / "scripts"))

import dashboard


relay = dashboard.relay_state
NOW = datetime.now(timezone.utc)


@unittest.skipIf(relay is None, "relay_state is supplied by unit 96-a")
class RelayDashboardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.ws = root / "project"
        self.home = root / "home"
        self.ws.mkdir()
        (self.ws / ".orchestration").mkdir()
        (self.ws / ".orchestration/project-profile.md").touch()
        self.home.mkdir()
        self.patch(patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home), PATH=str(self.home),
                              QUEBEE_RELAY_HOME=str(root / "relay"), XDG_CONFIG_HOME=str(root / "config")))
        self.patch(patch.object(relay, "_accounts", return_value=[("codex:sample", None, False),
                                                                 ("claude", self.home, True)]))
        self.patch(patch.object(relay.shutil, "which", return_value="fake-client"))
        self.launch = self.patch(patch.object(dashboard.subprocess, "Popen", side_effect=AssertionError("Started a process")))

    def patch(self, mock):
        self.addCleanup(mock.stop)
        return mock.start()

    def open(self, *, enabled=True, lang="en"):
        if enabled:
            relay.set_enabled(self.ws, True)
        self.screen = dashboard.Dashboard([self.ws], lang, "", True, settings={"notify": False, "seen": {}})
        self.press("g")

    def frame(self):
        rows = self.screen.paint(NOW, 80, 24)
        self.assertLessEqual(len(rows), 24)
        self.assertTrue(all(len(row) <= 80 and row.isascii() for row in rows))
        return "\n".join(rows)

    def press(self, key):
        self.screen.press(key, NOW)
        return self.frame()

    def pick(self, action, value=None):
        target = "relay", (self.ws, action, value)
        for _ in self.screen.targets:
            if self.screen.targets[self.screen.pick] == target:
                return
            key = "down" if self.screen.pick < self.screen.targets.index(target) else "up"
            self.press(key)
        self.fail(f"Could not select {action} {value}")

    def test_unused_then_enable_and_reorder_an_account(self):
        self.open(enabled=False)
        self.assertIn("Go on with another AI when my quota ends  off", self.frame())
        self.assertNotIn("Approve for me", self.frame())
        self.assertIn("Write to my chat from the panel  off", self.frame())
        self.assertEqual(len(self.screen.targets), 2)
        self.pick("enabled")
        self.assertFalse(relay.settings(self.ws)["enabled"])
        self.launch.side_effect = None
        self.launch.return_value.poll.return_value = 0
        is_file = Path.is_file
        with patch.object(Path, "is_file", lambda path: path.name == "relay.py" or is_file(path)):
            self.press("enter")
        self.launch.assert_called_once()
        args, flags = self.launch.call_args
        self.assertEqual(args[0][:3], [sys.executable, "-I", "-B"])
        self.assertEqual(args[0][4:], ["--lang", "en", "on"])
        self.assertEqual(Path(args[0][3]).name, "relay.py")
        self.assertEqual(flags["cwd"], self.ws)
        self.assertEqual(flags["stdin"], subprocess.DEVNULL)
        if os.name == "nt":
            self.assertTrue(flags["creationflags"] & subprocess.DETACHED_PROCESS)
        else:
            self.assertTrue(flags["start_new_session"])
        self.assertTrue(relay.settings(self.ws)["enabled"])
        self.assertIn("Your own chat manages now.", self.frame())
        self.assertIn("sign in needed", self.frame())

        original = [row["pool"] for row in relay.candidates(self.ws)]
        self.pick("account", original[1])
        self.assertIn("space on/off", self.frame())
        self.press("u")
        self.assertEqual([row["pool"] for row in relay.candidates(self.ws)], original[::-1])
        self.assertEqual(self.screen.relay_selected(), (self.ws, "account", original[1]))
        self.press("d")
        self.assertEqual([row["pool"] for row in relay.candidates(self.ws)], original)
        self.pick("account", "codex:sample")
        self.assertIn("Sol 6.2", self.press("enter"))
        self.press(" ")
        account = next(row for row in relay.candidates(self.ws) if row["pool"] == "codex:sample")
        self.assertFalse(account["on"])
        self.assertEqual(account["model"], "gpt-6.2-sol")
        self.assertEqual([p.name for p in self.ws.rglob("*")], [".orchestration", "project-profile.md"])

    def question(self, text, options):
        row = relay.post(self.ws, "manager", "question", text, options=options)
        relay.save_state(self.ws, phase="running", question=row["id"])
        self.screen.read_relay(self.ws)
        self.frame()
        return row["id"]

    def test_account_numbers_follow_moves_and_back_matches_the_web_panel(self):
        relay.save_state(self.ws, phase="running")
        self.open()
        self.assertIn("Back to my own chat", self.frame())
        self.assertIn("1. [on] Codex", self.frame())
        self.pick("account", "claude")
        self.assertIn("1. [on] Claude", self.press("u"))
        self.assertIn("2. [on] Codex", self.frame())
        self.open(lang="tr")
        self.assertIn("Kendi sohbetime don", self.frame())

    def test_messages_answers_and_commands_are_chat_rows(self):
        self.open(lang="tr")
        question = self.question("Bir sayfa seç.", ["Ana sayfa", "Yardım"])
        self.assertIn("Bir sayfa sec.", self.frame())
        self.pick("answer", (question, "Yardım"))
        self.press("enter")
        self.assertNotIn("Bir sayfa sec.", self.frame())
        question = self.question("Ne değişsin?", [])
        self.pick("reply", question)
        self.press("enter")
        for key in ("İ", "ş", "x", "\x7f", "enter"):
            self.press(key)

        for send in ("enter", "\x07"):
            self.assertIn("Mesaj >", self.press("m"))
            for key in ("q", "ğ", send):
                self.press(key)
        for command in ("handover", "back"):
            self.pick("control", command)
            self.press("enter")
        rows = relay.chat(self.ws)
        self.assertEqual([(r["kind"], r["text"], r["place"], r.get("to"), r.get("now"))
                          for r in rows if r["from"] == "user"],
                         [("answer", "Yardım", "panel", 1, None), ("answer", "İş", "panel", question, None),
                          ("message", "qğ", "panel", None, False), ("message", "qğ", "panel", None, True),
                          ("control", "handover", "panel", None, None), ("control", "back", "panel", None, None)])

    def test_a_draft_cannot_answer_a_replacement_question(self):
        self.open()
        question = self.question("Before?", [])
        self.pick("reply", question)
        self.press("enter")
        self.press("x")
        self.question("After?", [])
        self.assertIn("That question is no longer open.", self.press("enter"))
        self.assertFalse(any(row["kind"] == "answer" for row in relay.chat(self.ws)))
        self.press("esc")
        self.assertIn("After?", self.frame())

    def test_a_nontext_chat_row_leaves_the_last_screen_visible(self):
        self.open()
        row = relay.post(self.ws, "manager", "message", "A valid reply.")
        self.screen.read_relay(self.ws)
        self.assertIn("A valid reply.", self.frame())
        row["text"] = []
        (relay.folder(self.ws) / "chat.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
        self.screen.read_relay(self.ws)
        frame = self.frame()
        self.assertIn("Could not read the managers.", frame)
        self.assertIn("A valid reply.", frame)

    def test_choice_and_full_access_with_a_question_first(self):
        self.open()
        repo = self.patch(patch("relay_publish.Repository")).return_value
        repo.branch, repo.address, repo.destination, repo.head = "main", "https://example.invalid/team/shop.git", "a" * 64, "b" * 40
        self.assertIn("[x] Ask me", self.frame())
        self.pick("mode", "auto")
        self.assertIn("[x] Approve for me", self.press(" "))
        self.pick("mode", "full")
        self.assertIn("without asking for 8 hours?", self.press("enter"))
        self.assertEqual(relay.mode(self.ws), "auto")
        self.assertIn("[x] Full access  until", self.press("y"))
        self.assertTrue(relay.allowed(self.ws, "main"))
        self.pick("mode", "ask")
        self.press("enter")
        self.assertEqual((relay.mode(self.ws), relay.grants(self.ws)), ("ask", None))

    def test_app_permission_has_distinct_buttons_and_wraps_the_full_command(self):
        self.open(lang="tr")
        command = "echo  'a  b'\n" + "x" * 110 + " END"
        row = relay.post(self.ws, "system", "question", "Codex · Bash", options=["Allow", "Deny"],
                         approve=dict(do="permission", message=command, request="one"))
        relay.save_state(self.ws, phase="watching", approval=row["id"])
        self.screen.read_relay(self.ws)
        frame = self.frame()
        for word in ("Codex", "Bash", "echo  'a  b'", "END", "Izin ver", "Reddet"):
            self.assertIn(word, frame)
        self.pick("permission", (row["id"], "Deny", "one"))
        with patch.object(relay, "panel_permission") as answer:
            self.press("enter")
            answer.assert_called_once_with(self.ws, row["id"], "Deny", "one")

    def test_the_chat_works_without_handover(self):
        self.open()
        self.launch.side_effect = None
        self.launch.return_value.poll.return_value = 0
        self.assertNotIn("Write to my chat", self.frame())
        is_file = Path.is_file
        with patch.object(Path, "is_file", lambda path: path.name == "relay.py" or is_file(path)):
            self.pick("enabled")
            frame = self.press("enter")
        self.assertEqual(self.launch.call_args[0][0][4:], ["--lang", "en", "chat"])
        self.assertIn("Write to my chat from the panel  on", frame)
        self.assertIn("Go on with another AI when my quota ends  off", frame)
        self.screen.relay_starts.clear()
        self.pick("chat")
        self.press("enter")
        self.assertFalse(relay.settings(self.ws)["enabled"])

    def test_a_permission_shows_what_happens_and_is_answered_here(self):
        self.open(lang="tr")
        self.question("Renk?", ["Mavi", "Mor"])
        facts = dict(do="push", target="team/shop", branch="main", commits=2, count=3, lines=[41, 6], checked=False)
        row = relay.post(self.ws, "system", "question", "May I upload to GitHub?", tr="GitHub'a yükleyeyim mi?",
                         options=["Allow", "No"], approve=facts)
        relay.save_state(self.ws, approval=row["id"])
        self.screen.read_relay(self.ws)
        frame = self.frame()
        for text in ("GitHub'a yukleyeyim mi?", "team/shop", "2 commit, 3 dosya, +41 -6", "kontrol edilmedi", "Izin ver", "Hayir"):
            self.assertIn(text, frame)
        self.assertNotIn("Renk?", frame)
        self.pick("answer", (row["id"], "Allow"))
        self.press("enter")
        answer = relay.chat(self.ws)[-1]
        self.assertEqual((answer["kind"], answer["to"], answer["text"]), ("answer", row["id"], "Allow"))
        self.assertIn("Renk?", self.frame())


class RelayDemoTests(unittest.TestCase):
    def test_demo_fits_without_color_and_does_not_read_the_store(self):
        args = dashboard.argparse.Namespace(lang="tr", ascii=True, no_color=True)
        with patch.object(dashboard.Dashboard, "read_relay", side_effect=AssertionError("Read a real project")):
            screen = dashboard.demo_screen(args)
            rows = screen.paint(NOW, 80, 24)
        self.assertLessEqual(len(rows), 24)
        frame = "\n".join(rows)
        self.assertTrue(frame.isascii())
        self.assertNotIn("\x1b", frame)
        for text in ("Yoneticiler", "Kotam bitince baskasi devam etsin", "Neon 4", "saatine kadar dolu", "Soru", "Mesaj >"):
            self.assertIn(text, frame)


if __name__ == "__main__":
    unittest.main()
