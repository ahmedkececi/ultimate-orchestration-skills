"""Relay contract tests. The only accounts and clients here live in a temporary home."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "qb-benchmarks" / "scripts"))

import connect_ai as ai
import relay_state as relay
import resolve_lanes as lanes
import unit


def stamp(minutes=0):
    return lanes.format_iso_utc(datetime.now(timezone.utc) + timedelta(minutes=minutes))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")

POPEN, PATH = subprocess.Popen, os.environ["PATH"]  # The tests block both by default.


class RelayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.home, self.ws, self.relay = root / "home", root / "project", root / "private"
        self.orch = self.ws / ".orchestration"
        self.home.mkdir()
        self.orch.mkdir(parents=True)
        (self.orch / "project-profile.md").touch()
        env = patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home), PATH=str(self.home),
                         QUEBEE_RELAY_HOME=str(self.relay), XDG_CONFIG_HOME=str(root / "config"),
                         GEMINI_DAEMON_DIR=str(self.home / "daemon"), CODEX_HOME="", CODEX_POOL_CONFIG="",
                         CLAUDE_CONFIG_DIR="")
        env.start()
        self.addCleanup(env.stop)
        self.install("codex")
        self.install("claude")
        block = patch("subprocess.Popen", side_effect=AssertionError("Started a client"))
        block.start()
        self.addCleanup(block.stop)

    def install(self, client):
        path = self.home / (client + (".exe" if os.name == "nt" else ""))
        path.touch(mode=0o700)

    def codex(self, name="", *events):
        home = self.home / (".codex" + ("-" + name if name else ""))
        write(home / "auth.json", {"tokens": {"account_id": name or "fake"}})
        if events:
            path = home / "sessions" / "sample.jsonl"
            path.parent.mkdir(exist_ok=True)
            path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
        return home

    def claude(self):
        write(self.home / ".claude.json", {"oauthAccount": {"id": 1}})

    def quotas(self, data):
        write(self.ws / lanes.WORKSPACE_STATE, data)

    def rows(self):
        return {row["pool"]: row for row in relay.candidates(self.ws)}

    def test_windows_exit_access_denied_and_unknown_are_distinct(self):
        import ctypes
        from ctypes import wintypes
        from unittest.mock import Mock

        kernel = Mock()
        kernel.OpenProcess.return_value = 23
        with patch.object(os, "name", "nt"), patch.object(ctypes, "WinDLL", return_value=kernel, create=True):
            for code, expected in ((0, False), (258, True), (0xFFFFFFFF, None)):
                kernel.WaitForSingleObject.return_value = code
                self.assertIs(relay.process_alive(42), expected)
            self.assertEqual(kernel.CloseHandle.call_count, 3)
            self.assertIs(kernel.OpenProcess.restype, wintypes.HANDLE)
            kernel.OpenProcess.return_value = 0
            for error, expected in ((5, None), (87, False)):
                with patch.object(ctypes, "get_last_error", return_value=error, create=True):
                    self.assertIs(relay.process_alive(42), expected)

    def test_private_defaults_and_writes(self):
        ws = self.ws
        key = hashlib.sha256(str(ws.resolve()).encode()).hexdigest()[:16]
        self.assertEqual(relay.folder(ws), self.relay / key)
        with patch.dict(os.environ, QUEBEE_RELAY_HOME=""):
            self.assertEqual(relay.folder(ws), self.home.parent / "config" / "quebee" / "relay" / key)
        self.assertEqual(relay.settings(ws), dict(version=1, enabled=False, handover=True, mode=None, adapt=False, picked=0, lang=None, order=[]))
        self.assertIsNone(relay.grants(ws))
        self.assertEqual(relay.state(ws), dict(version=1, generation=0, phase="off", manager=None, first=None,
                         session=None, context=None, handovers=[], empty=0, read=0, question=None, approval=None, until=None, reason=None,
                         pid=None, beat=None))
        self.assertEqual(relay.note(ws), "")
        self.assertEqual(relay.chat(ws), [])
        self.assertFalse((relay.folder(ws) / "settings.json").exists())
        relay.set_enabled(ws, True)
        relay.save_state(ws, phase="watching")
        with patch("relay_publish.Repository") as repo:
            repo.return_value.address = "https://example.invalid/project/repo.git"
            repo.return_value.destination, repo.return_value.head, repo.return_value.branch = "a" * 64, "b" * 40, "main"
            relay.set_mode(ws, "full")
        relay.save_note(ws, "STATUS: open\nReview this.")
        relay.post(ws, "system", "notice", "Started.")
        self.assertEqual([p.name for p in self.orch.iterdir()], ["project-profile.md"])
        if os.name != "nt":
            root = relay.folder(ws)
            self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o700)
            for file in root.iterdir():
                self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600, file)

    def test_reject_links_and_in_project_storage(self):
        ws = self.ws
        with patch.dict(os.environ, QUEBEE_RELAY_HOME=str(self.orch)):
            with self.assertRaises(relay.RelayError):
                relay.folder(ws)
        root = relay.folder(ws)
        target = self.home / "outside"
        target.write_text("untouched")
        try:
            (self.home / "link").symlink_to(root, target_is_directory=True)
        except OSError as error:
            self.skipTest(str(error))
        with patch.dict(os.environ, QUEBEE_RELAY_HOME=str(self.home / "link" / "child")):
            with self.assertRaises(relay.RelayError):
                relay.folder(ws)
        for name, call in (("settings.json", relay.settings), ("grants.json", relay.grants),
                           ("chat.jsonl", lambda w: relay.post(w, "user", "message", "hello")),
                           ("note.md", lambda w: relay.save_note(w, "hello")),
                           (".state.json.lock", relay.save_state), ("state.json", relay.state)):
            (root / name).unlink(missing_ok=True)
            (root / name).symlink_to(target)
            with self.assertRaises(relay.RelayError, msg=name):
                call(ws)
        self.assertEqual(target.read_text(), "untouched")

    def test_invalid_data_is_not_replaced(self):
        ws = self.ws
        root = relay.folder(ws)
        for name, data, read in (("settings", dict(relay.settings(ws), enabled=1), relay.settings),
                                 ("grants", dict(version=1, branch="main", until=stamp(2)), relay.grants),
                                 ("state", dict(relay.state(ws), phase="gone"), relay.save_state)):
            path = root / (name + ".json")
            for contents in ("{", "null", json.dumps(data)):
                path.write_text(contents)
                with self.assertRaises(relay.RelayError) as caught:
                    read(ws)
                self.assertIn(caught.exception.args[0], relay.WORDS)
                self.assertEqual(path.read_text(), contents)

    def test_manager_changes_and_history(self):
        self.claude()
        self.codex()
        keys = ("pool", "label", "model", "effort")
        first, second = [{k: r[k] for k in keys} for r in relay.candidates(self.ws)]
        saved = relay.save_state(self.ws, phase="running", manager=first, session="one")
        history = [{"from": first, "to": second, "why": "asked", "at": stamp(), "accepted": i}
                   for i in range(55)]
        new = relay.save_state(self.ws, manager=second, handovers=history)
        self.assertEqual(new["generation"], saved["generation"] + 1)
        self.assertEqual(new["first"], first)
        self.assertIsNone(new["session"])
        self.assertEqual(new["handovers"], history[-50:])
        self.assertEqual(relay.state(self.ws), new)
        self.assertEqual(relay.save_state(self.ws, read=3)["generation"], new["generation"])

    @patch("relay_publish.Repository")
    def test_full_access_is_bound_to_a_branch_and_expires(self, repo):
        ws = self.ws
        repo.return_value.address = "https://example.invalid/project/repo.git"
        repo.return_value.destination = "a" * 64
        repo.return_value.head = "b" * 40
        repo.return_value.branch = "test/one"
        for branch in ("", "-bad", "a..b", "main\n", "a/.lock", "a:b"):
            with self.assertRaises(relay.RelayError):
                relay.set_mode(ws, "full", branch=branch)
        for duration in (True, 0, -3, 9, float("nan")):
            with self.assertRaises(relay.RelayError):
                relay.set_mode(ws, "full", hours=duration)
        self.assertEqual((relay.mode(ws), relay.grants(ws)), ("ask", None))
        relay.set_mode(ws, "full", branch="test/one", hours=8)
        saved = relay.grants(ws)
        self.assertEqual((saved["head"], saved["remote"]), (repo.return_value.head, repo.return_value.address))
        self.assertTrue(relay.allowed(ws) and relay.allowed(ws, "test/one"))
        self.assertFalse(relay.allowed(ws, "test/two"))
        write(relay.folder(ws) / "grants.json", dict(saved, until=stamp(-1)))
        self.assertFalse(relay.allowed(ws))
        write(relay.folder(ws) / "grants.json", saved)
        relay._change(ws, mode="ask")  # A forgotten file must not count.
        self.assertFalse(relay.allowed(ws))

    def test_full_access_tolerates_clock_step_without_extending_expiry(self):
        start = datetime.now(timezone.utc)
        until = start + timedelta(hours=8)
        grant = dict(branch="main", until=lanes.format_iso_precise(until))
        with patch.object(relay, "grants", return_value=grant), patch.object(relay, "settings", return_value={"mode": "full"}), \
                patch.object(relay, "datetime") as clock:
            for seconds, allowed in ((-1, True), (-60, True), (-61, False), (8 * 3600, False)):
                clock.now.return_value = start + timedelta(seconds=seconds)
                self.assertEqual(relay.allowed(self.ws), allowed)

    def test_the_language_of_the_last_panel_is_kept(self):
        relay.set_lang(self.ws, "tr")
        self.assertIsNone(relay.settings(self.ws)["lang"])  # Nothing is stored before the first choice.
        relay.set_enabled(self.ws, True)
        for value in ("tr", "de", "en"):
            relay.set_lang(self.ws, value)
            self.assertEqual(relay.settings(self.ws)["lang"], value if value != "de" else "tr")

    def test_messages_notes_and_snapshot(self):
        ws = self.ws
        question = relay.post(ws, "manager", "question", "Continue?", options=["yes", "no"], who="A")
        relay.save_state(ws, question=question["id"])
        message = relay.post(ws, "user", "message", "token=example\nhello", now=True, place="panel")
        self.assertEqual(message["text"], "[REDACTED]\nhello")
        self.assertNotIn("example", (relay.folder(ws) / "chat.jsonl").read_text())
        self.assertEqual(relay.chat(ws, after=1), [message])
        self.assertEqual(relay.chat(ws, limit=1), [message])
        # An unanswered question can be older than the display history.
        with (relay.folder(ws) / "chat.jsonl").open("a", encoding="utf-8") as stream:
            for i in range(3, 204):
                stream.write(json.dumps(dict(message, id=i)) + "\n")
        snap = relay.snapshot(ws)
        self.assertEqual(snap["question"], question)
        self.assertEqual(len(snap["chat"]), 200)
        self.assertEqual(snap["chat"][0]["id"], 4)
        answer = relay.post(ws, "user", "answer", "yes", to=1)
        self.assertEqual(answer["id"], 204)
        for kind, text, fields in (("message", "ş" * 8193, {}), ("control", "run", {}),
                                   ("message", "a", {"id": 5}), ("answer", "again", {"to": 1})):
            with self.assertRaises(relay.RelayError):
                relay.post(ws, "user", kind, text, **fields)
        relay.save_note(ws, "ş" * 3072)
        with self.assertRaises(relay.RelayError):
            relay.save_note(ws, "ş" * 3073)
        self.assertEqual(relay.note(ws), "ş" * 3072)

    def test_quotes_require_a_message_and_a_short_passage(self):
        ws = self.ws
        relay.post(ws, "manager", "message", "ş" * 1000)
        relay.post(ws, "system", "step", "test", ok=True)
        good = dict(id=1, text="ş" * 1000)
        for bad in (None, [], {}, dict(good, from_user=True), dict(good, id=True), dict(good, id=0),
                    dict(good, id=2), dict(good, id=3), dict(good, text=1), dict(good, text="  "),
                    dict(good, text="ş" * 1001), dict(good, reply="yes", extra=True),
                    *(dict(good, reply=value) for value in (None, 1, [], "", " \n", "😀" * 2001))):
            with self.subTest(quote=bad), self.assertRaises(relay.RelayError):
                relay.post(ws, "user", "message", "Why?", quote=bad)
        for sender, kind, text in (("user", "message", " "), ("user", "control", "stop"), ("manager", "message", "Ok")):
            with self.assertRaises(relay.RelayError):
                relay.post(ws, sender, kind, text, quote=dict(good, reply="Yes"))
        reply = relay.post(ws, "user", "message", "Why?", quote=good, now=True)
        self.assertEqual((reply["id"], reply["quote"]), (3, good))
        question = relay.post(ws, "manager", "question", "Really? token=example")
        relay.save_state(ws, question=question["id"])
        answer = relay.post(ws, "user", "answer", "Yes", to=4, quote=dict(id=4, text="token=example", reply="No token=example"))
        self.assertEqual(answer["quote"], dict(id=4, text="[REDACTED]", reply="No [REDACTED]"))
        self.assertNotIn("example", (relay.folder(ws) / "chat.jsonl").read_text(encoding="utf-8"))

    def test_panel_replies_follow_their_passages_in_the_prompt_and_edit_note(self):
        import hook_events

        ws = self.ws
        relay.set_enabled(ws, True)
        relay.post(ws, "manager", "message", "A B C")
        parts = [dict(id=1, text="A", reply="One"), dict(id=1, text="B"), dict(id=1, text="C", reply="Three")]
        old = relay.post(ws, "user", "message", "End", quote=parts, place="panel")
        self.assertEqual((old["quote"], relay.quotes(old)), (parts[0], parts))  # v4.8.1 reads row["quote"]["id"].
        turn = dict(delivered=old["id"])
        relay.write_file(relay._path(ws, "interactive.json"), turn)
        new = relay.post(ws, "user", "message", "End", quote=[dict(parts[0], reply="New"), *parts[1:]], edit=2, place="panel")
        for lang, title, label, reply in (("en", "The user wrote in the Quebee panel", "Quoted passage", "Reply"),
                                          ("tr", "Kullanıcı Quebee panelinden yazdı", "Alıntı", "Yanıt")):
            relay.set_lang(ws, lang)
            text = f"{label}: A\n\n{reply}: One\n\n{label}: B\n\n{label}: C\n\n{reply}: Three\n\nEnd"
            self.assertEqual(relay.panel_text(ws, [old]), title + ":\n" + text)
            self.assertEqual(relay.panel_text(ws, [old], plain=True), text)
            note = relay.edit_note(ws, [new])
            self.assertIn(text, note)
            self.assertIn(text.replace("One", "New"), note)
        long = dict(id=1, text="ş" * 1000, reply="😀" * 2000)
        full = relay.post(ws, "user", "message", "End", quote=[long] * 10, place="panel")
        changed = relay.panel_text(ws, [full], plain=True)
        turn["back"] = [relay.digest(changed), None, text]
        hook_events._fold_later(relay, ws, turn)
        self.assertNotIn("back", turn)
        self.assertEqual(relay.chat(ws)[-1]["edit"], old["id"])
        relay.write_file(relay._path(ws, "interactive.json"), dict(delivered=full["id"]))
        edit = relay.post(ws, "user", "message", "End", quote=[long] * 9 + [dict(long, reply="Changed")], edit=full["id"])
        self.assertIn("Changed", relay.edit_note(ws, [edit]))

    def test_an_edited_message_takes_the_place_of_the_old_one(self):
        relay.set_enabled(self.ws, True)
        relay.save_state(self.ws, phase="watching")
        say = lambda text, **fields: relay.post(self.ws, "user", "message", text, place="panel", **fields)
        turn = dict(client="claude", session="s", home=str(self.ws), delivered=0)
        old, answer = say("Paint it red"), relay.post(self.ws, "manager", "message", "Fine")
        for bad in (answer["id"], 99, 0, "1", True, None):
            with self.subTest(edit=bad), self.assertRaises(relay.RelayError):
                say("Paint it blue", edit=bad)
        with self.assertRaises(relay.RelayError):
            relay.post(self.ws, "manager", "message", "Mine", edit=old["id"])

        blue = say("Paint it blue", edit=old["id"])
        green = say("Paint it green", edit=blue["id"])
        self.assertEqual([row["id"] for row in relay.inbox(self.ws, turn)], [green["id"]])
        relay.write_file(relay._path(self.ws, "interactive.json"), turn)
        self.assertEqual(relay.edit_note(self.ws, [green]), "")  # Nobody read the first ones.

        for seen in (dict(delivered=old["id"]), dict(sent=[["digest", old["id"]]])):
            with self.subTest(seen=seen):
                relay.write_file(relay._path(self.ws, "interactive.json"), dict(turn, **seen))
                self.assertEqual(relay.panel_text(self.ws, [green], plain=True), "Paint it green")  # What the app shows.
                note = relay.edit_note(self.ws, [green])
                self.assertIn("The old version:\nPaint it red\n\nThe new version has just arrived:\nPaint it green\n", note)
                self.assertNotIn("blue", note)

    def test_quote_of_a_message_outside_the_last_page(self):
        ws = self.ws
        with patch.object(relay, "utc_now", return_value=stamp(-31 * 24 * 60)):
            first = relay.post(ws, "manager", "message", "Look here")
        with (relay.folder(ws) / "chat.jsonl").open("a", encoding="utf-8") as stream:
            for i in range(2, 403):
                stream.write(json.dumps(dict(first, id=i, at=stamp())) + "\n")
        relay.save_state(ws, read=402)
        reply = relay.post(ws, "user", "message", "Where?", quote=dict(id=1, text="here"))
        self.assertEqual(relay.chat(ws)[0]["id"], 204)
        self.assertEqual([r["id"] for r in relay.earlier(ws, 204)], list(range(3, 204)))
        self.assertEqual(relay.earlier(ws, 2), [first])
        self.assertEqual(relay.earlier(ws, 1), [])
        relay.post(ws, "user", "message", "And why?")
        self.assertEqual(relay.originals(ws, {reply["quote"]["id"]}), {1: first})

    def test_cut_chat_tail_is_ignored_until_the_next_post_replaces_it(self):
        first = relay.post(self.ws, "user", "message", "one")
        path = relay.folder(self.ws) / "chat.jsonl"
        cut = path.read_bytes() + b'{"id":2,"text":"\xc3'
        path.write_bytes(cut)
        self.assertEqual(relay.chat(self.ws), [first])
        self.assertEqual(path.read_bytes(), cut)
        second = relay.post(self.ws, "user", "message", "two")
        self.assertEqual(second["id"], 2)
        self.assertEqual(relay.chat(self.ws), [first, second])
        path.write_bytes(cut + b"\n")
        with self.assertRaises(relay.RelayError):
            relay.post(self.ws, "user", "message", "three")

    def test_concurrent_appends(self):
        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(lambda i: relay.post(self.ws, "user", "message", str(i)), range(25)))
        messages = relay.chat(self.ws)
        self.assertEqual([row["id"] for row in messages], list(range(1, 26)))
        self.assertEqual(sorted(int(row["text"]) for row in messages), list(range(25)))

    def test_post_expires_read_history_without_renumbering_questions_or_unread_rows(self):
        ws = self.ws
        with patch.object(relay, "utc_now", return_value=stamp(-31 * 24 * 60)):
            read = relay.post(ws, "user", "message", "old read row")
            question = relay.post(ws, "manager", "question", "Continue?")
            control = relay.post(ws, "user", "control", "back")
            retry = relay.post(ws, "user", "message", "pending retry")
            unread = relay.post(ws, "user", "message", "old unread row")
        store = relay.folder(ws)
        write(store / "turn.json", {"since": control["id"], "control": 0})
        relay.save_state(ws, read=retry["id"], question=question["id"])
        answer = relay.post(ws, "user", "answer", "yes", to=question["id"])
        self.assertEqual(answer["id"], unread["id"] + 1)
        self.assertEqual(relay.chat(ws, after=read["id"]), [question, control, retry, unread, answer])
        self.assertEqual(relay.conversation(ws)[2], {question["id"]: question})
        self.assertNotIn("old read row", (store / "chat.jsonl").read_text())
        write(store / "turn.json", {"control": answer["id"]})
        relay.save_state(ws, read=answer["id"], question=None)
        recent = relay.post(ws, "user", "message", "new row")
        self.assertEqual(relay.chat(ws), [answer, recent])

    def test_autonomous_setting_and_checkpoint(self):
        path = self.orch / "orchestration-checkpoint.md"
        path.write_text("```\n- **AUTONOMOUS ACTIVE**\n```\n")
        self.assertFalse(relay.autonomous(self.ws))
        for line in ("- **AUTONOMOUS ACTIVE** until tomorrow", "AUTONOMOUS ACTIVE"):
            path.write_text(line)
            self.assertTrue(relay.autonomous(self.ws))
        self.assertEqual(relay.snapshot(self.ws)["mode"], "auto")
        relay.set_mode(self.ws, "ask")  # The user's own choice wins over the checkpoint.
        self.assertEqual(relay.snapshot(self.ws)["mode"], "ask")
        path.write_text("")
        relay.set_mode(self.ws, "auto")
        self.assertTrue(relay.autonomous(self.ws))

    def test_full_access_needs_a_remote_ends_by_itself_and_goes_with_the_relay(self):
        ws = self.ws
        for real in (patch("subprocess.Popen", POPEN), patch.dict(os.environ, PATH=PATH)):
            real.start()
            self.addCleanup(real.stop)
        with self.assertRaisesRegex(relay.RelayError, "online repository"):
            relay.set_mode(ws, "full")
        self.assertEqual(relay.mode(ws), "ask")
        for argv in (["init", "-q", "-b", "main"],
                     ["-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "Start"]):
            subprocess.run(["git", *argv], cwd=ws, check=True)
        with self.assertRaisesRegex(relay.RelayError, "online repository"):
            relay.set_mode(ws, "full")
        for argv in (["remote", "add", "origin", "https://example.invalid/team/shop.git"],
                     ["config", "branch.main.remote", "origin"], ["config", "branch.main.merge", "refs/heads/main"]):
            subprocess.run(["git", *argv], cwd=ws, check=True)
        relay.set_enabled(ws, True)
        relay.set_mode(ws, "full")
        self.assertTrue(relay.allowed(ws, "main"))
        self.assertIsNotNone(relay.snapshot(ws)["until_full"])
        grants = relay.grants(ws)
        grants["until"] = "2026-01-01T00:00:00Z"
        relay.write_file(relay.folder(ws) / "grants.json", grants)
        self.assertEqual(relay.mode(ws), "auto")
        self.assertTrue(relay.end_full(ws))
        relay.set_mode(ws, "ask")
        self.assertFalse(relay.end_full(ws))  # The user chose something else just before the time was over.
        self.assertEqual(relay.mode(ws), "ask")
        relay.set_mode(ws, "full")
        relay.set_enabled(ws, False)
        self.assertEqual((relay.mode(ws), relay.grants(ws)), ("auto", None))

    def test_the_chat_can_be_on_without_handover(self):
        path = relay.folder(self.ws) / "settings.json"
        relay.set_enabled(self.ws, True)
        self.assertNotIn("handover", json.loads(path.read_text(encoding="utf-8")))  # As every older version wrote it.
        self.assertTrue(relay.snapshot(self.ws)["handover"])
        relay.set_enabled(self.ws, True, handover=False)
        relay.set_adapt(self.ws, True)
        self.assertIs(json.loads(path.read_text(encoding="utf-8"))["handover"], False)
        self.assertEqual([relay.snapshot(self.ws)[key] for key in ("enabled", "handover")], [True, False])
        relay.set_enabled(self.ws, False)
        self.assertEqual([relay.snapshot(self.ws)[key] for key in ("enabled", "handover")], [False, False])
        self.assertNotIn("handover", json.loads(path.read_text(encoding="utf-8")))

    def test_older_versions_can_read_the_settings_with_refresh_on(self):
        path = relay.folder(self.ws) / "settings.json"
        relay.set_enabled(self.ws, True)
        before = path.read_bytes()
        self.assertFalse(relay.snapshot(self.ws)["refresh"])
        relay.set_refresh(self.ws, True)
        self.assertTrue(relay.snapshot(self.ws)["refresh"])
        self.assertEqual(path.read_bytes(), before)
        relay.set_refresh(self.ws, False)
        self.assertFalse(relay.snapshot(self.ws)["refresh"])

    def api(self, name="lab", **values):
        card = dict(runner="claude", models=["deepseek-one", "two", "no"], trials={}, name=name.title(),
                    key_env="QUEBEE_PANEL_1234567890abcdef", base_url="http://127.0.0.1", data_class="publishable",
                    limit="tokens", budget=name, total_tokens=100000)
        card.update(values)
        for model in card["models"][:2]:
            card["trials"][model] = dict(passed=True, date="2026-01-01", digest=ai.digest(card))
        ai.register_budget(self.ws, card, None)
        write(self.ws / ai.CARDS, {**ai.load(self.ws), name: card})
        return card

    @patch.object(ai, "key_for", side_effect=AssertionError)
    @patch.object(ai, "binding", return_value={})
    def test_api_order_is_private_and_off_until_chosen(self, binding, key):
        ws = self.ws
        self.claude()
        self.codex()
        self.api()
        self.api("other", runner="codex")
        self.api("manual", key_env="LAB_KEY")
        self.quotas({"claude": {"weekly_pct": 85}, "codex": {"weekly_pct": 95}})
        rows = self.rows()
        self.assertEqual(list(rows), ["claude", "codex", "api:lab", "api:other"])
        row = rows["api:lab"]
        self.assertTrue(row["api"])
        self.assertEqual((row["label"], row["models"], row["efforts"]), ("Lab", ["deepseek-one", "two"], ["default"]))
        self.assertFalse(row["on"] or row["fast"])
        self.assertEqual(relay.successor(ws)[0]["pool"], "claude")
        relay.switch(ws, "api:lab", True)
        relay.choose_model(ws, "api:lab", "two")
        relay.choose_effort(ws, "api:lab", "default")
        for fn, value in ((relay.choose_effort, "high"), (relay.choose_model, "no"), (relay.set_fast, True)):
            with self.assertRaises(relay.RelayError):
                fn(ws, "api:other", value)
        relay.move(ws, "api:lab", -1)
        relay.move(ws, "claude", 1)
        relay.move(ws, "api:other", -1)
        relay.set_limit(ws, "api:lab", 15, "claude")
        own = ["api:lab", "claude", "api:other", "codex"]
        self.assertEqual(list(self.rows()), own)
        self.assertEqual(relay.successor(ws)[0]["model"], "two")
        first = relay.snapshot(ws)["candidates"][0]
        self.assertEqual((first["limit"], first["target"], first["effort"]), (15, "claude", "default"))
        self.assertNotIn("api:", (relay.folder(ws) / "settings.json").read_text())
        relay.set_automatic(ws, True)
        self.assertEqual(list(self.rows()), ["claude", "api:lab", "codex", "api:other"])
        relay.set_limit(ws, "claude", 20)
        self.assertEqual(relay.successor(ws)[0]["pool"], "claude")
        self.assertEqual(relay.snapshot(ws)["following"], "claude")
        relay.set_automatic(ws, False)
        self.assertEqual(list(self.rows()), own)
        home = relay.api_home(ws, "api:lab")
        self.assertNotEqual(home, relay.api_home(ws, "api:other"))
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(home.stat().st_mode), 0o700)
        path = relay.folder(ws) / "api-managers.json"
        path.write_text("{")
        self.assertFalse(self.rows()["api:lab"]["on"])
        relay.forget(ws)
        self.assertFalse(home.exists() or path.exists())

    def test_api_monthly_reset_and_restricted_work(self):
        card = self.api(data_class="restricted")
        card["monthly_tokens"] = card.pop("total_tokens")
        for trial in card["trials"].values():
            trial["digest"] = ai.digest(card)
        write(self.ws / ai.CARDS, {"lab": card})
        ai.save_budget(ai.budget_path(self.ws, card), card, dict(limits=dict(lab=dict(kind="monthly_tokens", amount=100000))))
        self.quotas({"_pending": {"a": {"request": {"restricted_data": True}}}})
        with patch.object(ai, "binding", return_value={}), patch.object(relay, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc)
            row = self.rows()["api:lab"]
            self.assertEqual(row["status"], "ready")
            self.assertEqual(lanes.parse_iso_utc(row["reset"]), datetime(2027, 1, 1, tzinfo=timezone.utc))

    def test_api_status_uses_the_card_and_ledger(self):
        card = self.api()
        def row():
            expected = self.rows()["api:lab"]
            with patch.object(relay, "_accounts", side_effect=AssertionError):
                selected, = relay.candidates(self.ws, only="api:lab")
            self.assertEqual(dict(selected, place=expected["place"]), expected)
            return selected

        self.assertEqual(row()["status"], "login")
        with patch.object(ai, "binding", return_value={}), patch.object(ai, "key_for", side_effect=AssertionError):
            self.assertEqual(row()["status"], "ready")
            self.quotas({"_pending": {"a": {"request": {"restricted_data": True}}}})
            self.assertEqual(row()["status"], "restricted")
            self.quotas({})
            with patch.object(relay.pool_limits, "read_limits", return_value={"lab": "close"}):
                self.assertEqual(row()["status"], "closed")
            with patch.object(relay.runners, "resting", return_value=True):
                self.assertEqual(row()["status"], "closed")
            with patch.object(relay, "_failures", return_value={"api:lab": datetime.now(timezone.utc)}):
                self.assertEqual(row()["status"], "full")
            path = ai.budget_path(self.ws, card)
            ledger = ai.read(path)
            ledger["total"] = {"lab": "90000"}
            ai.save_budget(path, card, ledger)
            self.assertEqual((row()["pct"], row()["status"], row()["reset"]), (90, "full", None))
            ai.set_budget(self.ws, "lab", card, ai.NO_LIMIT)
            self.assertEqual((row()["pct"], row()["unlimited"]), (0, True))
            path.write_text("{")
            self.assertEqual(row()["status"], "closed")
            with patch.object(relay.shutil, "which", return_value=None):
                self.assertEqual(row()["status"], "missing")
            write(self.ws / ai.CARDS, {"lab": dict(card, trials={})})
            self.assertNotIn("api:lab", self.rows())

    def test_first_order_and_new_accounts(self):
        ws = self.ws
        self.claude()
        self.codex("one")
        self.install("agy")
        (self.home / "daemon").mkdir()
        self.quotas({"claude": {"five_hour_pct": 10}, "codex-one": {"weekly_pct": 37}, "gemini": {"weekly_pct": 20}})
        manager = dict(pool="claude", label="Claude", model="claude-opus-5-6", effort="high")
        relay.save_state(ws, manager=manager)
        rows = self.rows()
        self.assertEqual(list(rows), ["gemini", "codex:one", "claude"])
        self.assertEqual([r["place"] for r in rows.values()], [1, 2, 3])
        self.assertTrue(all(r["on"] for r in rows.values()))
        self.assertEqual(rows["gemini"]["model"], "gemini-4-neon")
        self.assertEqual(rows["gemini"]["client"], "agy")
        self.assertEqual(rows["codex:one"]["model"], "gpt-6.3-astra")
        self.assertEqual(set(rows["claude"]), set("pool label client model effort efforts recommended fast models paid unsure charges wish status pct windows reset on place".split()))
        self.assertFalse((relay.folder(ws) / "settings.json").exists())
        relay.set_enabled(ws, True)
        self.codex("two")
        self.assertEqual(list(self.rows())[-1], "codex:two")
        self.assertFalse(self.rows()["codex:two"]["on"])
        relay.switch(ws, "codex:two", True)
        relay.switch(ws, "gemini", False)
        relay.move(ws, "claude", -1)
        self.assertEqual(relay.successor(ws)[0]["pool"], "claude")
        relay.choose_model(ws, "codex:one", "gpt-6.2-sol")
        chosen, until = relay.successor(ws, avoid={"claude"})
        self.assertEqual((chosen["pool"], chosen["model"], until), ("codex:one", "gpt-6.2-sol", None))
        with self.assertRaises(relay.RelayError):
            relay.choose_model(ws, "codex:one", "gpt-6.1-terra")
        self.assertEqual(len(relay.settings(ws)["order"]), 4)
        self.assertEqual((chosen["effort"], chosen["recommended"]), ("xhigh", "xhigh"))
        relay.choose_effort(ws, "codex:one", "low")
        relay.set_fast(ws, "codex:one", True)
        rows = {row["pool"]: row for row in relay.candidates(ws)}
        self.assertEqual([rows["codex:one"][k] for k in ("effort", "recommended", "fast")], ["low", "xhigh", True])
        relay.choose_model(ws, "codex:one", "gpt-6.3-astra")  # Another model starts at its own recommended level.
        self.assertEqual({r["pool"]: r for r in relay.candidates(ws)}["codex:one"]["effort"], "high")
        for call in ((relay.choose_effort, "codex:one", "ultra"), (relay.set_fast, "claude", True)):
            with self.assertRaises(relay.RelayError):
                call[0](ws, *call[1:])

    def test_automatic_sorts_anew_each_time_and_saves_no_order(self):
        self.claude()
        self.install("agy")
        (self.home / "daemon").mkdir()
        for name in ("one", "two", "off"):
            self.codex(name)
        soon, later = stamp(40), stamp(200)
        self.quotas({"codex-one": {"five_hour_pct": 1, "five_hour_resets_at": stamp(1),
                                   "weekly_pct": 76, "weekly_resets_at": later},
                     "codex-two": {"weekly_pct": 19, "weekly_resets_at": soon},
                     "claude": {"five_hour_pct": 25, "five_hour_resets_at": soon},
                     "gemini": {"weekly_pct": 1}, "codex-off": {"five_hour_pct": 0, "five_hour_resets_at": stamp(2)}})
        relay.switch(self.ws, "codex:off", False)
        relay.choose_model(self.ws, "codex:two", "gpt-6.2-sol")
        relay.choose_effort(self.ws, "codex:two", "low")
        relay.set_fast(self.ws, "codex:two", True)
        own, before = list(self.rows()), (relay.folder(self.ws) / "settings.json").read_bytes()
        relay.set_automatic(self.ws, True)
        rows = self.rows()
        self.assertEqual(list(rows), ["codex:two", "claude", "codex:one", "gemini", "codex:off"])
        self.assertEqual((rows["codex:one"]["pct"], rows["codex:one"]["reset"]), (76, later))
        self.assertEqual([row["place"] for row in rows.values()], [1, 2, 3, 4, 5])
        with self.assertRaises(relay.RelayError):
            relay.move(self.ws, "claude", -1)
        self.quotas({"gemini": {"weekly_pct": 0, "weekly_resets_at": stamp(1)}})  # The next look sees the new quota.
        self.assertEqual(list(self.rows())[0], "gemini")
        self.assertEqual(relay.successor(self.ws)[0]["pool"], "gemini")
        self.assertEqual((relay.folder(self.ws) / "settings.json").read_bytes(), before)
        relay.set_limit(self.ws, "claude", 15, "")
        relay.set_automatic(self.ws, False)
        relay.set_limit(self.ws, "claude", 15, "codex:two")
        relay.set_automatic(self.ws, True)
        self.assertEqual(relay.handover_limits(self.ws)["claude"], dict(limit=15, target=""))
        relay.set_limit(self.ws, "claude", 20, "")  # The panel does not show the chosen account now.
        relay.set_automatic(self.ws, False)
        self.assertEqual(relay.handover_limits(self.ws)["claude"], dict(limit=20, target="codex:two"))
        self.assertEqual(list(self.rows()), own)

    def test_automatic_keeps_unavailable_accounts_in_groups(self):
        rows = [dict(pool=name, status=status, on=name != "off", pct=pct, reset=stamp(minutes))
                for name, status, pct, minutes in (
                    ("off", "ready", 0, 1), ("unknown", "unknown", None, 1), ("out", "login", 0, 2),
                    ("closed", "closed", 0, 1), ("protected", "protected", 1, 1), ("full", "full", 99, 1),
                    ("low", "ready", 85, 1), ("limit", "ready", 50, 2), ("ready", "ready", 41, 50))]
        relay.sort_order(rows, {"limit": {"limit": 50}})
        self.assertEqual([r["pool"] for r in rows],
                         ["ready", "low", "limit", "full", "protected", "closed", "out", "unknown", "off"])

    def test_automatic_breaks_ties_and_does_not_guess_a_weekly_renewal(self):
        soon = stamp(2)
        quota = {"five_hour_pct": 2, "five_hour_resets_at": soon, "weekly_pct": 60}
        used, reset = relay._quota([quota], "claude", datetime.now(timezone.utc))
        self.assertEqual((used, reset), (60, None))
        rows = [dict(pool=pool, status="ready", pct=pct, on=True, reset=when)
                for pool, pct, when in (("d", 60, None), ("c", 5, None), ("b", 40, soon), ("a", 40, soon))]
        relay.sort_order(rows, {})
        self.assertEqual([row["pool"] for row in rows], ["a", "b", "c", "d"])

    def test_limits_are_separate_validated_and_cleared_per_account(self):
        self.claude()
        self.codex("one")
        self.codex("two")
        relay.set_enabled(self.ws, True)
        path = relay.folder(self.ws) / "settings.json"
        before = path.read_bytes()
        relay.save_state(self.ws, manager=dict(pool="claude", label="Claude", model="claude-opus-5-6", effort="high"))
        self.quotas({"codex-one": {"weekly_pct": 5}, "codex-two": {"weekly_pct": 50}})
        relay.set_limit(self.ws, "claude", 15, "codex:two")
        self.assertEqual(relay.snapshot(self.ws)["following"], "codex:two")
        relay.set_limit(self.ws, "codex:two", 50)
        self.assertEqual(relay.snapshot(self.ws)["following"], "codex:one")
        for pool, limit, target in (("claude", 0, "claude"), ("claude", 5, "claude"), ("claude", -5, ""), ("missing", 5, ""),
                                    ("claude", 15, "missing"), ("claude", 5.0, ""), ("claude", 25, "")):
            with self.assertRaises(relay.RelayError):
                relay.set_limit(self.ws, pool, limit, target)
        relay.set_limit(self.ws, "codex:two", 0)
        self.assertEqual(relay.threshold(relay.handover_limits(self.ws), "codex:two"), 100)
        relay.set_limit(self.ws, "codex:two", 5)
        self.assertEqual(relay.handover_limits(self.ws), {"claude": {"limit": 15, "target": "codex:two"}})
        self.assertEqual(path.read_bytes(), before)

    def test_a_limit_stays_when_the_project_names_the_default_login(self):
        row = dict(pct=86, on=True, status="ready", reset=None)
        limits = {}
        relay.change_limit([dict(row, pool="codex"), dict(row, pool="claude")], limits, "codex", 15, "claude")
        relay.change_limit([dict(row, pool="codex"), dict(row, pool="claude")], limits, "claude", 10, "codex")
        rows = [dict(row, pool="claude"), dict(row, pool="codex:main"), dict(row, pool="codex:work", pct=1)]
        self.assertTrue(relay.at_limit(rows[1], limits))
        shown = relay.order_snapshot(rows, limits, dict(pool="codex:main"), True)
        self.assertEqual([(r["limit"], r["target"]) for r in shown["candidates"]], [(10, "codex:main"), (15, "claude"), (5, "")])
        self.assertEqual(shown["following"], "claude")
        relay.change_limit(rows, limits, "codex:main", 5, "")
        self.assertEqual(list(limits), ["claude"])

    def test_the_default_login_keeps_its_place_when_the_project_names_it(self):
        home = self.codex()
        short, long = ("codex", home, True), ("codex:main", home, True)
        with patch.object(relay, "_accounts", return_value=[short]) as found:
            relay.set_enabled(self.ws, True)
            relay.switch(self.ws, "codex", False)
            for rows, name in (([long, short], "codex:main"), ([short], "codex")):
                found.return_value = rows
                self.assertEqual([(r["pool"], r["on"]) for r in relay.candidates(self.ws)], [(name, False)])

    def test_turning_on_needs_a_project_that_is_set_up(self):
        (self.orch / "project-profile.md").unlink()
        with self.assertRaisesRegex(relay.RelayError, "Set up Quebee"):
            relay.set_enabled(self.ws, True)
        relay.set_enabled(self.ws, False)

    def test_sign_out_and_restricted_work(self):
        home = self.codex("one")
        self.claude()
        relay.set_enabled(self.ws, True)
        (home / "auth.json").unlink()
        self.assertEqual(self.rows()["codex:one"]["status"], "login")
        self.codex("one")
        (self.ws / lanes.WORKSPACE_PROFILE).write_text(
            '<!-- orchestration-lanes:v1 -->\n```json\n{"extends":"default","pools":["codex","claude"],'
            '"restricted_data_pools":["claude"]}\n```\n')
        self.quotas({"_pending": {"open": {"request": {"restricted_data": True}}}})
        self.assertEqual(self.rows()["codex:one"]["status"], "restricted")
        self.assertEqual(relay.candidates(self.ws, only="codex:one")[0]["status"], "restricted")
        self.assertEqual(relay.successor(self.ws)[0]["pool"], "claude")

    def test_choices_exist_in_the_resolver_catalog(self):
        catalog = lanes.parse_historical_candidates(lanes.BUNDLED_MEASUREMENTS.read_text(encoding="utf-8"))
        approved = {(lanes.canonical_model_id(row["model"]), row["effort"]) for row in catalog}
        for models in relay.MODELS.values():
            for model, effort in models.items():
                self.assertIn((model.removesuffix("-high"), effort), approved)

    def test_configured_accounts_limits_and_missing_logins(self):
        home = self.codex("alias")
        write(self.orch / "codex-pool.json", {
            "thresholds": {"five_hour": 90, "weekly": 90},
            "homes": [{"name": "one", "path": str(home), "tier": "personal"}]})
        write(self.orch / "accounts.json", {"version": 1, "accounts": {"claude": {"name": "a"}}})
        self.assertEqual(self.rows()["claude:a"]["status"], "login")
        self.claude()
        self.quotas({"codex-one": {"five_hour_pct": 1}, "claude:a": {"weekly_pct": 26}})
        self.assertEqual(list(self.rows()), ["codex:one", "claude:a"])
        write(self.orch / "pool-limits.json", {"codex": {"mode": "protect", "until": None}})
        self.assertEqual(self.rows()["codex:one"]["status"], "protected")
        self.assertEqual(relay.successor(self.ws)[0]["pool"], "claude:a")
        self.quotas({"codex-one": {"five_hour_pct": 1}})
        self.assertEqual(relay.successor(self.ws)[0]["status"], "protected")
        self.assertEqual(relay.successor(self.ws, avoid=["codex:one"])[0]["status"], "unknown")
        write(self.orch / "pool-limits.json", {"claude": {"mode": "close", "until": None}})
        self.assertEqual(self.rows()["claude:a"]["status"], "closed")
        (self.ws / lanes.WORKSPACE_PROFILE).write_text(
            '<!-- orchestration-lanes:v1 -->\n```json\n{"extends":"default","pools":["claude"]}\n```\n')
        self.assertEqual(self.rows()["codex:one"]["status"], "restricted")
        self.assertEqual(relay.successor(self.ws), (None, None))
        with patch.object(relay.shutil, "which", return_value=None):
            self.assertEqual(self.rows()["codex:one"]["status"], "missing")

    def test_reset_estimates_are_per_window_and_account(self):
        now = datetime.now(timezone.utc)
        expired = int(now.timestamp()) - 60
        event = {"timestamp": stamp(-3), "type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
            "primary": {"window_minutes": 300, "used_percent": 96, "resets_at": expired},
            "secondary": {"window_minutes": 10080, "used_percent": 90, "resets_at": expired}}}}
        self.codex("a", event)
        self.codex("b")
        self.assertEqual(self.rows()["codex:a"]["pct"], 0)
        self.assertEqual(self.rows()["codex:b"]["status"], "unknown")
        self.assertEqual(relay.successor(self.ws)[0]["pool"], "codex:a")
        later, sooner = stamp(60), stamp(5)
        self.quotas({"codex-a": {"weekly_pct": 98, "weekly_resets_at": later, "observed_at": stamp(-1)},
                     "codex-b": {"five_hour_pct": 90, "five_hour_resets_at": sooner}})
        self.assertEqual(self.rows()["codex:a"]["pct"], 98)
        self.assertEqual(relay.successor(self.ws), (None, sooner))
        self.assertEqual(relay.successor(self.ws, avoid=["codex:b"]), (None, later))
        self.quotas({"codex": {"weekly_pct": 97, "weekly_resets_at": later}})
        self.assertEqual(relay.successor(self.ws), (None, later))

    def test_early_handover_keeps_the_remaining_quota_visible_until_a_real_refusal(self):
        self.codex("one")
        self.quotas({"codex-one": {"weekly_pct": 85, "source_time": stamp(-2)}})
        relay.set_limit(self.ws, "codex:one", 15)
        hand = {"from": "codex:one", "to": "claude", "at": stamp(-1), "why": "quota", "accepted": 0}
        relay.save_state(self.ws, handovers=[hand])
        self.assertEqual(self.rows()["codex:one"]["status"], "full")
        relay.record_early(self.ws, hand["at"])
        relay.set_limit(self.ws, "codex:one", 5)  # A later choice does not turn it into a refusal.
        self.assertEqual(self.rows()["codex:one"]["pct"], 85)
        unit.append_event(self.ws / unit.LOG, "job", "started", account="codex-one",
                          run={"kind": "quota", "ended": stamp(-1)})
        self.assertEqual(self.rows()["codex:one"]["status"], "full")

    def test_both_quotas_of_an_account_are_kept_apart(self):
        self.claude()
        self.codex("a")
        soon, later = stamp(40), stamp(200)
        self.quotas({"claude": {"five_hour_pct": 19, "five_hour_resets_at": soon, "weekly_pct": 87, "weekly_resets_at": later},
                     "codex-a": {"weekly_pct": 30, "source_time": stamp()}})
        rows = self.rows()
        self.assertEqual(rows["claude"]["pct"], 87)  # The handover still follows the fuller one.
        self.assertEqual(rows["claude"]["windows"], [dict(window="five_hour", own=False, pct=19, reset=soon),
                                                     dict(window="weekly", own=False, pct=87, reset=later)])
        self.assertEqual([(w["window"], w["pct"]) for w in rows["codex:a"]["windows"]], [("five_hour", None), ("weekly", 30)])
        now = datetime.now(timezone.utc)
        found = relay.quota_windows([{"five_hour_pct": 5, "weekly_pct": 20}, {"supported_windows": ["weekly"], "weekly_pct": 60}],
                                    "claude", now)
        self.assertEqual([(w["window"], w["own"], w["pct"]) for w in found],
                         [("five_hour", False, 5), ("weekly", False, 20), ("weekly", True, 60)])
        # A limit that the user wrote for all Codex accounts counts when it is fuller.
        found = relay.quota_windows([{"weekly_pct": 20}, {}, {"weekly_pct": 55}], "codex", now)
        self.assertEqual([(w["window"], w["pct"]) for w in found], [("five_hour", None), ("weekly", 55)])
        self.assertEqual(relay.quota_windows([{}, {}], "claude", now), [])

    def test_quota_refusal_overrides_an_assumed_zero(self):
        self.codex("a")
        self.quotas({"codex-a": {"five_hour_pct": None, "five_hour_resets_at": stamp(-2),
                                 "source_time": stamp(-5), "observed_at": stamp()}})
        self.assertEqual(self.rows()["codex:a"]["pct"], 0)
        unit.append_event(self.ws / unit.LOG, "job", "started", account="codex-a",
                          run={"kind": "quota", "ended": stamp(-1)})
        self.assertEqual(self.rows()["codex:a"]["status"], "full")
        self.assertEqual(self.rows()["codex:a"]["windows"], [])  # Old readings would contradict the refusal.
        self.assertIsNone(relay.successor(self.ws)[0])
        self.quotas({"codex-a": {"five_hour_pct": 12, "source_time": stamp()}})
        self.assertEqual(self.rows()["codex:a"]["status"], "ready")
        relay.save_state(self.ws, handovers=[{"from": "codex:a", "to": None, "at": stamp(),
                                             "why": "quota", "accepted": 0}])
        self.assertEqual(self.rows()["codex:a"]["status"], "full")

    def test_codex_start_error_without_a_new_counter(self):
        reset = stamp(5)
        refused = {"timestamp": stamp(-1), "type": "event_msg", "payload": {
            "type": "error", "message": "Usage limit reached", "resets_at": reset}}
        self.codex("a", refused)
        self.codex("b", dict(refused, payload={"type": "error", "message": "HTTP 429"}))
        self.quotas({"codex-a": {"five_hour_pct": 96, "five_hour_resets_at": stamp(-2),
                                 "source_time": stamp(-5)}})
        self.assertEqual(self.rows()["codex:a"]["status"], "full")
        self.assertEqual(relay.successor(self.ws, avoid=["codex:b"]), (None, reset))
        self.assertEqual(self.rows()["codex:b"]["status"], "unknown")

    def test_repeat_panels_reuse_scans_but_refresh_errors_and_changed_logins(self):
        usage = {"timestamp": stamp(-2), "type": "event_msg", "payload": {"type": "token_count",
                 "rate_limits": {"primary": {"window_minutes": 300, "used_percent": 12}}}}
        home = self.codex("a", usage)
        self.codex("b", {"type": "session_meta"})
        with patch.object(relay.time, "monotonic", return_value=100) as clock, \
                patch.object(relay.read_quota, "_scan_codex_log", wraps=relay.read_quota._scan_codex_log) as scan:
            self.assertEqual(self.rows()["codex:a"]["pct"], 12)
            self.assertEqual(scan.call_count, 2)
            clock.return_value += 5
            relay.snapshot(self.ws)
            relay.successor(self.ws)
            self.assertEqual(scan.call_count, 2)
            failure = {"type": "event_msg", "timestamp": stamp(-1),
                       "payload": {"type": "error", "codex_error_info": "usage_limit_exceeded", "account_id": "a"}}
            write(home / "sessions" / "refused.jsonl", failure)
            clock.return_value += 25
            self.assertEqual(self.rows()["codex:a"]["status"], "full")
            reads = scan.call_count
            self.assertGreater(reads, 2)
            self.assertEqual(self.rows()["codex:a"]["status"], "full")
            self.assertEqual(scan.call_count, reads)
            write(home / "auth.json", {"tokens": {"account_id": "changed"}})
            self.assertEqual(self.rows()["codex:a"]["status"], "unknown")
            self.assertGreater(scan.call_count, reads)


if __name__ == "__main__":
    unittest.main()
