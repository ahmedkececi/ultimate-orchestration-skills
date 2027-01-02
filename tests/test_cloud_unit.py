"""Cloud units with a fake Codex client and a private, local Git remote."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_unit import FINISH, MODEL, START, Workspace, authorized_lane, profile_text
import cloud_unit
import unit


SUBMIT = ["submit", "--unit", "u1", "--env", "sandbox", "--prompt-file", "prompt"]
COMMAND = ["command", "--unit", "u1", "--prompt-file", "prompt", "--runner"]
FETCH = ["fetch", "--unit", "u1"]
FAKE = r'''
import json, os, sys
from pathlib import Path

ws = Path(os.environ["FAKE_WORKSPACE"])
Path("error.log").write_text("private account ID")
with (ws.parent / "workdirs").open("a") as stream:
    print(json.dumps([sys.argv[2], str(Path.cwd()), Path.cwd().stat().st_mode & 0o077]), file=stream)
with (ws / "calls").open("a") as stream:
    prompt = [sys.stdin.buffer.read().decode()] if sys.argv[2] == "exec" else []
    print(json.dumps([os.environ.get("CODEX_HOME"), *sys.argv[1:], *prompt]), file=stream)
print("token=never-show-this", file=sys.stderr)
action = sys.argv[2]
if action == "exec":
    print("https://example.invalid/tasks/task_123?token=never-show-this")
elif action == "status":
    print(os.getenv("ANSWER", "[READY] title"))
    sys.exit(int(os.getenv("CODE", "0")))
elif action == "diff":
    sys.stdout.buffer.write((ws / "patch").read_bytes())
else:
    sys.exit(1)
'''


def addition(name, mode="100644", text="done"):
    return (f"diff --git a/{name} b/{name}\nnew file mode {mode}\n"
            f"--- /dev/null\n+++ b/{name}\n@@ -0,0 +1 @@\n+{text}\n").encode()


class CloudTests(Workspace):
    def setUp(self):
        super().setUp()
        env = patch.dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"],
                         GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="file",
                         GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
                         GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid",
                         FAKE_WORKSPACE=str(self.ws), CODE="0", ANSWER="[READY] title")
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CODEX_POOL_CONFIG", None)
        fake = self.root / ("fake_codex.py" if os.name == "nt" else "codex")
        fake.write_text("#!/usr/bin/env python3\n" + FAKE)
        fake.chmod(0o755)
        if os.name == "nt":
            (self.root / "codex.cmd").write_text(f'@"{sys.executable}" "{fake}" %*\n')
        self.remote = self.root / "remote.git"
        self.git("init", "-q", "-b", "main")
        self.git("init", "-q", "--bare", str(self.remote))
        self.git("remote", "add", "origin", str(self.remote))
        self.base = self.snapshot("old")
        self.track("main", self.base)
        self.git("update-ref", "HEAD", self.base)
        self.git("read-tree", "-u", "--reset", "HEAD")
        self.git("branch", "--set-upstream-to", "origin/main")
        self.cloud = self.ws / cloud_unit.CLOUD
        self.profile = self.ws / unit.lanes.WORKSPACE_PROFILE
        self.result = self.ws / "src/result"
        self.prompt = self.ws / "prompt"
        self.prompt.write_text("Fix 'this' $(false)\nnext line")
        self.calls = self.ws / "calls"
        self.diff = self.ws / "patch"
        self.diff.write_bytes(addition("src/result"))
        (self.ws / ".git/info/exclude").write_text(".orchestration/\nprompt\npatch\ncalls\n")

    def git(self, *args, data=None):
        return subprocess.check_output(["git", *args], cwd=self.ws, input=data, timeout=20).decode().strip()

    def snapshot(self, text, *parents, other=None):
        blob = self.git("hash-object", "-w", "--stdin", data=(text + "\n").encode())
        tree = self.git("mktree", data=f"100644 blob {blob}\tfile\n".encode())
        entries = f"040000 tree {tree}\tsrc\n"
        if other:
            oid = self.git("hash-object", "-w", "--stdin", data=other.encode())
            entries += f"100644 blob {oid}\tOTHER.md\n"
        root = self.git("mktree", data=entries.encode())
        return self.git("commit-tree", root, *parents, "-m", "fixture")

    def track(self, branch, oid):
        # The bare fixture serves one detached snapshot at a time.
        (self.remote / "objects/info/alternates").write_bytes(os.fsencode((self.ws / ".git/objects").as_posix()) + b"\n")
        (self.remote / "HEAD").write_text(oid + "\n")
        self.git("fetch", "-q", "origin", f"HEAD:refs/remotes/origin/{branch}")

    def cli(self, *args, ok=True, script=cloud_unit):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code = script.main(["--workspace", str(self.ws), *args])
        self.assertEqual(code, 0 if ok else 1, out.getvalue())
        self.assertNotIn("never-show-this", out.getvalue())
        return out.getvalue()

    def start(self, *extra, owned="src"):
        self.cli(*START, "--owns", owned, *extra, script=unit)

    def submit(self, *extra, ok=True):
        return self.cli(*SUBMIT, "--yes", *extra, ok=ok)

    def test_fetch_after_reservation_expired(self):
        self.start()
        self.submit()
        state = self.read(self.state)
        state["_pending"]["u1"]["created_at"] = (datetime.now(timezone.utc) - timedelta(hours=49)).isoformat()
        self.state.write_text(json.dumps(state))
        self.assertIn("finish", self.cli(*FETCH))
        self.assertIn("Already", self.cli(*FETCH, ok=False))

    def test_expiry_during_fetch_keeps_the_patch_once(self):
        self.start()
        self.submit()
        check = cloud_unit.check_patch

        def expire(*args):
            check(*args)
            state = self.read(self.state)
            state["_pending"]["u1"]["created_at"] = (datetime.now(timezone.utc) - timedelta(hours=49)).isoformat()
            self.state.write_text(json.dumps(state))

        with patch.object(cloud_unit, "check_patch", expire):
            self.assertIn("finish", self.cli(*FETCH))
        self.assertEqual(self.result.read_text(), "done\n")
        self.assertIn("Already", self.cli(*FETCH, ok=False))
        self.cli(*FINISH, "cancelled", script=unit)

    def test_codex_to_local_proof(self):
        self.start()
        preview = self.cli(*SUBMIT, ok=False)
        for value in ("remote.git", "main", "codex", "sandbox", "src", "--yes"):
            self.assertIn(value, preview)
        self.assertFalse(self.calls.exists())
        self.assertFalse(self.cloud.exists())
        self.assertIn("Invalid", self.submit("--env", "a&b", ok=False))
        self.assertFalse(self.calls.exists())
        self.submit()
        home, *argv = json.loads(self.calls.read_text())
        self.assertEqual(home, os.environ["CODEX_HOME"])
        self.assertEqual(argv[:-1], ["cloud", "exec", "--env", "sandbox", "--branch", "main", "-"])
        self.assertTrue(argv[-1].startswith(self.prompt.read_text()))
        for part in ("src", "Change nothing else", "pull request", "merge", "publish"):
            self.assertIn(part, argv[-1])
        self.assertEqual(self.read(self.cloud)["u1"]["task"], "task_123")
        self.assertEqual(unit.load_units(self.ws / unit.LOG)["u1"]["event"], "launched")
        self.assertNotIn("Fix", self.cloud.read_text())
        self.assertNotIn("never-show-this", self.cloud.read_text())
        self.assertIn("Already", self.submit("--again", ok=False))
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        self.assertIn("ready", self.cli("status", "--unit", "u1"))
        finish = shlex.split(self.cli(*FETCH).splitlines()[-1])
        self.assertFalse((self.ws / "error.log").exists())
        workdirs = [json.loads(line) for line in (self.root / "workdirs").read_text().splitlines()]
        self.assertEqual({action for action, _, _ in workdirs}, {"exec", "status", "diff"})
        for action, directory, permissions in workdirs:
            self.assertFalse(Path(directory).exists(), action)
            if os.name == "posix":
                self.assertEqual(permissions, 0, action)
        self.assertEqual(Path(finish[3]).name, "unit.py")
        self.assertEqual(finish[4:8], FINISH)
        self.assertEqual(self.result.read_text(), "done\n")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)
        self.assertEqual(self.git("diff", "--cached"), "")
        self.assertIn("finished_at", self.read(self.state)["_pending"]["u1"])
        self.assertIn("Already", self.cli(*FETCH, ok=False))
        self.assertFalse((self.ws / ".orchestration/receipts/u1.json").exists())
        check = shlex.join([sys.executable, "-B", "-c", "assert open('src/result').read().strip() == 'done'"])
        self.cli(*FINISH, "accepted", "--check", check, script=unit)
        proof = self.read(self.ws / ".orchestration/receipts/u1.json")
        self.assertEqual(proof["verdict"], "proven")
        self.assertEqual(list(proof["fingerprints"]), ["src/result"])

    def test_named_account_and_interrupted_save(self):
        self.state.write_text(json.dumps({"codex-work": self.read(self.state)["codex"]}))
        home = str(self.root / "named")
        self.start("--candidate", MODEL + ":high", "--account", "codex-work")
        self.submit(ok=False)
        self.assertFalse(self.calls.exists())
        (self.ws / ".orchestration/codex-pool.json").write_text(json.dumps({
            "thresholds": {"five_hour": 90, "weekly": 90},
            "homes": [{"name": "work", "path": home, "tier": "personal"}]}))
        save = cloud_unit.save

        def interrupt(path, uid, row):
            if row.get("task"):
                raise OSError("interrupted")
            save(path, uid, row)

        with patch.object(cloud_unit, "save", interrupt):
            self.submit(ok=False)
        self.assertIn("submitting", self.cli("status"))
        self.assertIn("--again", self.submit(ok=False))
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        self.submit("--again", "--branch", "origin/main")
        self.cli(*FETCH)
        self.assertEqual([json.loads(line)[0] for line in self.calls.read_text().splitlines()], [home] * 4)

    def test_cloud_codex_does_not_inherit_paid_keys(self):
        (self.root / "auth.json").write_text(json.dumps({"tokens": {"access_token": "subscription"}}))
        with patch.dict(os.environ, OPENAI_API_KEY="paid", CODEX_HOME=str(self.root)), \
                patch.object(subprocess, "run") as execute:
            execute.return_value.returncode = 0
            cloud_unit.run(self.ws, "codex", "cloud", "status", "task")
        self.assertNotIn("OPENAI_API_KEY", execute.call_args.kwargs["env"])

    def test_unknown_closed_wrong_pool_and_expired(self):
        self.submit(ok=False)
        self.start()
        self.assertIn("claude pool", self.cli(*COMMAND, "claude", ok=False))
        state = self.read(self.state)
        state["_pending"]["u1"]["created_at"] = (datetime.now(timezone.utc) - timedelta(hours=49)).isoformat()
        self.state.write_text(json.dumps(state))
        self.assertIn("reservation", self.submit(ok=False))
        self.cli(*FINISH, "cancelled", script=unit)
        self.assertIn("open unit", self.submit(ok=False))
        self.assertFalse(self.calls.exists())

    def test_close_between_preview_and_submission(self):
        self.start()
        self.assertIn("--yes", self.cli(*SUBMIT, ok=False))
        self.state.with_name("pool-limits.json").write_text('{"codex":{"mode":"close","until":null}}')
        self.assertIn("closed", self.submit(ok=False))
        self.assertFalse(self.calls.exists())
        self.assertFalse(self.cloud.exists())

    def test_closed_pool_cannot_print_a_cloud_command(self):
        self.profile.write_text(profile_text(authorized_lane("claude-opus-5-6", "medium", "claude")))
        self.state.write_text(json.dumps({"claude": self.read(self.state)["codex"]}))
        self.start()
        self.state.with_name("pool-limits.json").write_text('{"claude":{"mode":"close","until":null}}')
        self.assertIn("closed", self.cli(*COMMAND, "claude", ok=False))
        self.assertFalse(self.cloud.exists())

    def test_restricted_permission_checked_again(self):
        original = self.profile.read_text()
        allowed = profile_text(authorized_lane(MODEL, "high", "codex", restricted_data=True))
        self.profile.write_text(allowed)
        self.start("--restricted-data")
        self.profile.write_text(original)
        self.assertIn("restricted", self.submit(ok=False))
        self.assertFalse(self.calls.exists())
        self.profile.write_text(allowed)
        self.submit()

    def test_upstream_missing_unrelated_or_unpushed(self):
        self.start()
        self.git("branch", "--unset-upstream")
        self.assertIn("upstream", self.submit(ok=False))
        self.submit("--branch", "origin/missing", ok=False)
        self.track("other", self.snapshot("other"))
        self.assertIn("base", self.submit("--branch", "origin/other", ok=False))
        self.git("update-ref", "HEAD", self.snapshot("local", "-p", self.base))
        self.git("read-tree", "-u", "--reset", "HEAD")
        self.assertIn("Push", self.submit("--branch", "main", ok=False))
        self.assertFalse(self.calls.exists())

    def test_dirty_paths_before_submit_and_fetch(self):
        self.start()
        self.result.write_text("local")
        self.submit(ok=False)
        self.git("add", "src/result")
        self.submit(ok=False)
        self.assertFalse(self.calls.exists())
        self.git("restore", "--staged", "src/result")
        self.result.rename(self.ws / "other")
        self.submit()
        (self.ws / "src/file").write_text("edit")
        self.assertIn("local changes", self.cli(*FETCH, ok=False))
        self.assertFalse(self.result.exists())

    def test_status_and_forget(self):
        self.start()
        self.submit()
        for answer, code, expected in (("[PENDING] title", 1, "pending"), ("[APPLIED] done", 1, "applied"),
                                       ("[ERROR] failed", 1, "error"), ("[READY] bad", 1, "unknown"),
                                       ("[OTHER] title", 0, "unknown"), ("[READY] a\nextra", 0, "unknown"),
                                       ("\x1b[31m[READY] token=never-show-this", 0, "unknown"),
                                       ("[READY] " + "x" * 5000, 0, "unknown")):
            with self.subTest(expected=expected), patch.dict(os.environ, ANSWER=answer, CODE=str(code)):
                output = self.cli("status", "--json")
                self.assertEqual(json.loads(output)[0]["state"], expected)
                self.assertLess(len(output), 300)
                self.assertNotIn("\x1b", output)
                self.cli(*FETCH, ok=False)
        self.assertIn("continues", self.cli("forget", "--unit", "u1"))
        self.assertEqual(json.loads(self.cli("status", "--json")), [])
        self.assertIn("u1", self.read(self.state)["_pending"])

    def test_hostile_diff_is_all_or_nothing(self):
        (self.ws / "link").symlink_to(self.root, target_is_directory=True)
        self.git("add", "link")
        (self.ws / "sub").mkdir()
        self.git("update-index", "--add", "--cacheinfo", f"160000,{self.base},sub")
        head = self.git("commit-tree", self.git("write-tree"), "-p", self.base, "-m", "fixture")
        self.git("update-ref", "HEAD", head)
        self.track("main", head)
        self.start(owned=".")
        self.submit()
        good = self.diff.read_bytes()
        for bad in (addition("../escape"), addition(".git/config"), addition(".orchestration/units.jsonl"),
                    addition("/tmp/absolute"), addition("absolute").replace(b"a/absolute", b"/absolute")
                    .replace(b"b/absolute", b"/absolute"), addition("link/escape"), addition("sub/file"),
                    addition("new", "120000"), addition("new", "160000"), addition("new", text="a\0b"),
                    b"GIT binary patch\n", b"Binary files a/bin and b/bin differ\n",
                    b"diff --git a/src/file b/move\nsimilarity index 100%\nrename from src/file\nrename to move\n",
                    b"--- a/src/file\n+++ b/src/file\n@@ -1 +1 @@\n-wrong\n+bad\n",
                    b"x" * cloud_unit.MAX_DIFF):
            with self.subTest(diff=bad[:80]):
                self.diff.write_bytes(good + bad)
                self.cli(*FETCH, ok=False)
                self.assertFalse(self.result.exists())
                self.assertFalse((self.root / "escape").exists())
                self.assertEqual((self.ws / "src/file").read_text(), "old\n")
                self.assertNotIn("finished_at", self.read(self.state)["_pending"]["u1"])

    def test_unowned_paths_are_listed_and_cleaned(self):
        self.start()
        self.submit()
        self.diff.write_bytes(addition("src/result") + addition("src2/file") + addition("outside") +
                              addition("token=never-show-this\x1b[31m") + addition("x" * 500))
        output = self.cli(*FETCH, ok=False)
        self.assertIn("src2/file", output)
        self.assertIn("outside", output)
        self.assertNotIn("\x1b", output)
        self.assertLess(len(output), 500)
        self.assertFalse(self.result.exists())
        self.assertFalse((self.ws / "outside").exists())

    def test_printed_cloud_command_unsets_the_paid_key(self):
        self.profile.write_text(profile_text(authorized_lane("claude-opus-5-6", "medium", "claude")))
        self.state.write_text(json.dumps({"claude": self.read(self.state)["codex"]}))
        self.start()
        (self.root / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "a@b.example"}}))
        with patch.dict(os.environ, ANTHROPIC_API_KEY="paid", CLAUDE_CONFIG_DIR=str(self.root)):
            output = self.cli(*COMMAND, "claude")
        self.assertIn("env -u ANTHROPIC_API_KEY", output)
        self.assertNotIn("paid", output)

    def manual(self, runner, pool, model):
        effort = "medium" if pool == "claude" else "high"
        self.profile.write_text(profile_text(authorized_lane(model, effort, pool)))
        self.state.write_text(json.dumps({pool: self.read(self.state)["codex"]}))
        self.start()
        self.submit(ok=False)
        output = self.cli(*COMMAND, runner)
        command = shlex.split(output.split("\n", 1)[1])
        self.assertEqual(command[:2], [runner, "--cloud" if runner == "claude" else "--remote-agent"])
        self.assertEqual(len(command), 3)
        self.assertTrue(command[2].startswith(self.prompt.read_text()))
        self.assertIn("quebee/u1", command[2])
        self.assertIn("waiting", self.cli("status"))
        self.cli(*COMMAND, runner, ok=False)
        self.cli("attach", "--unit", "u1", "--ref", "HEAD", ok=False)
        self.cli("attach", "--unit", "u1", "--ref", "origin/quebee/u1")
        status = self.cli("status")
        self.assertIn("git fetch origin", status)
        self.assertNotIn("ready", status)
        self.track("quebee/u1", self.snapshot("returned", "-p", self.base))
        self.assertIn("ready", self.cli("status"))
        self.cli(*FETCH)
        self.assertEqual((self.ws / "src/file").read_text(), "returned\n")
        self.assertFalse(self.calls.exists())

    def test_result_forks_from_updated_upstream_and_must_stay_in_scope(self):
        self.profile.write_text(profile_text(authorized_lane("claude-opus-5-6", "medium", "claude")))
        self.state.write_text(json.dumps({"claude": self.read(self.state)["codex"]}))
        self.start()
        fork = self.snapshot("old", "-p", self.base, other="teammate")
        self.track("main", fork)
        self.cli(*COMMAND, "claude")
        self.cli("attach", "--unit", "u1", "--ref", "origin/quebee/u1")
        self.track("main", self.snapshot("old", "-p", fork, other="later"))
        worker = self.snapshot("returned", "-p", fork, other="worker")
        self.track("quebee/u1", worker)
        self.assertIn("OTHER.md", self.cli(*FETCH, ok=False))
        self.assertEqual((self.ws / "src/file").read_text(), "old\n")
        self.track("quebee/u1", self.snapshot("returned", "-p", worker, other="teammate"))
        self.cli(*FETCH)
        self.assertEqual((self.ws / "src/file").read_text(), "returned\n")
        self.assertFalse((self.ws / "OTHER.md").exists())

    def test_claude_branch(self):
        self.manual("claude", "claude", "claude-opus-5-6")

    def test_agy_branch(self):
        self.manual("agy", "gemini", "gemini-4-neon")


if __name__ == "__main__":
    unittest.main()
