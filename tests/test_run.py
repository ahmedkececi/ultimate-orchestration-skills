"""One command from the brief to a proven result, with fake clients."""

from concurrent.futures import ProcessPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
from multiprocessing import get_context
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_resolve_lanes import SCRIPTS_DIR, authorized_lane, fresh_state, profile_text, resolve_lanes  # noqa: E402
import codex_pool  # noqa: E402
import run  # noqa: E402
import unit  # noqa: E402


CODEX, CLAUDE, GEMINI = "gpt-6.2-sol:high", "claude-opus-5-6:medium", "gemini-4-neon:high"
QUOTA = {"code": "usage_limit_reached", "message": "Usage limit reached"}
CHECK = shlex.join([sys.executable, "-B", "check.py"])
ALWAYS = shlex.join([sys.executable, "-c", "pass"])
BRIEF = "Write good into src/out.txt.\n\nTarget: none\n\nSTATUS:\nRESULT:\nEVIDENCE:\nNOT DONE:\n"
PASS = "SCOPE: pass\nQUALITY: pass\nBLOCKERS: none\nNOTES: none\nCHECKED: all\nNOT CHECKED: none"
FAIL = PASS.replace("QUALITY: pass", "QUALITY: fail").replace("BLOCKERS: none", "BLOCKERS: src/out.txt:1 is wrong")
FAKE = '''
import json, os, sys, time
from pathlib import Path
root, client = Path(sys.argv[1]), sys.argv[2]
text = sys.stdin.read()
if client == "agy":
    text = json.loads(text)["message"]["content"][0]["text"]
calls = root / "calls.jsonl"
number = len(calls.read_text().splitlines()) if calls.exists() else 0
with calls.open("a") as stream:
    row = dict(client=client, argv=sys.argv[3:], text=text, env=dict(os.environ), cwd=os.getcwd())
    stream.write(json.dumps(row) + chr(10))
plan = json.loads((root / "plan.json").read_text())
act = plan[number] if number < len(plan) else {"error": {"message": "No more steps"}}
session = "session-%d" % number
if client == "codex":
    print(json.dumps({"type": "thread.started", "thread_id": session}), flush=True)
for name, content in act.get("write", {}).items():
    Path(name).parent.mkdir(parents=True, exist_ok=True)
    Path(name).write_text(content)
    Path(name).chmod(act.get("mode", 0o644))
for name in act.get("delete", ()):
    Path(name).unlink()
error, say = act.get("error"), act.get("say", "done")
if client == "codex":
    print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": say}}), flush=True)
time.sleep(act.get("sleep", 0))
if client == "codex":
    print(json.dumps({"type": "turn.failed", "error": error} if error else {"type": "turn.completed"}))
elif client == "claude":
    print(json.dumps({"type": "result", "subtype": "error" if error else "success", "is_error": bool(error),
                      "errors": [error] if error else [], "result": say, "session_id": session,
                      "permission_denials": act.get("denials", [])}))
else:
    print(json.dumps({"error": error} if error else {"response": say, "conversation_id": session}))
sys.exit(act.get("exit", bool(error)))
'''


def writes(text, **more):
    return dict(write={"src/out.txt": text}, **more)


@unittest.skipIf(os.name == "nt", "The fake clients are shell scripts")
class RunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """Compile the modules once. Without this cache each helper process compiles them again."""
        directory = tempfile.TemporaryDirectory(dir=HERE)
        cls.addClassCleanup(directory.cleanup)
        cls.cache, cls.python = directory.name, str(Path(directory.name, "python"))
        command = shlex.join([sys.executable, "-X", "pycache_prefix=" + cls.cache])
        Path(cls.python).write_text("#!/bin/sh\nexec " + command + ' "$@"\n')
        os.chmod(cls.python, 0o755)
        subprocess.run([cls.python, "-I", "-c", "import sys; sys.path.insert(0, sys.argv[1]); import run",
                        str(SCRIPTS_DIR)], check=True)
        # On macOS the git in /usr/bin looks for the real one at each start.
        cls.git = subprocess.run(["git", "--exec-path"], capture_output=True, text=True, check=True).stdout.strip()

    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.ws, self.bin, home = self.root / "project", self.root / "bin", self.root / "home"
        for folder in (self.ws / ".orchestration", self.ws / "src", self.bin, home):
            folder.mkdir(parents=True)
        (self.root / "fake.py").write_text(FAKE, encoding="utf-8")
        for client in ("claude", "codex", "agy"):
            script = self.bin / client
            command = shlex.join([sys.executable, "-B", str(self.root / "fake.py"), str(self.root), client])
            script.write_text("#!/bin/sh\nexec " + command + ' "$@"\n')
            script.chmod(0o755)
        path = os.pathsep.join([str(self.bin), self.git, str(Path(shutil.which("git")).parent), "/usr/bin", "/bin"])
        env = patch.dict(os.environ, PATH=path, HOME=str(home), CODEX_HOME=str(home / ".codex"),
                         ORCHESTRATION_SHARED_QUOTA=str(self.root / "private/shared.json"),
                         PYTHONPYCACHEPREFIX=self.cache, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        env.start()
        self.addCleanup(env.stop)
        self.pauses, sleep = [], time.sleep

        def pause(seconds):
            if seconds >= 5:
                self.pauses.append(seconds)
            else:
                sleep(seconds)

        for change in (patch.object(unit, "refresh_quota", return_value=False), patch.object(run.time, "sleep", pause),
                       patch.object(sys, "executable", self.python)):
            change.start()
            self.addCleanup(change.stop)
        self.log = self.ws / unit.LOG
        self.write("src/a.txt", "old\n")
        self.write("brief.md", BRIEF)
        self.write(".gitignore", ".orchestration/\n")
        self.write("check.py", "import pathlib, sys\npath = pathlib.Path('src/out.txt')\n"
                               "text = path.read_text() if path.exists() else 'nothing'\n"
                               "print('Error: found', text)\nsys.exit(text != 'good')\n")
        self.lanes(CODEX, CLAUDE)
        self.commit()

    def commit(self):
        for args in (["init", "-q"], ["add", "-A"],
                     ["-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "base"]):
            subprocess.run(["git", *args], cwd=self.ws, check=True)

    def write(self, name, text):
        (self.ws / name).write_text(text, encoding="utf-8")

    def lanes(self, *specs, **states):
        rows, data, pools = [], {}, {CODEX: "codex", CLAUDE: "claude", GEMINI: "gemini"}
        for spec in specs:
            model, effort = spec.split(":")
            pool = pools[spec]
            rows.append(authorized_lane(model, effort, pool, roles=["coding", "review"]))
            data[pool] = fresh_state(datetime.now(timezone.utc).isoformat(), **states.get(pool, {}))
        self.write(".orchestration/project-profile.md", profile_text(*rows))
        self.write(".orchestration/provider-state.json", json.dumps(data))

    def plan(self, *steps):
        (self.root / "plan.json").write_text(json.dumps(steps), encoding="utf-8")

    def calls(self):
        path = self.root / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def cli(self, *args, code=0):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            result = run.main(["--workspace", str(self.ws), *args])
        self.assertEqual(result, code, out.getvalue())
        self.assertLessEqual(len(out.getvalue().splitlines()), 20, out.getvalue())
        return out.getvalue()

    def arguments(self, *extra, check=CHECK):
        return ["start", "--unit", "u1", "--role", "coding", "--unit-size", "s", "--brief", "brief.md",
                "--owns", "src", "--check", check, *extra]

    def start(self, *extra, code=0):
        return self.cli(*self.arguments(*extra), code=code)

    def units(self):
        return unit.load_units(self.log)

    def job(self):
        return json.loads((self.ws / ".orchestration/runs/u1/job.json").read_text())

    # Success

    def test_success_is_proven_finished_and_not_accepted(self):
        folder = Path(os.environ["CODEX_HOME"])
        folder.mkdir(exist_ok=True)
        (folder / "auth.json").write_text(json.dumps({"tokens": {"access_token": "subscription"}}))
        self.plan(writes("good", say="All done"))
        with patch.dict(os.environ, OPENAI_API_KEY="own", ANTHROPIC_API_KEY="other", GH_TOKEN="other", CLAUDECODE="1"):
            text = self.start("--candidate", CODEX)
        self.assertIn("STATUS: proven", text)
        self.assertIn("A src/out.txt", text)
        self.assertIn("CHECKS: 1 of 1 passed", text)
        self.assertIn("finish --unit u1 --result accepted --check", text)
        item = self.units()["u1"]
        self.assertNotIn("result", item)
        self.assertIn("finished_at", item)
        self.assertEqual(item["run"]["state"], "done")
        call, = self.calls()
        self.assertIn(BRIEF.rstrip(), call["text"])
        self.assertNotIn("OPENAI_API_KEY", call["env"])
        self.assertFalse({"ANTHROPIC_API_KEY", "GH_TOKEN", "CLAUDECODE"} & call["env"].keys())
        folder = self.ws / ".orchestration/runs/u1"
        self.assertIn("+good", (folder / "patch.diff").read_text())
        for name in ("brief.md", "u1-1.log", "checks.json", "result.txt"):
            self.assertTrue((folder / name).is_file(), name)
        # The printed command accepts the unit without repeating the checks.
        command = next(line for line in text.splitlines() if "finish --unit" in line).split("NEXT: ")[1]
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(unit.main(["--workspace", str(self.ws), *shlex.split(command)[4:]]), 0)
        self.assertNotIn("receipt", out.getvalue())
        self.assertIn("STATUS: accepted", self.cli("resume", "--unit", "u1"))

    def test_the_hook_still_reads_the_unit_log(self):
        import orchestration_hook
        self.plan(writes("good"))
        self.start()
        self.assertIn("u1", orchestration_hook._open_units(self.log))

    def test_worker_key_requires_a_matching_key_only_login(self):
        folder = self.root / "seat"
        folder.mkdir()
        env = dict(CODEX_HOME=str(folder), OPENAI_API_KEY="my-key", CODEX_API_KEY="other-key")
        for login, keep in (({"OPENAI_API_KEY": "my-key"}, True), ({"OPENAI_API_KEY": "other"}, False),
                            ({"OPENAI_API_KEY": "my-key", "tokens": {"access_token": "subscription"}}, False)):
            (folder / "auth.json").write_text(json.dumps(login))
            worker = run.worker_env(self.ws, "codex", env)
            self.assertEqual("OPENAI_API_KEY" in worker, keep)
            self.assertNotIn("CODEX_API_KEY", worker)
            self.assertEqual(worker["CODEX_HOME"], str(folder))

    def test_a_key_stays_when_it_is_the_only_login(self):
        folder = self.root / "seat"
        folder.mkdir()
        env = dict(CODEX_HOME=str(folder), CODEX_API_KEY="my-key")
        self.assertEqual(run.worker_env(self.ws, "codex", env), env)
        (folder / "config.toml").write_text('cli_auth_credentials_store = "keyring"\n')
        self.assertNotIn("CODEX_API_KEY", run.worker_env(self.ws, "codex", env))
        claude = dict(CLAUDE_CONFIG_DIR=str(folder), ANTHROPIC_API_KEY="my-key")
        self.assertEqual(run.worker_env(self.ws, "claude", claude), claude)
        (folder / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "a@b.example"}}))
        self.assertNotIn("ANTHROPIC_API_KEY", run.worker_env(self.ws, "claude", claude))

    def test_a_setting_allowed_for_checks_reaches_the_worker(self):
        env = dict(CLAUDE_CODE_OAUTH_TOKEN="login", DATABASE_URL="postgres://local", ANTHROPIC_API_KEY="paid")
        self.assertNotIn("DATABASE_URL", run.worker_env(self.ws, "claude", env))
        self.write(".orchestration/check-env.json", '{"version":1,"allow":["DATABASE_URL","ANTHROPIC_API_KEY"]}')
        worker = run.worker_env(self.ws, "claude", env)
        self.assertIn("DATABASE_URL", worker)
        self.assertNotIn("ANTHROPIC_API_KEY", worker)

    def test_worker_keeps_subscription_and_explicit_cloud_routes(self):
        login = dict(CLAUDE_CODE_OAUTH_TOKEN="oauth", CLAUDE_CONFIG_DIR=str(self.root),
                     ANTHROPIC_BASE_URL="https://api.anthropic.com")
        env = dict(login, ANTHROPIC_API_KEY="paid", ANTHROPIC_AUTH_TOKEN="paid-token", AWS_SECRET_ACCESS_KEY="aws")
        self.assertEqual(run.worker_env(self.ws, "claude", env), login)
        for route, key in (({"CLAUDE_CODE_USE_BEDROCK": "1"}, "AWS_SECRET_ACCESS_KEY"),
                           ({"CLAUDE_CODE_USE_VERTEX": "1", "GOOGLE_APPLICATION_CREDENTIALS": "file"},
                            "GOOGLE_APPLICATION_CREDENTIALS"),
                           ({"CLAUDE_CODE_USE_FOUNDRY": "1", "ANTHROPIC_FOUNDRY_API_KEY": "f"}, "ANTHROPIC_FOUNDRY_API_KEY"),
                           ({"ANTHROPIC_BASE_URL": "https://gateway.example"}, "ANTHROPIC_AUTH_TOKEN")):
            self.assertIn(key, run.worker_env(self.ws, "claude", {**env, **route}))
        gemini = dict(GEMINI_DAEMON_DIR=str(self.root), GEMINI_MODEL="example")
        self.assertEqual(run.worker_env(self.ws, "agy", dict(gemini, GEMINI_API_KEY="paid")), gemini)
        (self.root / ".claude.json").write_text(json.dumps({"primaryApiKey": "paid"}))
        claude = dict(CLAUDE_CONFIG_DIR=str(self.root), ANTHROPIC_API_KEY="paid")
        self.assertEqual(run.worker_env(self.ws, "claude", claude), claude)
        (self.root / ".credentials.json").write_text("{}")
        self.assertNotIn("ANTHROPIC_API_KEY", run.worker_env(self.ws, "claude", claude))

    def test_failed_check_identifies_only_the_missing_setting(self):
        self.write("check.py", "import os, sys\nprint('Missing GH_TOKEN')\nsys.exit('GH_TOKEN' not in os.environ)\n")
        self.commit()
        self.plan(writes("good"))
        with patch.dict(os.environ, GH_TOKEN="test-token", AWS_SECRET_ACCESS_KEY="private"):
            text = self.start("--no-fix", code=1)
        self.assertIn("checks allow GH_TOKEN", text)
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", text)
        self.assertNotIn("test-token", text)

    def test_accept_and_dry_run(self):
        self.plan(writes("good"))
        self.assertIn("could start", self.start("--dry-run"))
        self.assertFalse(self.log.exists() or self.calls() or (self.ws / ".orchestration/runs").exists())
        self.assertIn("STATUS: accepted", self.start("--accept"))
        self.assertEqual(self.units()["u1"]["result"], "accepted")

    def test_a_plain_brief_gets_the_report_lines(self):
        self.write("brief.md", "Write good into src/out.txt.\n")
        self.commit()
        self.plan(writes("good"))
        self.assertIn("could start", self.start("--dry-run"))
        self.start()
        for field in ("STATUS:", "RESULT:", "EVIDENCE:", "NOT DONE:"):
            self.assertIn(field, self.calls()[0]["text"])

    def test_check_that_passes_before_the_work_is_named(self):
        self.plan(writes("good"))
        text = self.start("--check", ALWAYS)
        self.assertEqual(text.count("Passed before the work"), 1)
        self.assertIn("CHECKS: 2 of 2 passed", text)

    def test_bugfix_needs_a_failing_baseline(self):
        self.write("brief.md", "Hatayı düzelt. " + BRIEF)
        self.plan(writes("still wrong"))
        text = self.cli(*self.arguments("--accept", check=ALWAYS), code=2)
        self.assertIn("PROOF: kept", text)
        self.assertIn("bug fix", text)
        self.assertNotIn("result", self.units()["u1"])
        with redirect_stdout(io.StringIO()):
            self.assertEqual(unit.main(["--workspace", str(self.ws), "finish", "--unit", "u1",
                                        "--result", "accepted"]), 0)

    def test_fixed_baseline_survives_handover(self):
        self.plan(writes("half", error=QUOTA), writes("good"))
        self.assertIn("PROOF: fixed", self.start("--accept", "--check", ALWAYS))
        self.assertEqual(self.job()["before"], [1, 0])
        data = run.receipt.read_receipt(run.receipt.receipt_path(self.ws, "u1-2"), "u1-2")
        self.assertEqual(data["before"], [1, 0])

    def test_kept_work_can_be_accepted(self):
        self.write("brief.md", "Refactor the prefix and debug view. " + BRIEF)
        self.plan(writes("good"))
        text = self.cli(*self.arguments("--accept", check=ALWAYS))
        self.assertIn("PROOF: kept", text)
        self.assertIn("STATUS: accepted", text)

    def test_bugfix_words_in_unit_names(self):
        for name in ("fix_login", "login-fix", "bug_1", "hotfix2-fix", "giriş_hatası"):
            self.assertTrue(run.BUGFIX.search(name), name)
        for name in ("prefix_list", "fixture", "debugger", "hatay_page2"):
            self.assertFalse(run.BUGFIX.search(name), name)

    def test_explicit_bugfix_overrides_the_brief(self):
        self.plan(writes("good"))
        self.assertIn("PROOF: kept", self.cli(*self.arguments("--bugfix", "--accept", check=ALWAYS), code=2))

    def test_explicit_non_bugfix_overrides_the_brief(self):
        self.write("brief.md", "Document the regression. " + BRIEF)
        self.plan(writes("good"))
        self.assertIn("STATUS: accepted", self.cli(*self.arguments("--no-bugfix", "--accept", check=ALWAYS)))

    def test_missing_program_before_work_is_no_proof(self):
        self.plan(dict(write={"src/test-check": "#!/bin/sh\nexit 0\n"}, mode=0o755))
        text = self.cli(*self.arguments("--bugfix", "--accept", check="./src/test-check"), code=2)
        self.assertNotIn("PROOF: fixed", text)
        self.assertEqual(self.job()["before"], [127])

    def test_accepted_resume_names_later_edits(self):
        self.plan(writes("good"))
        self.start("--accept")
        self.write("src/out.txt", "other")
        text = self.cli("resume", "--unit", "u1")
        self.assertIn("STATUS: accepted", text)
        self.assertIn("CHANGED SINCE ACCEPTANCE: src/out.txt", text)

    def test_a_worker_that_changes_nothing_is_not_proven(self):
        self.plan({})
        self.assertIn("changed no files", self.cli(*self.arguments(check=ALWAYS), code=2))

    def test_files_outside_the_owned_paths_need_a_person(self):
        self.plan(dict(write={"src/out.txt": "good", "elsewhere": "x"}))
        self.assertIn("OUTSIDE OWNED PATHS: elsewhere", self.start(code=2))

    def reserve_other(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(unit.main(["--workspace", str(self.ws), "start", "--unit", "b", "--role", "coding",
                                        "--unit-size", "s", "--owns", "other"]), 0)
        self.plan(dict(write={"src/out.txt": "good", "other/b.txt": "changed"}))

    def test_reserved_owner_cannot_explain_an_outside_edit(self):
        self.reserve_other()
        text = self.start(code=2)
        self.assertIn("FILES OF OTHER UNITS: other/b.txt (b)", text)
        self.assertIn("OUTSIDE OWNED PATHS: other/b.txt", text)
        self.assertEqual(run.Run(self.ws, "u1").checked()["verdict"], "needs-review")

    def test_accepting_the_owner_settles_an_outside_edit(self):
        self.reserve_other()
        self.start("--accept", code=2)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(unit.main(["--workspace", str(self.ws), "finish", "--unit", "b", "--result", "accepted",
                                        "--check", ALWAYS]), 0)
            self.assertEqual(unit.main(["--workspace", str(self.ws), "finish", "--unit", "u1", "--result", "accepted",
                                        "--check", ALWAYS]), 0)

    def test_finished_worker_cannot_explain_an_outside_edit(self):
        self.reserve_other()
        unit.record_launch(self.ws, "b")
        unit.append_event(self.log, "b", "finished")
        (self.ws / "other").mkdir()
        self.write("other/b.txt", "old")
        self.assertIn("OUTSIDE OWNED PATHS: other/b.txt", self.start("--accept", code=2))

    def test_concurrent_owner_prevents_auto_accept(self):
        self.reserve_other()
        unit.record_launch(self.ws, "b")
        text = self.start("--accept", code=2)
        self.assertIn("FILES OF OTHER UNITS: other/b.txt (b)", text)
        self.assertNotIn("OUTSIDE OWNED PATHS", text)
        self.assertNotIn("result", self.units()["u1"])

    def test_unchanged_sibling_is_reported_without_blocking(self):
        self.reserve_other()
        (self.ws / "other").mkdir()
        self.write("other/b.txt", "previous")
        self.plan(writes("good"))
        text = self.start("--accept")
        self.assertIn("FILES OF OTHER UNITS: other/b.txt (b)", text)
        self.assertIn("STATUS: accepted", text)

    def test_files_changed_after_the_checks_are_not_proven(self):
        self.plan(writes("good"))
        self.start()
        self.write("src/out.txt", "other")
        self.assertIn("changed after the checks", self.cli("resume", "--unit", "u1", code=2))

    def test_a_file_added_after_the_checks_is_not_proven(self):
        self.plan(writes("good"), {"say": PASS})
        self.start("--candidate", CODEX)
        self.write("src/extra.txt", "never checked")
        self.assertIn("changed after the checks", self.cli("resume", "--unit", "u1", code=2))
        # A review by hand repeats the checks first and asks nobody if they fail.
        self.write("src/out.txt", "broken")
        self.assertIn("A check failed", self.cli("review", "--unit", "u1", code=1))
        self.assertEqual(len(self.calls()), 1)

    def test_a_check_that_changes_the_files_proves_nothing(self):
        self.write("check.py", (self.ws / "check.py").read_text().replace(
            "sys.exit(", "path.parent.mkdir(exist_ok=True)\nif text == 'good':\n    path.write_text('broken')\nsys.exit("))
        self.commit()
        for unit_id, extra in (("u1", ["--copy"]), ("u2", [])):
            with self.subTest(extra=extra):
                self.plan(writes("good"), writes("good"))
                arguments = self.arguments("--no-fix", *extra)
                arguments[2] = unit_id
                if unit_id == "u2":
                    unit.append_event(self.log, "u1", "result", result="cancelled")
                self.assertIn("STATUS: failed", self.cli(*arguments, code=1))

    def test_the_file_mode_belongs_to_the_proof(self):
        self.write("check.py", (self.ws / "check.py").read_text().replace("sys.exit(", (
            "if path.exists() and not pathlib.Path('.orchestration/keep').exists():\n"
            "    path.chmod(path.stat().st_mode ^ 0o111)\nsys.exit(")))
        self.commit()
        for unit_id, extra in (("u1", ["--copy"]), ("u2", [])):
            with self.subTest(extra=extra):
                self.plan(*[writes("good", mode=0o755)] * 2)
                arguments = self.arguments("--no-fix", *extra)
                arguments[2] = unit_id
                self.assertIn("changed again during the checks", self.cli(*arguments, code=1))
            unit.append_event(self.log, unit_id, "result", result="cancelled")
        proof = json.loads((self.ws / ".orchestration/receipts/u2.json").read_text())
        self.assertEqual((proof["verdict"], proof["unstable_files"]), ("failed", ["src/out.txt"]))
        self.write(".orchestration/keep", "")
        (self.ws / "src/out.txt").unlink()
        (self.root / "calls.jsonl").unlink()
        arguments[2] = "u3"
        self.assertIn("STATUS: proven", self.cli(*arguments))
        (self.ws / "src/out.txt").chmod(0o644)
        self.assertIn("changed after the checks", self.cli("resume", "--unit", "u3", code=2))

    def test_a_changed_mode_of_a_draft_outside_the_owned_paths_is_missed(self):
        self.write("notes.txt", "my draft")
        self.plan(dict(write={"src/out.txt": "good", "notes.txt": "my draft"}, mode=0o755))
        self.assertIn("REASON: Uncommitted files outside", self.start(code=2))

    def test_a_draft_outside_the_owned_paths_is_saved_and_missed(self):
        self.write("notes.txt", "my draft")
        self.plan(dict(writes("good"), delete=["notes.txt"]))
        text = self.start("--accept", code=2)
        self.assertNotIn("result", self.units()["u1"])
        self.assertIn("REASON: Uncommitted files outside", text)
        self.assertIn("CHANGED OUTSIDE: 1 uncommitted", text)
        command = next(line for line in text.splitlines() if "git restore" in line).split("with ")[1]
        subprocess.run(shlex.split(command), cwd=self.ws, check=True)
        self.assertEqual((self.ws / "notes.txt").read_text(), "my draft")
        self.assertNotIn("CHANGED OUTSIDE", self.cli("resume", "--unit", "u1", code=2))

    def test_credentials_of_a_check_stay_out_of_prompts_and_output(self):
        self.write("check.py", (self.ws / "check.py").read_text().replace(
            "print('Error", "print('x' * 5000)\nprint('Error in', sys.argv)\nprint('Error"))
        self.commit()
        check = CHECK + (" --token hidden-value-1 --api-key=hidden-value-2 --private-key=hidden-value-3"
                         " --PRIVATE_KEY hidden-value-4 PRIVATE-KEY=hidden-value-5 PRIVATE_KEY=hidden-value-6")
        self.plan(writes("bad"), writes("good"))
        text = self.cli(*self.arguments(check=check))
        self.assertNotIn("hidden-value", text)
        self.assertIn("Put it back", text)
        self.assertNotIn("hidden-value", self.cli(*self.arguments("--dry-run", check=check)))
        for call in self.calls():
            self.assertNotIn("hidden-value", call["text"])
        folder = self.ws / ".orchestration/runs/u1"
        for path in (folder / "result.txt", folder / "steps.log", run.receipt.receipt_path(self.ws, "u1")):
            with self.subTest(path=path.name):
                self.assertNotIn("hidden-value", path.read_text())
        self.assertIn("--token '[REDACTED]'", self.calls()[1]["text"])
        # The receipt holds the same hidden command, so the printed one still accepts the unit.
        command = next(line for line in text.splitlines() if "finish --unit" in line).split("NEXT: ")[1]
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(unit.main(["--workspace", str(self.ws), *shlex.split(command)[4:]]), 0)
        self.assertNotIn("receipt", out.getvalue())

    def test_a_credential_printed_by_itself_stays_local(self):
        for word, values in {"--api-key=hide-1": {"hide-1"}, "--api-key=hide-1,hide-2": {"hide-1", "hide-2"},
                             "API_KEY=hide-1": {"hide-1"}, "X-Token: Bearer hide-1": {"hide-1"},
                             "Authorization: Bearer hide-1": {"hide-1"}, '{"password": "hide-1"}': {"hide-1"},
                             "db://hide-1:hide-2@host": {"hide-1", "hide-2"}, "sk-hide-1234": {"sk-hide-1234"},
                             "TOKEN=hide-1 python3 check.py": {"hide-1"}}.items():
            with self.subTest(word=word):
                check = shlex.join(["python3", "check.py", word, *values])
                self.assertLessEqual(values, set(run.credentials(check)))
                self.assertNotIn("hide-", run.shown(check))
                self.assertIn("python3 check.py", run.shown(check))
        self.write("check.py", (self.ws / "check.py").read_text().replace("print('Error", (
            "value = sys.argv[1].split('=')[1]\nif path.exists():\n    pathlib.Path('src/log.txt').write_text(value)\n"
            "print(value * 300)\nprint('Error', value)\nprint(value)\nprint('Error")))
        self.commit()
        check = CHECK + " --api-key=hide-value-1,hide-value-2"
        self.plan(writes("bad"), writes("bad"), {"say": PASS})
        text = self.cli(*self.arguments("--high-stakes", check=check), code=1)
        self.write("src/out.txt", "good")
        text += self.cli("review", "--unit", "u1")
        self.assertEqual(len(self.calls()), 3)
        folder = self.ws / ".orchestration/runs/u1"
        seen = {path.name: path.read_text() for path in folder.iterdir() if path.name != "job.json"}
        self.assertIn("src/log.txt", seen["patch.diff"])
        for name, content in {**seen, "screen": text, **{str(n): c["text"] for n, c in enumerate(self.calls())}}.items():
            with self.subTest(name=name):
                self.assertNotRegex(content, "hide-value|e-value|ide-v")

    def test_a_common_credential_does_not_change_the_task_or_finish_command(self):
        brief = "Add a test in tests/test_out.py.\n\n" + BRIEF
        self.write("brief.md", brief)
        (self.ws / "tests").mkdir()
        self.commit()
        check = "env DB_PASSWORD=test " + CHECK + " --test-mode"
        self.plan({"write": {"src/out.txt": "good", "tests/test_out.py": "added"}}, {"say": PASS})
        arguments = self.arguments("--high-stakes", "--candidate", CODEX, check=check)
        arguments[2] = "fix-tests"
        arguments.insert(arguments.index("src") + 1, "tests")
        self.cli(*arguments)
        self.assertIn("Change only these paths: src, tests", self.calls()[0]["text"])
        self.assertIn(brief.rstrip(), self.calls()[0]["text"])
        self.assertIn("--test-mode", self.calls()[0]["text"])
        self.assertNotIn("DB_PASSWORD=test", self.calls()[0]["text"])
        text = self.cli("review", "--unit", "fix-tests")
        self.assertIn(brief.rstrip(), self.calls()[1]["text"])
        self.assertIn("+++ b/tests/test_out.py", self.calls()[1]["text"])
        self.assertIn("LOG: .orchestration/runs/fix-tests/", text)
        self.assertIn("(codex, fix-tests)", text)
        folder = self.ws / ".orchestration/runs/fix-tests"
        self.assertIn("Reservation: fix-tests", (folder / "steps.log").read_text())
        self.assertIn("LOG: .orchestration/runs/fix-tests/", (folder / "result.txt").read_text())
        command = next(line for line in text.splitlines() if "finish --unit" in line).split("NEXT: ")[1]
        self.assertIn("--unit fix-tests", command)
        self.assertIn("--test-mode", command)
        self.assertNotIn("DB_PASSWORD=test", command)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(unit.main(["--workspace", str(self.ws), *shlex.split(command)[4:]]), 0)

    # Correction

    def test_long_failure_runs_only_once(self):
        self.write("check.py", "from pathlib import Path\nwith Path('.orchestration/count').open('a') as f:\n"
                               "    f.write('x')\nprint('Error: first cause')\nprint('x' * 220000)\n"
                               + (self.ws / "check.py").read_text())
        self.plan(writes("bad"), writes("good"))
        self.start()
        self.assertEqual((self.ws / ".orchestration/count").read_text(), "xxx")
        self.assertIn("Error: first cause", self.calls()[1]["text"])

    def test_one_correction_in_the_same_session(self):
        self.write("check.py", (self.ws / "check.py").read_text().replace(
            "print('Error", "print('ValueError: early cause')\nprint('x' * 5000)\nprint('Error"))
        self.commit()
        self.plan(writes("bad"), writes("good"))
        text = self.start("--candidate", CODEX)
        self.assertIn("passed after one correction", text)
        first, second = self.calls()
        self.assertEqual(second["argv"][:2], ["exec", "resume"])
        self.assertIn("session-0", second["argv"])
        self.assertNotIn("Write good into", second["text"])
        self.assertIn(CHECK, second["text"])
        self.assertIn("ValueError: early cause", second["text"])
        self.assertIn("found bad", second["text"])
        self.assertIn("src/out.txt", second["text"])
        self.assertLess(len(second["text"].encode()), 3 * 1024 + 700)

    def test_two_failures_end_without_a_third_round(self):
        self.plan(writes("bad"), writes("worse"), writes("good"))
        text = self.start(code=1)
        self.assertIn("STATUS: failed", text)
        self.assertIn("CHECK FAILED", text)
        self.assertIn("--result rejected --reject-type impl", text)
        self.assertEqual(len(self.calls()), 2)
        self.assertNotIn("result", self.units()["u1"])

    def test_no_fix_stops_after_the_first_failure(self):
        self.plan(writes("bad"), writes("good"))
        self.start("--no-fix", code=1)
        self.assertEqual(len(self.calls()), 1)

    # Quota and other failures

    def test_quota_before_writing_takes_another_lane(self):
        self.plan({"error": QUOTA}, writes("good"))
        text = self.start()
        first, second = self.calls()
        self.assertNotEqual(first["client"], second["client"])
        self.assertIn("stopped: Usage quota is exhausted", text)
        units = self.units()
        self.assertEqual((units["u1"]["result"], units["u1-2"]["target"]), ("cancelled", "u1"))
        self.assertNotEqual(units["u1"]["lane"]["model"], units["u1-2"]["lane"]["model"])
        self.assertEqual(second["text"], first["text"])

    def test_quota_after_writing_hands_the_files_over(self):
        self.write("src/mine.txt", "mine")
        self.commit()
        self.plan(dict(write={"src/out.txt": "half", "src/a.txt": "new\n"}, say="Half is done", error=QUOTA),
                  writes("good"))
        text = self.start("--candidate", CODEX, "--or-other")
        self.assertIn("u1-2", text)
        second = self.calls()[1]["text"]
        self.assertIn(BRIEF.rstrip(), second)
        self.assertIn("Do not start again", second)
        self.assertIn("Half is done", second)
        self.assertIn("+half", second)
        self.assertIn("-old", second)
        self.assertNotIn("mine", second)
        units = self.units()
        self.assertEqual((units["u1"]["result"], units["u1"]["reject_type"]), ("rejected", "env"))
        self.assertNotIn("result", units["u1-2"])
        pending = json.loads((self.ws / ".orchestration/provider-state.json").read_text())["_pending"]
        self.assertIn("u1-2", pending)
        # Undo goes back to before the first attempt and refuses later edits by someone else.
        self.write("src/out.txt", "edited later")
        self.assertIn("Conflict", self.cli("undo", "--unit", "u1", code=1))
        self.write("src/out.txt", "good")
        self.cli("undo", "--unit", "u1")
        self.assertFalse((self.ws / "src/out.txt").exists())
        self.assertEqual((self.ws / "src/a.txt").read_text(), "old\n")
        self.assertEqual((self.ws / "src/mine.txt").read_text(), "mine")

    def test_handover_keeps_both_author_families(self):
        self.plan(writes("half", error=QUOTA), writes("good"))
        self.start("--candidate", CLAUDE, "--or-other", "--high-stakes")
        unit.record_review(self.ws, "u1-2", by=CLAUDE, scope="pass", quality="pass")
        self.assertEqual(run.Run(self.ws, "u1").review_state(), "same-family")

    def test_quality_statistics_name_only_the_model_that_finished(self):
        self.plan(dict(writes("half"), error=QUOTA), writes("good"))
        self.start("--accept")
        rows = unit.outcomes.load_outcomes(self.ws)
        self.assertEqual([(row["unit"], row["result"]) for row in rows], [("u1-2", "pass")])
        self.assertEqual(rows[0]["model"], self.units()["u1-2"]["lane"]["model"])

    def test_restricted_data_holds_for_the_second_lane(self):
        profile = self.ws / ".orchestration/project-profile.md"
        model, effort = CODEX.split(":")
        lane = authorized_lane(model, effort, "codex", roles=["coding"], restricted_data=True)
        other = authorized_lane(*CLAUDE.split(":"), "claude", roles=["coding"])
        profile.write_text(profile_text(lane, other), encoding="utf-8")
        self.plan(dict(writes("half"), error=QUOTA), writes("good"))
        self.start("--restricted-data", code=3)
        self.assertEqual([call["client"] for call in self.calls()], ["codex"])
        self.assertNotIn("result", self.units()["u1"])

    def test_a_large_difference_is_sent_as_a_list(self):
        self.plan(dict(writes("half\n" * 5000), error=QUOTA), writes("good"))
        self.start()
        self.assertNotIn("+half", self.calls()[1]["text"])
        self.assertIn("A src/out.txt", self.calls()[1]["text"])

    def test_at_most_two_handovers(self):
        self.lanes(CODEX, CLAUDE, GEMINI)
        self.plan(*[dict(writes("half"), error=QUOTA)] * 4)
        text = self.start(code=2)
        self.assertIn("3 attempts were used", text)
        self.assertIn("--reject-type env", text)
        self.assertEqual({call["client"] for call in self.calls()}, {"claude", "codex", "agy"})
        self.assertEqual(self.job()["attempts"], ["u1", "u1-2", "u1-3"])

    def test_no_handover_leaves_the_files_to_a_person(self):
        self.plan(dict(writes("half"), error=QUOTA), writes("good"))
        self.assertIn("--no-handover", self.start("--no-handover", code=2))
        self.assertEqual(len(self.calls()), 1)

    def test_a_used_name_is_skipped(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(unit.main(["--workspace", str(self.ws), "start", "--unit", "u1-2", "--role", "coding",
                                        "--unit-size", "xs", "--owns", "docs"]), 0)
        self.plan({"error": QUOTA}, writes("good"))
        self.start()
        self.assertEqual(self.job()["attempts"], ["u1", "u1-3"])

    def test_chosen_candidate_is_not_replaced(self):
        self.lanes(CODEX, CLAUDE, codex={"five_hour_pct": 99})
        self.plan(writes("good"))
        self.assertIn("--or-other", self.start("--candidate", CODEX, code=3))
        self.assertFalse(self.calls() or self.log.exists())
        self.assertIn("Another lane was allowed", self.start("--candidate", CODEX, "--or-other"))
        self.assertEqual(self.calls()[0]["client"], "claude")

    def test_chosen_candidate_whose_quota_ends(self):
        self.plan(dict(writes("half"), error=QUOTA), writes("good"))
        self.assertIn("--or-other", self.start("--candidate", CODEX, code=2))
        self.assertNotIn("result", self.units()["u1"])
        self.assertIn("FOUND: The worker had stopped. Usage quota",
                      self.cli("resume", "--unit", "u1", "--or-other"))

    def test_network_failure_waits_and_repeats(self):
        network = {"error": {"message": "Connection reset by peer"}}
        self.plan(network, network, writes("good"))
        self.start("--candidate", CODEX)
        self.assertEqual(self.pauses, [10, 20])
        self.assertEqual(list(self.units()), ["u1"])

    def test_missing_client_takes_another_lane(self):
        (self.bin / "codex").write_text("#!/does/not/exist\n")
        self.plan(writes("good"))
        text = self.start("--candidate", CODEX, "--or-other")
        self.assertIn("cannot start now. It already failed here.", text)
        self.assertEqual([call["client"] for call in self.calls()], ["claude"])

    def test_refusal_names_the_cause_and_no_approval(self):
        (self.bin / "codex").write_text("#!/does/not/exist\n")
        self.plan(writes("good"))
        text = self.start("--candidate", CODEX, "--or-other", "--difficulty", "easy")
        self.assertIn("cannot start now. It already failed here. Another", text)

    def test_resting_lane_is_named_as_the_cause(self):
        self.lanes(CODEX)
        self.write(run.runners.REST_FILE, json.dumps({"codex": {"failures": 2, "until": time.time() + 600}}))
        self.assertIn("No lane can start now. It failed repeatedly and rests", self.start(code=3))
        self.assertEqual(self.calls(), [])

    def test_shell_syntax_in_a_check_is_refused_before_the_work(self):
        text = self.cli(*self.arguments(check="true && false"), code=2)
        self.assertIn("Repeat --check for each command", text)
        self.assertEqual(self.calls(), [])

    def test_denied_permission_asks_a_person(self):
        self.plan({"error": {"status": 403}})
        self.assertIn("denied", self.start(code=2))

    def test_finished_work_is_checked_after_a_denied_tool(self):
        self.plan(writes("good", denials=[{"tool_name": "Grep"}]))
        text = self.start()
        self.assertIn("STATUS: proven", text)
        self.assertIn("not allowed", text)

    def test_a_denied_tool_without_any_work_asks_a_person(self):
        self.plan({"denials": [{"tool_name": "Write"}]})
        self.assertIn("denied", self.start(code=2))

    def test_a_denied_handoff_must_change_owned_files_in_its_own_turn(self):
        self.plan(writes("half", error=QUOTA), {"denials": [{"tool_name": "Write"}], "say": "STATUS: done"})
        check = shlex.join([sys.executable, "-c", "from pathlib import Path; assert Path('src/out.txt').is_file()"])
        text = self.cli(*self.arguments("--candidate", CODEX, "--or-other", "--accept", check=check), code=2)
        self.assertIn("CHECKS: not run after the work", text)
        self.assertNotIn("result", self.units()["u1-2"])

    def test_a_denied_worker_that_reports_blocked_asks_a_person_even_after_writing(self):
        self.plan(writes("good", denials=[{"tool_name": "Write"}], say="STATUS: blocked\nRESULT: Waiting."))
        text = self.start("--accept", "--candidate", CLAUDE, code=2)
        self.assertIn("CHECKS: not run after the work", text)
        self.assertNotIn("result", self.units()["u1"])

    def test_a_worker_that_reports_blocked_asks_a_person_without_a_denial(self):
        self.plan(writes("good", say="STATUS: blocked\nRESULT: Waiting."))
        self.assertIn("STATUS: a person has to decide", self.start("--accept", "--candidate", CODEX, code=2))
        self.assertNotIn("result", self.units()["u1"])

    def test_a_worker_that_reports_blocked_in_markdown_is_not_accepted(self):
        self.plan(writes("good", say="**STATUS:** blocked\nRESULT: Waiting."))
        self.assertIn("STATUS: a person has to decide", self.start("--accept", "--candidate", CODEX, code=2))
        self.assertNotIn("result", self.units()["u1"])
        for line in ("**STATUS: blocked**", "STATUS: **blocked**", "- STATUS: blocked", "## STATUS: blocked"):
            with self.subTest(line=line):
                self.assertIsNotNone(run.BLOCKED.search(line))

    def test_resume_keeps_login_and_work_failures(self):
        self.plan({"error": {"code": "authentication_error"}}, writes("good"))
        self.start("--candidate", CODEX, code=3)
        self.cli("resume", "--unit", "u1", "--or-other")
        self.assertEqual([call["client"] for call in self.calls()], ["codex", "claude"])

    def test_resume_remembers_the_failed_lane(self):
        self.plan({"error": {"code": "context_length_exceeded"}}, writes("good"))
        self.start("--candidate", CODEX, code=3)
        self.cli("resume", "--unit", "u1", "--or-other")
        self.assertEqual([call["client"] for call in self.calls()], ["codex", "claude"])

    def test_resume_can_retry_quota(self):
        self.plan({"error": QUOTA}, writes("good"))
        self.start("--candidate", CODEX, code=3)
        self.assertIn("PROOF: fixed", self.cli("resume", "--unit", "u1"))
        self.assertEqual([call["client"] for call in self.calls()], ["codex", "codex"])

    def test_resume_checks_have_a_deadline(self):
        job = run.Run(self.ws, "u1")
        job.job = dict(checks=[ALWAYS], check_timeout=1)
        with patch.object(run, "running", side_effect=[True, True, False]), \
                patch.object(run.time, "monotonic", side_effect=[0, 1000]), patch.object(run.time, "sleep"), \
                self.assertRaises(run.Stop) as stopped:
            job.run_checks("checks", fresh=False)
        self.assertEqual(stopped.exception.code, 2)

    def test_zombie_does_not_hold_up_recovery(self):
        log = self.ws / "worker.log"
        log.with_suffix(".pid").write_text("42")
        read = Path.read_text
        with patch.object(sys, "platform", "linux"), patch.object(codex_pool, "is_pid_alive", return_value=True), \
                patch.object(os, "getpgid", return_value=42), \
                patch.object(Path, "read_text", lambda p: "42 (worker) Z 1 42" if p.name == "stat" else read(p)):
            self.assertFalse(run.running(log))

    def test_unknown_failure_stops_until_resumed(self):
        self.plan({"error": {"message": "Strange"}}, writes("good"))
        self.assertIn("STATUS: failed", self.start(code=1))
        self.assertIn("STATUS: proven", self.cli("resume", "--unit", "u1"))

    def test_time_limit_after_writing_hands_over(self):
        self.plan(writes("half", sleep=30), writes("good"))
        self.assertIn("Worker reached its time limit", self.start("--timeout", "0.08"))

    def test_waits_once_for_a_window_that_resets_soon(self):
        soon = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        self.lanes(CODEX, codex={"five_hour_pct": 96, "five_hour_resets_at": soon})
        self.plan(writes("good"))
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as terminal:
            code = run.main(["--workspace", str(self.ws), *self.arguments()])
        self.assertEqual(code, 3)
        self.assertEqual(len(self.pauses), 1)
        self.assertGreater(self.pauses[0], 200)
        self.assertIn("seconds. Waiting.", terminal.getvalue())

    def test_brief_errors_stop_before_the_reservation(self):
        self.write("brief.md", BRIEF.replace("Target: none", "Target:\n\nTarget: two"))
        self.assertIn("lint failed", self.start(code=2))
        self.assertFalse(self.units())
        self.write("brief.md", BRIEF)
        self.plan(writes("good"))
        self.start()

    # Two processes and a process that died

    def spawn(self, *args):
        command = [self.python, "-I", "-B", str(SCRIPTS_DIR / "run.py"), "--workspace", str(self.ws), *args]
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def test_two_processes_start_one_worker(self):
        self.lanes(CODEX)
        self.plan(writes("good", sleep=1), writes("good"))
        both = [self.spawn(*self.arguments()) for _ in range(2)]
        answers = [process.communicate(timeout=60)[0] for process in both]
        self.assertEqual(sorted(process.returncode for process in both), [0, 2], answers)
        self.assertEqual(len(self.calls()), 1)

    def kill_during(self, first):
        """Kill the runner while its worker is busy."""
        self.lanes(CODEX)
        self.plan(first, writes("good"))
        process = self.spawn(*self.arguments())
        deadline = time.monotonic() + 30
        log = self.ws / ".orchestration/runs/u1/u1-1.log"
        while not (log.exists() and "agent_message" in log.read_text()):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        process.send_signal(signal.SIGKILL)
        process.wait()
        self.assertEqual(self.units()["u1"]["run"]["state"], "working")

    def test_resume_waits_for_a_live_worker_and_goes_on_with_its_files(self):
        self.kill_during(writes("half", say="Half", sleep=3))
        self.assertIn("already started", self.start(code=2))
        text = self.cli("resume", "--unit", "u1")
        self.assertIn("FOUND: The worker was still running without its runner. It has ended now.", text)
        self.assertIn("written files", text)
        self.assertEqual(list(self.units()), ["u1"])
        second = self.calls()[1]
        self.assertIn("session-0", second["argv"])
        self.assertIn("Do not start again", second["text"])

    def test_resume_after_a_worker_that_did_nothing(self):
        self.kill_during({"sleep": 1})
        self.assertIn("without writing a file", self.cli("resume", "--unit", "u1"))
        self.assertEqual(self.units()["u1"]["result"], "cancelled")

    def kill_during_checks(self):
        """Kill the runner while its check after the work is busy."""
        started = self.root / "started"
        self.write("check.py", (self.ws / "check.py").read_text().replace("sys.exit(", (
            "import os, time\nif path.exists():\n"
            f"    with open({str(started)!r}, 'a') as stream:\n        stream.write('x')\n    time.sleep(2)\nsys.exit(")))
        self.commit()
        self.plan(writes("good"))
        process = self.spawn(*self.arguments())
        deadline = time.monotonic() + 30
        while not started.exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        process.send_signal(signal.SIGKILL)
        process.wait()
        return started

    def test_resume_waits_for_checks_that_still_run(self):
        started = self.kill_during_checks()
        text = self.cli("resume", "--unit", "u1")
        self.assertIn("FOUND: The checks had started", text)
        self.assertIn("STATUS: proven", text)
        self.assertEqual(started.read_text(), "x")
        self.assertEqual(len(self.calls()), 1)

    def test_resume_asks_before_it_repeats_interrupted_checks(self):
        started = self.kill_during_checks()
        os.kill(int((self.ws / ".orchestration/runs/u1/checks.pid").read_text()), signal.SIGKILL)
        self.assertIn("result is unknown", self.cli("resume", "--unit", "u1", code=2))
        self.assertEqual(started.read_text(), "x")
        self.assertIn("STATUS: proven", self.cli("resume", "--unit", "u1"))

    def interrupt(self, name, change, *args):
        with patch.object(run.Run, name, change), self.assertRaises(KeyboardInterrupt):
            self.cli(*args)

    def test_resume_checks_a_worker_that_had_finished(self):
        def stop(*args, **kwargs):
            raise KeyboardInterrupt

        self.plan(writes("good"))
        self.interrupt("check", stop, *self.arguments())
        self.assertIn("had finished. Its work was not checked yet", self.cli("resume", "--unit", "u1"))
        self.assertIn("STATUS: proven", self.cli("resume", "--unit", "u1"))
        self.assertEqual(len(self.calls()), 1)

    def test_resume_reads_the_end_from_the_log(self):
        step = run.Run.step

        def stop(self, item, **fields):
            if fields.get("state") == "worked":
                raise KeyboardInterrupt
            step(self, item, **fields)

        self.plan(writes("good"))
        self.interrupt("step", stop, *self.arguments())
        self.assertIn("The worker had finished", self.cli("resume", "--unit", "u1"))
        self.assertEqual(len(self.calls()), 1)

    def test_resume_asks_a_person_after_a_denial_or_blocked_report(self):
        step = run.Run.step

        def stop(self, item, **fields):
            if fields.get("state") == "worked":
                raise KeyboardInterrupt
            step(self, item, **fields)

        self.plan(writes("good", denials=[{"tool_name": "Write"}], say="- STATUS: **blocked**"))
        self.interrupt("step", stop, *self.arguments("--accept", "--candidate", CLAUDE))
        text = self.cli("resume", "--unit", "u1", code=2)
        self.assertIn("CHECKS: not run after the work", text)
        self.assertIn("The worker reported that it was blocked.", text)
        self.assertNotIn("result", self.units()["u1"])

    def test_resume_before_a_launch_and_between_two_lanes(self):
        def stop(*args, **kwargs):
            raise KeyboardInterrupt

        self.plan({"error": QUOTA}, writes("good"))
        self.interrupt("turn", stop, *self.arguments())
        self.interrupt("reserve", stop, "resume", "--unit", "u1")
        self.assertEqual(self.units()["u1"]["result"], "cancelled")
        self.assertIn("The next attempt had not started", self.cli("resume", "--unit", "u1"))
        self.assertEqual(len(self.calls()), 2)

    # Review

    def review_start(self, *steps, extra=(), code=0):
        self.plan(writes("good"), *steps)
        return self.start("--high-stakes", "--review", "--candidate", CODEX, *extra, code=code)

    def test_recommended_review_uses_a_reviewer_when_available(self):
        self.plan(writes("good"), {"say": PASS})
        text = self.start("--candidate", CODEX, "--review", "--accept")
        self.assertEqual(self.units()["u1"]["lane"]["verification"], "one step higher")
        self.assertIn("REVIEW: passed by " + CLAUDE, text)

    def test_recommended_review_can_run_with_one_family(self):
        self.lanes(CODEX)
        self.plan(dict(write={"src/out.txt": "good", "src/package.json": "{}"}))
        text = self.start("--review", "--accept")
        self.assertIn("REVIEW: recommended", text)
        self.assertIn("No independent review", text)
        self.assertIn("STATUS: accepted", text)

    def test_review_pass_unlocks_acceptance(self):
        text = self.review_start({"say": PASS}, extra=("--accept",))
        self.assertIn("STATUS: accepted", text)
        self.assertIn("REVIEW: passed by " + CLAUDE, text)
        call = self.calls()[1]
        self.assertEqual(call["client"], "claude")
        self.assertEqual(call["argv"][call["argv"].index("--tools") + 1], "Read,Glob,Grep")
        self.assertIn("+good", call["text"])
        self.assertIn("Write good into", call["text"])
        self.assertEqual(self.units()["u1-review"]["result"], "accepted")

    def test_a_reviewer_with_a_denied_tool_counts_if_it_reached_a_verdict(self):
        denied = [{"tool_name": "Bash"}]
        self.assertIn("STATUS: accepted", self.review_start({"say": PASS, "denials": denied}, extra=("--accept",)))

    def test_a_denied_reviewer_without_a_verdict_does_not_count(self):
        text = self.review_start({"say": "I could not read it.", "denials": [{"tool_name": "Read"}]},
                                 extra=("--accept",), code=2)
        self.assertNotIn("result", self.units()["u1"])
        self.assertIn("person has to decide", text)

    def test_a_review_worker_that_reports_blocked_is_not_accepted(self):
        text = self.review_start({"say": "## STATUS: blocked\n" + PASS}, extra=("--accept",), code=2)
        self.assertIn("STATUS: a person has to decide", text)
        self.assertNotIn("result", self.units()["u1"])
        self.assertNotEqual(self.units()["u1-review"].get("result"), "accepted")

    def test_high_stakes_without_review_is_not_accepted(self):
        self.plan(writes("good"))
        text = self.start("--high-stakes")
        self.assertIn("REVIEW: required", text)
        self.assertIn("review --unit u1", text)
        self.assertNotIn("result", self.units()["u1"])

    def test_failed_review_and_a_second_one_of_the_correction_only(self):
        self.assertIn("src/out.txt:1 is wrong", self.review_start({"say": FAIL}, {"say": PASS}, {"say": PASS}, code=1))
        self.assertIn("review failed", self.cli("resume", "--unit", "u1", code=1))
        self.assertIn("Nothing changed", self.cli("review", "--unit", "u1", code=2))
        self.write("src/more.txt", "fixed")
        self.assertIn("REVIEW: passed", self.cli("review", "--unit", "u1"))
        second = self.calls()[2]["text"]
        self.assertIn("+fixed", second)
        self.assertNotIn("+good", second)
        self.assertIn("src/out.txt:1 is wrong", second)
        self.write("src/more.txt", "again")
        self.assertIn("Two reviews were done", self.cli("review", "--unit", "u1", code=2))
        self.assertEqual(len(self.calls()), 3)

    def test_unclear_review_is_no_approval_and_can_be_repeated(self):
        self.assertIn("unclear", self.review_start({"say": "Looks fine to me."}, {"say": PASS}, code=2))
        self.assertEqual(self.units()["u1"]["review"]["quality"], "fail")
        self.cli("review", "--unit", "u1")
        self.assertIn("+good", self.calls()[2]["text"])

    def test_review_answer_of_a_dead_runner_is_used(self):
        def stop(*args, **kwargs):
            raise KeyboardInterrupt

        self.plan(writes("good"), {"say": PASS})
        self.start("--high-stakes", "--candidate", CODEX)
        self.interrupt("store_review", stop, "review", "--unit", "u1")
        self.assertIn("REVIEW: passed", self.cli("review", "--unit", "u1"))
        self.assertEqual(len(self.calls()), 2)

    def test_a_failed_review_of_a_dead_runner_does_not_count(self):
        def stop(*args, **kwargs):
            launch(*args, **kwargs)
            raise KeyboardInterrupt

        self.plan(writes("good"), {"say": PASS, "exit": 1}, {"say": PASS})
        self.start("--high-stakes", "--candidate", CODEX)
        launch = run.launch
        with patch.object(run, "launch", stop), self.assertRaises(KeyboardInterrupt):
            self.cli("review", "--unit", "u1")
        self.assertIn("SCOPE: pass", (self.ws / ".orchestration/runs/u1/u1-review.log").read_text())
        self.assertIn("REVIEW: passed", self.cli("review", "--unit", "u1"))
        self.assertEqual(len(self.calls()), 3)
        self.assertEqual(self.units()["u1-review"]["result"], "cancelled")

    def test_review_needs_another_family(self):
        self.plan(writes("good"), {"say": PASS})
        self.start("--high-stakes", "--candidate", CODEX)
        self.assertIn("cannot start", self.cli("review", "--unit", "u1", "--candidate", CODEX, code=3))
        self.assertEqual(len(self.calls()), 1)

    def test_review_moves_on_when_a_reviewer_has_no_quota(self):
        self.lanes(CODEX, CLAUDE, GEMINI)
        self.assertIn("REVIEW: passed", self.review_start({"error": QUOTA}, {"say": PASS}))
        self.assertEqual(self.units()["u1-review"]["result"], "cancelled")
        self.assertEqual({call["client"] for call in self.calls()[1:]}, {"claude", "agy"})

    # Copies and logins

    def test_review_uses_unlanded_copy(self):
        self.plan(dict(write={"src/out.txt": "good", "src/login.py": "new"}))
        text = self.start("--copy", "--review")
        self.assertIn("REVIEW: required", text)
        self.assertIn("after landing", text)
        self.assertFalse((self.ws / "src/login.py").exists())

    def test_land_rechecks_an_edited_copy_before_applying_anything(self):
        self.plan(writes("good"))
        self.start("--copy")
        copy = Path(self.calls()[0]["cwd"])
        (copy / "src/out.txt").write_text("bad")
        self.assertIn("failed", self.cli("land", "--unit", "u1", code=1))
        self.assertFalse((self.ws / "src/out.txt").exists())
        self.assertTrue(copy.exists())
        (copy / "src/out.txt").write_text("good")
        self.cli("land", "--unit", "u1")
        self.assertEqual((self.ws / "src/out.txt").read_text(), "good")

    def test_copy_accept_checks_combined_project_and_removes_copy(self):
        self.write(".gitignore", ".orchestration/\ntarget/\n")
        (self.ws / "target").mkdir()
        self.plan(writes("good"))
        self.assertIn("STATUS: accepted", self.start("--copy", "--accept"))
        copy = Path(self.calls()[0]["cwd"])
        self.assertNotEqual(copy, self.ws)
        self.assertFalse(copy.exists())
        self.assertEqual(self.units()["u1"]["result"], "accepted")
        self.assertEqual((self.ws / "src/out.txt").read_text(), "good")
        self.assertTrue(run.receipt.receipt_path(self.ws, "u1").exists())

    def test_dependent_copy_uses_last_accepted_files(self):
        self.plan(dict(write={"src/a.txt": "first", "src/out.txt": "good"}), dict(write={"src/a.txt": "second"}))
        self.start("--copy", "--accept")
        self.write("helper.py", "from pathlib import Path\nassert Path('src/out.txt').read_text() == 'good'\n")
        check = shlex.join([sys.executable, "-B", "helper.py"])
        text = self.start("--unit", "u2", "--copy", "--accept", "--check", check)
        self.assertNotEqual(Path(self.calls()[1]["cwd"]), self.ws, text)
        self.assertNotIn("excludes uncommitted", text)
        job = run.Run(self.ws, "u2").job
        proof = unit.current_receipt(self.ws, self.units()["u2"])
        self.assertEqual(proof["base"], job["base"])
        self.assertEqual(run.receipt.git(self.ws, "show", job["base"] + ":src/out.txt"), b"good")
        self.assertEqual(run.receipt.git(self.ws, "show", job["base"] + ":src/a.txt"), b"first")
        self.assertEqual(set(proof["fingerprints"]), {"src/a.txt"})

    def test_only_the_changed_files_of_a_later_job_keep_an_acceptance(self):
        import work_queue
        self.plan(writes("good"), dict(write={"src/b.txt": "b"}), writes("good again"))
        self.start("--accept")
        check = shlex.join([sys.executable, "-B", "-c", "from pathlib import Path; assert Path('src/b.txt').is_file()"])
        self.start("--unit", "u2", "--accept", "--check", check)
        self.write("src/out.txt", "edited by the user")
        self.assertEqual(work_queue.unit_rows(self.ws)["u1"]["status"], "stale")
        check = shlex.join([sys.executable, "-B", "-c",
                            "from pathlib import Path; assert Path('src/out.txt').read_text() == 'good again'"])
        self.cli(*self.arguments("--unit", "u3", "--accept", check=check))
        self.assertEqual(work_queue.unit_rows(self.ws)["u1"]["status"], "accepted")

    def test_copy_accept_refuses_a_bad_combined_result(self):
        self.write("src/a.txt", "one\ntwo\nthree\nfour\nfive\n")
        self.write("check.py", "from pathlib import Path\nassert Path('src/a.txt').read_text().endswith('five\\n')\n")
        self.commit()
        self.plan(dict(write={"src/a.txt": "changed\ntwo\nthree\nfour\nfive\n"}))
        land = run.workcopy.land

        def concurrent_edit(*args, **kwargs):
            self.write("src/a.txt", "one\ntwo\nthree\nfour\nnew\n")
            return land(*args, **kwargs)

        with patch.object(run.workcopy, "land", side_effect=concurrent_edit):
            self.assertIn("failed", self.start("--copy", "--accept", code=1))
        self.assertEqual((self.ws / "src/a.txt").read_text(), "changed\ntwo\nthree\nfour\nnew\n")
        self.assertNotIn("result", self.units()["u1"])
        self.assertEqual(run.Run(self.ws, "u1").checked()["verdict"], "failed")

    def test_finish_checks_the_merged_files_after_manual_land(self):
        self.plan(writes("good"))
        self.start("--copy")
        self.write("src/a.txt", "later")
        self.cli("land", "--unit", "u1")
        check = shlex.join([sys.executable, "-B", "-c",
                            "from pathlib import Path; assert Path('src/a.txt').read_text().strip() == 'old'"])
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = unit.main(["--workspace", str(self.ws), "finish", "--unit", "u1", "--result", "accepted",
                              "--check", check])
        self.assertNotEqual(code, 0)
        self.assertNotIn("result", self.units()["u1"])
        self.assertEqual(run.receipt.read_receipt(run.receipt.receipt_path(self.ws, "u1"), "u1")["verdict"], "failed")

    def test_dirty_job_and_missing_copy_dependencies_use_the_project(self):
        self.write(".orchestration/local", "installed")
        self.plan(writes("good"), writes("good"))
        check = shlex.join([sys.executable, "-B", "-c",
                            "from pathlib import Path; assert Path('.orchestration/local').is_file()"])
        text = self.start("--copy", "--accept", "--check", check)
        self.assertIn("alone", text)
        self.write("src/out.txt", "my draft")
        text = self.start("--unit", "u2", "--copy", "--accept")
        self.assertIn("uncommitted", text)
        self.assertEqual([Path(c["cwd"]) for c in self.calls()], [self.ws, self.ws])

    def test_failed_baseline_with_missing_ignored_dependency_runs_alone(self):
        self.write(".gitignore", ".orchestration/\n.venv/\n")
        (self.ws / ".venv").mkdir()
        self.plan(writes("good"))
        check = shlex.join([sys.executable, "-B", "-c", "from pathlib import Path; "
                            "assert Path('.venv').is_dir(); assert Path('src/out.txt').read_text() == 'good'"])
        text = self.cli(*self.arguments("--copy", "--accept", "--no-fix", check=check))
        self.assertEqual(Path(self.calls()[0]["cwd"]), self.ws)
        self.assertIn(".venv", text)
        self.assertIn(".orchestration/copy-setup.json", text)

    def test_unavailable_copy_takes_all_worker_slots(self):
        self.plan(writes("good"))
        launch = run.launch

        def alone(*args, **kwargs):
            for number in range(4):
                with self.assertRaises(TimeoutError):
                    with run.file_mutex(self.ws / f".orchestration/.worker-{number}.lock", timeout_sec=0):
                        pass
            return launch(*args, **kwargs)

        with patch.object(run.workcopy, "_add", side_effect=OSError("cannot create")), patch.object(run, "launch", alone):
            text = self.start("--copy", "--accept")
        self.assertIn("cannot create", text)
        self.assertEqual(Path(self.calls()[0]["cwd"]), self.ws)

    def test_copy_conflict_keeps_both_versions_and_the_job(self):
        self.plan(writes("good"))
        land = run.workcopy.land

        def concurrent_edit(*args, **kwargs):
            self.write("src/out.txt", "mine")
            return land(*args, **kwargs)

        with patch.object(run.workcopy, "land", side_effect=concurrent_edit):
            text = self.start("--copy", "--accept", code=2)
        self.assertIn("conflict", text.lower())
        self.assertIn("land --unit u1", text)
        self.assertEqual((Path(self.job()["folder"]) / "src/out.txt").read_text(), "good")
        self.assertEqual((self.ws / "src/out.txt").read_text(), "mine")
        self.assertNotIn("result", self.units()["u1"])
        copy = Path(self.job()["folder"])
        (self.ws / "src/out.txt").unlink()
        (copy / "src/resolved").write_text("resolved")
        self.assertIn("STATUS: accepted", self.cli("resume", "--unit", "u1"))
        self.assertEqual((self.ws / "src/resolved").read_text(), "resolved")
        self.assertFalse(copy.exists())
        self.assertEqual(len(self.calls()), 1)

    def test_resume_auto_copy_after_quota(self):
        self.lanes(CODEX, codex={"five_hour_pct": 99})
        self.plan({"error": QUOTA}, writes("good"))
        self.start("--copy", "--accept", "--candidate", CODEX, code=3)
        self.assertFalse(self.calls())
        self.lanes(CODEX)
        self.cli("resume", "--unit", "u1", code=3)
        copy = Path(self.job()["folder"])
        with patch.object(run, "worker_slots", wraps=run.worker_slots) as slots:
            text = self.cli("resume", "--unit", "u1")
        self.assertIn("STATUS: accepted", text)
        slots.assert_called_once()
        self.assertEqual(Path(self.calls()[1]["cwd"]), copy)
        self.assertFalse(copy.exists())
        self.assertEqual(unit.current_receipt(self.ws, self.units()["u1-2"])["verdict"], "proven")

    def test_resumed_copy_can_land_after_another_copy(self):
        (self.ws / "lib").mkdir()
        self.write("lib/b.txt", "old")
        self.commit()
        self.plan({"error": QUOTA}, dict(write={"lib/b.txt": "new"}), writes("good"))
        self.lanes(CODEX)
        self.start("--copy", "--accept", "--candidate", CODEX, code=3)
        self.write("notes.txt", "mine")  # The second snapshot differs, even within the same second.
        self.lanes(CODEX, CLAUDE)
        check = shlex.join([sys.executable, "-B", "-c",
                            "from pathlib import Path; assert Path('lib/b.txt').read_text() == 'new'"])
        with patch.object(run.unit, "overlap", return_value=False):  # The clocks of these short jobs are too coarse.
            text = self.cli("start", "--unit", "u2", "--role", "coding", "--unit-size", "s", "--brief", "brief.md",
                            "--owns", "lib", "--check", check, "--copy", "--accept", "--candidate", CLAUDE)
            self.assertIn("STATUS: accepted", text)
            (self.ws / "notes.txt").unlink()
            text = self.cli("resume", "--unit", "u1")
        self.assertIn("STATUS: accepted", text)
        items = self.units()
        self.assertNotEqual(items["u1-2"]["base"], items["u2"]["base"])
        self.assertEqual(items["u1-2"]["origin"], items["u2"]["origin"])

    def test_resume_relay_copy_after_interruption_lands_without_accept(self):
        check = run.Run.check

        def stop_in_project(runner, *args, **kwargs):
            if runner.folder == self.ws:
                raise KeyboardInterrupt
            return check(runner, *args, **kwargs)

        self.plan(writes("good"))
        with patch.dict(os.environ, QUEBEE_AUTO_LAND="1"):
            self.interrupt("turn", unittest.mock.Mock(side_effect=KeyboardInterrupt), *self.arguments("--copy"))
        self.interrupt("check", stop_in_project, "resume", "--unit", "u1")
        with patch.object(run.workcopy, "land") as land:
            text = self.cli("resume", "--unit", "u1")
        land.assert_not_called()
        self.assertNotIn("land --unit", text)
        self.assertNotIn("result", self.units()["u1"])
        self.assertEqual(unit.current_receipt(self.ws, self.units()["u1"])["verdict"], "proven")
        self.assertEqual((self.ws / "src/out.txt").read_text(), "good")

    def test_parallel_start_without_accept_lands_and_waits(self):
        self.plan(writes("good"))
        with patch.dict(os.environ, QUEBEE_AUTO_LAND="1"):
            text = self.start("--copy")
        self.assertNotIn("land --unit", text)
        self.assertIn("finish --unit u1", text)
        self.assertNotIn("result", self.units()["u1"])
        self.assertFalse(Path(self.calls()[0]["cwd"]).exists())
        self.assertEqual((self.ws / "src/out.txt").read_text(), "good")

    def test_submodules_allow_serial_work_in_the_project(self):
        base = run.receipt.commit(self.ws, "HEAD")
        run.receipt.git(self.ws, "update-index", "--add", "--cacheinfo", "160000", base, "vendor")
        self.plan(writes("good"))
        self.assertIn("alone", self.start("--copy", "--accept"))
        self.assertEqual(Path(self.calls()[0]["cwd"]), self.ws)
        self.assertEqual(self.units()["u1"]["result"], "accepted")

    def test_copy_lands_and_names_discarded_files(self):
        self.plan(dict(write={"src/out.txt": "good", ".orchestration/cache": "x"}))
        text = self.start("--copy")
        self.assertIn("STATUS: proven", text)
        self.assertFalse((self.ws / "src/out.txt").exists())
        copy = Path(self.calls()[0]["cwd"])
        self.assertNotEqual(copy, self.ws)
        self.assertIn("land --unit u1", text)
        self.assertIn(".orchestration", self.cli("land", "--unit", "u1"))
        self.assertTrue(copy.exists())
        self.assertEqual((self.ws / "src/out.txt").read_text(), "good")
        self.assertIn(".orchestration", self.cli("land", "--unit", "u1", "--discard-ignored"))
        self.assertFalse(copy.exists())

    def test_undo_leaves_the_project_alone_before_landing(self):
        self.plan(writes("good"))
        self.start("--copy")
        copy = Path(self.calls()[0]["cwd"])
        self.write("src/mine", "my draft")
        text = self.cli("undo", "--unit", "u1", code=2)
        self.assertIn("Land", text)
        self.assertIn("workcopy.py close --unit u1", text)
        self.assertEqual((self.ws / "src/mine").read_text(), "my draft")
        self.assertEqual((copy / "src/out.txt").read_text(), "good")

    def test_combine_runs_the_checks_on_all_copies(self):
        self.plan(writes("good"))
        self.start("--copy")
        check = "env DB_PASSWORD=Passed " + CHECK
        text = self.cli("combine", "--units", "u1", "--check", check)
        self.assertIn("Passed", text)
        self.assertNotIn("DB_PASSWORD=Passed", text)
        self.cli("land", "--unit", "u1")

    def connect(self):
        card = dict(runner="claude", base_url="http://127.0.0.1:9", models=["lab-model"], key_env="LAB_KEY",
                    data_class="publishable", limit="local", trials={})
        card["trials"]["lab-model"] = dict(passed=True, date="2026-12-27", digest=run.connect_ai.digest(card))
        self.write(".orchestration/ai-connections.json", json.dumps({"lab": card}))
        lane = dict(authorized_lane("lab-model", "high", "lab"), runner="claude")
        self.write(".orchestration/project-profile.md", profile_text(lane))
        return card

    def test_a_lane_removed_during_the_checks_gets_no_correction(self):
        profile = self.ws / ".orchestration/project-profile.md"
        self.write("check.py", (self.ws / "check.py").read_text().replace("sys.exit(", (
            "if text == 'bad':\n    pathlib.Path('.orchestration/project-profile.md').write_text("
            "pathlib.Path('.orchestration/later.md').read_text())\nsys.exit(")))
        self.commit()
        self.write(".orchestration/later.md", profile_text(authorized_lane(*CLAUDE.split(":"), "claude", roles=["coding"])))
        before = profile.read_text()
        for number, candidate in enumerate((CODEX, "lab-model:high")):
            with self.subTest(candidate=candidate), patch.dict(os.environ, LAB_KEY="lab-secret-value"):
                self.write(".orchestration/project-profile.md", before)
                if number:
                    self.connect()
                    unit.append_event(self.log, "u1", "result", result="cancelled")
                    (self.ws / "src/out.txt").unlink()
                    (self.root / "calls.jsonl").unlink()
                self.plan(writes("bad"), writes("good"))
                arguments = self.arguments("--candidate", candidate, "--difficulty", "easy")
                arguments[2] = f"u{number + 1}"
                self.assertIn("no longer allowed here. The profile does not allow this lane for the role.", self.cli(*arguments, code=2))
                self.assertEqual(len(self.calls()), 1)

    def test_connected_pool_starts_through_its_own_script_and_gets_a_correction(self):
        card = self.connect()
        self.plan(writes("bad", say="First try"), writes("good"))
        with patch.dict(os.environ, LAB_KEY="lab-secret-value", OPENAI_API_KEY="other"):
            text = self.start("--candidate", "lab-model:high", "--difficulty", "easy")
        self.assertIn("passed after one correction", text)
        self.assertEqual(self.pauses, [])
        self.assertEqual(self.units()["u1"]["run"]["turn"], 2)
        first, second = self.calls()
        self.assertNotIn("OPENAI_API_KEY", first["env"])
        for env in (first["env"], second["env"]):  # The worker sees a local address and a token instead of the key.
            self.assertTrue(env["ANTHROPIC_BASE_URL"].startswith("http://127.0.0.1:"))
            self.assertNotEqual(env["ANTHROPIC_BASE_URL"], card["base_url"])
            self.assertNotIn("lab-secret-value", env.values())
        for part in ("Write good into", "First try", "+bad", "found bad"):  # It has no session to go on with.
            self.assertIn(part, second["text"])
        self.assertNotIn("lab-secret-value", (self.ws / ".orchestration/runs/u1/u1-1.log").read_text())

    def test_state_folder_cannot_be_owned_unless_ignored(self):
        self.write(".gitignore", "")
        self.assertIn(".gitignore", self.start("--owns", ".", code=2))

    def test_listed_codex_login_is_used_and_held(self):
        home = self.root / "seat"
        home.mkdir()
        homes = [{"name": "work", "path": str(home), "tier": "business", "expires": None}]
        self.write(".orchestration/codex-pool.json", json.dumps(
            {"thresholds": {"five_hour": 90, "weekly": 90}, "homes": homes}))
        self.lanes(CODEX)
        path = self.ws / resolve_lanes.WORKSPACE_STATE
        path.write_text(json.dumps({"codex-work": json.loads(path.read_text())["codex"]}), encoding="utf-8")
        self.plan(writes("good"))
        with patch.object(run, "codex_seat", return_value="codex-work"), \
                patch.object(codex_pool, "acquire_lock", wraps=codex_pool.acquire_lock) as held:
            self.start()
        self.assertEqual(self.units()["u1"]["account"], "codex-work")
        self.assertEqual(self.calls()[0]["env"]["CODEX_HOME"], str(home))
        self.assertEqual(held.call_count, 1)
        self.assertEqual(codex_pool.check_busy(home), (False, None))


def problems(name):
    result = unittest.TestResult()
    RunTests(name).run(result)
    return [text for _, text in result.errors + result.failures]


class Shared(unittest.TestSuite):
    """Run the tests in several processes, because they mostly wait for Git and Python to start."""

    def run(self, result, debug=False):
        try:
            RunTests.setUpClass()
            names = [test._testMethodName for test in self]
            with ProcessPoolExecutor(min(os.cpu_count() or 1, 8), mp_context=get_context("fork")) as pool:
                for test, texts in zip(self, pool.map(problems, names)):
                    result.startTest(test)
                    for text in texts:
                        result.addFailure(test, (AssertionError, AssertionError(text), None))
                    if not texts:
                        result.addSuccess(test)
                    result.stopTest(test)
        finally:
            RunTests.doClassCleanups()
        return result


def load_tests(loader, tests, pattern):
    return tests if os.name == "nt" else Shared(test for suite in tests for test in suite)


if __name__ == "__main__":
    unittest.main()
