"""Regression tests for benchmark editions and profile imports."""

from datetime import date, timedelta
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_updater import benchmarks, catalogs, refresh, resolve_lanes, run_script, sample_check, sample_measurement  # noqa: E402
import profiles


CODING = ("frontiercode-aa-2.0", "terminal-bench-4.1", "automationbench-aa-v1.5")


def coding_rows(models, cohort="a", value=50):
    return [sample_measurement(model=model, metric=metric, cohort=cohort, value=value)
            for model in models for metric in CODING]


class MetricEditionTests(unittest.TestCase):
    def test_complete_checklists_score_all_profiles(self):
        checks = [sample_check(model) for model in ("a", "b", "c")]
        rows = [sample_measurement(model=check["model"], metric=metric, unit=benchmarks.UNITS[metric],
                                   value=1200 if benchmarks.UNITS[metric] == "elo" else 60)
                for check in checks for metric in check["checked"]]
        data = refresh.normalize({"measurements": rows, "benchmark_checks": checks}, strict_units=True)
        benchmarks.require_coverage(data, {"a", "b", "c"})
        self.assertEqual(len(rows), 30)
        self.assertIn("gdp-pdf-v1.1", checks[0]["checked"])
        self.assertCountEqual([(row["model"], row["metric"]) for row in profiles.derive(rows)],
                              [(model, profile) for model in "abc"
                               for profile in ("coding", "reasoning", "accuracy", "knowledge")])

    def test_old_checklist_and_scores_remain_distinct(self):
        old = {"terminal-bench-4.1": "terminal-bench-4.0", "automationbench-aa-v1.5": "automationbench-aa",
               "gdp-pdf-v1.1": "gdp-pdf"}
        check = sample_check("a")
        check["checked"] = [old.get(metric, metric) for metric in check["checked"]]
        rows = [sample_measurement(model="a", metric=metric, value=42) for metric in old.values()]
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / refresh.DESTINATION
            path.parent.mkdir()
            path.write_text(refresh.render("# Old", {"models": [], "measurements": rows,
                                                     "benchmark_checks": [check]}, None), encoding="utf-8")
            _, data, _ = refresh.read_previous(path)

            def resolved_models():
                candidates = resolve_lanes.parse_workspace_observations(path.read_text(encoding="utf-8"))
                return [row["model"] for row in candidates]

            def import_check(row):
                return run_script("refresh.py", "--workspace", td, "--input", "-",
                                  stdin_text=json.dumps({"benchmark_checks": [row]}))

            self.assertEqual(resolved_models(), ["a"])
            result = import_check(sample_check("b"))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(resolved_models(), ["a", "b"])
            result = import_check(check)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("every metric", result.stderr)
        self.assertEqual(data["benchmark_checks"], [check])
        data["measurements"].append(sample_measurement(model="a", metric=CODING[1], value=86))
        table = refresh.render("# Old", data, None).split("### Scores and profile averages")[0]
        self.assertEqual(table.count("42%"), 3)
        self.assertIn("86%", table)
        self.assertNotIn("64%", table)

    def test_incomplete_groups_cannot_combine(self):
        for field in ("cohort", "source", "effort"):
            with self.subTest(field=field):
                rows = coding_rows("abc")
                for row in rows:
                    if row["metric"] == CODING[0]:
                        row[field] = "other"
                self.assertEqual(profiles.derive(rows), [])
        self.assertEqual(profiles.derive(coding_rows("ab") + coding_rows("c", "b")), [])
        rows = coding_rows("abc")
        for row in rows:
            if row["metric"] == CODING[1]:
                row["metric"] = "terminal-bench-4.0"
        self.assertEqual(profiles.derive(rows), [])

    def test_another_cohort_keeps_existing_labels(self):
        rows = coding_rows("abc")
        self.assertEqual(profiles.derive(rows), profiles.derive(rows + coding_rows("xyz", "b"))[:3])

    def test_legacy_rubric_selects_the_only_matching_cohort(self):
        from test_resolve_lanes_benchmarks import observation, workspace_candidates
        label = "quebee-rubric-2026-12"
        rows = workspace_candidates(observation("gpt-6.2-sol", 86, cohort=label + ":a"))
        result = resolve_lanes.resolve_lanes(rows, {}, cohort=label)
        self.assertEqual(result["score_basis"], "workspace")

    def test_complete_cohorts_scale_and_round_trip_separately(self):
        rows = coding_rows("abc") + coding_rows("ab", "b") + coding_rows("c", "b", 100)
        data = profiles.with_profiles(refresh.normalize({"measurements": rows}))
        scores = [row for row in data["measurements"] if row["metric"] == "coding"]
        self.assertEqual(len({row["cohort"] for row in scores}), 2)
        # The scale belongs to the edition, so another cohort or a better model does not change it.
        self.assertEqual([row["value"] for row in scores if row["model"] == "a"], [75.6, 75.6])
        self.assertEqual(profiles.with_profiles(refresh.normalize(data)), data)

    def test_a_stronger_model_takes_no_points_from_the_others(self):
        before = profiles.derive(coding_rows("abc", value=60))
        after = profiles.derive(coding_rows("abc", value=60) + coding_rows("d", value=95))
        self.assertEqual(before, [row for row in after if row["model"] != "d"])
        best, = (row for row in after if row["model"] == "d")
        self.assertGreater(best["value"], 100)
        names = ("gpt-6.2-sol", "claude-opus-5-6", "gemini-4-neon")
        data = refresh.normalize({"measurements": coding_rows(names[1:]) + coding_rows(names[:1], value=95)})
        lanes = resolve_lanes.parse_workspace_observations(refresh.render("# New", profiles.with_profiles(data), None))
        result = resolve_lanes.resolve_lanes(lanes, {}, role="coding")
        self.assertEqual([(row["model"], row["score"]) for row in result["ranked"][:1]], [(names[0], best["value"])])

    def test_shipped_scores_use_the_fixed_reference_of_their_edition(self):
        for edition, suite in benchmarks.SUITES.items():
            self.assertEqual({item["test"] for item in suite}, set(benchmarks.RUBRIC["references"][edition]))
        text = (benchmarks.REFERENCES / "model-measurements.md").read_text(encoding="utf-8")
        text = text[text.index("## Current raw tests"):text.index("### Superseded reference rows")]
        (_, _, raw), (_, headers, shipped) = resolve_lanes.extract_markdown_tables(text)
        metrics = [item["metric"] for item in benchmarks.SUITES[max(benchmarks.SUITES)]]
        rows = [sample_measurement(model="{} {}".format(*resolve_lanes.parse_model_and_effort(row[0])), metric=metric,
                                   unit=benchmarks.UNITS[metric], value=float(value))
                for row in raw for metric, value in zip(metrics, row[1:])]
        scores = {(row["model"], row["metric"]): row["value"] for row in profiles.derive(rows)}
        for row in shipped:
            model = "{} {}".format(*resolve_lanes.parse_model_and_effort(row[0]))
            for column, profile in enumerate(("coding", "reasoning", "accuracy", "knowledge"), 3):
                with self.subTest(model=model, profile=profile):  # The source rounds each test to one decimal place.
                    self.assertAlmostEqual(float(row[column]), scores[model, profile], delta=.6)

    def test_wrong_units_refused_on_import_and_derivation(self):
        for metric, unit in (("Terminal-Bench-4.1", "percent"), ("automationbench-aa-v1.5", "percent"),
                             ("gdp-pdf-v1.1", "percent"), ("aa-briefcase-v1.1", "elo")):
            rows = [sample_measurement(metric=metric, unit="usd")]
            with self.subTest(metric=metric):
                message = f"{metric} must use the {unit} unit"
                with self.assertRaisesRegex(ValueError, message):
                    refresh.normalize({"measurements": rows}, strict_units=True)
                with self.assertRaisesRegex(ValueError, message):
                    profiles.derive(rows)

    def test_no_profile_explained_outside_preview(self):
        with tempfile.TemporaryDirectory() as td:
            def preview(rows):
                result = run_script("refresh.py", "--workspace", td, "--preview", "--input", "-",
                                    stdin_text=json.dumps({"measurements": rows}))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("routing unchanged", result.stdout)
                return result.stderr

            self.assertIn("coding: 3 of 3 tests present, 1 of 3 comparison models", preview(coding_rows("a")))
            self.assertIn("routing unchanged", preview(coding_rows("ab") + coding_rows("c", "b")))
            self.assertIn("coding: 2 of 3 tests present", preview(coding_rows("a")[:2]))
            self.assertIn("no positive comparison value", preview(coding_rows("abc", value=0)))
            self.assertNotIn("routing unchanged", preview(coding_rows("abc")))
            self.assertIn("routing unchanged", preview([sample_measurement(metric="custom")]))
            written = run_script("refresh.py", "--workspace", td, "--input", "-",
                                 stdin_text=json.dumps({"measurements": coding_rows("abc")}))
            self.assertEqual(written.returncode, 0, written.stderr)
            self.assertIn("1 of 3 comparison models", preview(coding_rows("d", "other")))
            fourth = run_script("refresh.py", "--workspace", td, "--input", "-",
                                stdin_text=json.dumps({"measurements": coding_rows("d")}))
            self.assertEqual(fourth.returncode, 0, fourth.stderr)
            self.assertIn("1 of 3 tests present, 4 comparison models", preview(coding_rows("e")[:1]))

    def test_future_observation_allows_one_day(self):
        tomorrow = date.today() + timedelta(days=1)
        refresh.normalize({"measurements": [sample_measurement(obs_date=tomorrow.isoformat())]})
        with self.assertRaisesRegex(ValueError, "future"):
            refresh.normalize({"measurements": [sample_measurement(obs_date=(tomorrow + timedelta(days=1)).isoformat())]})

    def test_atomic_write_flushes_before_sync_and_replace(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "out.md"
            path.write_text("old", encoding="utf-8")

            def sync(fd):
                self.assertEqual(os.fstat(fd).st_size, 3)
                self.assertEqual(path.read_text(encoding="utf-8"), "old")
                raise OSError("sync failed")

            with patch.object(catalogs.os, "fsync", side_effect=sync):
                with self.assertRaisesRegex(OSError, "sync failed"):
                    catalogs.write_atomic(path, "new")
            self.assertEqual(path.read_text(encoding="utf-8"), "old")
            self.assertEqual(list(path.parent.iterdir()), [path])


if __name__ == "__main__":
    unittest.main()
