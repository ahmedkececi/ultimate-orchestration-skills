"""Regression tests for local state and default routing."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_resolve_lanes import SCRIPTS_DIR, authorized_lane, fresh_state, profile_text, resolve_lanes, run_script  # noqa: E402
from test_resolve_lanes_benchmarks import observation  # noqa: E402

import outcomes
import pool_limits
import read_quota
import session_audit


NOW = datetime(2026, 11, 21, 16, tzinfo=timezone.utc)
OPUS = "claude-opus-5-6"
LANE = ("accuracy", OPUS, "high")


def outcome(unit, result="pass", date="2026-11-21"):
    return {"unit": unit, "role": "accuracy", "model": OPUS, "effort": "high", "result": result, "date": date}


class StateTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = Path(folder.name)
        (self.ws / ".orchestration").mkdir()
        pools = ["claude", "codex", "gemini", "deepseek"]
        profile = {"extends": "default", "pools": pools}
        (self.ws / resolve_lanes.WORKSPACE_PROFILE).write_text(
            "<!-- orchestration-lanes:v1 -->\n```json\n" + json.dumps(profile) + "\n```\n", encoding="utf-8")
        (self.ws / resolve_lanes.WORKSPACE_STATE).write_text(
            json.dumps({pool: fresh_state() for pool in pools}), encoding="utf-8")

    def resolve(self, role="accuracy"):
        return resolve_lanes.resolve_from_paths(workspace=self.ws, now=NOW, role=role)

    def measurements(self, rows):
        (self.ws / resolve_lanes.WORKSPACE_MEASUREMENTS).write_text(
            "<!-- workspace-measurements:v1 -->\n<!-- observations:start -->\n```json\n" + json.dumps({"measurements": rows})
            + "\n```\n<!-- observations:end -->", encoding="utf-8")

    def test_future_scores_do_not_count_as_evidence(self):
        model = "gemini-4-neon"
        future = [{**observation(model, 100, metric="accuracy", source=source), "date": "2026-11-22"}
                  for source in ("b", "c")]
        self.measurements([observation(model, 70, metric="accuracy"), *future])
        report = self.resolve()
        self.assertEqual(report["recommended"]["score"], 70)
        self.assertIn("1 benchmark source", report["evidence"]["reasons"])
        self.assertEqual(sum(model in w and "2026-11-22" in w for w in report["warnings"]), 1)
        self.measurements(future)
        report = self.resolve()
        self.assertEqual(report["score_basis"], "historical")
        self.assertNotIn("current scores", report["evidence"]["reasons"])

    def record(self, unit):
        return run_script("outcomes.py", "--workspace", str(self.ws), "record", "--unit", unit,
                          "--role", "accuracy", "--model", OPUS, "--effort", "high", "--result", "pass")

    def test_unit_ids_keep_case(self):
        for unit in ("RunA", "runa"):
            result = self.record(unit)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(outcomes.summarize(outcomes.load_outcomes(self.ws))[LANE]["total"], 2)

    def test_new_outcomes_have_utc_times(self):
        self.assertEqual(self.record("u").returncode, 0)
        row, = outcomes.load_outcomes(self.ws)
        self.assertIn("recorded_at", row)
        stamp = datetime.fromisoformat(row["recorded_at"].replace("Z", "+00:00"))
        self.assertEqual(stamp.utcoffset(), timedelta(0))
        self.assertEqual(stamp.date().isoformat(), row["date"])

    def test_recent_outcomes_ignore_file_order(self):
        old = [outcome(f"z{i}", "fail", "2026-11-20") for i in range(40)]
        new = [outcome(f"a{i}") for i in range(40)]
        for rows in (old + new, new + old):
            self.assertEqual(outcomes.summarize(rows)[LANE]["verdict"], "proven")
        same_day = [{**row, "date": "2026-11-21", "recorded_at": "2026-11-21T09:00:00+00:00"} for row in old]
        later = [{**row, "recorded_at": "2026-11-21T09:00:00.001000+00:00"} for row in new]
        self.assertEqual(outcomes.summarize(later + same_day)[LANE]["passed"], 40)
        tied = [{**row, "date": "2026-11-21"} for row in old] + new
        self.assertEqual(outcomes.summarize(tied), outcomes.summarize(tied[::-1]))

    def test_duplicate_and_conflicting_outcomes(self):
        rows = [outcome("a"), outcome("a"), outcome("b"), outcome("b", "fail"), outcome("b")]
        (self.ws / outcomes.OUTCOMES_FILE).write_text(json.dumps(rows), encoding="utf-8")
        report = run_script("outcomes.py", "--workspace", str(self.ws), "report")
        self.assertIn("1/1", report.stdout)
        self.assertIn("conflict", report.stderr.lower())
        self.assertTrue(any("conflict" in w.lower() and "'b'" in w for w in self.resolve()["warnings"]))

    def limit(self, *args):
        return run_script("pool_limits.py", "--workspace", str(self.ws), *args)

    def test_closed_pool_must_be_opened_first(self):
        self.assertEqual(self.limit("protect", "claude").returncode, 0)
        self.assertEqual(self.limit("close", "claude", "--hours", "1").returncode, 0)
        path = self.ws / pool_limits.LIMITS_FILE
        before = path.read_bytes()
        result = self.limit("protect", "gemini", "claude")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("open claude", result.stderr.lower())
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.limit("open", "claude").returncode, 0)
        self.assertEqual(self.limit("protect", "claude").returncode, 0)

    def test_limits_expire_at_the_deadline(self):
        path = self.ws / pool_limits.LIMITS_FILE
        for mode in ("close", "protect"):
            path.write_text(json.dumps({"claude": {"mode": mode, "until": NOW.isoformat()}}), encoding="utf-8")
            self.assertEqual(pool_limits.read_limits(self.ws, NOW - timedelta(seconds=1)), {"claude": mode})
            self.assertEqual(pool_limits.read_limits(self.ws, NOW), {})
        path.write_text('{"claude":{"mode":"close","until":"2000-01-01T00:00:00+00:00"}}', encoding="utf-8")
        self.assertEqual(self.limit("protect", "claude").returncode, 0)

    def test_default_routes_with_and_without_gemini(self):
        for role in ("accuracy", "knowledge"):
            self.assertEqual(self.resolve(role)["recommended"]["pool"], "gemini")
        self.assertEqual(self.limit("close", "gemini").returncode, 0)
        for role, score in (("accuracy", 81), ("knowledge", 89)):
            with self.subTest(role=role):
                report = self.resolve(role)
                self.assertTrue(report["dispatch_ok"])
                lane = report["recommended"]
                self.assertEqual((lane["model"], lane["effort"], lane["score"]), (OPUS, "high", score))
                if role == "accuracy":
                    self.assertIn(("claude-sonnet-5-6", "high", 76),
                                  [(r["model"], r["effort"], r["score"]) for r in report["ranked"]])

    def test_knowledge_preference_only_applies_to_default_historical_scores(self):
        models = ((OPUS, "claude", 89), ("gemini-4-neon", "gemini", 87))
        self.measurements([observation(model, score, metric="knowledge") for model, _, score in models])
        self.assertEqual(self.resolve("knowledge")["recommended"]["model"], OPUS)
        self.measurements([])
        lanes = [authorized_lane(model, "high", pool, roles=("knowledge",)) for model, pool, _ in models]
        (self.ws / resolve_lanes.WORKSPACE_PROFILE).write_text(profile_text(*lanes), encoding="utf-8")
        self.assertEqual(self.resolve("knowledge")["recommended"]["model"], OPUS)

    def test_pool_limits_are_local(self):
        self.assertTrue(session_audit._is_tracked_local_or_secret(".orchestration/pool-limits.json"))

    def test_quota_user_agent(self):
        def agent():
            opener = MagicMock()
            opener.open.side_effect = OSError("offline")
            read_quota._fetch_claude_live("token", http_opener=opener)
            return opener.open.call_args.args[0].get_header("User-agent")

        version = (SCRIPTS_DIR.parent / "VERSION").read_text(encoding="utf-8").strip()
        self.assertEqual(agent(), f"ultimate-orchestration-skills/{version}")
        with patch.object(Path, "read_text", side_effect=FileNotFoundError):
            self.assertEqual(agent(), "ultimate-orchestration-skills/2.0")


if __name__ == "__main__":
    unittest.main()
