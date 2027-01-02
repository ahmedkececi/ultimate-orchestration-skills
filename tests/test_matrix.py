"""Offline checks for the published simulator and five example profiles."""

from itertools import product
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

import _test_env  # noqa: F401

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


def example_profile(name):
    return ROOT / "skills" / f"qb-{name}" / "project-profile.example.md"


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
    def test_readme_measurements_match_published_results(self):
        page = (ROOT / "docs/index.html").read_text(encoding="utf-8")
        decisions = (ROOT / "evals/README.md").read_text(encoding="utf-8")
        refresh = (ROOT / "evals/refresh/README.md").read_text(encoding="utf-8")
        self.assertRegex(decisions, r"Sol, high .*?\| 72 of 84 \| 80 of 84")
        self.assertIn("124,645 | 12,893 | 13,341", refresh)
        self.assertIn("20 of 20 | 16 of 20 | 20 of 20", refresh)
        for name, phrases in (("README.md", ("**80 of 84** answers with Quebee and in 72 without",
                                             "about 90% fewer tokens", "20 of 20 decisions")),
                              ("README.tr.md", ("**84 cevabın 80’inde**, Quebee olmadan 72’sinde",
                                                "yaklaşık %90 daha az token", "20 kararın 20’sini"))):
            text = (ROOT / name).read_text(encoding="utf-8")
            for phrase in phrases:
                with self.subTest(name=name, phrase=phrase):
                    self.assertIn(phrase, text)
        for path in ("evals/README.md", "evals/refresh/README.md"):
            self.assertIn(f'/blob/main/{path}"', page)

    def test_readme_concrete_impact_matches_measured_skill_bytes(self):
        def size(path):
            return len(path.read_bytes().replace(b"\r\n", b"\n"))

        pcts = []
        for name in EXAMPLE_FAMILIES:
            folder = ROOT / "skills" / f"qb-{name}"
            skill = size(folder / "SKILL.md")
            refs = sum(size(path) for path in (folder / "references").glob("*.md"))
            pcts.append(round(100 * refs / (skill + refs), 1))
        low, high = min(pcts), max(pcts)

        en_section = (ROOT / "docs/features.md").read_text(encoding="utf-8").split("## Size of the skill text\n", 1)[1]
        tr_section = (ROOT / "docs/features.tr.md").read_text(encoding="utf-8").split("## Skill metinlerinin boyutu\n", 1)[1]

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


if __name__ == "__main__":
    unittest.main()
