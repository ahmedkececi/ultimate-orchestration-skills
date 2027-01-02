"""Easy ranking uses local results only inside the score floor and headroom band."""

import json
from pathlib import Path
import random
import sys

import _test_env  # noqa: F401

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_difficulty import RoutingCase, authorized_lane, profile_text, routing_block, run_script  # noqa: E402

FAST = "gpt-6.3-astra:medium"
SLOW = "gpt-6.2-sol:high"


def records(lane, passed, total, **fields):
    model, effort = lane.split(":")
    return [{"unit": f"{model}-{i}", "role": "coding", "size": "s", "model": model, "effort": effort,
             "result": "pass" if i < passed else "fail", "date": "2026-12-19", **fields} for i in range(total)]


class LocalLearningTests(RoutingCase):
    def test_correction_breaks_tie_and_other_pool_does_not_count(self):
        rows = records(FAST, 8, 8) + records(SLOW, 8, 8)
        rows[0].update(pool="codex", corrected=True)
        self.put("lane-outcomes.json", rows)
        self.assertEqual(self.order(unit_size="s")[:2], [SLOW, FAST])
        rows[0].update(corrected=False)
        rows.extend(dict(row, unit="x" + row["unit"]) for row in records(FAST, 0, 8, pool="other"))
        self.put("lane-outcomes.json", rows)
        self.assertEqual(self.order(unit_size="s")[:2], [FAST, SLOW])

    def test_lower_bound_before_time_only_on_easy(self):
        rows = records(FAST, 8, 8) + records(SLOW, 37, 40)
        self.put("lane-outcomes.json", rows)
        self.assertEqual(self.order(unit_size="s")[:2], [SLOW, FAST])
        self.assertEqual(self.order(unit_size="m")[:2], [FAST, SLOW])
        self.assertEqual(self.order()[:2], [FAST, SLOW])
        baseline = [json.dumps(self.resolve(difficulty=d, unit_size="s")) for d in ("normal", "hard")]
        self.profile(routing_block('{"easy_learning": false}'))
        self.assertEqual(self.order(unit_size="s")[:2], [FAST, SLOW])
        self.assertEqual([json.dumps(self.resolve(difficulty=d, unit_size="s")) for d in ("normal", "hard")], baseline)
        self.profile(routing_block('{"easy_learning": 0}'))
        with self.assertRaisesRegex(ValueError, "easy_learning"):
            self.easy(unit_size="s")

    def test_threshold_ignores_duplicates_environment_and_other_classes(self):
        rows = records(FAST, 6, 8) + records(SLOW, 7, 7)
        rows += [dict(rows[-1]), dict(rows[-1], unit="env", environment=True),
                 dict(rows[-1], unit="other", role="reasoning"), dict(rows[-1], unit="big", size="l")]
        self.put("lane-outcomes.json", rows)
        self.assertEqual(self.order(unit_size="s")[:2], [FAST, SLOW])
        rows.append(dict(rows[-1], size="s", unit="eighth"))
        for seed in range(3):
            random.Random(seed).shuffle(rows)
            self.put("lane-outcomes.json", rows)
            self.assertEqual(self.order(unit_size="s")[:2], [SLOW, FAST])
        self.put("lane-outcomes.json", records(FAST, 8, 8) + records(SLOW, 8, 8))
        self.assertEqual(self.order(unit_size="s")[:2], [FAST, SLOW])

    def test_sized_failures_demote_a_lane_like_unsized_failures(self):
        rows = records(FAST, 0, 8)
        self.put("lane-outcomes.json", [{k: v for k, v in row.items() if k != "size"} for row in rows])
        baseline = [json.dumps(self.resolve(difficulty=d, unit_size="s")["ranked"]) for d in ("normal", "hard")]
        for row in rows[:4]:
            row["size"] = "l"
        self.put("lane-outcomes.json", rows)
        self.assertEqual(self.order(unit_size="s")[-1], FAST)
        self.assertEqual([json.dumps(self.resolve(difficulty=d, unit_size="s")["ranked"])
                          for d in ("normal", "hard")], baseline)

    def test_learning_respects_existing_limits(self):
        other = "gemini-4-neon:medium"
        below = "gpt-6.1-terra:medium"
        self.put("lane-outcomes.json", records(FAST, 6, 8) + records(other, 8, 8) + records(below, 20, 20))
        self.assertEqual(self.order(unit_size="s")[:3], [other, SLOW, FAST])
        self.assertEqual(self.order(unit_size="s")[-1], below)
        self.assertEqual(self.order(unit_size="s", manager_pool="gemini")[0], FAST)
        self.usage(gemini=60)
        self.assertEqual(self.order(unit_size="s")[0], FAST)
        self.usage()
        self.put("pool-limits.json", {"gemini": {"mode": "protect", "until": None}})
        self.assertEqual(self.order(unit_size="s")[0], FAST)
        self.assertEqual({r["pool"] for r in self.easy(unit_size="s", restricted_data=True)["ranked"]}, {"claude"})
        self.put("project-profile.md", profile_text(authorized_lane("gpt-6.3-astra", "medium", "codex")))
        self.assertNotIn(other, self.order(unit_size="s"))

    def test_preview_explains_the_actual_move_without_writing(self):
        self.profile(routing_block('{"manager_pool": "claude"}'))
        self.put("lane-outcomes.json", records(FAST, 6, 8) + records(SLOW, 8, 8))

        def snapshot():
            return {p: p.read_bytes() for p in self.ws.rglob("*") if p.is_file()}

        before = snapshot()
        result = run_script("outcomes.py", "--workspace", str(self.ws), "report", "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        preview = " ".join(json.loads(result.stdout)["ranking"])
        for word in (FAST, SLOW, "2 to 1", "Wilson", "headroom"):
            self.assertIn(word, preview)
        self.assertEqual(snapshot(), before)

    def test_preview_explains_when_learning_is_off(self):
        self.profile(routing_block('{"easy_learning": false}'))
        self.put("lane-outcomes.json", records(FAST, 6, 8) + records(SLOW, 8, 8))
        result = run_script("outcomes.py", "--workspace", str(self.ws), "report")
        self.assertIn("easy_learning is off", result.stdout)
        self.assertNotIn("would move", result.stdout)
