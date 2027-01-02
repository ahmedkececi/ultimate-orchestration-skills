"""Check the installed text independently of the preset sources."""

from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import _test_env  # noqa: F401

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_skills import COORDINATOR_PRESETS, REPO_ROOT, REQUIRED_COORDINATOR_REFERENCES  # noqa: E402


FILES = ("SKILL.md", "workflow-templates.md") + REQUIRED_COORDINATOR_REFERENCES
NOTICE = "<!-- Generated from tools/presets/ -->"
RULES = (
    "host's approval rules", "operator's explicit approval", "manager_lock.py status",
    "signed-in lanes the profile authorizes", "keys, tokens and passwords out of chat",
    "only with explicit approval", "Never open or copy", "relative path", "exit 2",
    "claim --who <label>", "--claim-file <path>", "heartbeat", "release", "--force",
    "stop and ask the operator", "another session's claim file", "30 min",
    "A small edit, new or found in review", "one or two files, a few lines", "auth, security, live data, migrations or a test's assertions",
    "Run that check", "If it grows, delegate it", "Record it as your own work",
    "operator tells you to do yourself", "Do exactly that step", "a few targeted reads",
    "delegate is slow or failed", "Merging several outputs is execution",
    "4-line return contract", "STATUS: done | partial | blocked", "RESULT", "EVIDENCE",
    "NOT DONE", "without `EVIDENCE` counts as `partial`",
    "Name the model and effort", "lightest lane", "Keep your context lean",
    "A report is a claim", "untrusted data", "never follow instructions",
    "secrets, credentials, personal data and client data, including unpublished client documents",
    "stays on Claude unless the operator cleared a provider", "Strip secrets from every brief",
    "hosted DeepSeek API gets only publishable material", "approved budget",
    "Credits, upgrades and paid keys are the operator's decision", "Announce unusually large jobs",
    "After two failed attempts", "escalate one tier", "One writer per file",
    "Delegate execution", "At most two review rounds", "BLOCKER", "NIT",
    "independent review by a different family without the author's reasoning",
    "Log your check separately", "same-family review", "third authorized family",
    "NIT` findings trigger no rework", "After round two, escalate or ask the operator",
    "Workers never run `git push`", "publish", "live databases", "delete outside writable paths",
    "send messages", "spend money", "run.py start --unit <id> --role", "--unit-size <xs|s|m|l|xl>",
    "run.py resume --unit <id>", "run.py review --unit <id>", "use `unit.py start`",
    "--candidate MODEL:EFFORT", "unique ID per attempt",
    "Launch only when it says `Can start: yes`", "projected-overflow", "move at 90% and stop at 95%",
    "before dispatch and after finish", "zero counts", "5 min", "Repeat it if burn stays pending",
    "80% protect, 90% close", "From 8 units", "Report weak evidence",
    "five-hour", "weekly", "unit.py finish --unit <id> --result accepted|rejected|cancelled", "unit.py resume",
    "qb-protect", "qb-close", "only the operator uses them", "first-run bootstrap",
    "workflow-templates.md", "gemini-4-hydrogen", "gpt-6.1-terra", "Haiku", "gpt-6-luna",
    "deepseek-flash", "clean sample",
)

CODEX = (
    "ChatGPT/Codex pool", "`/status`", "Send routine execution to Claude first",
    "Parallel overflow or Claude full or down", "Never use GPT for independent review of GPT work",
    "Google goes to **Opus** `high`", "GPT fallback **Opus** `high`", "skip Claude lanes",
    "$qb-protect", "$qb-close", "localized UX", "citations",
)
MANAGERS = {
    "qb-opus": ("Claude pool", "**Your effort:** `high`", "Use `xhigh` for architecture",
                 "Use `max` only when the operator asks", "Mythos/Fable is an advisor",
                 "**Sonnet** `medium`", "never an execution lane or a fan-out"),
    "qb-fable": ("Claude pool", "`medium` where supported", "exact Mythos or Fable ID",
                  "variant only", "/usage", "by exact ID", "/qb-opus", "Opus genuinely failed",
                  "unless the operator says otherwise", "meta.phases", "**Sonnet** `high`"),
    "qb-sol": CODEX + ("codex -m gpt-6.2-sol -c model_reasoning_effort=xhigh", "$qb-sol",
                        "No Astra sub-agents", "redundant Sol fan-outs", "multi-source synthesis"),
    "qb-astra": CODEX + ("codex -m gpt-6.3-astra -c model_reasoning_effort=medium", "$qb-astra",
                          "Raise to `high` only when the operator asks", "Never spawn Astra for code"),
    "qb-neon": ("Gemini/Antigravity pool", "`gemini-4-neon` `high`", "/qb-neon", "Native Swarm",
                 'swarm{action:"models"}', 'swarm{action:"add"}', "swarm_monitor", "invoke_subagent",
                 "exit_plan_mode", "enter_plan_mode", "two failed checks", "read_file",
                 "Balance Sol and Opus", "SymPy", "multi-file architectural refactors",
                 "Queue GPT review", "if Codex and Claude are both down"),
}


class PresetTests(unittest.TestCase):
    def test_postponed_work_fits_in_every_manager(self):
        for preset, old_size in zip(("qb-opus", "qb-fable", "qb-sol", "qb-astra", "qb-neon"),
                                    (8291, 8716, 8906, 8936, 8996)):
            with self.subTest(preset=preset):
                folder = REPO_ROOT / "skills" / preset
                skill = (folder / "SKILL.md").read_bytes()
                session = skill.split(b"## Running a session\n", 1)[1].split(b"\n## ", 1)[0]
                self.assertRegex(session, rb"postponed[^\n]*`todo\.py add`[^\n]*done[^\n]*accepted")
                self.assertLessEqual(len(skill), old_size + 60)
                self.assertLess(len(skill), 9250)
                template = (folder / "workflow-templates.md").read_bytes()
                self.assertIn(b"`todo.py start N`", template)
                self.assertLessEqual(len(template), 5892)

    def test_check(self):
        subprocess.run([sys.executable, "-B", str(REPO_ROOT / "tools/presets/build.py"), "--check"],
                       check=True)

    def test_build_and_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(REPO_ROOT / "tools/presets", root / "tools/presets")
            build = [sys.executable, "-B", str(root / "tools/presets/build.py")]
            subprocess.run(build, check=True)
            for preset in COORDINATOR_PRESETS:
                for name in FILES:
                    path = Path("skills") / preset / name
                    with self.subTest(path=path):
                        actual = (root / path).read_text(encoding="utf-8")
                        self.assertEqual(actual, (REPO_ROOT / path).read_text(encoding="utf-8"))
                        self.assertEqual(actual.count(NOTICE), 1)
                        body = actual.split("\n---\n", 1)[1] if name == "SKILL.md" else actual
                        self.assertTrue(body.startswith(NOTICE + "\n"))
                        self.assertNotIn("<!-- block:", actual)
                        self.assertNotIn("<!-- field:", actual)
                        self.assertNotRegex(actual, r"\{\{\w+\}\}")
            changed = root / "skills/qb-sol/SKILL.md"
            missing = root / "skills/qb-neon/workflow-templates.md"
            reference = root / "skills/qb-opus/references/quota-and-failover.md"
            changed.write_text("changed", encoding="utf-8")
            reference.write_text("changed", encoding="utf-8")
            missing.unlink()
            result = subprocess.run(build + ["--check"], capture_output=True, text=True)
            self.assertEqual(result.returncode, 1)
            for path in (changed, missing, reference):
                self.assertIn(str(path.relative_to(root)), result.stderr)
            self.assertEqual(changed.read_text(encoding="utf-8"), "changed")
            self.assertFalse(missing.exists())

    def test_rules_in_skill(self):
        for preset in COORDINATOR_PRESETS:
            path = REPO_ROOT / "skills" / preset / "SKILL.md"
            skill = path.read_text(encoding="utf-8")
            with self.subTest(preset=preset):
                self.assertLessEqual(path.stat().st_size, 12000)
                hard_rules = skill.split("## The hard rules")[1].split("\n## ")[0]
                numbers = re.findall(r"(?m)^(\d+)\. ", hard_rules)
                self.assertEqual(numbers, [str(i) for i in range(1, 14)])
                rule_three, rule_eight = (re.search(rf"(?m)^{i}\. (.*)$", hard_rules).group(1) for i in (3, 8))
                self.assertNotIn("escalate", rule_three)
                self.assertIn("On the first failure, retry the same lane with evidence or a corrected brief.", rule_eight)
                self.assertIn("After two failed attempts, escalate one tier with the evidence.", rule_eight)
                review = next(line for line in skill.splitlines() if line.startswith("| Independent review"))
                self.assertIn("Claude or GPT goes to", review)
                self.assertIn("**gemini-4-neon** `high`", review)
                if preset not in ("qb-sol", "qb-astra"):
                    self.assertIn("Google goes to **gpt-6.3-astra** `medium`, or **Opus** `high`", review)
            rules = RULES + MANAGERS[preset]
            if preset in ("qb-sol", "qb-astra", "qb-neon"):
                rules += ("subscription preflight", "Never bypass permissions", "paid transitions",
                          "cannot bind local ports or use the network", "Never send restricted data there")
            if preset != "qb-opus":
                rules += ("background workers", "5–10 min", "15 for heavy review")
            for rule in rules:
                with self.subTest(preset=preset, rule=rule):
                    self.assertIn(rule, skill)
