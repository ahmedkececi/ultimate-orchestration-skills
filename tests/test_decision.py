"""Tests for the one start decision, high-stakes requests and the evidence behind a recommendation."""

import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_difficulty import NOW, ROLES, TABLE, RoutingCase  # noqa: E402
from test_resolve_lanes import authorized_lane, profile_text, resolve_lanes, run_script  # noqa: E402

ASTRA = "gpt-6.3-astra:medium"
OPUS = "claude-opus-5-6:medium"


def label(lane):
    return lane and f"{lane['model']}:{lane['effort']}"


def score(model, effort, value, *, metric="coding", source="s1", date="2026-12-19"):
    return {"model": model, "effort": effort, "metric": metric, "cohort": "c1", "unit": "points", "source": source,
            "date": date, "value": value, "url": "https://example.com/a"}


class DecisionTests(RoutingCase):
    def test_the_decision_is_about_the_requested_lane(self):
        self.usage(codex=92)
        report = self.resolve(candidate=ASTRA)
        self.assertTrue(report["dispatch_ok"])
        decision = report["decision"]
        self.assertEqual((label(decision["selected"]), decision["requested"], decision["can_start"]), (ASTRA, True, False))
        self.assertEqual(decision["reason_codes"], ["deprioritized"])
        self.assertEqual(label(decision["next_startable"]), OPUS)

        self.usage(claude=92)
        report = self.resolve(candidate=ASTRA)
        self.assertFalse(report["dispatch_ok"])
        decision = report["decision"]
        self.assertEqual((label(decision["selected"]), decision["can_start"]), (ASTRA, True))
        self.assertEqual(decision["reason_codes"], ["ready"])
        self.assertEqual(decision["required_verification"], "one step higher")

    def test_the_decision_without_a_candidate(self):
        decision = self.resolve()["decision"]
        self.assertEqual(list(decision), ["selected", "requested", "can_start", "reserved", "reason_codes", "best_scored",
                                          "next_startable", "required_verification"])
        self.assertEqual((label(decision["selected"]), decision["requested"], decision["can_start"], decision["reserved"]),
                         (OPUS, False, True, False))
        self.assertEqual(label(decision["best_scored"]), OPUS)
        self.assertEqual(label(decision["next_startable"]), "gemini-4-neon:high")
        self.assertEqual(decision["required_verification"], "normal")
        self.usage(claude=92)
        decision = self.resolve()["decision"]
        self.assertEqual((label(decision["selected"]), decision["can_start"]), (OPUS, False))
        self.assertEqual(label(decision["next_startable"]), "gemini-4-neon:high")

    def test_a_replay_keeps_its_lane_and_cannot_start(self):
        first = self.resolve(unit="u1", unit_size="xs")["decision"]
        self.assertEqual((label(first["selected"]), first["can_start"], first["reserved"]), (OPUS, True, True))
        state = self.state()
        state["claude"]["five_hour_pct"] = 96
        self.put("provider-state.json", state)
        report = self.resolve(unit="u1", unit_size="xs")
        self.assertNotEqual(label(report["recommended"]), OPUS)
        decision = report["decision"]
        self.assertEqual((label(decision["selected"]), decision["can_start"], decision["reserved"]), (OPUS, False, True))
        self.assertIn("replay", decision["reason_codes"])
        self.assertIsNone(decision["next_startable"], "another lane would do the same unit twice")

    def test_a_candidate_is_never_replaced(self):
        for candidate, code in (("gpt-9:high", "not_found"), ("gpt-6.1-terra:medium", "not_authorized")):
            self.put("project-profile.md", profile_text(*(
                authorized_lane(*row[:3], roles=ROLES) for row in TABLE if row[0] != "gpt-6.1-terra")))
            decision = self.resolve(candidate=candidate, unit="u1", unit_size="xs")["decision"]
            self.assertEqual((label(decision["selected"]), decision["can_start"], decision["reserved"]),
                             (candidate, False, False))
            self.assertEqual(decision["reason_codes"], [code])
            self.assertEqual(label(decision["next_startable"]), OPUS)
        self.assertNotIn("_pending", self.state())

    def test_reason_codes(self):
        self.put("pool-limits.json", {"gemini": {"mode": "close", "until": None},
                                      "claude": {"mode": "protect", "until": None}})
        for usage, candidate, codes in (
            ({}, "gemini-4-neon:high", ["pool_closed"]), ({}, OPUS, ["protected"]),
            ({"codex": 96}, ASTRA, ["pool_stopped"]), ({"codex": None}, ASTRA, ["stale", "quota_unknown"]),
        ):
            self.usage(**usage)
            with self.subTest(candidate=candidate, usage=usage):
                self.assertEqual(self.resolve(candidate=candidate)["decision"]["reason_codes"], codes)
        for pct, code in ((8.0, "projected_deprioritized"), (15.0, "projected_overflow")):
            burn = {"five_hour_pct": pct, "weekly_pct": 0.0, "safety_margin": 1.0, "safety_margin_5h": 1.0,
                    "safety_margin_weekly": 1.0, "source": "fixed"}
            self.usage(codex=84)
            with patch.object(resolve_lanes, "estimate_burn", lambda *_, **__: burn):
                self.assertEqual(self.resolve(candidate=ASTRA, unit_size="s")["decision"]["reason_codes"], [code])

    def test_no_lane_and_advisory(self):
        decision = self.resolve(allowed_providers=["deepseek"])["decision"]
        self.assertIsNone(decision["selected"])
        self.assertIsNone(decision["best_scored"])
        self.assertEqual((decision["can_start"], decision["reason_codes"]), (False, ["no_lane"]))
        for candidate in (None, ASTRA):
            decision = self.resolve(advisory=True, candidate=candidate)["decision"]
            self.assertEqual((label(decision["selected"]), decision["can_start"]), (candidate, False))
            self.assertEqual(decision["reason_codes"], ["advisory_only"])
            self.assertIsNone(decision["next_startable"])

    def test_one_line_in_markdown_and_compact(self):
        def run(*args):
            done = run_script("resolve_lanes.py", "--workspace", str(self.ws), "--now", NOW.isoformat(), *args)
            self.assertEqual(done.returncode, 0, done.stderr)
            return [line for line in done.stdout.splitlines() if "**Decision:**" in line]
        self.usage(codex=92)
        for args in ((), ("--candidate", ASTRA), ("--providers", "deepseek")):
            full, compact = run(*args), run(*args, "--compact")
            self.assertEqual(len(full), 1)
            self.assertEqual(full, compact)
        line = run("--candidate", ASTRA)[0]
        for part in ("`gpt-6.3-astra` (`medium`)", "can_start: false", "reserved: false", "deprioritized",
                     "next startable `claude-opus-5-6` (`medium`)", "verification: one step higher"):
            self.assertIn(part, line)

    def test_every_lane_in_the_line_names_its_pool(self):
        self.measure((*TABLE, ("claude-opus-5-6", "medium", "partner", "partner", *TABLE[0][4:])))
        self.put("project-profile.md", profile_text(
            authorized_lane(*TABLE[0][:3], roles=ROLES),
            authorized_lane("claude-opus-5-6", "medium", "partner", roles=ROLES)))
        self.usage(partner=20)
        for candidate_pool, other in (("claude", "partner"), ("partner", "claude")):
            report = self.resolve(candidate=OPUS, candidate_pool=candidate_pool)
            self.assertEqual(report["decision"]["next_startable"]["pool"], other)
            full = resolve_lanes.render_markdown(report)
            for text in (full, resolve_lanes.compact_markdown(full)):
                line = next(line for line in text.splitlines() if "**Decision:**" in line)
                self.assertIn(f"requested lane `claude-opus-5-6` (`medium`) · pool `{candidate_pool}`", line)
                self.assertIn(f"best scored `claude-opus-5-6` (`medium`) · pool `{report['decision']['best_scored']['pool']}`", line)
                self.assertIn(f"next startable `claude-opus-5-6` (`medium`) · pool `{other}`", line)


class CommandLineTests(RoutingCase):
    def test_other_commands_refuse_the_request_options(self):
        self.resolve(unit="u1", unit_size="xs")
        before = self.state()
        burn = ("--record-burn", "--unit", "u1", "--before-5h", "10", "--after-5h", "12")
        for command in (("--cancel-unit", "u1"), ("--finish-unit", "u1"), burn, ("--list-lanes",)):
            for options in (("--difficulty", "easy", "--high-stakes"), ("--difficulty", "easy"), ("--difficulty", "normal"),
                            ("--high-stakes",), ("--manager-pool", "claude")):
                with self.subTest(command=command, options=options):
                    done = run_script("resolve_lanes.py", "--workspace", str(self.ws), "--now", NOW.isoformat(),
                                      *command, *options)
                    self.assertEqual(done.returncode, 2, done.stdout)
                    self.assertIn(options[0], done.stderr)
                    self.assertEqual(self.state(), before)
        done = run_script("resolve_lanes.py", "--workspace", str(self.ws), "--now", NOW.isoformat(), "--cancel-unit", "u1")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("u1", self.state().get("_pending", {}))


class PendingRequestTests(RoutingCase):
    def reserve(self, **options):
        return self.resolve(**{"unit": "u1", "unit_size": "xs", "candidate": ASTRA, **options})

    def test_a_replay_with_another_value_is_a_conflict(self):
        self.reserve()
        self.assertTrue(self.reserve(difficulty="normal", high_stakes=False)["pending_unit"]["reused"])
        for options in ({"difficulty": "hard"}, {"difficulty": "easy"}, {"high_stakes": True}):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, "identity conflict"):
                self.reserve(**options)

    def test_an_older_record_counts_as_normal(self):
        self.reserve()
        path = self.ws / ".orchestration/provider-state.json"
        for whole in (False, True):
            state = json.loads(path.read_text(encoding="utf-8"))
            entry = state["_pending"]["u1"]
            if whole:
                del entry["request"]
            else:
                del entry["request"]["difficulty"], entry["request"]["high_stakes"]
            path.write_text(json.dumps(state), encoding="utf-8")
            self.assertTrue(self.reserve()["pending_unit"]["reused"])
            for options in ({"difficulty": "hard"}, {"high_stakes": True}):
                with self.subTest(whole=whole, options=options), self.assertRaisesRegex(ValueError, "identity conflict"):
                    self.reserve(**options)


class HighStakesTests(RoutingCase):
    def review(self, **options):
        return self.resolve(**{"role": "review", "author_family": "openai", "high_stakes": True, **options})

    def test_the_author_family_is_required_and_easy_is_refused(self):
        with self.assertRaisesRegex(ValueError, "--author-family"):
            self.review(author_family=None)
        with self.assertRaisesRegex(ValueError, "--high-stakes"):
            self.resolve(difficulty="easy", high_stakes=True)
        for args in (("--role", "review"), ("--difficulty", "easy")):
            done = run_script("resolve_lanes.py", "--workspace", str(self.ws), "--high-stakes", *args)
            self.assertEqual(done.returncode, 2, args)

    def test_an_author_family_that_nothing_knows_is_refused(self):
        # Every lane would look independent of a mistyped family, also one of the author's real family.
        for family in ("gpt", "gpt-6.3-astra", "unknown"):
            with self.subTest(family=family), self.assertRaisesRegex(ValueError, "known --author-family"):
                self.review(author_family=family, candidate=ASTRA, unit="u1", unit_size="xs")
        self.assertNotIn("_pending", self.state())
        self.assertTrue(self.review(author_family="gpt", high_stakes=False)["recommended"])
        self.put("project-profile.md", profile_text(
            *(authorized_lane(*row[:3], roles=ROLES) for row in TABLE),
            {**authorized_lane("mystery-1", "high", "partner", roles=ROLES), "family": "partner-labs"}))
        self.assertTrue(self.review(author_family="partner-labs")["decision"]["can_start"])

    def test_an_independent_reviewer_is_accepted(self):
        report = self.review(unit="u1", unit_size="xs")
        self.assertTrue(report["recommended"]["cross_family"])
        self.assertTrue(report["decision"]["can_start"] and report["decision"]["reserved"])
        self.assertEqual(report["decision"]["required_verification"], "independent review")

    def test_a_same_family_reviewer_is_refused(self):
        usual = self.review(high_stakes=False, candidate=ASTRA)
        self.assertTrue(usual["candidate"]["dispatch_ok"], "without --high-stakes it is only marked")
        report = self.review(candidate=ASTRA, unit="u1", unit_size="xs")
        self.assertFalse(report["pending_unit"]["stored"])
        self.assertFalse(report["candidate"]["dispatch_ok"])
        self.assertTrue(any("operator decides" in reason for reason in report["candidate"]["reasons"]))
        self.assertEqual((label(report["decision"]["selected"]), report["decision"]["reason_codes"]),
                         (ASTRA, ["independence_required"]))

        report = self.review(allowed_providers=["codex"], unit="u2", unit_size="xs")
        self.assertIsNone(report["recommended"])
        self.assertFalse(report["pending_unit"]["stored"])
        self.assertTrue(any("operator decides" in warning for warning in report["warnings"]))
        decision = report["decision"]
        self.assertEqual((decision["selected"], decision["can_start"], decision["reason_codes"]),
                         (None, False, ["independence_required"]))
        self.assertIsNone(decision["next_startable"])

    def test_an_unknown_family_is_refused(self):
        self.measure((*TABLE, ("mystery-1", "high", "partner", "partner", 99, 99, 99, 99, "100")))
        self.put("project-profile.md", profile_text(
            authorized_lane("mystery-1", "high", "partner", roles=ROLES), authorized_lane(*TABLE[3][:3], roles=ROLES)))
        self.usage(partner=1)
        report = self.review(candidate="mystery-1:high")
        self.assertIsNone(report["recommended"])
        self.assertFalse(report["candidate"]["dispatch_ok"])
        self.assertEqual(report["decision"]["reason_codes"], ["independence_required"])

    def test_other_roles_warn_when_no_reviewer_could_start(self):
        def warned(**options):
            report = self.resolve(high_stakes=True, **options)
            self.assertEqual(report["decision"]["required_verification"], "independent review")
            self.assertTrue(report["decision"]["can_start"])
            return any("No independent reviewer lane" in warning for warning in report["warnings"])
        self.assertFalse(warned())
        self.usage(codex=92, gemini=None)
        self.assertTrue(warned())
        self.usage(claude=92, gemini=92)
        self.assertTrue(warned(candidate=ASTRA))
        self.usage(claude=10, gemini=92)
        self.assertFalse(warned(candidate=ASTRA))
        self.assertFalse(any("reviewer" in warning for warning in self.resolve()["warnings"]))

    def test_the_reviewer_check_projects_a_review_of_the_same_size(self):
        def warned(**options):
            report = self.resolve(high_stakes=True, **options)
            return any("No independent reviewer lane" in warning for warning in report["warnings"])
        self.usage(codex=89.9, gemini=89.9)
        self.assertFalse(warned(), "without a size there is nothing to project")
        self.assertTrue(warned(unit_size="xs"))
        rows = self.resolve(role="review", author_family="claude", high_stakes=True, unit_size="xs")["ranked"]
        self.assertFalse(any(resolve_lanes.dispatch_ok(row) for row in rows if row["cross_family"]))

        seen = []
        def burn(pool, model, effort, size, *, calibration, safety_margin, now):
            seen.append((size, safety_margin, calibration))
            return {"five_hour_pct": 0.05, "weekly_pct": 0.0, "safety_margin": 1.0, "safety_margin_5h": 1.0,
                    "safety_margin_weekly": 1.0, "source": "fixed"}
        with patch.object(resolve_lanes, "estimate_burn", burn):
            self.assertFalse(warned(unit_size="s", safety_margin=1.5))
        self.assertEqual({entry[:2] for entry in seen}, {("s", 1.5)})
        self.assertTrue(all(entry[2] == seen[0][2] for entry in seen))


    def test_the_reviewer_check_matches_the_review_request_with_the_same_options(self):
        def live(*families):
            models = {"claude": ("claude-opus-5-6", "medium"), "openai": ("gpt-6.3-astra", "medium")}
            return [score(*models[family], value, metric=metric)
                    for family in families for metric, value in (("coding", 84), ("review", 82))]
        cases = (
            ("only the author's family is measured", live("claude"), {"cohort": "c1"}, True),
            ("another family is measured", live("claude", "openai"), {"cohort": "c1"}, False),
            ("no cohort falls back to history", live("claude"), {}, False),
            ("only the author's pool is allowed", (), {"allowed_providers": ["claude"]}, True),
            ("only the author's pool takes restricted data", (), {"restricted_data": True}, True),
        )
        for name, rows, options, expected in cases:
            self.measure(TABLE, rows)
            with self.subTest(name):
                report = self.resolve(candidate=OPUS, high_stakes=True, **options)
                review = self.resolve(role="review", author_family="claude", high_stakes=True, **options)
                self.assertEqual(review["decision"]["can_start"], not expected)
                self.assertEqual(any("No independent reviewer lane" in text for text in report["warnings"]), expected)


class EvidenceTests(RoutingCase):
    def evidence(self, *rows, **options):
        self.measure((), rows)
        return self.resolve(cohort="c1", **options)["evidence"]

    def test_only_rows_that_made_the_score_count(self):
        evidence = self.evidence(
            score("claude-opus-5-6", "medium", 90), score("gpt-6.3-astra", "medium", 80),
            score("claude-opus-5-6", "medium", 99, source="s2", date="2026-06-01"))
        self.assertIn("1 benchmark source", evidence["reasons"])
        self.assertIn("current scores", evidence["reasons"])

    def test_a_direct_review_score_has_its_own_sources(self):
        rows = [score(model, "medium", value, metric="review", source=source, date="2026-06-01")
                for model, value in (("claude-opus-5-6", 90), ("gpt-6.3-astra", 80)) for source in ("s1", "s2")]
        evidence = self.evidence(*rows, role="review")
        self.assertIn("2 benchmark sources", evidence["reasons"])
        self.assertIn("scores older than 60 days", evidence["reasons"])

    def test_zero_sources_are_never_current(self):
        lane = {"score": 90, "local": None, "source": "workspace"}
        evidence = resolve_lanes.grade_evidence(lane, "c1", NOW, [], False)
        self.assertEqual(evidence["grade"], "weak")
        self.assertIn("0 benchmark sources", evidence["reasons"])
        self.assertNotIn("current scores", evidence["reasons"])

    def test_sources_that_prefer_different_lanes(self):
        def rows(second):
            return [score("claude-opus-5-6", "medium", 90), score("gpt-6.3-astra", "medium", 80),
                    score("claude-opus-5-6", "medium", 80, source="s2"),
                    score("gpt-6.3-astra", "medium", second, source="s2")]
        agree, disagree, tie = (self.evidence(*rows(second)) for second in (70, 85, 80))
        self.assertNotIn("sources disagree", agree["reasons"])
        self.assertNotIn("sources disagree", tie["reasons"])
        self.assertIn("sources disagree", disagree["reasons"])
        self.assertEqual((agree["grade"], disagree["grade"]), ("fair", "fair"))
        self.put("lane-outcomes.json", [
            {"unit": f"u{n}", "role": "coding", "model": "claude-opus-5-6", "effort": "medium", "result": "pass",
             "date": "2026-12-19"} for n in range(20)])
        self.assertEqual([self.evidence(*rows(second))["grade"] for second in (70, 85)], ["strong", "strong"])
        old = [{**row, "date": "2026-06-01"} for row in rows(85)]
        self.put("lane-outcomes.json", [])
        self.assertEqual(self.evidence(*old)["grade"], "weak")

    def test_a_mixed_score_compares_the_sources_of_each_metric(self):
        def rows(metric, source, opus, astra):
            return [score(model, "medium", value, metric=metric, source=source, date="2026-06-01")
                    for model, value in (("claude-opus-5-6", opus), ("gpt-6.3-astra", astra))]
        accuracy = rows("accuracy", "a", 99, 70)
        same = rows("reasoning", "a", 80, 80)
        for name, extra, disagree in (
            ("accuracy", rows("accuracy", "b", 70, 95) + same, True),
            ("accuracy, both sources complete", rows("accuracy", "b", 70, 95) + same + rows("reasoning", "b", 80, 80), True),
            ("reasoning", rows("reasoning", "a", 80, 70) + rows("reasoning", "b", 70, 80), True),
            ("knowledge", same + rows("knowledge", "b", 90, 80) + rows("knowledge", "c", 80, 90), True),
            ("same order", rows("accuracy", "b", 95, 70) + same, False),
            ("a tie", rows("accuracy", "b", 80, 80) + same, False),
            ("different metrics", rows("reasoning", "b", 70, 80), False),
        ):
            with self.subTest(name):
                evidence = self.evidence(*accuracy, *extra, role="review")
                self.assertEqual("sources disagree" in evidence["reasons"], disagree)
                if disagree:
                    self.assertEqual(evidence["grade"], "weak")

    def test_a_mixed_score_sees_a_conflict_below_the_first_place(self):
        def rows(metric, source, *values):
            models = (("claude-opus-5-6", "medium"), ("gpt-6.3-astra", "medium"), ("gemini-4-neon", "high"))
            return [score(*model, value, metric=metric, source=source) for model, value in zip(models, values)]
        evidence = self.evidence(*rows("accuracy", "a", 90, 80, 70), *rows("accuracy", "b", 90, 70, 80),
                                 *rows("reasoning", "a", 80, 80, 80), role="review")
        self.assertIn("sources disagree", evidence["reasons"])


if __name__ == "__main__":
    unittest.main()
