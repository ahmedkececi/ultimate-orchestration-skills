"""Offline checks for the published simulator and five example profiles."""

from itertools import product
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_resolve_lanes import resolve_lanes as lanes


ROOT = Path(__file__).resolve().parents[1]
NOW_ISO = "2026-12-20T12:00:00Z"
NOW = lanes.parse_iso_utc(NOW_ISO)
EXAMPLE_FAMILIES = {
    "sol": "openai",
    "astra": "openai",
    "fable": "claude",
    "opus": "claude",
    "neon": "google",
}
ROLES = ("coding", "reasoning", "accuracy", "knowledge", "review")
NODE = shutil.which("node")

SIMULATOR_ESTIMATES = r"""
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync(process.argv[1], 'utf8');
const inputs = JSON.parse(fs.readFileSync(0, 'utf8'));
const script = Array.from(html.matchAll(/<script>([\s\S]*?)<\/script>/g), match => match[1])
  .find(body => body.includes('function estimateUnitBurn('));
if (!script) throw new Error('Simulator estimate function was not found');
// Invoke the page's actual function in its lexical scope before DOM setup.
const marker = /^(\s*function computeProjection\()/m;
if (!marker.test(script)) throw new Error('Simulator estimate entry point was not found');
const instrumented = script.replace(marker,
  '\nreport(inputs.map(args => estimateUnitBurn(...args, null, null)));\nreturn;\n$1');
vm.runInNewContext(instrumented, { inputs, report: result => console.log(JSON.stringify(result)) });
"""


def example_profile(name):
    return ROOT / "skills" / f"uos-{name}" / "project-profile.example.md"


class ExampleProfileTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workspace = Path(directory.name)
        self.state = self.workspace / lanes.WORKSPACE_STATE
        self.state.parent.mkdir()
        quotas = {"five_hour_pct": 10, "weekly_pct": 20, "observed_at": NOW_ISO}
        self.providers = {pool: dict(quotas) for pool in ("codex", "claude", "gemini")}

    def resolve(self, profile, **options):
        self.state.write_text(json.dumps(self.providers), encoding="utf-8")
        return lanes.resolve_from_paths(workspace=self.workspace, profile_path=example_profile(profile),
                                        now=NOW, unit_size="m", **options)

    def test_five_roles_in_five_example_profiles(self):
        for profile, role in product(EXAMPLE_FAMILIES, ROLES):
            with self.subTest(profile=profile, role=role):
                text = example_profile(profile).read_text(encoding="utf-8")
                raw_lanes = json.loads(re.search(r"```json\s*(\[.*?\])\s*```", text, re.S).group(1))
                expected = {(row["model"], row["effort"], row["pool"]) for row in raw_lanes if role in row["roles"]}
                author = EXAMPLE_FAMILIES[profile] if role == "review" else None
                report = self.resolve(profile, role=role, author_family=author)
                self.assertTrue(report["dispatch_ok"], report["warnings"])
                recommended = report["recommended"]
                model, effort, pool = (recommended[field] for field in ("model", "effort", "pool"))
                self.assertIn((model, effort, pool), expected)
                selected = self.resolve(profile, role=role, author_family=author,
                                        candidate=f"{model}:{effort}", candidate_pool=pool, unit="fresh-unit")
                self.assertTrue(selected["candidate"]["dispatch_ok"], selected["candidate"]["reasons"])
                self.assertTrue(selected["pending_unit"]["stored"], selected["pending_unit"])

    def test_sol_restricted_profile_limits_coding_to_claude(self):
        report = self.resolve("sol", role="coding", restricted_data=True)
        self.assertTrue(report["dispatch_ok"])
        self.assertEqual({row["pool"] for row in report["ranked"]}, {"claude"})
        blocked = self.resolve("sol", role="coding", restricted_data=True,
                               candidate="gpt-6.2-sol:high", unit="restricted")
        self.assertFalse(blocked["candidate"]["dispatch_ok"])
        self.assertFalse(blocked["pending_unit"]["stored"])

    def test_sol_active_gemini_outage_blocks_accuracy_dispatch(self):
        self.providers["gemini"].update(status="down", down_until="2026-12-20T12:30:00Z")
        report = self.resolve("sol", role="accuracy", candidate="gemini-4-neon:high", unit="outage")
        self.assertEqual(report["providers"]["gemini"]["effective_state"], "down")
        self.assertFalse(report["dispatch_ok"])
        self.assertFalse(report["candidate"]["dispatch_ok"])
        self.assertFalse(report["pending_unit"]["stored"])

    def test_sol_review_distinguishes_independent_and_same_family(self):
        independent = self.resolve("sol", role="review", author_family="openai")
        self.assertTrue(independent["dispatch_ok"])
        self.assertTrue(independent["recommended"]["cross_family"])
        self.assertFalse(independent["recommended"]["same_family"])
        self.assertEqual(independent["recommended"]["family"], "google")

        fallback = self.resolve("sol", role="review", author_family="openai", allowed_providers=["codex"])
        self.assertTrue(fallback["recommended"]["same_family"])
        self.assertFalse(fallback["recommended"]["cross_family"])
        self.assertTrue(any("No cross-family reviewer" in warning for warning in fallback["warnings"]))


class BrowserSimulatorTests(unittest.TestCase):
    def test_simulator_lanes_match_the_bundled_profiles(self):
        page = (ROOT / "docs/index.html").read_text(encoding="utf-8")
        catalog = page.split("const BUNDLED_CANDIDATES = [", 1)[1].split("];", 1)[0]
        candidates = set(re.findall(r'model: "([^"]+)", display: "[^"]+", effort: "([^"]+)", pool: "([^"]+)"',
                                    catalog))
        defaults = json.loads((ROOT / "skills/uos-benchmarks/references/default-lanes.json").read_text(
            encoding="utf-8"))["lanes"]
        self.assertLessEqual({(lanes.canonical_model_id(row["model"]), row["effort"], row["pool"])
                              for row in defaults}, candidates)

        for name in EXAMPLE_FAMILIES:
            with self.subTest(preset=name):
                profile = example_profile(name).read_text(encoding="utf-8")
                expected = json.loads(re.search(r"```json\s*(\[.*?\])\s*```", profile, re.S).group(1))
                for row in expected:
                    row.setdefault("restricted_data", False)
                actual = re.search(rf'id: "{name}",.*?lanes: (\[\n.*?\n\s*\])', page, re.S).group(1)
                self.assertEqual(json.loads(re.sub(r'(\w+): ', r'"\1": ', actual)), expected)

    def test_measured_context_figures_match_the_skill_files(self):
        page = (ROOT / "docs/index.html").read_text(encoding="utf-8")
        for name in EXAMPLE_FAMILIES:
            skill_dir = ROOT / "skills" / f"uos-{name}"
            size = lambda path: len(path.read_bytes().replace(b"\r\n", b"\n"))  # noqa: E731
            upfront = size(skill_dir / "SKILL.md")
            deferred = sum(size(path) for path in (skill_dir / "references").glob("*.md"))
            preset = page[page.index(f'id: "{name}"'):]
            shown = float(re.search(r"measuredUpfrontPct: ([\d.]+)", preset).group(1))
            with self.subTest(preset=name):
                self.assertAlmostEqual(shown, 100 * deferred / (upfront + deferred), delta=1.0)

    def test_simulator_skill_sizes_match_the_files(self):
        page = (ROOT / "docs/index.html").read_text(encoding="utf-8")
        rows = re.findall(
            r'dir: "(uos-[a-z]+)".*?measuredUpfrontPct: ([0-9.]+),\s*skillBytes: ([0-9]+),\s*refBytes: ([0-9]+)',
            page, re.S,
        )
        self.assertEqual(len(rows), 5)

        def size(path):
            return len(path.read_bytes().replace(b"\r\n", b"\n"))

        for name, deferred_pct, skill_bytes, ref_bytes in rows:
            with self.subTest(skill=name):
                folder = ROOT / "skills" / name
                skill = size(folder / "SKILL.md")
                refs = sum(size(path) for path in (folder / "references").glob("*.md"))
                self.assertEqual((int(skill_bytes), int(ref_bytes)), (skill, refs))
                self.assertEqual(float(deferred_pct), round(100 * refs / (skill + refs), 1))

    def test_readme_concrete_impact_matches_measured_skill_bytes(self):
        def size(path):
            return len(path.read_bytes().replace(b"\r\n", b"\n"))

        pcts = []
        for name in EXAMPLE_FAMILIES:
            folder = ROOT / "skills" / f"uos-{name}"
            skill = size(folder / "SKILL.md")
            refs = sum(size(path) for path in (folder / "references").glob("*.md"))
            pcts.append(round(100 * refs / (skill + refs), 1))
        low, high = min(pcts), max(pcts)

        en_readme = (ROOT / "README.md").read_text(encoding="utf-8")
        tr_readme = (ROOT / "README.tr.md").read_text(encoding="utf-8")
        en_section = en_readme[en_readme.index("## What is measured and what is not"):en_readme.index("## Safety")]
        tr_section = tr_readme[tr_readme.index("## Neler ölçülüyor, neler ölçülmüyor"):tr_readme.index("## Güvenlik")]

        en_upfront_row = next(line for line in en_section.splitlines() if "Upfront skill" in line)
        self.assertIn(f"{low:.1f}–{high:.1f}%", en_upfront_row)
        self.assertIn("byte", en_upfront_row.lower())
        self.assertNotIn("token", en_upfront_row.lower())
        self.assertRegex(en_upfront_row, r"\b20\d\d-\d\d-\d\d\b")
        self.assertIn("utf-8", en_upfront_row.lower())
        for term in ("file size", "token use", "subscription quota", "estimate"):
            self.assertIn(term, en_section.lower())
        self.assertNotRegex(en_section, r"(?:40–65%|25–45%|2[.,]2×)")

        tr_low = f"{low:.1f}".replace(".", ",")
        tr_high = f"{high:.1f}".replace(".", ",")
        tr_upfront_row = next(line for line in tr_section.splitlines() if "Başlangıç skill" in line)
        self.assertIn(f"%{tr_low}–{tr_high}", tr_upfront_row)
        self.assertIn("bayt", tr_upfront_row.lower())
        self.assertNotIn("token", tr_upfront_row.lower())
        self.assertRegex(tr_upfront_row, r"\b20\d\d-\d\d-\d\d\b")
        self.assertIn("utf-8", tr_upfront_row.lower())
        for term in ("dosya boyutu", "token kullanımı", "abonelik kotası", "tahmin"):
            self.assertIn(term, tr_section.lower())
        self.assertNotRegex(tr_section, r"(?:40–65|25–45|2[.,]2×)")

    @unittest.skipUnless(NODE, "Node.js is needed to execute the published simulator JavaScript")
    def test_cold_start_burn_estimates_match_python(self):
        models = (
            ("codex", "gpt-6.2-sol"),
            ("codex", "gpt-6.3-astra"),
            ("claude", "claude-opus-5-6"),
            ("claude", "claude-sonnet-5-6"),
            ("gemini", "gemini-4-neon"),
            ("gemini", "gemini-4-hydrogen"),
            ("deepseek", "deepseek-v4.1-flash-1214"),
        )
        cases = [(pool, model, effort, size) for (pool, model), effort, size in product(
            models, ("medium", "high", "xhigh"), ("xs", "s", "m", "l", "xl")
        )]
        proc = subprocess.run([NODE, "-e", SIMULATOR_ESTIMATES, str(ROOT / "docs/index.html")],
                              input=json.dumps(cases), capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        simulated = json.loads(proc.stdout)
        self.assertEqual(len(simulated), 105)
        for case, actual in zip(cases, simulated):
            with self.subTest(case=case):
                # The page shows one margin. Without samples both windows use it.
                margins = dict.fromkeys(("safety_margin_5h", "safety_margin_weekly"), actual["safety_margin"])
                self.assertEqual({**actual, **margins}, lanes.estimate_burn(*case))


if __name__ == "__main__":
    unittest.main()
