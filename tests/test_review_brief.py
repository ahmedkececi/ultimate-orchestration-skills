"""Tests for the independent review brief and answer."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import _test_env  # noqa: F401


SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "qb-benchmarks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

ANSWER = ("Here is my review.\n**Scope:** **PASS**\n**QUALITY**: pass\n"
          "**Blockers**:\n**Notes:** A note.\nChecked: old input\n- empty input\n"
          "__Not Checked:__ load test\n")


class ReviewBriefTests(unittest.TestCase):
    def test_build_asks_scope_then_quality_and_sets_evidence_standard(self):
        import review_brief

        brief = review_brief.build("/project", "Fix old records.", "base-ref", ["app.py", "test_app.py"])
        for token in ("/project", "Fix old records.", "base-ref", "app.py", "test_app.py",
                      "user wanted", "unrequested", "edge cases", "weakened tests", "concrete input",
                      "line", "defect class", "easy path"):
            self.assertIn(token, brief)
        self.assertLess(brief.index("Scope"), brief.index("Quality"))
        self.assertIn("SCOPE: pass|fail\nQUALITY: pass|fail\nBLOCKERS:\nNOTES:\nCHECKED:\nNOT CHECKED:", brief)

    def test_round_two_limits_review_and_keeps_context_within_budget(self):
        import review_brief

        earlier = "Earlier blocker at app.py:12. " + "ğ" * 1800
        recipe = "Start: open an old record. " + "ğ" * 1800
        brief = review_brief.build("/project/" + "ğ" * 200, "", "base-" + "ğ" * 100, [],
                                   round=2, earlier=earlier, recipe=recipe)
        for token in ("only the fixes", "what they touch", "Earlier blocker at app.py:12", "Start: open an old record"):
            self.assertIn(token, brief)
        self.assertLessEqual(len(brief.encode("utf-8")), 2500)
        self.assertNotIn("Earlier blocker", review_brief.build("/project", "", "base", [], earlier=earlier))

    def test_parse_accepts_bold_and_mixed_case_and_keeps_details(self):
        import review_brief

        self.assertEqual(review_brief.parse(ANSWER), {
            "SCOPE": "pass", "QUALITY": "pass", "BLOCKERS": "", "NOTES": "A note.",
            "CHECKED": "old input\n- empty input", "NOT CHECKED": "load test",
        })

    def test_unclear_and_conflicting_verdicts_never_pass(self):
        import review_brief

        for answer in ("QUALITY: pass", "SCOPE: pass|fail", "SCOPE: passing", "SCOPE: pass?",
                       "SCOPE: pass\nSCOPE: fail", "```\nSCOPE: pass\n```", "SCOPE: pass or fail"):
            with self.subTest(answer=answer):
                self.assertEqual(review_brief.parse(answer)["SCOPE"], "unclear")
        self.assertEqual(review_brief.parse("SCOPE: __FAIL__\nQUALITY: **pass**")["SCOPE"], "fail")

    def test_cli_build_and_parse(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            task, answer = ws / "task.md", ws / "answer.md"
            task.write_text("Fix the sync.\n", encoding="utf-8")
            folder = ws / ".orchestration"
            folder.mkdir()
            (folder / "project-profile.md").write_text("## Verification recipe\nStart: launch sync.\n", encoding="utf-8")
            cmd = [sys.executable, "-I", "-B", str(SCRIPTS / "review_brief.py")]
            for content, code in ((ANSWER, 0), ("SCOPE: pass\nQUALITY: fail", 1), ("SCOPE: pass", 1)):
                answer.write_text(content, encoding="utf-8")
                result = subprocess.run(cmd + ["--parse", str(answer)], cwd=ws, capture_output=True, text=True)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(json.loads(result.stdout)["SCOPE"], "pass")
            result = subprocess.run(cmd + ["--base", "HEAD", "--task", str(task), "--round", "2",
                                           "--earlier", str(answer)], cwd=ws, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            for token in ("HEAD", "Fix the sync.", "only the fixes", "SCOPE: pass", "Start: launch sync."):
                self.assertIn(token, result.stdout)
