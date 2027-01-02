import json
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "qb-benchmarks" / "scripts"))

import relay_memory as memory
import relay_state as store


def talk(*said, days=0):
    """Rows as the panel chat keeps them: (who, text, more fields)."""
    at = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return [{"id": number, "at": at, "from": who, "kind": "message", "text": text, **(more[0] if more else {})}
            for number, (who, text, *more) in enumerate(said, 1)]


class MemoryTests(unittest.TestCase):
    def texts(self, rows, **options):
        return [row["text"] for row in memory.recent(rows, **options)[0]]

    def test_long_answers_and_notices_never_push_out_what_the_user_said(self):
        said = []
        for number in range(12):
            said += [("user", f"Service {number} uses port {4000 + number}."), ("manager", "ş" * 6000)]
            said += [("system", "Unit done.", {"kind": "notice"})] * 30
        rows, older = memory.recent(talk(*said))
        self.assertEqual([row["text"] for row in rows if row["from"] == "user"],
                         [f"Service {number} uses port {4000 + number}." for number in range(12)])
        self.assertEqual(older, 0)
        self.assertLess(memory.size(rows), 16 * 1024)
        self.assertEqual([row["id"] for row in rows], sorted(row["id"] for row in rows))

    def test_the_rest_is_counted_when_the_user_wrote_more_than_fits(self):
        rows, older = memory.recent(talk(*[("user", f"{number} " + "word " * 100) for number in range(60)]))
        self.assertEqual(len(rows) + older, 60)
        self.assertTrue(rows[-1]["text"].startswith("59 "))
        long, older = memory.recent(talk(("user", "start " + "x" * 12000 + " end")))
        self.assertEqual((older, long[0]["text"][:5], long[0]["text"][-3:]), (0, "start", "end"))
        self.assertIn("[cut]", long[0]["text"])

    def test_edits_and_rewinds_follow_the_panel(self):
        edited = talk(("user", "red"), ("manager", "red it is"), ("user", "blue", {"edit": 1}), ("user", "go on"))
        self.assertEqual(self.texts(edited), ["blue", "go on"])
        twice = talk(("user", "red"), ("user", "blue", {"edit": 1}), ("manager", "ok"), ("user", "green", {"edit": 2}))
        self.assertEqual(self.texts(twice), ["green"])
        # The user went back in the app and then undid it: the message after row 2 takes the place of row 3 only.
        undone = talk(("user", "red"), ("manager", "ok"), ("user", "blue", {"edit": 1, "after": 0}),
                      ("user", "go on", {"edit": 3, "after": 2}))
        self.assertEqual(self.texts(undone), ["red", "ok", "go on"])

    def test_an_answer_comes_with_its_question_and_a_quote_with_its_text(self):
        rows = talk(("manager", "Which color?", {"kind": "question", "options": ["Red", "Blue"]}),
                    ("user", "The second one", {"kind": "answer", "to": 1}),
                    ("user", "Keep this", {"quote": {"id": 1, "text": "Which color?"}}))
        found = memory.recent(rows)[0]
        self.assertEqual(found[1]["answers"], {"question": "Which color?", "options": ["Red", "Blue"]})
        self.assertEqual(found[2]["quotes"], ["Which color?"])

    def test_approvals_waiting_messages_and_old_quotes_stay_out(self):
        rows = talk(("manager", "Push?", {"kind": "question", "approve": {"do": "push"}}),
                    ("user", "Yes", {"kind": "answer", "to": 1}), ("user", "in the app", {"place": "chat"}),
                    ("user", "seen", {"place": "panel"}), ("user", "not yet", {"place": "panel"}))
        self.assertEqual(self.texts(rows, delivered=4), ["in the app", "seen"])
        old = talk(("user", "Seven days."), days=40)
        self.assertEqual(self.texts(old), [])
        self.assertEqual([row["id"] for row in memory.conversation(old, keep={1})], [1])

    def test_decisions_come_from_individual_replies_or_the_message(self):
        parts = [dict(id=1, text="Leave it red.", reply="Always use blue."), dict(id=1, text="How long?", reply="Seven days.")]
        rows = talk(("manager", "Leave it red. How long?"), ("user", "No exceptions.", dict(quote=parts)))
        batch = [memory.entry(rows[-1], {})]
        known = dict(read=None, rows=[])
        lesson = memory.lesson(batch, known)
        phrases = ["Leave it red.", "Always use blue.", "How long?", "Seven days.", "No exceptions."]
        self.assertEqual(sorted(phrases, key=lesson.index), phrases)
        candidates = [*phrases, "Always use green.", "blue. Seven", "days. No exceptions."]
        reply = json.dumps(dict(decisions=[dict(id=2, quote=text) for text in candidates]))
        learned = memory.learned(known, batch, reply)
        self.assertEqual([item["text"] for item in learned["rows"]], [phrases[1], *phrases[3:]])

    def test_an_old_decision_comes_back_with_its_later_version(self):
        rows = talk(("user", "Never attach the invoice PDF to an e-mail."), ("manager", "Understood, no invoice attachments."),
                    ("user", "Keep the receipts for seven days."), ("manager", "Done."), *[("user", f"Go on with step {n}") for n in range(30)],
                    ("user", "Make the receipts thirty days."), ("manager", "Receipts stay thirty days now."))
        ids = [row["id"] for row in memory.related(rows, "Show on the page how long we keep the receipts", 36)]
        self.assertEqual(ids[-1], 35)
        self.assertEqual([row["id"] for row in memory.related(rows, "fix the invoice pdf download", 36)], [1])
        self.assertEqual(memory.related(rows, "go on", 36), [])
        self.assertEqual(memory.related(rows, "fix the invoice pdf download", 36, told=[1]), [])

    def test_words_match_in_turkish_with_other_endings(self):
        rows = talk(("user", "Fatura PDF'lerini hiçbir zaman e-postaya ekleme"), ("manager", "Tamam"),
                    ("user", "İstatistik sayfası quebee_panel.py içinde kalsın"), ("user", "devam et"))
        self.assertEqual([row["id"] for row in memory.related(rows, "faturanın pdf indirmesi bozuk", 4)], [1])
        self.assertEqual([row["id"] for row in memory.related(rows, "quebee_panel.py yavaş", 4)], [3])
        self.assertEqual(memory.fold("IŞIK İstatistik"), memory.fold("ışık istatistik"))

    def test_the_small_model_can_only_point_at_what_the_user_wrote(self):
        rows = talk(("user", "Keep receipts for seven days, please."), ("user", "Actually  thirty."), ("user", "Never use red."),
                    ("user", "Forget what I said about red."), ("user", "Blue then"))
        batch = [memory.entry(row, {}) for row in rows[:4]]
        reply = {"decisions": [{"id": 1, "quote": "Keep receipts for seven days"}, {"id": 2, "quote": "Actually thirty."},
                               {"id": 3, "quote": "Never use red."}, {"id": 4, "quote": "Use green"}, {"id": 9, "quote": "Blue"}, 7],
                 "ended": [{"old": 1, "by": 2}, {"old": 3, "by": 4}, {"old": 2, "by": 1}]}
        known = memory.learned(dict(read=None, rows=[]), batch, "```json\n" + json.dumps(reply) + "\n```")
        self.assertEqual(known["read"], 4)
        found = memory.valid(rows, known)
        self.assertEqual([(item["id"], item["text"], item.get("instead_of")) for item in found],
                         [(2, "Actually thirty.", "Keep receipts for seven days")])
        self.assertEqual(memory.sources(rows, known), {1, 2})
        self.assertEqual(memory.valid([*rows, dict(rows[0], id=6, edit=2, text="Sixty.")], known), [])
        with self.assertRaises(ValueError):
            memory.learned(known, batch, "I found nothing.")


class RecallTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.ws, self.old = root / "project", root / "old.jsonl"
        self.ws.mkdir()
        env = patch.dict(os.environ, XDG_CONFIG_HOME=str(root / "config"))
        env.start()
        self.addCleanup(env.stop)

    def test_replies_are_searchable_and_in_the_order_the_user_wrote_them(self):
        store.post(self.ws, "manager", "message", "Use old.py? And the port?")
        parts = [dict(id=1, text="Use old.py?", reply="Use checkout.py."), dict(id=1, text="And the port?", reply="Keep port 4417.")]
        store.post(self.ws, "user", "message", "Go ahead.", quote=parts, place="panel")
        rows = memory.load(self.ws)
        self.assertEqual(memory.related(rows, "checkout.py", 2), rows[1:])
        self.assertEqual(memory.related(rows, "old.py", 2), [])
        self.assertIn("Keep port 4417.", memory.remind(self.ws, dict(past=dict(through=2, told=[])), "port 4417"))
        self.assertIn("Use checkout.py.", memory.recall(self.ws, "Find checkout.py"))
        self.assertIn("Keep port 4417.", memory.recall(self.ws, 1))
        shown = memory.recall(self.ws, 2)
        phrases = ["Use old.py?", "Use checkout.py.", "And the port?", "Keep port 4417.", "Go ahead."]
        self.assertEqual(sorted(phrases, key=shown.index), phrases)
        prompt = store.panel_text(self.ws, rows[1:], plain=True)
        self.old.write_text(json.dumps(dict(type="user", message=dict(content=prompt))) + "\n", encoding="utf-8")
        memory.join(self.ws, dict(client="claude", transcript=str(self.old)))
        self.assertEqual(memory.load(self.ws), rows)

    def test_recall_finds_messages_command_output_and_hides_secrets(self):
        store.post(self.ws, "user", "message", "Use port 4417 for the login service.", place="chat")
        store.post(self.ws, "manager", "message", "The login service runs on port 4417.")
        noise = "\n".join(f"{n:05d} login/cache_{n}.py ok" for n in range(3000))
        rows = [{"type": "user", "message": {"content": [{"type": "tool_result", "content": noise
                 + "\nFAIL login/test_login.py line 345: unexpected value\napi_key = sk-ant-" + "a1B2" * 12}]}},
                {"type": "assistant", "message": {"content": [{"type": "text", "text": "Which line did the login test fail in?"}]}}]
        self.old.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        with store._locked(self.ws):
            memory.remember(self.ws, dict(client="claude", session="one", transcript=str(self.old)))
        found = memory.recall(self.ws, "Which line did the login test fail in?\nWhich port has the login service?\napi_key")
        self.assertIn("line 345", found)
        self.assertIn("4417", found)
        self.assertNotIn("a1B2a1B2", found)
        self.assertLessEqual(len(found.encode()), 4 * 1024 + 60)
        self.assertIn("4417 for the login", memory.recall(self.ws, 1))
        self.assertIn("Then #2 manager", memory.recall(self.ws, 1))
        self.assertIn("no message 9", memory.recall(self.ws, 9))
        memory.recall(self.ws, "")
        store.forget(self.ws)
        self.assertEqual(memory.sessions(self.ws), [])

    def test_a_decision_outlives_thirty_days_and_other_messages_do_not(self):
        for text in ("Receipts stay seven days.", "Actually thirty days.", "Thanks!"):
            store.post(self.ws, "user", "message", text, place="chat")
        path = store._path(self.ws, "chat.jsonl")
        path.write_text(path.read_text(encoding="utf-8").replace(store.utc_now()[:4] + "-", "2020-"), encoding="utf-8")
        store.save_state(self.ws, read=3)
        store.write_file(store._path(self.ws, "decisions.json"), dict(read=3, rows=[
            dict(id=1, text="Receipts stay seven days.", until=2), dict(id=2, text="Actually thirty days.")]))
        store.post(self.ws, "user", "message", "go on", place="chat")
        rows = memory.load(self.ws)
        self.assertEqual([row["id"] for row in rows], [1, 2, 4])
        self.assertEqual([item["id"] for item in memory.valid(rows, memory.decisions(self.ws))], [2])

    def test_what_the_user_wrote_before_quebee_joined_comes_along_once(self):
        lines = [{"type": "user", "timestamp": store.utc_now(), "message": {"content": text}} for text in (
            "Use port 4417.", "<command-name>/model</command-name>", "The shop is called Fern.", "go on", "later")]
        self.old.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        store.post(self.ws, "user", "message", "go on", place="chat")
        turn = dict(client="claude", session="one", transcript=str(self.old), prompt=1)
        memory.join(self.ws, turn)
        memory.join(self.ws, turn)
        self.assertEqual([row["text"] for row in memory.load(self.ws)], ["Use port 4417.", "The shop is called Fern.", "go on"])
        self.assertEqual([row["id"] for row in memory.load(self.ws)], [-2, -1, 1])
        self.assertIn("4417", memory.recall(self.ws, -2))

    def test_a_refresh_leaves_a_trace_and_the_next_message_brings_old_ones_back(self):
        store.post(self.ws, "user", "message", "Never attach the invoice PDF to an e-mail.", place="chat")
        store.post(self.ws, "user", "message", "The footer stays grey for good.", place="chat")
        for number in range(40):
            store.post(self.ws, "user", "message", f"Step {number}: " + "please check every part of this page again " * 12, place="chat")
        turn = dict(client="claude", session="one", transcript=str(self.old), delivered=0, prompt=42)
        batch, known = memory.unlearned(self.ws)
        self.assertEqual(batch[0]["id"], 1)
        memory.learn(self.ws, batch, json.dumps(dict(decisions=[dict(id=2, quote="The footer stays grey for good.")], ended=[])))
        self.assertEqual(memory.unlearned(self.ws)[0], [])
        with store._locked(self.ws):
            fresh = store.moved(self.ws, turn, "two")
            self.assertEqual(fresh["past"]["told"], [2])
            self.assertIn("invoice PDF", memory.remind(self.ws, fresh, "send the invoice as a pdf by e-mail"))
            self.assertIsNone(memory.remind(self.ws, fresh, "send the invoice as a pdf by e-mail"))
            fresh["past"] = memory.past(self.ws, dict(fresh, prompt=43), compacted=True)
            self.assertIn("footer stays grey", memory.remind(self.ws, fresh, "go on"))
            self.assertIsNone(memory.remind(self.ws, fresh, "go on"))
        self.assertEqual([row["session"] for row in memory.sessions(self.ws)], ["one"])


if __name__ == "__main__":
    unittest.main()
