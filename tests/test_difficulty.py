"""Tests for --difficulty: easy work takes a good-enough lane, normal and hard rank as before."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_resolve_lanes import authorized_lane, profile_text, resolve_lanes, run_script  # noqa: E402

NOW = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
ROLES = ("coding", "reasoning", "review")
# model, effort, pool, provider, coding, reasoning, accuracy, knowledge, seconds
TABLE = (
    ("claude-opus-5-6", "medium", "claude", "Anthropic", 94, 86, 80, 86, "283"),
    ("claude-sonnet-5-6", "medium", "claude", "Anthropic", 81, 67, 73, 75, "206"),
    ("gpt-6.2-sol", "high", "codex", "OpenAI", 76, 78, 57, 77, "356"),
    ("gpt-6.3-astra", "medium", "codex", "OpenAI", 82, 82, 63, 76, "196"),
    ("gpt-6.1-terra", "medium", "codex", "OpenAI", 56, 48, 64, 54, "217"),
    ("gemini-4-neon", "medium", "gemini", "Google", 75, 76, 84, 79, "462"),
    ("gemini-4-neon", "high", "gemini", "Google", 86, 81, 86, 87, "821"),
)
NEW_FIELDS = ("decision", "difficulty", "high_stakes", "easy_floor", "manager_pool")
PATH_FIELDS = ("measurements_path", "state_path", "profile_path")
WINDOW_FIELDS = ("safety_margin_5h", "safety_margin_weekly")
# SHA-256 of the reports that the resolver printed before --difficulty existed.
GRID_DIGESTS = {
    "coding": "fedf5157c42d217db73bbe7f0d989f0cfabfcbf1ea2fb92985e13ee62eb6e295",
    "live-coding": "5039ae25289b035e850fe97fac91c8b660a23245c48eedaf885dac80e89d5f37",
    "reasoning": "5913155c711d355fe5dd0eb57df49b1d0cf194872009ea731cbd46e396f961a5",
    "review": "2b6b2cfaf03f9428e5d8a30b6d24983e5a36431845505bad6236d5adcbabfc58",
    "cross-review": "e2f5068da468bfc95341240e80ee99a79ca584076baf5340db7072c2872dbc6a",
}


def fixed_burn(pool, model, effort, unit_size, **_):
    """Keep the recorded grid independent of the burn estimates."""
    base = {"claude": 6.0, "codex": 4.0}.get(pool, 3.0)
    return {"five_hour_pct": base, "weekly_pct": base / 2, "safety_margin": 1.25, "safety_margin_5h": 1.25,
            "safety_margin_weekly": 1.25, "source": "fixed", "samples": 0}


def without_window_margins(value):
    """Drop the per-window margins, which v3.1.1 did not report."""
    if isinstance(value, dict):
        return {key: without_window_margins(item) for key, item in value.items() if key not in WINDOW_FIELDS}
    return [without_window_margins(item) for item in value] if isinstance(value, list) else value


def routing_block(text):
    return f"\n<!-- orchestration-routing:v1 -->\n\n```json\n{text}\n```\n"


class RoutingCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = Path(folder.name).resolve()
        (self.ws / ".orchestration").mkdir()
        self.measure(TABLE)
        self.profile()
        self.usage()

    def put(self, name, value):
        text = value if isinstance(value, str) else json.dumps(value)
        (self.ws / ".orchestration" / name).write_text(text, encoding="utf-8")

    def measure(self, table, live=()):
        rows = "".join(
            f"| {model} `{effort}` | {provider} | {coding} | {reasoning} | {accuracy} | {knowledge} | {seconds} |\n"
            for model, effort, _, provider, coding, reasoning, accuracy, knowledge, seconds in table)
        text = ("## Historical routing reference\n\n| Model (effort) | Provider | Coding | Reasoning | Accuracy | "
                "Knowledge work | s/task |\n| --- | --- | --- | --- | --- | --- | --- |\n" + rows)
        if live:
            text += ("\n<!-- observations:start -->\n```json\n" + json.dumps({"measurements": list(live)})
                     + "\n```\n<!-- observations:end -->\n")
        self.put("model-measurements.md", text)

    def profile(self, extra=""):
        lanes = [authorized_lane(row[0], row[1], row[2], roles=ROLES, restricted_data=row[2] == "claude")
                 for row in TABLE]
        self.put("project-profile.md", profile_text(*lanes) + extra)

    def usage(self, **pools):
        pools = {"claude": 10, "codex": 10, "gemini": 10, **pools}
        self.put("provider-state.json", {
            pool: {"status": "up", "five_hour_pct": pct, "weekly_pct": 5, "observed_at": NOW.isoformat()}
            for pool, pct in pools.items() if pct is not None})

    def state(self):
        return json.loads((self.ws / ".orchestration/provider-state.json").read_text(encoding="utf-8"))

    def resolve(self, **options):
        return resolve_lanes.resolve_from_paths(workspace=self.ws, now=NOW, **options)

    def easy(self, **options):
        return self.resolve(**{"difficulty": "easy", "manager_pool": "claude", **options})

    def order(self, **options):
        return [f"{row['model']}:{row['effort']}" for row in self.easy(**options)["ranked"]]


class UnchangedGridTests(RoutingCase):
    STATES = (
        {}, {"claude": 80}, {"claude": 92}, {"claude": 96, "codex": 60}, {"codex": None},
        {"claude": 88, "codex": 87, "gemini": 86},
    )
    LIMITS = ({}, {"claude": "protect"}, {"codex": "close"})
    REQUESTS = {
        "coding": {"role": "coding"},
        "live-coding": {"role": "coding", "cohort": "c1"},
        "reasoning": {"role": "reasoning", "restricted_data": True},
        "review": {"role": "review"},
        "cross-review": {"role": "review", "author_family": "claude"},
    }

    def digest(self, request, **options):
        """Hash every report of the grid for one kind of request."""
        live = [{"model": row[0], "effort": row[1], "metric": "coding", "cohort": "c1", "unit": "points", "source": "s",
                 "date": "2026-12-19", "value": row[4] - 3, "url": "https://example.com/a"} for row in TABLE[:5]]
        self.measure(TABLE, live if "cohort" in request else ())
        self.put("lane-outcomes.json", [
            {"unit": f"u{n}", "role": "coding", "model": "gemini-4-neon", "effort": "high", "result": "fail",
             "date": "2026-12-19"} for n in range(9)])
        total = hashlib.sha256()
        with patch.object(resolve_lanes, "estimate_burn", fixed_burn):
            for state in self.STATES:
                self.usage(**state)
                for limits in self.LIMITS:
                    self.put("pool-limits.json", {pool: {"mode": mode, "until": None} for pool, mode in limits.items()})
                    for size in (None, "m"):
                        report = self.resolve(unit_size=size, candidate="gpt-6.3-astra:medium", **request, **options)
                        for field in NEW_FIELDS + PATH_FIELDS:
                            report.pop(field, None)
                        total.update(json.dumps(without_window_margins(report), indent=2).encode())
        return total.hexdigest()

    def test_normal_and_hard_report_what_they_did_before(self):
        for name, request in self.REQUESTS.items():
            for options in ({}, {"difficulty": "normal"}, {"difficulty": "hard"}):
                with self.subTest(request=name, options=options):
                    self.assertEqual(self.digest(request, **options), GRID_DIGESTS[name])


class EasyRankingTests(RoutingCase):
    def test_easy_work_leaves_a_busy_manager_pool(self):
        self.usage(claude=80, codex=5, gemini=5)
        normal = self.resolve(unit_size="xs")["recommended"]
        self.assertEqual((normal["model"], normal["score"]), ("claude-opus-5-6", 94))
        report = self.easy(unit_size="xs")
        self.assertEqual(report["recommended"]["model"], "gpt-6.3-astra")
        self.assertTrue(report["decision"]["can_start"])
        self.assertEqual(report["decision"]["best_scored"]["model"], "claude-opus-5-6")

    def test_order_is_start_then_manager_then_room_then_time(self):
        self.usage(claude=0, codex=60, gemini=20)
        self.assertEqual(self.order(), [
            "gemini-4-neon:medium", "gemini-4-neon:high",  # 50 and more, the faster one first
            "gpt-6.3-astra:medium", "gpt-6.2-sol:high",  # 25 to 50
            "claude-sonnet-5-6:medium", "claude-opus-5-6:medium",  # the manager's own pool
            "gpt-6.1-terra:medium",  # below the floor
        ])
        self.usage(claude=0, codex=60, gemini=91)
        self.assertEqual(self.order()[-3:-1], ["gemini-4-neon:medium", "gemini-4-neon:high"])

    def test_room_is_compared_in_bands(self):
        for codex, gemini, first in ((50, 0, "gpt-6.3-astra"), (51, 50, "gemini-4-neon"), (75, 74, "gpt-6.3-astra"),
                                     (76, 75, "gemini-4-neon"), (89, 76, "gpt-6.3-astra")):
            self.usage(codex=codex, gemini=gemini)
            self.assertTrue(self.order()[0].startswith(first), (codex, gemini, self.order()))

    def test_lanes_without_a_measured_time_follow_and_burn_breaks_the_tie(self):
        times = {"gpt-6.3-astra": "196*", "gpt-6.2-sol": "-"}
        self.measure([(*row[:8], times.get(row[0], "300")) for row in TABLE])
        burns = {("gemini-4-neon", "medium"): 9.0, ("gpt-6.3-astra", "medium"): 3.0}

        def burn(pool, model, effort, size, **_):
            return {"five_hour_pct": burns.get((model, effort), 1.0), "weekly_pct": 0.1, "safety_margin": 1.0, "safety_margin_5h": 1.0,
                    "safety_margin_weekly": 1.0, "source": "fixed"}

        with patch.object(resolve_lanes, "estimate_burn", burn):
            self.assertEqual(self.order(unit_size="xs")[:4], [
                "gemini-4-neon:high", "gemini-4-neon:medium", "gpt-6.2-sol:high", "gpt-6.3-astra:medium"])
            burns[("gemini-4-neon", "medium")] = 0.5
            burns[("gpt-6.3-astra", "medium")] = 0.5
            self.assertEqual(self.order(unit_size="xs")[:4], [
                "gemini-4-neon:medium", "gemini-4-neon:high", "gpt-6.3-astra:medium", "gpt-6.2-sol:high"])

    def test_times_of_different_benchmarks_are_not_compared(self):
        def row(model, effort, metric, unit, cohort, value):
            return {"model": model, "effort": effort, "metric": metric, "cohort": cohort, "unit": unit, "source": "s",
                    "date": "2026-12-19", "value": value, "url": "https://example.com/a"}
        for cohort, first in (("t2", "gemini-4-neon"), ("t1", "gpt-6.2-sol")):
            self.measure((), [
                row("gpt-6.2-sol", "high", "coding", "points", "c1", 80),
                row("gemini-4-neon", "high", "coding", "points", "c1", 80),
                row("gpt-6.2-sol", "high", "seconds-per-task", "seconds", "t1", 5),
                row("gemini-4-neon", "high", "seconds-per-task", "seconds", cohort, 900)])
            self.assertEqual(self.easy()["recommended"]["model"], first)

    def test_no_manager_pool_is_said_once(self):
        self.usage(claude=0, codex=60, gemini=60)
        report = self.easy(manager_pool=None)
        self.assertEqual(report["recommended"]["pool"], "claude")
        self.assertEqual(sum("manager" in warning for warning in report["warnings"]), 1)
        self.assertFalse(any("manager" in warning for warning in self.easy()["warnings"]))
        self.assertFalse(any("manager" in warning for warning in self.resolve()["warnings"]))

    def test_nothing_reaches_the_floor(self):
        self.profile(routing_block('{"easy_floor": 99}'))
        report = self.easy()
        self.assertEqual(report["ranked"], self.resolve()["ranked"])
        self.assertTrue(any("floor of 99" in warning for warning in report["warnings"]))
        self.assertIn("below_easy_floor", report["decision"]["reason_codes"])

    def test_permissions_and_limits_keep_their_force(self):
        self.assertEqual({row["pool"] for row in self.easy(restricted_data=True)["ranked"]}, {"claude"})
        self.put("pool-limits.json", {"gemini": {"mode": "close", "until": None},
                                      "codex": {"mode": "protect", "until": None}})
        report = self.easy()
        self.assertEqual(report["recommended"]["pool"], "claude")
        self.assertNotIn("gemini", {row["pool"] for row in report["ranked"]})
        self.assertEqual({row["pool"] for row in report["ranked"][-3:]}, {"codex"})

    def test_a_locally_weak_lane_stays_last(self):
        lane = self.easy()["recommended"]
        self.put("lane-outcomes.json", [
            {"unit": f"u{n}", "role": "coding", "model": lane["model"], "effort": lane["effort"], "result": "fail",
             "date": "2026-12-19"} for n in range(9)])
        self.assertEqual(self.order()[-1], f"{lane['model']}:{lane['effort']}")

    def test_a_good_enough_lane_needs_no_extra_verification(self):
        report = self.easy()
        self.assertEqual(report["recommended"]["tier"], "good enough")
        self.assertNotIn("below (+1 verification)", report["recommended"]["flags"])
        self.assertEqual(report["decision"]["required_verification"], "normal")
        self.assertIn("good_enough", report["decision"]["reason_codes"])

    def test_review_ignores_easy_with_a_warning(self):
        report = self.easy(role="review", author_family="claude")
        normal = self.resolve(role="review", author_family="claude")
        self.assertEqual(report["ranked"], normal["ranked"])
        self.assertTrue(any("does not apply to role 'review'" in warning for warning in report["warnings"]))


class RoutingBlockTests(RoutingCase):
    def test_the_profile_sets_floor_and_manager(self):
        self.usage(claude=0, codex=60, gemini=60)
        self.profile(routing_block('{"easy_floor": 85, "manager_pool": "gemini"}'))
        report = self.easy(manager_pool=None)
        self.assertEqual((report["easy_floor"], report["manager_pool"]), (85, "gemini"))
        self.assertEqual([row["model"] for row in report["ranked"]][:2], ["claude-opus-5-6", "gemini-4-neon"])
        self.assertEqual(self.easy(manager_pool="anthropic")["recommended"]["pool"], "gemini")

    def test_null_turns_the_floor_off(self):
        self.profile(routing_block('{"easy_floor": null}'))
        report = self.easy()
        self.assertEqual(report["ranked"], self.resolve()["ranked"])
        self.assertIn("easy_floor_off", report["decision"]["reason_codes"])

    def test_an_example_block_does_not_count(self):
        self.profile("\n```md\n<!-- orchestration-routing:v1 -->\n```\n")
        self.assertEqual(self.easy()["easy_floor"], 75)

    def test_a_bad_block_is_refused(self):
        good = '{"easy_floor": 75}'
        bad = ("[]", "75", "{", '{"floor": 75}', '{"easy_floor": "75"}', '{"easy_floor": true}', '{"easy_floor": 101}',
               '{"easy_floor": NaN}', '{"manager_pool": null}', '{"manager_pool": "a b"}', '{"manager_pool": 5}')
        blocks = [routing_block(text) for text in bad]
        blocks += [routing_block(good) * 2, f"\n<!-- orchestration-routing:v1 -->\n{good}\n",
                   f"\n<!-- orchestration-routing:v1 -->\ntext\n```json\n{good}\n```\n"]
        for block in blocks:
            self.profile(block)
            with self.subTest(block=block), self.assertRaises(ValueError):
                self.easy()

    def test_command_line(self):
        def run(*args):
            return run_script("resolve_lanes.py", "--workspace", str(self.ws), "--now", NOW.isoformat(), *args)
        done = run("--difficulty", "easy", "--manager-pool", "anthropic", "--format", "json")
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual((report["difficulty"], report["manager_pool"]), ("easy", "claude"))
        self.assertNotEqual(report["recommended"]["pool"], "claude")
        for args in (("--difficulty", "trivial"), ("--difficulty", "easy", "--high-stakes"), ("--manager-pool", "a b")):
            self.assertEqual(run(*args).returncode, 2, args)


if __name__ == "__main__":
    unittest.main()
