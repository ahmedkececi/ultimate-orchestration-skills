"""Tests for the optional Claude Code Bash hook."""

import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import _test_env  # noqa: F401


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "qb-benchmarks" / "scripts" / "long_output.py"
sys.path.insert(0, str(SCRIPT.parent))
import long_output  # noqa: E402


def event(text, command="run-checks", **fields):
    return {"hook_event_name": "PostToolUse", "tool_name": "Bash",
            "tool_input": {"command": command}, "tool_response": {"stdout": text, **fields}}


@unittest.skipUnless(os.name == "posix", "Private storage requires POSIX permissions")
class LongOutputTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT / "tests")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.project = Path(tmp.name) / "private-project"
        self.home.mkdir()
        self.project.mkdir()
        self.store = self.home / ".quebee-long-output"
        self.env = dict(os.environ, HOME=str(self.home), CLAUDE_PROJECT_DIR=str(self.project))

    def run_script(self, *args, payload=""):
        result = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), *args],
                                input=payload, capture_output=True, text=True, encoding="utf-8",
                                env=self.env, cwd=self.project)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return result.stdout

    def hook(self, payload):
        return self.run_script(payload=json.dumps(payload))

    def shorten(self, text, **fields):
        response = json.loads(self.hook(event(text, **fields)))["hookSpecificOutput"]
        self.assertEqual(response["hookEventName"], "PostToolUse")
        return response["updatedToolOutput"]

    def test_excerpt_and_private_copy(self):
        errors = ["ERROR first", "Failed second", "warning third"] + [f"error #{i}" for i in range(40)]
        text = "ü" * 3999 + "\n" + "quiet\n" * 1100 + "\n".join(errors) + "\n" + "z" * 2000
        update = self.shorten(text, stderr="note", interrupted=False, extra=42)
        short = update.pop("stdout")
        self.assertEqual(update, {"stderr": "note", "interrupted": False, "extra": 42})
        self.assertTrue(short.startswith(text[:4000]))
        self.assertTrue(short.endswith(text[-2000:]))
        self.assertNotIn("quiet", short)
        for number, line in enumerate(errors[:40], 1102):
            self.assertIn(f"{number}: {line}\n", short)
        self.assertNotIn("error #37", short)
        omitted = 6600 + sum(len(line) + 1 for line in errors[40:])
        self.assertIn(f"{omitted} characters omitted", short)
        path, = self.store.glob("*.txt")
        self.assertIn(str(path), short)
        self.assertNotIn(self.project.name, path.name)
        self.assertEqual(path.read_text(encoding="utf-8"), text)
        self.assertEqual(stat.S_IMODE(self.store.stat().st_mode), 0o700)
        for entry in self.store.iterdir():
            self.assertEqual(stat.S_IMODE(entry.stat().st_mode), 0o600)

    def test_bad_input_and_ineligible_results_pass_through(self):
        text = "a" * 12001
        self.assertEqual(self.run_script(payload="{"), "")
        for payload in (None, [], {}, event("ü" * 12000), event(12), event(text, interrupted=True),
                        event(text, isImage=True), event(text, persistedOutputPath="already-saved"),
                        event(text, command="QUEBEE_FULL_OUTPUT=1 run-checks"),
                        dict(event(text), hook_event_name="PreToolUse"), dict(event(text), tool_name="Read"),
                        dict(event(text), tool_input={}), dict(event(text), tool_response=text)):
            self.assertEqual(self.hook(payload), "")
        self.assertFalse(self.store.exists())
        self.assertLess(len(self.shorten("ü" * 12001)["stdout"]), 12001)

    def test_token_prefixes_inside_words_preserve_diagnostics(self):
        line = "task-failed: disk-error in flask-session (run_npm_test)"
        text = "a" * 4500 + "\n" + line + "\n" + "b" * 8000
        update = self.shorten(text, stderr=line + " (npm_hidden)")
        path, = self.store.glob("*.txt")
        self.assertEqual(path.read_text(encoding="utf-8"), text)
        self.assertIn(f"2: {line}\n", update["stdout"])
        self.assertEqual(update["stderr"], line + " ([REDACTED])")

    def test_wide_line_keeps_the_diagnostic_and_masks_across_cut(self):
        text = ("x" * 3997 + " sk-ant-hidden\nhttps://user:hi@hidden@example.test/\nBearer hidden\n"
                + "a" * 6500 + "ERROR: stop" + "b" * 6500)
        short = self.shorten(text)["stdout"]
        self.assertIn("ERROR: stop", short)
        self.assertLess(len(short), 7000)
        path, = self.store.glob("*.txt")
        for content in (short, path.read_text(encoding="utf-8")):
            self.assertNotIn("hidden", content)

    def test_mask_before_slicing_and_number_original_lines(self):
        text = ("export MY_SECRET='hidden words'\nToKeN=hidden\nDB_PASSWORD = hidden\nKEY=hidden\n"
                "https://name:hidden@example.test/\nAuthorization: Custom hidden string\n"
                "sk-ant-hidden ghp_hidden github_pat_hidden AKIAHIDDEN12345678 xoxb-hidden\n"
                "-----BEGIN OPENSSH PRIVATE KEY-----\n" + "hidden\n" * 800 +
                "-----END OPENSSH PRIVATE KEY-----\n" + "a" * 4500 +
                "\nWARNING SERVICE_KEY=hidden\n" + "b" * 5000 + "\nuser_token=hidden")
        update = self.shorten(text, stderr="Authorization: Bearer hidden")
        saved, = self.store.glob("*.txt")
        for content in (json.dumps(update), saved.read_text(encoding="utf-8")):
            self.assertNotIn("hidden", content.lower())
            self.assertIn("[REDACTED]", content)
        self.assertIn(f"{text.splitlines().index('WARNING SERVICE_KEY=hidden') + 1}: WARNING", update["stdout"])

    def test_mask_failure_writes_nothing(self):
        stream = io.TextIOWrapper(io.BytesIO(json.dumps(event("x" * 13000)).encode()))
        with mock.patch.dict(os.environ, self.env), mock.patch("os.getcwd", return_value=str(self.project)), \
                mock.patch("sys.stdin", stream), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as output, \
                mock.patch.object(long_output, "mask", side_effect=ValueError) as mask:
            self.assertEqual(long_output.main([]), 0)
            mask.assert_called_once()
            self.assertEqual(output.getvalue(), "")
        self.assertFalse(self.store.exists())

    def test_counts_reopening_and_clean(self):
        text = "private stuff\n" * 1000
        short = self.shorten(text)["stdout"]
        path, = self.store.glob("*.txt")
        self.assertEqual(self.hook(event(text, f'cat "{path}"')), "")
        self.assertEqual(self.hook(event("private", f'head "{path}"')), "")
        self.assertEqual(self.hook(event(text, f'cat "{path}"', persistedOutputPath="client-copy")), "")
        self.assertEqual(self.hook(event(text, "QUEBEE_FULL_OUTPUT=1 run-checks")), "")
        totals = {"shortened": 1, "characters_before": len(text), "characters_after": len(short), "opened": 3}
        self.assertEqual(json.loads(self.run_script("report")), totals)
        self.run_script("clean")
        self.assertFalse(path.exists())
        self.assertEqual(json.loads(self.run_script("report")), totals)
        self.assertEqual(json.loads((self.store / "counts.json").read_text()), totals)

    def test_prune_expired_and_make_room_in_bytes(self):
        self.shorten("x" * 13000)
        old, = self.store.glob("*.txt")
        past = time.time() - 8 * 86400
        os.utime(old, (past, past))
        self.assertEqual(self.hook(event("short")), "")
        self.assertFalse(old.exists())
        self.shorten("y" * 13000)
        large, = self.store.glob("*.txt")
        with large.open("r+b") as stream:
            stream.truncate(long_output.MAX_BYTES - 15000)
        self.shorten("ü" * 13000)
        self.assertFalse(large.exists())
        self.assertEqual(len(list(self.store.glob("*.txt"))), 1)

    def test_never_store_in_project_or_follow_directory_links(self):
        payload = event("x" * 13000)
        self.assertEqual(self.hook(dict(payload, cwd=str(self.home))), "")
        self.assertFalse(self.store.exists())
        self.store.symlink_to(self.project, target_is_directory=True)
        self.assertEqual(self.hook(payload), "")
        self.assertEqual(list(self.project.iterdir()), [])
        self.store.unlink()
        alias = self.home.parent / "alias"
        alias.symlink_to(self.home, target_is_directory=True)
        self.env["HOME"] = str(alias)
        self.assertEqual(self.hook(payload), "")
        self.assertFalse(self.store.exists())

    def test_unsafe_counter_and_cleanup_leave_targets_alone(self):
        self.store.mkdir(mode=0o700)
        target = self.project / "keep"
        target.write_text("untouched")
        (self.store / "counts.json").symlink_to(target)
        self.assertEqual(self.hook(event("x" * 13000)), "")
        self.assertEqual(list(self.store.glob("*.txt")), [])
        (self.store / "counts.json").unlink()
        link = self.store / ("output-" + "a" * 32 + ".txt")
        link.symlink_to(target)
        self.run_script("clean")
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_text(), "untouched")


if __name__ == "__main__":
    unittest.main()
