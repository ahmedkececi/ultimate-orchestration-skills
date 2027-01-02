"""First-delivery reports and optional measurements."""

import json
from pathlib import Path
import random
import sys
import tempfile
import unittest

import _test_env  # noqa: F401

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_resolve_lanes import run_script  # noqa: E402
import outcomes  # noqa: E402


def outcome(unit, **fields):
    return {"unit": unit, "role": "coding", "size": "s", "model": "m", "effort": "high",
            "result": "pass", "date": "2026-12-19", **fields}


class OutcomeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = Path(folder.name)
        self.path = self.ws / ".orchestration/lane-outcomes.json"
        self.path.parent.mkdir()

    def command(self, *args):
        return run_script("outcomes.py", "--workspace", str(self.ws), *args)

    def report(self, rows):
        self.path.write_text(json.dumps(rows), encoding="utf-8")
        result = self.command("report", "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)["lanes"]

    def test_unit_records_correction_and_pool(self):
        import unit
        job = self.path.parent / "runs/a"
        job.mkdir(parents=True)
        (job / "job.json").write_text('{"fixed":true,"attempts":["a"]}')
        lane = dict(model="m", effort="high", pool="codex")
        unit.outcome(self.ws, dict(id="a", role="coding", lane=lane, result="accepted", run={"turn": 2}), [])
        row, = outcomes.load_outcomes(self.ws)
        self.assertEqual((row.get("pool"), row.get("corrected")), ("codex", True))
        # Version 4.8.0 rejects a row with any other field.
        self.assertLessEqual(json.loads(self.path.read_text(encoding="utf-8"))[0].keys(), outcomes.FIELDS | {
            "recorded_at", "role", "size", "seconds", "quota_pct", "environment"})
        details = self.ws / outcomes.DETAILS_FILE
        for text in ("broken", "[]", '{"a": 1}', '{"a": {"pool": 5, "corrected": "no"}}'):
            details.write_text(text, encoding="utf-8")
            row, = outcomes.load_outcomes(self.ws)
            self.assertFalse({"pool", "corrected"} & row.keys())

    def test_report_separates_pools_and_first_deliveries(self):
        lanes = self.report([outcome("a", pool="codex", corrected=True), outcome("b", pool="other")])
        self.assertEqual({row["pool"]: row["passed"] for row in lanes}, {"codex": 0, "other": 1})

    def test_only_accepted_units_supply_measurements(self):
        rows = [outcome("a", seconds=9, quota_pct=0), outcome("b", seconds=3, date="2026-12-18"),
                outcome("c", quota_pct=4), outcome("d", result="fail", seconds=100, quota_pct=100),
                outcome("e", result="environment"), outcome("f", result="fail", environment=True)]
        lane, = self.report(rows)
        self.assertEqual((lane["units"], lane["passed"], lane["acceptance"]), (4, 3, 0.75))
        self.assertAlmostEqual(lane["wilson_low"], 0.30064, places=4)
        self.assertAlmostEqual(lane["wilson_high"], 0.95441, places=4)
        self.assertEqual((lane["median_seconds"], lane["median_quota_pct"]), (6, 2))
        self.assertEqual((lane["first_date"], lane["last_date"]), ("2026-12-18", "2026-12-19"))
        self.assertEqual(lane["status"], "not enough data")
        text = self.command("report").stdout
        for word in ("not enough data", "95% Wilson", "3/4", "6 s", "2%", "2026-12-18", "2026-12-19"):
            self.assertIn(word, text)

    def test_missing_fields_stay_unknown(self):
        a, b = outcome("a"), outcome("b")
        del a["role"]
        del b["size"]
        lanes = self.report([a, b, outcome("c")])
        self.assertEqual({(r["role"], r["size"]) for r in lanes},
                         {("unknown", "s"), ("coding", "unknown"), ("coding", "s")})
        for row in lanes:
            self.assertIsNone(row["median_seconds"])
            self.assertIsNone(row["median_quota_pct"])
            self.assertEqual(row["units"], 1)

    def test_record_optional_correction_and_pool(self):
        result = self.command("record", "--role", "coding", "--model", "m", "--effort", "high",
                              "--result", "pass", "--unit", "fix", "--pool", "codex", "--corrected")
        self.assertEqual(result.returncode, 0, result.stderr)
        row, = outcomes.load_outcomes(self.ws)
        self.assertEqual((row["pool"], row["corrected"]), ("codex", True))

    def test_record_optional_fields(self):
        args = ("record", "--role", "coding", "--model", "m", "--effort", "high", "--result", "pass")
        result = self.command(*args, "--unit", "a", "--size", "s", "--seconds", "3.5", "--quota-pct", "0")
        self.assertEqual(result.returncode, 0, result.stderr)
        lane, = json.loads(self.command("report", "--format", "json").stdout)["lanes"]
        self.assertEqual((lane["size"], lane["median_seconds"], lane["median_quota_pct"]), ("s", 3.5, 0))
        for flag, value in (("--size", "bad"), ("--seconds", "nan"), ("--quota-pct", "-1")):
            self.assertNotEqual(self.command(*args, "--unit", flag[2:], flag, value).returncode, 0)

    def test_record_counts_prior_units_without_size(self):
        rows = [outcome(str(i), result="fail") for i in range(7)]
        for row in rows:
            del row["size"]
        self.path.write_text(json.dumps(rows), encoding="utf-8")
        result = self.command("record", "--role", "coding", "--model", "m", "--effort", "high",
                              "--unit", "last", "--size", "s", "--result", "fail")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("0/8 · weak", result.stdout)

    def test_record_groups_model_aliases_with_the_canonical_lane(self):
        self.path.write_text(json.dumps([outcome("old", model="opus-5.6")]), encoding="utf-8")
        result = self.command("record", "--role", "coding", "--model", "claude-opus-5-6", "--effort", "high",
                              "--unit", "new", "--size", "s", "--result", "fail")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stdout.splitlines()), 1, result.stdout)
        self.assertIn("claude-opus-5-6:high · first delivery accepted 1/2", result.stdout)

    def test_role_verdict_uses_latest_40_across_sizes(self):
        rows = [outcome("z", result="fail", date="2026-12-18"), outcome("b", size="l", result="fail")]
        rows += [outcome(f"p{i}", size="s" if i % 2 else "l") for i in range(40)]
        del rows[-1]["size"]
        rows.append(dict(rows[2]))
        for seed in range(3):
            random.Random(seed).shuffle(rows)
            self.assertEqual(outcomes.summarize(rows)[("coding", "m", "high")],
                             {"passed": 40, "total": 40, "verdict": "proven"})

    def test_recent_window_and_duplicate_measurements_ignore_file_order(self):
        rows = [outcome(str(i), result="fail", date="2026-12-17") for i in range(40)]
        rows += [outcome("p" + str(i)) for i in range(39)]
        rows += [outcome("x", seconds=5), outcome("x", seconds=7),
                 outcome("x", seconds=1, recorded_at="2026-12-19T13:00:00Z")]
        expected = self.report(rows)
        lane, = expected
        self.assertEqual((lane["units"], lane["passed"], lane["first_date"]), (40, 40, "2026-12-19"))
        self.assertIn(lane["median_seconds"], (5, 7))
        random.Random(12).shuffle(rows)
        self.assertEqual(self.report(rows), expected)
        self.assertEqual(self.report(rows[::-1]), expected)
