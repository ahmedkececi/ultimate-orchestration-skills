"""Unit tests for static pre-dispatch worker brief linter (brief_lint.py)."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import _test_env  # noqa: F401


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "qb-benchmarks" / "scripts"
SCRIPT = SCRIPTS_DIR / "brief_lint.py"
REJECT_SCRIPT = SCRIPTS_DIR / "reject_tracker.py"

CONTRACT_TAIL = (
    "\nReturn exactly 4 lines:\n"
    "STATUS: ok|blocked\n"
    "RESULT: summary\n"
    "EVIDENCE: test output\n"
    "NOT DONE: none\n"
)


def run_cli(brief_path, *args, workspace=None):
    cmd = [sys.executable, "-I", "-B", str(SCRIPT), str(brief_path), *args]
    if workspace is not None:
        cmd.extend(["--workspace", str(workspace)])
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")


def run_reject(workspace, *args):
    cmd = [sys.executable, "-I", "-B", str(REJECT_SCRIPT), "--workspace", str(workspace), *args]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=True)


def _git_env():
    env = os.environ.copy()
    env.update(
        {
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
    )
    return env


class BriefLintTests(unittest.TestCase):
    def test_isolated_help_exits_0(self):
        res = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), "--help"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--runner", res.stdout)
        self.assertIn("--task", res.stdout)

    def test_missing_four_line_return_contract_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            brief = ws / "brief.md"
            brief.write_text("# Task\nDo the thing.\nSTATUS: ok\n", encoding="utf-8")

            res = run_cli(brief, "--runner", "codex", "--format", "json", workspace=ws)
            self.assertEqual(res.returncode, 1)
            data = json.loads(res.stdout)
            self.assertFalse(data["ok"])
            self.assertTrue(any("4-line return contract" in e for e in data["errors"]), data["errors"])
            self.assertTrue(any("RESULT:" in e and "EVIDENCE:" in e and "NOT DONE:" in e for e in data["errors"]))

    def test_over_8kb_brief_warns_without_failing(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            brief = ws / "brief.md"
            brief.write_text("# Task\n" + ("a" * 8500) + CONTRACT_TAIL, encoding="utf-8")

            res = run_cli(brief, "--runner", "claude", "--format", "json", workspace=ws)
            self.assertEqual(res.returncode, 0, res.stderr)
            data = json.loads(res.stdout)
            self.assertTrue(data["ok"])
            self.assertTrue(any("exceeds 8 KB" in w for w in data["warnings"]), data["warnings"])

    def test_parked_and_locked_targets_require_operator_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            for status in ("PARKED", "LOCKED"):
                target = f"target-{status.lower()}"
                run_reject(ws, "lock", "--target", target, "--status", status, "--date", "2026-12-20")

                brief_no_appr = ws / f"brief-{status}-bad.md"
                brief_no_appr.write_text(
                    f"Target: {target}\nStop condition: tests pass\nThreshold: 100% pass\n" + CONTRACT_TAIL,
                    encoding="utf-8",
                )
                r_bad = run_cli(brief_no_appr, "--runner", "codex", "--format", "json", workspace=ws)
                self.assertEqual(r_bad.returncode, 1)
                data_bad = json.loads(r_bad.stdout)
                self.assertTrue(any("Operator approval: YYYY-MM-DD" in e for e in data_bad["errors"]), data_bad["errors"])

                brief_appr = ws / f"brief-{status}-ok.md"
                brief_appr.write_text(
                    f"Target: {target}\nOperator approval: 2026-12-20\n"
                    "Stop condition: tests pass\nThreshold: 100% pass\n" + CONTRACT_TAIL,
                    encoding="utf-8",
                )
                # A date typed in the brief is not a recorded approval.
                unrecorded = run_cli(brief_appr, "--runner", "codex", "--format", "json", workspace=ws)
                self.assertEqual(unrecorded.returncode, 1)
                self.assertIn("reject_tracker.py approve", unrecorded.stdout)
                run_reject(ws, "approve", "--target", target, "--date", "2026-12-20")
                r_ok = run_cli(brief_appr, "--runner", "codex", "--format", "json", workspace=ws)
                self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
                self.assertTrue(json.loads(r_ok.stdout)["ok"])

    def test_second_impl_escalation_requires_escalation_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            run_reject(
                ws, "record", "--target", "billing-parser", "--unit", "U-1",
                "--type", "impl", "--reason", "Rounding failed", "--evidence", "pytest exit 1",
                "--date", "2026-12-20",
            )
            run_reject(
                ws, "record", "--target", "billing-parser", "--unit", "U-2",
                "--type", "impl", "--reason", "Tax failed", "--evidence", "pytest exit 1",
                "--date", "2026-12-20",
            )

            brief_bad = ws / "brief-esc-bad.md"
            brief_bad.write_text(
                "Target: billing-parser\nStop condition: tests pass\nThreshold: 0 failures\n" + CONTRACT_TAIL,
                encoding="utf-8",
            )
            r_bad = run_cli(brief_bad, "--runner", "claude", "--format", "json", workspace=ws)
            self.assertEqual(r_bad.returncode, 1)
            self.assertTrue(
                any("Escalation: <model>" in e for e in json.loads(r_bad.stdout)["errors"]),
                r_bad.stdout,
            )

            brief_ok = ws / "brief-esc-ok.md"
            brief_ok.write_text(
                "Target: billing-parser\n"
                "Escalation: claude-opus-5-5 — pytest test_tax failed on negative subtotal\n"
                "Stop condition: tests pass\nThreshold: 0 failures\n" + CONTRACT_TAIL,
                encoding="utf-8",
            )
            r_ok = run_cli(brief_ok, "--runner", "claude", "--format", "json", workspace=ws)
            self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
            self.assertTrue(json.loads(r_ok.stdout)["ok"])

    def test_agy_runner_blocks_claude_paths_missing_abs_paths_and_git_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            env = _git_env()
            subprocess.run(["git", "init", "-q"], cwd=ws, check=True, env=env)
            (ws / ".gitignore").write_text("ignored_dir/\n", encoding="utf-8")
            (ws / "src").mkdir()
            existing_file = ws / "src" / "real.py"
            existing_file.write_text("x = 1\n", encoding="utf-8")
            (ws / "ignored_dir").mkdir()
            (ws / "ignored_dir" / "secret.md").write_text("hidden\n", encoding="utf-8")

            missing_abs = ws / "src" / "does_not_exist.py"
            writable_new = ws / "src" / "planned_new.py"

            brief = ws / "brief-agy.md"
            brief.write_text(
                f"Read `.claude/settings.json`, `{existing_file}`, `{missing_abs}`, "
                f"`{writable_new}`, and `ignored_dir/secret.md`.\n" + CONTRACT_TAIL,
                encoding="utf-8",
            )

            res = run_cli(
                brief,
                "--runner",
                "agy",
                "--files",
                "src/planned_new.py",
                "--format",
                "json",
                workspace=ws,
            )
            self.assertEqual(res.returncode, 1)
            errors = json.loads(res.stdout)["errors"]
            self.assertTrue(any(".claude/" in e for e in errors), errors)
            self.assertTrue(any("does_not_exist.py" in e for e in errors), errors)
            self.assertTrue(any("Git-ignored" in e and "ignored_dir/secret.md" in e for e in errors), errors)
            # Existing path and writable --files path must NOT produce errors.
            self.assertFalse(any("real.py" in e for e in errors), errors)
            self.assertFalse(any("planned_new.py" in e for e in errors), errors)

    def test_task_flag_warns_when_git_log_grep_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            env = _git_env()
            subprocess.run(["git", "init", "-q"], cwd=ws, check=True, env=env)
            (ws / "app.py").write_text("print(1)\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=ws, check=True, env=env)
            subprocess.run(["git", "commit", "-q", "-m", "feat: complete TASK-42 parser"], cwd=ws, check=True, env=env)

            brief = ws / "brief.md"
            brief.write_text("# Task\nDo TASK-42.\n" + CONTRACT_TAIL, encoding="utf-8")

            res = run_cli(brief, "--runner", "codex", "--task", "TASK-42", "--format", "json", workspace=ws)
            self.assertEqual(res.returncode, 0, res.stderr)
            data = json.loads(res.stdout)
            self.assertTrue(data["ok"])
            self.assertTrue(
                any("TASK-42" in w and "git history" in w for w in data["warnings"]),
                data["warnings"],
            )


class BriefSizeTests(unittest.TestCase):
    def test_size_controls_missing_field_severity(self):
        with tempfile.TemporaryDirectory() as tmp:
            brief = Path(tmp) / "brief.md"
            brief.write_text("Target: none\n" + CONTRACT_TAIL, encoding="utf-8")
            for size in (None, "xs", "s", "m", "l", "xl"):
                with self.subTest(size=size):
                    args = ("--unit-size", size) if size else ()
                    res = run_cli(brief, "--runner", "codex", "--format", "json", *args, workspace=tmp)
                    self.assertEqual(res.returncode, int(size in ("l", "xl")), res.stderr)
                    data = json.loads(res.stdout)
                    if size in ("l", "xl"):
                        self.assertEqual(len(data["errors"]), 3)
                        for label in ("Done when", "Not included", "Check"):
                            self.assertRegex("\n".join(data["errors"]), rf"{label}: [^`\n]+")
                    else:
                        self.assertEqual(data["errors"], [])
                    if size == "m":
                        self.assertEqual(len(data["warnings"]), 1)
                        self.assertIn("Done when:", data["warnings"][0])
                    else:
                        self.assertEqual(data["warnings"], [])

    def test_size_fields_accept_turkish_and_require_content_outside_examples(self):
        with tempfile.TemporaryDirectory() as tmp:
            brief = Path(tmp) / "brief.md"
            fields = "- **Bitti ölçütü:** Eski kayıt açılır.\nKapsam dışı: Yeni biçim.\nKontrol: Eski kayıtla dene.\n"
            for prefix, missing in ((fields, False), (f"```md\n{fields}```\n", True),
                                    ("**Done when:**\nNot included: \nCheck:\n", True)):
                with self.subTest(prefix=prefix):
                    brief.write_text(prefix + CONTRACT_TAIL, encoding="utf-8")
                    res = run_cli(brief, "--runner", "codex", "--unit-size", "xl", "--format", "json", workspace=tmp)
                    self.assertEqual(res.returncode, int(missing), res.stderr)
                    self.assertEqual(len(json.loads(res.stdout)["errors"]), 3 if missing else 0)

    def test_size_fields_accept_text_below_the_label(self):
        with tempfile.TemporaryDirectory() as tmp:
            brief = Path(tmp) / "brief.md"
            brief.write_text("Done when:\n- Old records open.\n\nNot included: New formats.\n"
                             "Check:\n1. Open a saved record.\n" + CONTRACT_TAIL, encoding="utf-8")
            res = run_cli(brief, "--runner", "codex", "--unit-size", "l", workspace=tmp)
            self.assertEqual(res.returncode, 0, res.stderr)


class BriefInputTests(unittest.TestCase):
    def test_non_utf8_brief_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            brief = Path(tmp) / "brief.md"
            brief.write_bytes(b"caf\xe9")
            res = run_cli(brief, "--runner", "codex", "--format", "json", workspace=tmp)
            self.assertEqual(res.returncode, 1, res.stderr)
            self.assertIn("Could not read brief file", json.loads(res.stdout)["errors"][0])

    def test_markdown_around_a_locked_target_does_not_hide_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_reject(tmp, "lock", "--target", "slow-query", "--reason", "x")
            brief = Path(tmp) / "brief.md"
            for target in ("slow-query", "`slow-query`", "**slow-query**", '"slow-query"'):
                with self.subTest(target=target):
                    brief.write_text(f"Target: {target}\n{CONTRACT_TAIL}", encoding="utf-8")
                    res = run_cli(brief, "--runner", "codex", workspace=tmp)
                    self.assertEqual(res.returncode, 1, res.stdout)
                    self.assertIn("circuit breaker", res.stderr)


if __name__ == "__main__":
    unittest.main()
