"""Check the walkthrough and site against v3.1 output.

These checks assume the current Markdown bullets, code spans and site translation
keys. They read source text and cannot check dates assembled at runtime.
"""

import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import _test_env  # noqa: F401


ROOT = Path(__file__).resolve().parents[1]
RESOLVER = ROOT / "skills/qb-benchmarks/scripts/resolve_lanes.py"
ASTRA_PROFILE = ROOT / "skills/qb-astra/project-profile.example.md"
SAMPLE_STATE = ROOT / "examples/provider-state.json"
NOW_ISO = "2026-11-21T16:00:00Z"


def run_resolver(*extra_args, workspace=None, state=None):
    def _run(ws_path):
        cmd = [
            sys.executable, "-I", "-B", str(RESOLVER),
            "--workspace", str(ws_path),
            "--profile", str(ASTRA_PROFILE),
            "--state", str(state or SAMPLE_STATE),
            "--now", NOW_ISO,
            *extra_args,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=60)
        if proc.returncode != 0:
            raise AssertionError(f"resolve_lanes.py failed ({proc.returncode}): {proc.stderr}")
        return proc.stdout

    if workspace is not None:
        return _run(workspace)
    with tempfile.TemporaryDirectory() as tmpdir:
        return _run(tmpdir)


def _extract_i18n_blocks(page):
    en_start = page.index("en: {")
    tr_start = page.index("tr: {", en_start)
    state_start = page.index("const state =", tr_start)
    return page[en_start:tr_start], page[tr_start:state_start]


def _extract_html_i18n(page, key):
    match = re.search(rf'<([a-z0-9]+)\b[^>]*data-i18n="{re.escape(key)}"[^>]*>(.*?)</\1>', page, re.S)
    if not match:
        raise AssertionError(f'Missing HTML element with data-i18n="{key}"')
    return re.sub(r"<[^>]+>", "", match.group(2))


def _extract_js_string(block, key):
    match = re.search(rf'\b{re.escape(key)}:\s*"([^"]*)"', block)
    if not match:
        raise AssertionError(f'Missing JS i18n key "{key}"')
    return match.group(1)


class PublishedTextTests(unittest.TestCase):
    def test_ci_actions_have_full_commit_pins_and_read_only_contents(self):
        ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        actions = re.findall(r"(?m)^\s*(?:-\s*)?uses:\s*(\S+)", ci)
        self.assertTrue(actions)
        for action in actions:
            self.assertRegex(action, r"^[^@]+@[0-9a-f]{40}$")
        self.assertRegex(ci, r"(?m)^permissions:\n  contents: read$")

    def test_security_supports_the_latest_release(self):
        policy = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
        supported = policy.split("## Supported Versions", 1)[1].split("\n## ", 1)[0]
        self.assertIn("latest release", supported.lower())
        self.assertNotIn("3.1.x", supported)
        self.assertIn("SHA256SUMS", policy)

    def test_install_guidance_explains_release_checks_in_both_languages(self):
        en, tr = (ROOT / "examples/workspace-and-faq.md").read_text(encoding="utf-8").split("## Türkçe\n", 1)
        for name, section in (("README.md", en), ("README.tr.md", tr)):
            for text in ((ROOT / name).read_text(encoding="utf-8"), section):
                self.assertIn("--ref main", text)
                self.assertIn("SHA-256", text)

    @unittest.skipUnless(shutil.which("sh"), "needs a POSIX shell")
    def test_start_remove_safety_scripts_and_options(self):
        guide = (ROOT / "examples/start-remove-safety.md").read_text(encoding="utf-8")
        self.assertEqual(guide.count('scripts="$base/skills/qb-benchmarks/scripts"'), 2)
        for line in guide.splitlines():
            self.assertNotRegex(line, r'--result(?:=|\s+)(?:accepted|pass)\b')
        for name in set(re.findall(r"[\w$./-]+\.(?:py|sh)\b", guide)):
            if name.endswith(".sh"):
                path = ROOT / name.removeprefix("$qb_repo/")
            else:
                path = RESOLVER.parent / name.removeprefix("$scripts/")
            self.assertTrue(path.is_file(), name)

        commands = {'sh "$qb_repo/install.sh"': ["sh", ROOT / "install.sh"]}
        for script, action in (("read_quota.py", ""), ("resolve_lanes.py", ""),
                               ("receipt.py", "run"), ("receipt.py", "show")):
            prefix = f'python3 -I -B "$scripts/{script}" {action}'.rstrip()
            commands[prefix] = [sys.executable, "-I", "-B", RESOLVER.parent / script, *action.split()]
        seen = set()
        for line in set(guide.splitlines()):
            options = set(re.findall(r"--[\w-]+", line))
            if not options:
                continue
            with self.subTest(command=line):
                prefix = line.split(" --", 1)[0]
                self.assertIn(prefix, commands)
                help_text = subprocess.check_output([*commands[prefix], "--help"], text=True, timeout=30)
                self.assertLessEqual(options, set(re.findall(r"--[\w-]+", help_text)))
                seen.add(prefix)
        self.assertEqual(seen, set(commands))

    def recommendation(self, output):
        rec = re.search(
            r"\*\*Recommended lane:\*\*\s+`([^`]+)`\s+\(`([^`]+)`\)\s+·\s+pool\s+`([^`]+)`\s+·\s+score\s+`([^`]+)`",
            output,
        )
        self.assertIsNotNone(rec, output)
        model, effort, _pool, score = rec.groups()
        return model, effort, score

    def test_first_run_walkthrough_matches_resolver_output(self):
        coding_out = run_resolver("--role", "coding")
        model, effort, score = self.recommendation(coding_out)
        self.assertIn("/qb-close chatgpt", coding_out)
        self.assertIn("**Evidence for the recommendation:** weak", coding_out)
        grade = re.search(r"\*\*Evidence for the recommendation:\*\*\s+(\w+)", coding_out).group(1)

        review_out = run_resolver("--role", "review", "--author-family", "openai")
        rev_model, rev_effort, rev_score = self.recommendation(review_out)

        unit_l_out = run_resolver("--role", "coding", "--unit-size", "l")
        unit_l_model, unit_l_effort, unit_l_score = self.recommendation(unit_l_out)

        walkthrough = (ROOT / "examples/first-run.md").read_text(encoding="utf-8")
        marker = "## Türkçe kısa başlangıç"
        self.assertIn(marker, walkthrough)
        english, turkish = walkthrough.split(marker, 1)

        for label, section in (("English", english), ("Turkish", turkish)):
            with self.subTest(language=label):
                self.assertIn("/qb-close chatgpt", section)
                self.assertIn("weak", section)
                self.assertNotIn("proxy score `81`", section)
                self.assertNotIn("skor `82`", section)
                self.assertNotIn("score `82`", section)

        coding_bullet = re.search(r"^- \*\*Coding:\*\*.*?(?=\n- \*\*|\Z)", english, re.M | re.S)
        self.assertIsNotNone(coding_bullet)
        flat_coding = re.sub(r"\s+", " ", coding_bullet.group(0))
        flat_tr = re.sub(r"\s+", " ", turkish)
        for text, start, label, end in (
            (flat_coding, "recommends", "score", "first"),
            (flat_tr, "`--role coding`", "skor", "ilk sırada önerilir"),
        ):
            with self.subTest(recommendation=label):
                clause = re.search(rf"{start} [^`]*`([^`]+)` \(`([^`]+)`, {label} `([^`]+)`[^)]*\) {end}", text)
                self.assertIsNotNone(clause, text)
                self.assertEqual(clause.groups(), (model, effort, score))
        self.assertIn("/qb-close chatgpt", flat_coding)
        self.assertIn("`weak`", flat_coding)
        self.assertIn(f"evidence grade is `{grade}`", flat_coding)

        review_bullet = re.search(r"^- \*\*Cross-family review:\*\*.*?(?=\n- \*\*|\Z)", english, re.M | re.S)
        self.assertIsNotNone(review_bullet)
        flat_review = re.sub(r"\s+", " ", review_bullet.group(0))
        reviewer = f"`{rev_model} ({rev_effort})`"
        self.assertRegex(flat_review, rf"{re.escape(reviewer)} \([^)]*score `{re.escape(rev_score)}`")
        self.assertIn(f"{reviewer} ranks first", flat_review)

        unit_l_bullet = re.search(
            r"^- \*\*Pre-dispatch projected overflow.*?(?=\n- |\Z)", english, re.M | re.S
        )
        self.assertIsNotNone(unit_l_bullet)
        flat_unit_l = re.sub(r"\s+", " ", unit_l_bullet.group(0))
        large = f"`{unit_l_model} ({unit_l_effort})` (score `{unit_l_score}`"
        self.assertRegex(flat_unit_l, rf"{re.escape(large)}[^)]*\) beats")

        self.assertIn(f"kanıt düzeyi `{grade}`", flat_tr)
        tr_unit_l_clause = re.search(r"`--unit-size l` çalıştırmasında[^.]+?seçilir", flat_tr)
        self.assertIsNotNone(tr_unit_l_clause, flat_tr)
        self.assertIn(f"`{unit_l_model}` (`{unit_l_effort}`, skor `{unit_l_score}`) seçilir", tr_unit_l_clause.group(0))
        self.assertRegex(
            turkish,
            r"codex_pool\.py[^\n]*\brun\b[^\n]*--home\s+work1[^\n]*--unit\s+oku-001",
        )

    def test_walkthrough_separates_below_tier_from_codex_quota_deprioritization(self):
        state = json.loads(SAMPLE_STATE.read_text(encoding="utf-8"))
        state["codex"]["weekly_pct"] = 10
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = Path(tmpdir) / "provider-state.json"
            state_path.write_text(json.dumps(state), encoding="utf-8")
            healthy_codex_out = run_resolver("--role", "coding", workspace=tmpdir, state=state_path)

        sol_row = re.search(r"^\|[^|\n]*\|\s*`gpt-6\.2-sol`\s*\|.*$", healthy_codex_out, re.M)
        self.assertIsNotNone(sol_row, healthy_codex_out)
        self.assertIn("below (+1 verification)", sol_row.group(0))
        self.assertNotIn("deprioritized", sol_row.group(0))

        walkthrough = (ROOT / "examples/first-run.md").read_text(encoding="utf-8")
        coding_bullet = re.search(r"^- \*\*Coding:\*\*.*?(?=\n- \*\*|\Z)", walkthrough, re.M | re.S)
        self.assertIsNotNone(coding_bullet)
        flat_coding = re.sub(r"\s+", " ", coding_bullet.group(0))
        self.assertNotRegex(
            flat_coding,
            r"both\s+`below \(\+1 verification\)`\s+and\s+`deprioritized`\s+because\s+Codex",
        )
        self.assertRegex(
            flat_coding,
            r"`gpt-6\.2-sol`[^.]*`below \(\+1 verification\)`[^.]*(?:score|tier)[^.]*`deprioritized`\s+because\s+Codex",
        )

    def test_site_bundled_date_and_dynamic_counts(self):
        page = (ROOT / "docs/index.html").read_text(encoding="utf-8")
        self.assertNotRegex(page, r"\bNov(?:ember)?\s+(?:15|19|2026)")
        self.assertNotRegex(page, r"Kasım\s+2026")
        self.assertNotRegex(page, r"(?i)\bNov(?:ember)?\b")
        self.assertNotRegex(page, r"(?i)\bKasım\b")
        self.assertNotRegex(page, r"\b2026-11\b")
        self.assertIn("Dec 26, 2026", page)
        self.assertIn("26 Aralık 2026", page)

        en_block, tr_block = _extract_i18n_blocks(page)
        self.assertIn("Dec 26, 2026", _extract_html_i18n(page, "footerLeft"))
        self.assertIn("Dec 26, 2026", _extract_js_string(en_block, "footerLeft"))
        self.assertIn("26 Aralık 2026", _extract_js_string(tr_block, "footerLeft"))

        self.assertNotIn("All 20", page)
        self.assertNotIn("Tümü 20", page)
        self.assertNotIn("all 20 bundled", page)
        self.assertNotIn("20 modelin", page)
        self.assertNotIn("BUNDLED_CANDIDATES", page)
        self.assertIn("See all 48 features", _extract_js_string(en_block, "features"))
        self.assertIn("48 özelliğin tümünü", _extract_js_string(tr_block, "features"))
        self.assertNotIn("200+", page)

    def test_site_mentions_v31_controls_outcomes_and_evidence(self):
        page = (ROOT / "docs/index.html").read_text(encoding="utf-8")
        en_block, tr_block = _extract_i18n_blocks(page)

        for label, block in (("EN", en_block), ("TR", tr_block)):
            with self.subTest(language=label):
                self.assertIn("/qb-protect", block)
                self.assertIn("/qb-close", block)
                self.assertIn("v31OutcomesDesc", block)
                grades = ("strong", "fair", "weak") if label == "EN" else ("güçlü", "orta", "zayıf")
                for grade in grades:
                    self.assertIn(grade, _extract_js_string(block, "v31EvidenceDesc"))
                self.assertIn("--no-hooks", block)
                self.assertIn("/hooks", block)
                for value in ("90", "95"):
                    self.assertIn(value, _extract_js_string(block, "limits"))

    def test_site_qualifies_local_weak_demotion_and_evidence_grade(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            outcomes_path = Path(tmpdir) / ".orchestration" / "lane-outcomes.json"
            outcomes_path.parent.mkdir(parents=True)
            rows = [
                {
                    "unit": f"r{i}",
                    "role": "reasoning",
                    "model": "claude-opus-5-6",
                    "effort": "high",
                    "result": "fail",
                    "date": "2026-11-20",
                }
                for i in range(8)
            ]
            outcomes_path.write_text(json.dumps(rows), encoding="utf-8")
            reasoning_out = run_resolver("--role", "reasoning", workspace=tmpdir)

        self.assertRegex(
            reasoning_out,
            r"\*\*Recommended lane:\*\*\s+`claude-opus-5-6`\s+\(`high`\)",
        )
        self.assertRegex(reasoning_out, r"(?m)^\|\s*1\s*\|\s*`claude-opus-5-6`.*local-weak 0/8")

        no_rec_out = run_resolver("--role", "coding", "--providers", "gemini")
        self.assertNotIn("**Evidence for the recommendation:**", no_rec_out)

        page = (ROOT / "docs/index.html").read_text(encoding="utf-8")
        en_block, tr_block = _extract_i18n_blocks(page)

        for label, text in (
            ("html", _extract_html_i18n(page, "v31OutcomesDesc")),
            ("en", _extract_js_string(en_block, "v31OutcomesDesc")),
        ):
            with self.subTest(outcomes=label):
                self.assertNotIn("to the back of the ranking", text)
                self.assertIn("healthy", text.lower())
                self.assertIn("alternative", text.lower())

        tr_outcomes = _extract_js_string(tr_block, "v31OutcomesDesc")
        self.assertNotIn("sıralamada sona atar", tr_outcomes)
        self.assertIn("sağlıklı", tr_outcomes.lower())
        self.assertIn("alternatif", tr_outcomes.lower())

        for label, text in (
            ("html", _extract_html_i18n(page, "v31EvidenceDesc")),
            ("en", _extract_js_string(en_block, "v31EvidenceDesc")),
        ):
            with self.subTest(evidence=label):
                self.assertNotIn("Every resolve_lanes.py run", text)
                self.assertRegex(text.lower(), r"recommend")

        tr_evidence = _extract_js_string(tr_block, "v31EvidenceDesc")
        self.assertNotIn("Her resolve_lanes.py çıktısı", tr_evidence)
        self.assertRegex(tr_evidence.lower(), r"öner")


if __name__ == "__main__":
    unittest.main()
