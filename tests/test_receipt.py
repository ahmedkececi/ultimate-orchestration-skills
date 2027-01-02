"""Offline CLI tests for work receipts."""

import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import _test_env  # noqa: F401


HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "skills" / "qb-benchmarks" / "scripts" / "receipt.py"
sys.path.insert(0, str(SCRIPT.parent))
import receipt  # noqa: E402


def command(source, *args):
    return shlex.join([sys.executable, "-B", "-c", source, *args])


OK = command("pass")


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name)
        self.path = self.ws / ".orchestration" / "receipts" / "U-1.json"
        self.env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(HERE), GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q")
        self.write("old file", b"before")
        self.write("src/data.bin", b"\0before")
        self.write("tests/test_one.py", "def test_one():\n    assert value\n\ndef test_two():\n    assert other\n")
        self.base = self.snapshot()

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.ws, env=self.env, text=True).strip()

    def snapshot(self):
        self.git("add", "-A", "--", ".", ":(exclude).orchestration")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def write(self, name, data):
        path = self.ws / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        return path

    def cli(self, *args, code=0, unit="U-1", as_json=True):
        argv = [sys.executable, "-I", "-B", str(SCRIPT), "--workspace", str(self.ws), *args, "--unit", unit]
        if as_json:
            argv.extend(["--format", "json"])
        result = subprocess.run(argv, capture_output=True, text=True, env=self.env, timeout=60)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        self.assertNotIn("Traceback", result.stderr)
        if as_json:
            return json.loads(result.stdout)
        return result.stdout

    def prove(self, *args, **kwargs):
        return self.cli("run", "--base", self.base, "--check", OK, *args, **kwargs)

    def test_fingerprints_and_later_unrelated_commit(self):
        (self.ws / "old file").unlink()
        head = self.snapshot()
        self.write("src/data.bin", b"\0after\xff")
        self.git("add", "src/data.bin")
        self.write("src/new file", "untracked")
        self.write(".orchestration/private", "ignored")
        data = self.prove("--owned", "src", "old file")
        self.assertEqual(data, json.loads(self.path.read_text(encoding="utf-8")))
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual((data["unit"], data["base"], data["head"]), ("U-1", self.base, head))
        self.assertTrue(all(data[key].endswith("Z") for key in ("started_at", "finished_at")))
        self.assertEqual(data["verdict"], "proven")
        self.assertEqual(data["fingerprints"], {
            "old file": None, "src/data.bin": hashlib.sha256(b"\0after\xff").hexdigest(),
            "src/new file": hashlib.sha256(b"untracked").hexdigest(),
        })
        self.write("other", "unrelated")
        self.snapshot()
        self.assertEqual(self.cli("check")["status"], "valid")
        self.write("old file", "back")
        self.write("src/data.bin", b"\0new")
        (self.ws / "src/new file").unlink()
        stale = self.cli("check", code=4)
        self.assertEqual(stale["status"], "stale")
        self.assertEqual(stale["changed"], sorted(data["fingerprints"]))

    def test_checks_capture_argv_stdin_and_redacted_tail(self):
        self.write("run me.py", """import sys
assert sys.stdin.read() == ''
print('start' + 'x'*3000)
print('API_KEY=neverrecord Authorization: Bearer dontrecord')
print('password="two words" ghp_123456789012345678901234567890123456')
print('--password do-not-store')
print(sys.argv[1], file=sys.stderr)
""")
        argv = [sys.executable, "-u", "run me.py", "literal ; echo $HOME"]
        data = self.prove("--check", shlex.join(argv))
        self.assertEqual(len(data["checks"]), 2)
        check = data["checks"][1]
        self.assertEqual(check["argv"], argv)
        self.assertEqual(check["exit_code"], 0)
        self.assertGreater(check["duration"], 0)
        tail = check["output_tail"]
        self.assertLessEqual(len(tail.encode()), 2048)
        self.assertIn(argv[-1], tail)
        self.assertIn("[REDACTED]", tail)
        for word in ("start", "neverrecord", "dontrecord", "two words", "ghp_", "do-not-store"):
            self.assertNotIn(word, tail)

    def test_private_keys_are_hidden_in_every_spelling(self):
        for text in ("--private-key=hide-me", "PRIVATE-KEY=hide-me", "private_key: hide-me", "--private-key hide-me",
                     "export AWS_SECRET_ACCESS_KEY=hide-me", "accessKey: hide-me"):
            self.assertNotIn("hide-me", receipt.redact(text))

    def test_markdown_around_a_secret_separator(self):
        for text in ("**Password:** demoPa55", "__Password__ = demoPa55", "`Password:` demoPa55",
                     '**API_KEY**: **"two words"**', '"password": "two words"'):
            with self.subTest(text):
                hidden = receipt.redact(text)
                self.assertIn("[REDACTED]", hidden)
                self.assertNotRegex(hidden, "demoPa55|two|words")

    def test_checks_that_edit_a_file_cannot_prove_the_untested_content(self):
        self.write("f.txt", "good\n")
        verify = command("from pathlib import Path; assert Path('f.txt').read_text() == 'good\\n'")
        edit = command("from pathlib import Path; Path('f.txt').write_text('bad\\n')")
        data = self.cli("run", "--base", self.base, "--check", verify, "--check", edit, code=1)
        self.assertEqual(data["verdict"], "failed")
        self.assertEqual([check["exit_code"] for check in data["checks"]], [1, 0])
        self.assertEqual(self.cli("check", code=1)["status"], "failed")

    def test_shell_words_are_refused_before_any_check(self):
        first = command("open('ran', 'w').close()")
        for word in ("&&", "||", "|", ";", "&", ">", ">>", "<", "ok;"):
            with self.subTest(word=word):
                data = self.cli("run", "--base", self.base, "--check", first,
                                "--check", f"{OK} {word} false", code=2)
                self.assertIn("Repeat --check for each command, or use sh -c '...'.", data["error"])
        self.assertFalse((self.ws / "ran").exists())
        self.assertFalse(self.path.exists())
        if os.name != "nt":
            self.assertEqual(self.prove("--check", "sh -c 'true && true;'")["verdict"], "proven")

    def test_show_prints_only_the_last_fifteen_redacted_lines_of_a_failure(self):
        self.write("fail.py", "for i in range(20): print('line', i)\nprint('token=private-value')\nexit(1)\n")
        self.prove("--check", shlex.join([sys.executable, "fail.py"]), code=1)
        text = self.cli("show", code=1, as_json=False)
        self.assertEqual(text.splitlines()[-15:], [f"line {i}" for i in range(6, 20)] + ["[REDACTED]"])
        self.assertNotIn("line 5", text)
        self.assertNotIn("private-value", text)

    def test_failed_check_cannot_echo_its_credential(self):
        check = command("import sys; print(sys.argv[-1]); sys.exit(1)", "--token", "private-value")
        self.prove("--check", check, code=1)
        self.assertNotIn("private-value", self.cli("show", code=1, as_json=False))

    def test_check_hides_secrets_and_reports_names_only(self):
        self.env.update(GH_TOKEN="never-echo", AWS_SECRET_ACCESS_KEY="never-echo",
                        DATABASE_URL="private", PUBLIC_URL="postgres://u:pass@db", SSH_AUTH_SOCK="socket",
                        EXTRA="ghp_" + "b" * 20, STRIPE_SECRET_KEY="private")
        check = command("import os; print('Missing DATABASE_URL'); "
                        "assert 'SSH_AUTH_SOCK' in os.environ; assert not set('GH_TOKEN AWS_SECRET_ACCESS_KEY PUBLIC_URL EXTRA "
                        "STRIPE_SECRET_KEY'.split()).intersection(os.environ); exit('DATABASE_URL' not in os.environ)")
        text = self.prove("--check", check, code=1, as_json=False)
        self.assertIn("checks allow DATABASE_URL", text)
        self.assertNotIn("never-echo", text)
        fallback = self.prove("--check", command("exit(1)"), code=1, as_json=False)
        line = next(line for line in fallback.splitlines() if "These settings were hidden from the check:" in line)
        self.assertLessEqual(line.count(","), 4)
        self.write(".orchestration/check-env.json", '{"version":1,"allow":["DATABASE_URL"]}')
        self.prove("--check", check)

    def test_inline_check_environment_overrides_the_filter(self):
        self.env["GH_TOKEN"] = "inherited"
        check = command("import os; assert os.getenv('GH_TOKEN') == 'inline-value'")
        for prefix in ("GH_TOKEN=inline-value ", "env GH_TOKEN=inline-value "):
            with self.subTest(prefix=prefix):
                row = self.prove("--check", prefix + check)["checks"][-1]
                self.assertEqual(row["exit_code"], 0)
                self.assertNotIn("GH_TOKEN=inline-value", row["argv"])

    def test_checks_retry_once_and_can_prove_stable_generated_files(self):
        build = command("from pathlib import Path; Path('f.txt').write_text('generated')")
        verify = command("from pathlib import Path; print(Path('f.txt').read_text())")
        data = self.cli("run", "--base", self.base, "--check", verify, "--check", build)
        self.assertEqual(data["checks"][0]["output_tail"].strip(), "generated")
        self.assertEqual(list(data["fingerprints"]), ["f.txt"])

    def test_checks_that_keep_changing_files_fail_even_when_all_pass(self):
        edit = command("with open('f.txt', 'a') as f: f.write('x')")
        data = self.prove("--check", edit, code=1)
        self.assertEqual((self.ws / "f.txt").read_text(), "xx")
        self.assertEqual([check["exit_code"] for check in data["checks"]], [0, 0])
        self.assertEqual(self.cli("show", code=1), data)
        self.assertIn("Files changed again during checks: 'f.txt'", self.cli("show", code=1, as_json=False))

    def test_windows_finds_the_scripts_of_the_project(self):
        with mock.patch.object(receipt.shutil, "which", return_value=None):
            for name in ("./gradlew", "gradlew.bat", "./gradlew.bat"):
                self.assertEqual(receipt.windows_program(self.ws, name), name)
            (self.ws / "gradlew").touch()
            (self.ws / "gradlew.bat").touch()
            (self.ws / "npm.bat").touch()
            for name in ("./gradlew", "gradlew.bat", "./gradlew.bat"):
                self.assertEqual(receipt.windows_program(self.ws, name), str(self.ws / "gradlew.bat"))
            self.assertEqual(receipt.windows_program(self.ws, "npm"), "npm")  # Only from PATH.

    @unittest.skipUnless(os.name == "nt", "needs cmd.exe")
    def test_windows_runs_a_script_of_the_project(self):
        (self.ws / "gradlew.bat").write_text("@echo off\necho task %1\n")
        for name in ("./gradlew", "gradlew.bat"):
            check = receipt.run_check(self.ws, [name, "test"], 60)
            self.assertEqual((check["exit_code"], check["output_tail"].strip()), (0, "task test"))

    def test_windows_batch_check_kills_the_job_on_timeout(self):
        program = r"C:\Program Files\nodejs\npm.cmd"
        with mock.patch.object(receipt.shutil, "which", return_value=program), \
                mock.patch.object(receipt.subprocess, "Popen") as popen, \
                mock.patch.object(receipt.runners, "_WindowsJob") as job, \
                mock.patch.object(receipt.runners, "_signal_group") as kill, mock.patch.object(os, "name", "nt"):
            proc = popen.return_value.__enter__.return_value
            proc.stdout.read.side_effect = [b"testing", b""]
            proc.wait.side_effect = subprocess.TimeoutExpired("npm", 1)
            check = receipt.run_check(self.ws, ["npm", "test"], 1)
            self.assertEqual(popen.call_args.args[0], [program, "test"])
            self.assertFalse(popen.call_args.kwargs.get("shell"))
            job.assert_called_once_with(proc)
            kill.assert_called_once_with(proc, job.return_value, hard=True)
            job.return_value.close.assert_called_once_with()
            proc.wait.assert_called_once_with(timeout=1)
            self.assertEqual(check["argv"], ["npm", "test"])
            self.assertEqual((check["exit_code"], check["timed_out"], check["output_tail"]), (124, True, "testing"))
            self.assertEqual(receipt.run_check(self.ws, ["npm", "test&echo"], 1)["exit_code"], 127)
            popen.assert_called_once()

    def test_failure_timeout_and_no_checks(self):
        data = self.cli("run", "--base", self.base, code=1)
        self.assertEqual(data["verdict"], "failed")
        data = self.cli("run", "--base", self.base, "--timeout", "0.5",
                        "--check", command("import time; time.sleep(60)"),
                        "--check", command("raise SystemExit(7)"), "--check", OK, code=1)
        self.assertTrue(data["checks"][0]["timed_out"])
        self.assertEqual([c["exit_code"] for c in data["checks"]], [124, 7, 0])
        self.assertEqual(self.cli("check", code=1)["status"], "failed")
        self.assertLessEqual(len(self.cli("show", as_json=False, code=1).splitlines()), 8)

    def test_owned_paths_and_invalid_windows_names(self):
        self.write("src/sub/a file", "owned")
        self.write("src/submarine/a", "foreign")
        data = self.prove("--owned", r"src\sub", code=3)
        self.assertEqual(data["outside_owned"], ["src/submarine/a"])
        self.assertEqual(self.cli("check", code=3)["status"], "needs-review")
        self.assertEqual(self.prove("--owned", "src/sub", "--owned", "src/submarine")["verdict"], "proven")
        for unit in ("../x", r"..\x", r"C:\x", "NUL", "con.log", "a:b"):
            with self.subTest(unit=unit):
                self.assertIn("unit", self.prove(unit=unit, code=2)["error"].lower())
        for path in ("../x", r"C:\src", r"\\server\share"):
            self.assertIn("owned", self.prove("--owned", path, code=2)["error"])

    def test_standalone_run_does_not_consult_unit_ownership(self):
        row = {"schema_version": 1, "id": "U-2", "event": "started", "base": self.base, "owned": ["other"]}
        self.write(".orchestration/units.jsonl", json.dumps(row) + "\n")
        self.write("other/file", "new")
        data = self.prove("--owned", "src", code=3)
        self.assertEqual(data["outside_owned"], ["other/file"])
        self.assertIn("other/file", data["fingerprints"])
        self.assertNotIn("other_units", data)

    def test_action_gate_settings_are_visible_to_review(self):
        name = ".orchestration/action-gate.json"
        self.write(name, "{}")
        self.assertIn(name, self.prove()["fingerprints"])

    def test_move_and_rename_keep_tests(self):
        old = self.ws / "tests/test_one.py"
        self.write("tests/test with spaces.py", old.read_text().replace("test_one", "test_renamed"))
        old.unlink()
        data = self.prove()
        self.assertEqual(data["flags"], [])
        self.assertEqual(set(data["fingerprints"]), {"tests/test_one.py", "tests/test with spaces.py"})
        self.git("add", "-A", "tests")
        self.assertEqual(self.prove()["flags"], [])

    def test_deleted_tests_and_assertion_loss(self):
        path = "tests/test_one.py"
        self.write(path, "def test_one():\n    assert value\n")
        flags = self.prove(code=3)["flags"]
        self.assertEqual({(f["kind"], f["line"]) for f in flags},
                         {("deleted-test", 4), ("assertion-loss", 5)})
        (self.ws / path).unlink()
        flags = self.prove(code=3)["flags"]
        self.assertIn("deleted-file", {f["kind"] for f in flags})
        self.assertTrue(all(f["file"] == path for f in flags))

    def test_weaker_assertions_per_test(self):
        python = ("class Tests:\n    async def test_one(self):\n        assert value == 42\n"
                  "    def test_two(self):\n        self.assertEqual(other, 9)\n")
        script = "it('one', () => { expect(value).toBe(42); });\ntest('two', () => {\n  expect(other).toEqual(9);\n});\n"
        sources = {"tests/test_one.py": python, "a.spec.ts": script, "b.test.js": script}
        for name, text in sources.items():
            self.write(name, text)
        self.base = self.snapshot()
        for name, text in sources.items():
            self.write(name, text.replace("42", "43"))
        self.assertEqual(self.prove()["flags"], [])
        for case, (left, right) in {
            "moved": (python.replace("assert value == 42", "pass").replace("self.assert", "assert value == 42\n        self.assert"),
                      script.replace("expect(value).toBe(42);", "").replace("expect(other)", "expect(value).toBe(42); expect(other)")),
            "return": (python.replace("assert value", "return\n        assert value"),
                       script.replace("expect(other)", "return;\n  expect(other)")),
            "condition": (python.replace("assert value", "if slow:\n            return\n        assert value"),
                          script.replace("expect(other)", "if (slow) { return; }\n  expect(other)")),
            "truth": (python.replace(" == 42", ""), script.replace("toBe(42)", "toBeTruthy()")),
            "nonnull": (python.replace(" == 42", " is not None"), script.replace("toEqual(9)", "toBeDefined()")),
            "method": (python.replace("assertEqual(other, 9)", "assertTrue(other)"),
                       script.replace("toEqual(9)", "toBeTruthy()")),
        }.items():
            with self.subTest(case=case):
                for name in sources:
                    self.write(name, left if name.endswith(".py") else right)
                flags = self.prove(code=3)["flags"]
                self.assertEqual({flag["file"] for flag in flags}, set(sources))

    def test_stronger_check_and_return_of_a_helper_are_not_weaker(self):
        self.write("tests/test_one.py", "def test_one():\n    assert value == 42\n")
        self.base = self.snapshot()
        self.write("tests/test_one.py", "def test_one():\n    def helper():\n        return 42\n"
                                        "    assert value == helper() and other == 9\n")
        self.assertEqual(self.prove()["flags"], [])

    def test_comment_between_except_and_pass_is_not_a_skip(self):
        self.write("test_error.py", "def test_x():\n    try:\n        run()\n    except Exception:\n        # ignore\n        pass\n")
        self.assertEqual([f["kind"] for f in self.prove(code=3)["flags"]], ["swallowed-exception"])

    def test_move_does_not_hide_loss_in_another_test(self):
        self.write("tests/test_one.py", "def test_one():\n    run()\n")
        self.write("tests/test_moved.py", "def test_two():\n    assert other\n\ndef test_extra():\n    assert ok\n")
        flags = self.prove(code=3)["flags"]
        self.assertEqual([(f["kind"], f["file"], f["line"]) for f in flags],
                         [("assertion-loss", "tests/test_one.py", 2)])

    def test_same_name_in_another_file_does_not_hide_deletion(self):
        first = self.write("test_a.py", "def test_basic():\n    assert a == 1\n")
        other = "def test_basic():\n    assert b == 2\n"
        self.write("test_b.py", other)
        self.base = self.snapshot()
        first.unlink()
        self.write("test_b.py", other + "def test_extra():\n    assert c == 3\n")
        flags = self.prove(code=3)["flags"]
        self.assertEqual({(f["kind"], f["file"], f["line"]) for f in flags}, {
            ("deleted-file", "test_a.py", 1), ("deleted-test", "test_a.py", 1),
            ("assertion-loss", "test_a.py", 2),
        })

    def test_same_body_in_another_file_does_not_hide_deletion(self):
        basic = "def test_basic():\n    assert value\n"
        extra = "def test_extra():\n    assert other\n"
        self.write("test_a.py", basic + extra)
        self.write("test_b.py", basic)
        self.base = self.snapshot()
        self.write("test_a.py", extra)
        self.write("test_b.py", basic.replace("test_basic", "test_renamed"))
        flags = self.prove(code=3)["flags"]
        self.assertEqual({(f["kind"], f["file"], f["line"]) for f in flags}, {
            ("deleted-test", "test_a.py", 1), ("assertion-loss", "test_a.py", 2),
        })

    def test_moved_test_prefers_matching_body_over_shared_name(self):
        first = self.write("test_a.py", "def test_basic():\n    assert a\n")
        other = self.write("test_b.py", "def test_basic():\n    assert b\n")
        self.base = self.snapshot()
        first.unlink()
        other.rename(self.ws / "test_c.py")
        flags = self.prove(code=3)["flags"]
        self.assertEqual({(f["kind"], f["file"]) for f in flags}, {
            ("deleted-file", "test_a.py"), ("deleted-test", "test_a.py"),
            ("assertion-loss", "test_a.py"),
        })

    def test_moved_test_keeps_its_name_when_bodies_match(self):
        first = self.write("test_a.py", "def test_first():\n    assert value\n")
        other = self.write("test_b.py", "def test_other():\n    assert value\n")
        self.base = self.snapshot()
        self.write("test_c.py", "# moved\n" + other.read_text())
        first.unlink()
        other.unlink()
        flags = self.prove(code=3)["flags"]
        self.assertEqual({(f["kind"], f["file"]) for f in flags}, {
            ("deleted-file", "test_a.py"), ("deleted-test", "test_a.py"),
            ("assertion-loss", "test_a.py"),
        })

    def test_one_file_move_cannot_cover_two_deletions(self):
        first = self.write("test_a.sh", "[ -f result ]\n")
        other = self.write("test_b.sh", "[ -f result ]\n")
        self.base = self.snapshot()
        first.unlink()
        other.rename(self.ws / "test_c.sh")
        flags = self.prove(code=3)["flags"]
        self.assertCountEqual([f["kind"] for f in flags], ["deleted-file", "assertion-loss"])
        self.assertEqual(len({f["file"] for f in flags}), 1)

    def test_moved_and_renamed_test_titles_are_not_assertions(self):
        keep = "it('keeps one', () => {\n  expect(y).toBe(2)\n})\n"
        moved = "it('should compute sum', () => {\n  expect(x).toBe(1)\n})\n"
        self.write("a.test.js", keep + moved)
        self.write("math.spec.ts", "it('expect a sum', () => expect(x).toBe(1))\n")
        self.write("math_spec.rb", "it 'should add' do\n  expect(x).to eq(1)\nend\n")
        self.base = self.snapshot()
        self.write("a.test.js", keep)
        self.write("b.test.js", moved)
        self.write("math.spec.ts", "it('a sum', () => expect(x).toBe(1))\n")
        self.write("other_spec.rb", "it 'adds' do\n  expect(x).to eq(1)\nend\n")
        (self.ws / "math_spec.rb").unlink()
        self.assertEqual(self.prove()["flags"], [])

    def test_title_cannot_replace_inline_assertion(self):
        self.write("a.test.js", "it('adds', () => expect(x).toBe(1))\n")
        self.base = self.snapshot()
        self.write("a.test.js", "it('should add', () => compute())\n")
        flags = self.prove(code=3)["flags"]
        self.assertIn(("assertion-loss", 1), {(f["kind"], f["line"]) for f in flags})

    def test_flag_decision_and_show(self):
        self.write("tests/test_new.py", "def test_shortcut():\n    assert True\n")
        data = self.prove(code=3)
        self.assertEqual(data["verdict"], "needs-review")
        flag, = data["flags"]
        self.assertEqual((flag["kind"], flag["line"]), ("tautology", 2))
        self.assertIn(flag["id"], self.cli("show", code=3, as_json=False))
        self.prove("--accept-flag", flag["id"], code=2)
        self.prove("--accept-flag", "unknown", "--reason", "checked", code=2)
        accepted = self.prove("--accept-flag", flag["id"], "--reason", "reviewed fixture")
        self.assertEqual(accepted["flags"][0]["reason"], "reviewed fixture")
        self.assertEqual(self.cli("show"), accepted)
        self.assertEqual(self.cli("check")["status"], "valid")

    def test_recognisable_changes_in_test_languages(self):
        self.write("math.spec.ts", "expect(actual).toBeCloseTo(1, 5)\n")
        self.write("tests/test_math.py", "@pytest.mark.skip\ndef test_pi():\n    assert approx(x, abs=1e-6)\n")
        self.write("a.snap", "old")
        self.base = self.snapshot()
        self.write("math.spec.ts", "expect(actual).toBeCloseTo(1, 2)\n")
        self.write("tests/test_math.py", "@pytest.mark.skip\ndef test_pi():\n    assert approx(x, abs=1e-3)\n"
                   "    try:\n        run()\n    except Exception:\n        pass\n")
        self.write("a.snap", "new")
        for name, line in {
            "a.test.js": "it.only('case', () => {})", "thing_test.go": "t.SkipNow()",
            "tests/case.rs": "#[ignore]", "ThingTest.java": "@Disabled",
            "thing_spec.rb": "skip 'reason'", "test-check.sh": "skip 'not today'",
            "test_x.py": "@pytest.mark.xfail",
        }.items():
            self.write(name, line)
        self.write("ordinary.py", "assert True")
        data = self.prove(code=3)
        self.assertEqual({(f["file"], f["kind"], f["line"]) for f in data["flags"]}, {
            ("a.snap", "snapshot", 1), ("math.spec.ts", "tolerance", 1),
            ("tests/test_math.py", "tolerance", 3), ("tests/test_math.py", "swallowed-exception", 6),
            ("a.test.js", "only", 1), ("thing_test.go", "skip", 1), ("tests/case.rs", "skip", 1),
            ("ThingTest.java", "skip", 1), ("thing_spec.rb", "skip", 1),
            ("test-check.sh", "skip", 1), ("test_x.py", "xfail", 1),
        })
        self.assertLessEqual(len(self.cli("show", as_json=False, code=3).splitlines()), 8)

    def test_looser_limit_and_trailing_comment(self):
        self.write("test_limit.py", "assert abs(x - y) < 0.001\nassert abs(a - b) <= 0.1\n")
        self.base = self.snapshot()
        self.write("test_limit.py", "assert abs(x - y) < 0.1\nassert abs(a - b) <= 0.01\nassert True # temporary\n")
        flags = self.prove(code=3)["flags"]
        self.assertEqual({(f["kind"], f["line"]) for f in flags}, {("tolerance", 1), ("tautology", 3)})

    def test_invalid_repo_base_and_receipt(self):
        self.assertIn("base", self.cli("run", "--base", "unknown", "--check", OK, code=2)["error"])
        data = self.prove()
        for bad in ("{", "[]", "{}", json.dumps(dict(data, checks=[])),
                    json.dumps(dict(data, fingerprints={"../outside": None}))):
            self.path.write_text(bad, encoding="utf-8")
            self.assertIn("receipt", self.cli("check", code=2)["error"].lower())
            self.prove(code=2)
            self.assertEqual(self.path.read_text(encoding="utf-8"), bad)
        (self.ws / ".git").rename(self.ws / "hidden")
        self.assertIn("git", self.prove(code=2)["error"].lower())

    def test_symlink_output_components(self):
        target = self.ws / "target"
        target.mkdir()
        for link in (self.path.parent.parent, self.path.parent, self.path):
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(target, target_is_directory=True)
            self.assertIn("symlink", self.prove(code=2)["error"].lower())
            self.cli("show", code=2)
            link.unlink()
        self.assertEqual(list(target.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
