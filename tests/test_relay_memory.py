import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "uos-benchmarks" / "scripts"))

import relay_memory as memory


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


if __name__ == "__main__":
    unittest.main()
