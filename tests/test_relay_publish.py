"""Exercise publishing using real local Git repositories and an offline gh."""

from datetime import datetime, timedelta
from io import BytesIO
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/qb-benchmarks/scripts"
sys.path.insert(0, str(SCRIPTS))

import receipt
import relay_publish as publish
import relay_state
import unit


HTTPS = "https://github.com/example/project.git"
FAKE_GH = """
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
action, tag, *args = sys.argv[3:]
assert args[args.index("--repo") + 1] == "github.com/example/project"
with (root / "gh.calls").open("a") as stream:
    stream.write(f"{action} {tag}\\n")
saved = root / ("release-" + tag)
if action == "view":
    if not saved.exists():
        sys.exit("release not found")
    print(json.dumps({"tagName": tag}))
elif action == "create":
    assert "--verify-tag" in args
    assert len(args[args.index("--target") + 1]) in (40, 64)
    assert args[args.index("--notes-file") + 1] == "-"
    assert not saved.exists()
    if (root / "fail-create").exists():
        sys.exit("service unavailable")
    saved.write_text(sys.stdin.read(), encoding="utf-8")
    if (root / "lose-response").exists():
        sys.exit("connection closed")
else:
    raise AssertionError(action)
"""


class Publishing(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.ws, self.remote = self.root / "project", self.root / "remote.git"
        home = self.root / "home"
        home.mkdir()
        inherited = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        env = patch.dict(os.environ, inherited, clear=True, HOME=str(home), USERPROFILE=str(home), XDG_CONFIG_HOME=str(home),
                         QUEBEE_RELAY_HOME=str(self.root / "relay"), GIT_CONFIG_NOSYSTEM="1",
                         GIT_CONFIG_GLOBAL=os.devnull, GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
                         GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid")
        env.start()
        self.addCleanup(env.stop)
        self.ws.mkdir()
        self.git("init", "-q", "--initial-branch=main")
        self.git("init", "-q", "--bare", cwd=self.root, tail=[str(self.remote)])
        self.write(".gitignore", ".orchestration/\n")
        self.write("app.txt", "base\n")
        self.commit("Initial commit", ".gitignore", "app.txt")
        self.base = self.git("rev-parse", "HEAD")
        self.git("remote", "add", "origin", str(self.remote))
        self.git("push", "-q", "--set-upstream", "origin", "main")
        self.calls = []
        self.after_command = lambda args, result: result
        self.fake_gh = self.root / "fake_gh.py"
        self.fake_gh.write_text(FAKE_GH, encoding="utf-8")
        self.run = publish._run
        commands = patch.object(publish, "_run", side_effect=self.command)
        commands.start()
        self.addCleanup(commands.stop)

    def git(self, *args, cwd=None, tail=(), ok=True):
        result = subprocess.run(["git", *args, *tail], cwd=cwd or self.ws, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=10)
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def command(self, args, cwd, env, **kwargs):
        self.calls.append(args)
        actual = args
        if args[0] == "gh":
            actual = [sys.executable, "-I", "-B", str(self.fake_gh), str(self.root), *args[1:]]
        if args[0] == "git" and "https://github.com/example/project.git" in args:
            actual = [str(self.remote) if arg == HTTPS else arg for arg in args]
        result = self.run(actual, cwd, env, **kwargs)
        return self.after_command(args, result)

    def write(self, name, text):
        path = self.ws / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit(self, message, *paths):
        self.git("add", "--", *paths)
        self.git("commit", "-qm", message)

    def accept(self, uid, *names, owned=None):
        files = receipt.fingerprints(self.ws, names)
        owned = list(names) if owned is None else owned
        now = receipt.utc_now()
        path = receipt.receipt_path(self.ws, uid)
        path.parent.mkdir(parents=True, exist_ok=True)
        proof = dict(schema_version=1, unit=uid, base=self.base, head=self.git("rev-parse", "HEAD"),
                     started_at=now, finished_at=now, fingerprints=files, owned=owned,
                     checks=[dict(argv=["check"], exit_code=0, timed_out=False, duration=0, output_tail="")],
                     outside_owned=[], flags=[], verdict="proven")
        path.write_text(json.dumps(proof), encoding="utf-8")
        log = self.ws / unit.LOG
        unit.append_event(log, uid, "started", owned=owned, base=self.base)
        unit.append_event(log, uid, "result", result="accepted", receipt=path.relative_to(self.ws).as_posix())

    def accepted_commit(self):
        self.write("app.txt", "accepted\n")
        self.accept("u1", "app.txt")
        self.commit("Reviewed change", "app.txt")
        return self.git("rev-parse", "HEAD")

    def grant_push(self, branch="main"):
        relay_state.set_mode(self.ws, "full", branch=branch)

    def grant_release(self):
        self.git("remote", "set-url", "origin", HTTPS)
        relay_state.set_mode(self.ws, "full")

    def remote_ref(self, ref="refs/heads/main"):
        return self.git("rev-parse", "--verify", ref, cwd=self.remote, ok=False)

    def count(self, operation):
        return sum(args[:2] == ["git", operation] for args in self.calls)

    def test_a_missing_permission_never_looks_like_success(self):
        self.git("branch", "other")
        for prepare in (lambda: None, lambda: (self.grant_push(), relay_state.set_mode(self.ws, "auto"))):
            prepare()
            self.assertEqual(publish.push(self.ws), (False, publish.PUSH_PERMISSION))
            self.assertEqual(publish.release(self.ws, "1.2.3", ""), (False, publish.RELEASE_PERMISSION))
        self.assertEqual(self.count("ls-remote"), 0)
        self.grant_release()
        self.git("checkout", "-q", "other")  # Full access was confirmed for main.
        self.assertFalse(publish.release(self.ws, "1.2.3", "")[0])
        self.assertFalse((self.root / "gh.calls").exists())

    def test_one_approval_covers_only_what_was_shown(self):
        first = self.accepted_commit()
        facts, seen = publish.preview(self.ws, "push")
        self.assertEqual((facts["commits"], facts["checked"]), (1, True))
        self.write("app.txt", "second review\n")
        self.accept("u2", "app.txt")
        self.commit("Second reviewed change", "app.txt")
        self.assertEqual(publish.push(self.ws, seen), (False, publish.CHANGED))
        seen = publish.preview(self.ws, "push")[1]
        self.git("push", "-q", str(self.remote), first + ":refs/heads/main")  # The remote moved after the question.
        self.assertEqual(publish.push(self.ws, seen), (False, publish.CHANGED))
        self.assertEqual(self.remote_ref(), first)
        self.assertEqual(publish.push(self.ws, publish.preview(self.ws, "push")[1]), (True, "The branch was pushed."))
        self.assertIsNone(relay_state.grants(self.ws))
        self.git("remote", "set-url", "origin", HTTPS)
        seen = publish.preview(self.ws, "release")[1]
        self.assertEqual(publish.release(self.ws, "1.2.3", "Notes", seen), (True, "The release was created."))
        self.assertEqual(publish.release(self.ws, "1.2.4", "Notes"), (False, publish.RELEASE_PERMISSION))

    def test_grant_expiring_after_checks_blocks_push(self):
        self.accepted_commit()
        self.grant_push()
        history = publish._check_history

        class Later(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.now(tz) + timedelta(days=2)

        def expire(*args):
            history(*args)
            clock = patch.object(relay_state, "datetime", Later)
            clock.start()
            self.addCleanup(clock.stop)

        with patch.object(publish, "_check_history", side_effect=expire):
            self.assertEqual(publish.push(self.ws), (False, publish.PUSH_PERMISSION))
        self.assertEqual(self.remote_ref(), self.base)

    def test_changed_remote_blocks_recheck_and_retry_under_same_grant(self):
        self.accepted_commit()
        self.grant_push()
        other = self.root / "other.git"
        self.git("init", "-q", "--bare", cwd=self.root, tail=[str(other)])
        check = publish._check_history

        def switch(*args):
            check(*args)
            self.git("remote", "set-url", "origin", str(other))

        with patch.object(publish, "_check_history", side_effect=switch):
            self.assertEqual(publish.push(self.ws), (False, publish.REMOTE_CHANGED))
        self.assertEqual(publish.push(self.ws), (False, publish.REMOTE_CHANGED))
        self.assertEqual(self.remote_ref(), self.base)
        self.assertEqual(self.git("for-each-ref", cwd=other), "")
        self.assertEqual(self.count("push"), 0)

    def test_destination_changes_before_first_use_require_renewal(self):
        self.grant_push()
        self.git("remote", "set-url", "origin", HTTPS)
        self.assertEqual(publish.push(self.ws), (False, publish.REMOTE_CHANGED))
        self.assertEqual(self.count("ls-remote"), 0)
        self.grant_push()
        self.assertEqual(publish.push(self.ws), (True, "The branch is already pushed."))
        self.grant_release()
        self.git("remote", "set-url", "origin", str(self.remote))
        self.assertEqual(publish.release(self.ws, "1.2.3", ""), (False, publish.REMOTE_CHANGED))
        self.assertFalse((self.root / "gh.calls").exists())

    def test_granted_branch_and_option_like_branch(self):
        self.git("branch", "other")
        self.git("config", "branch.other.remote", "origin")
        self.git("config", "branch.other.merge", "refs/heads/other")
        self.accepted_commit()
        self.grant_push("other")
        self.assertEqual(relay_state.grants(self.ws)["head"], self.base)
        self.assertFalse(publish.push(self.ws)[0])
        self.grant_push()
        # Full ref names permit a leading hyphen in a component even though git branch rejects it.
        self.git("symbolic-ref", "HEAD", "refs/heads/-outside")
        self.git("update-ref", "refs/heads/-outside", self.base)
        self.assertFalse(publish.push(self.ws)[0])
        self.assertEqual(self.count("push"), 0)

    def test_lost_push_response_is_checked_and_the_push_is_not_repeated(self):
        head = self.accepted_commit()
        self.grant_push()

        def interrupt(args, result):
            if args[:2] == ["git", "push"]:
                self.assertEqual(result.returncode, 0, result.stderr)
                raise subprocess.TimeoutExpired(args, 30)
            return result

        self.after_command = interrupt
        self.assertTrue(publish.push(self.ws)[0])
        self.assertEqual(self.remote_ref(), head)
        self.assertEqual(publish.push(self.ws), (True, "The branch is already pushed."))
        self.assertEqual(self.count("push"), 1)

    def test_pre_push_receives_the_update_without_secrets_and_can_refuse(self):
        self.grant_push()
        head = self.accepted_commit()
        hook = self.ws / ".git/hooks/pre-push"
        hook.parent.mkdir(exist_ok=True)
        hook.write_bytes(b'#!/bin/sh\nprintf "%s\\n" "$1" "$2" "$GH_TOKEN$CUSTOM_API_KEY" > received\n'
                         b'cat >> received\necho "check failed" >&2\nexit 1\n')
        hook.chmod(0o755)
        with patch.dict(os.environ, GH_TOKEN="secret", CUSTOM_API_KEY="private"):
            ok, message = publish.push(self.ws)
        self.assertFalse(ok)
        self.assertIn("check failed", message)
        self.assertEqual((self.ws / "received").read_text().splitlines(),
                         ["origin", str(self.remote), "", f"refs/heads/main {head} refs/heads/main {self.base}"])
        self.assertEqual(self.count("push"), 0)

    def test_global_hook_and_new_branch(self):
        self.git("switch", "-c", "topic")
        self.git("config", "branch.topic.remote", "origin")
        head = self.accepted_commit()
        self.grant_push("topic")
        (self.root / "home/.gitconfig").write_text("[core]\n hooksPath = ~/my-hooks\n")
        hook = self.root / "home/my-hooks/pre-push"
        hook.parent.mkdir()
        hook.write_bytes(b"#!/bin/sh\ncat > received\n")
        hook.chmod(0o755)
        self.assertTrue(publish.push(self.ws)[0])
        self.assertEqual((self.ws / "received").read_text().strip(),
                         f"refs/heads/topic {head} refs/heads/topic {'0' * len(head)}")

    def test_never_runs_a_hook_from_outgoing_work(self):
        self.git("config", "core.hooksPath", ".husky")
        hook = self.ws / ".husky/pre-push"
        hook.parent.mkdir()
        hook.write_bytes(b"#!/bin/sh\ntouch ran\n")
        hook.chmod(0o755)
        self.commit("New hook", ".husky")
        self.grant_push()
        ok, message = publish.push(self.ws)
        self.assertFalse(ok)
        self.assertIn("pre-push", message)
        self.assertFalse((self.ws / "ran").exists())
        self.assertEqual(self.count("push"), 0)

    def test_lfs_without_hook_needs_manual_push(self):
        self.write("assets/.gitattributes", "*.bin filter=lfs diff=lfs merge=lfs -text\n")
        self.commit("Large files", "assets")
        self.grant_push()
        ok, message = publish.push(self.ws)
        self.assertFalse(ok)
        self.assertIn("Git LFS", message)
        self.assertIn("by hand", message)
        self.assertEqual(self.count("push"), 0)

    def test_only_receipts_needed_for_outgoing_changes(self):
        self.grant_push()
        self.accepted_commit()
        self.assertTrue(publish.push(self.ws)[0])
        receipt.receipt_path(self.ws, "u1").unlink()
        self.write("other.txt", "new\n")
        self.accept("u2", "other.txt")
        self.commit("Next", "other.txt")
        self.assertTrue(publish.preview(self.ws, "push")[0]["checked"])
        self.assertTrue(publish.push(self.ws)[0])
        self.write("app.txt", "newer\n")
        self.accept("u3", "app.txt")
        self.commit("Same path", "app.txt")
        self.assertTrue(publish.push(self.ws)[0])

    def test_missing_required_receipt_names_unit_and_repair(self):
        self.grant_push()
        self.accepted_commit()
        receipt.receipt_path(self.ws, "u1").unlink()
        ok, message = publish.push(self.ws)
        self.assertFalse(ok)
        self.assertIn("receipt.py", message)
        self.assertIn("run --unit u1", message)
        self.assertIn("--check", message)
        self.assertEqual(self.count("push"), 0)

    def test_ignores_unrelated_project_hooks_and_unrequested_refs(self):
        head = self.accepted_commit()
        self.grant_push()
        self.git("tag", "-a", "do-not-send", "-m", "Local tag")
        hook_dir = self.ws / "hooks"
        hook_dir.mkdir()
        marker = self.root / "ran-hook"
        for name in ("post-commit", "fsmonitor"):
            hook = hook_dir / name
            hook.write_text(f"#!/bin/sh\ntouch {shlex.quote(marker.as_posix())}\nexit 1\n", encoding="utf-8")
            hook.chmod(0o755)
        self.git("config", "core.hooksPath", str(hook_dir))
        self.git("config", "core.fsmonitor", str(hook_dir / "fsmonitor"))
        self.git("config", "remote.origin.receivepack", "false")
        self.git("config", "remote.origin.mirror", "true")
        self.git("config", "push.followTags", "true")
        self.git("config", "url.ext::false.insteadOf", str(self.remote))
        ok, message = publish.push(self.ws)
        self.assertTrue(ok, message)
        self.assertEqual(self.remote_ref(), head)
        self.assertEqual(self.remote_ref("refs/tags/do-not-send"), "")
        self.assertFalse(marker.exists())

    def test_refuses_local_receiver_configured_to_run_hooks(self):
        self.accepted_commit()
        self.grant_push()
        self.git("config", "core.hooksPath", str(self.root / "hooks"), cwd=self.remote)
        self.assertFalse(publish.push(self.ws)[0])
        self.assertEqual(self.count("push"), 0)

    def test_new_branch_can_start_from_already_published_history(self):
        # The published history would fail a secret scan if visited again.
        self.write("old.txt", "ghp_" + "test" * 8)
        self.commit("Previously pushed", "old.txt")
        self.git("push", "origin", "main")
        base = self.git("rev-parse", "HEAD")
        peer = self.root / "peer"
        self.git("clone", "--branch", "main", str(self.remote), str(peer))
        self.git("commit", "--allow-empty", "-m", "Move main forward", cwd=peer)
        self.git("push", "origin", "main", cwd=peer)
        remote_head = self.remote_ref()
        self.assertEqual(self.git("cat-file", "-t", remote_head, ok=False), "")
        self.git("switch", "-c", "topic")
        self.git("config", "branch.topic.remote", "origin")
        self.git("config", "branch.topic.merge", "refs/heads/topic")
        self.git("remote", "set-url", "origin", self.remote.as_uri())
        self.grant_push("topic")
        head = self.accepted_commit()
        self.assertTrue(publish.push(self.ws)[0])
        self.assertNotEqual(remote_head, base)
        self.assertEqual(self.remote_ref(), remote_head)
        self.assertEqual(self.remote_ref("refs/heads/topic"), head)
        self.assertEqual(self.git("cat-file", "-t", remote_head, ok=False), "")

    def test_merge_checks_resolution_and_skips_published_parent(self):
        self.grant_push()
        self.accepted_commit()
        self.git("switch", "-c", "peer", self.base)
        self.write("from-remote.txt", "Already published\n")
        self.commit("Remote change", "from-remote.txt")
        self.git("push", "origin", "HEAD:main")
        self.git("switch", "main")
        self.git("pull", "--no-rebase", "--no-commit")
        self.write("resolution.txt", "Written during the merge\n")
        self.commit("Merge origin/main", "resolution.txt")
        self.assertEqual(publish.push(self.ws), (False, publish.UNACCEPTED))
        self.accept("u2", "resolution.txt")
        self.assertEqual(publish.push(self.ws), (True, "The branch was pushed."))

    def test_push_grant_covers_commits_through_its_head(self):
        self.write("app.txt", 'token = self.data.get("token")\ndef login(password: str):\n    pass\n')
        self.commit("Allow basic auth", "app.txt")
        self.grant_push()
        self.assertEqual(publish.push(self.ws), (True, "The branch was pushed."))
        self.write("app.txt", "Added after permission\n")
        self.commit("New unreviewed change", "app.txt")
        self.assertEqual(publish.push(self.ws), (False, publish.UNACCEPTED))
        self.grant_push()
        self.assertEqual(publish.push(self.ws), (True, "The branch was pushed."))

    def test_valueless_credential_boolean_and_empty_helper(self):
        (self.root / "home/.gitconfig").write_text("[credential]\n    useHttpPath\n    helper =\n", encoding="utf-8")
        self.git("remote", "set-url", "origin", HTTPS)
        self.grant_push()
        self.assertEqual(publish.push(self.ws), (True, "The branch is already pushed."))
        for key, value in (("credential.usehttppath", "true"), ("credential.helper", "")):
            self.assertIn(["git", "config", "--local", "--add", key, value], self.calls)

    def test_dirty_accepted_file_is_detected_even_if_assumed_unchanged(self):
        self.accepted_commit()
        self.grant_push()
        self.git("update-index", "--assume-unchanged", "app.txt")
        self.write("app.txt", "unfinished\n")
        self.assertFalse(publish.push(self.ws)[0])
        self.assertEqual(self.remote_ref(), self.base)
        self.assertEqual(self.count("push"), 0)

    def test_declared_directory_is_not_permission_to_push_unreviewed_files(self):
        self.grant_push()
        self.write("src/app.txt", "accepted\n")
        self.accept("u1", "src/app.txt", owned=["src"])
        self.write("src/unreviewed.txt", "extra\n")
        self.commit("Mixed changes", "src")
        self.assertEqual(publish.push(self.ws), (False, publish.UNACCEPTED))
        self.assertEqual(self.remote_ref(), self.base)

    def test_changed_content_after_acceptance_cannot_be_pushed(self):
        self.grant_push()
        self.write("app.txt", "accepted\n")
        self.accept("u1", "app.txt")
        self.write("app.txt", "changed after acceptance\n")
        self.commit("Different content", "app.txt")
        self.assertEqual(publish.push(self.ws), (False, publish.UNACCEPTED))

    def test_secret_deleted_before_tip_is_still_blocked(self):
        fake = "ghp_" + "test" * 8
        self.write("app.txt", fake + "\n")
        self.commit("Intermediate change", "app.txt")
        self.accepted_commit()
        self.grant_push()
        ok, message = publish.push(self.ws)
        self.assertFalse(ok)
        self.assertIn(publish.SECRET, message)
        self.assertIn("app.txt", message)
        self.assertNotIn(fake, message)
        self.assertEqual(self.remote_ref(), self.base)

    def test_secret_formats_and_quoted_literals(self):
        values = (
            "-----BEGIN OPENSSH PRIVATE KEY-----", "sk-" + "x9" * 16, "github_pat_" + "a1" * 16,
            "AKIA" + "A1" * 8, "AIza" + "a" * 35, "xoxb-1234567890-abcdef",
            "glpat-" + "x9" * 10, "eyJhbGciOiJIUzI1NiJ9.eyJ1aWQiOjF9.ZmFrZS1zaWduYXR1cmU",
            "https://user:pass@example.invalid/path", """'api_key': 'bT3m8rQ2j4sX9V7P'""",
            "password = \"p8'V7u96U2mNsYjL\"",
        )
        for data in values:
            with self.assertRaisesRegex(publish.PublishError, "settings.txt") as caught:
                publish._scan(data.encode(), "settings.txt")
            self.assertNotIn(data, str(caught.exception))
        publish._scan(b'token = "your-api-key-1234567890"\npassword = "password1234567890"\n'
                      b'api_key = "${SERVICE_TOKEN_2026}"\nsecret = "abc123abc123abc123"', "example.txt")
        with self.assertRaises(publish.PublishError) as caught:
            publish._scan(values[1].encode(), f"{values[1]}.txt")
        self.assertNotIn(values[1], str(caught.exception))

    def test_repository_head_passes_secret_scan(self):
        root = SCRIPTS.parents[2]
        git = ["git", "-C", str(root)]
        env = publish._env(root)
        fixtures = {
            "tests/test_connect_ai.py", "tests/test_doctor.py", "tests/test_long_output.py", "tests/test_memory_audit.py",
            "tests/test_read_quota.py", "tests/test_receipt.py", "tests/test_relay_publish.py", "tests/test_run.py",
            "tests/test_updater.py",
        }
        tree = publish._output(self.run([*git, "ls-tree", "-rz", "HEAD"], self.root, env))
        files = []
        for entry in tree.split(b"\0")[:-1]:
            meta, path = entry.split(b"\t", 1)
            _, kind, oid = meta.split()
            if kind == b"blob" and os.fsdecode(path) not in fixtures:
                files.append((path, oid))
        data = b"".join(oid + b"\n" for _, oid in files)
        blobs = BytesIO(publish._output(self.run([*git, "cat-file", "--batch"], self.root, env, data=data)))
        for path, oid in files:
            found, kind, length = blobs.readline().split()
            blob = blobs.read(int(length))
            name = os.fsdecode(path)
            with self.subTest(name=name):
                self.assertEqual((found, kind, blobs.read(1)), (oid, b"blob", b"\n"))
                self.assertFalse(publish._secret_path(name))
                publish._scan(path, name)
                publish._scan(blob, name)

    def test_remote_rewind_cannot_expand_the_checked_range(self):
        checked_base = self.accepted_commit()
        self.git("push", "origin", "main")
        self.write("app.txt", "second review\n")
        self.accept("u2", "app.txt")
        self.commit("Second reviewed change", "app.txt")
        self.grant_push()
        prepared = publish.Repository.recheck

        def rewind(repo):
            prepared(repo)
            self.git("update-ref", "refs/heads/main", self.base, checked_base, cwd=self.remote)

        with patch.object(publish.Repository, "recheck", rewind):
            self.assertEqual(publish.push(self.ws), (False, publish.PUSH_UNCONFIRMED))
        self.assertEqual(self.remote_ref(), self.base)

    def test_release_requires_clean_tree_and_pushed_commit(self):
        self.accepted_commit()
        self.grant_release()
        self.assertEqual(publish.release(self.ws, "1.2.3", ""), (False, publish.UNPUSHED))
        self.git("push", str(self.remote), "main")
        self.write("draft.txt", "local draft\n")
        self.assertFalse(publish.release(self.ws, "1.2.3", "")[0])
        self.assertEqual(self.remote_ref("refs/tags/v1.2.3"), "")
        self.assertEqual(self.count("push"), 0)

    def test_release_never_reuses_an_unrelated_tag_at_the_same_commit(self):
        self.git("tag", "v1.2.3")
        self.grant_release()
        self.assertEqual(publish.release(self.ws, "1.2.3", ""), (False, publish.TAG_EXISTS))
        self.git("push", str(self.remote), "refs/tags/v1.2.3")
        self.git("tag", "-d", "v1.2.3")
        self.assertEqual(publish.release(self.ws, "1.2.3", ""), (False, publish.TAG_EXISTS))
        self.assertEqual(self.remote_ref("refs/tags/v1.2.3"), self.base)
        self.assertEqual(self.count("push"), 0)

    def test_released_version_is_refused_on_a_new_commit(self):
        self.grant_release()
        self.assertEqual(publish.release(self.ws, "1.2.3", "Allow basic auth"), (True, "The release was created."))
        self.accepted_commit()
        self.git("push", str(self.remote), "main")
        self.assertEqual(publish.release(self.ws, "1.2.3", "New notes"), (False, publish.VERSION_EXISTS))
        self.assertEqual(self.remote_ref("refs/tags/v1.2.3^{}"), self.base)
        self.assertEqual((self.root / "release-v1.2.3").read_text(encoding="utf-8"), "Allow basic auth")

    def test_release_revocation_after_tag_and_recovery_after_lost_response(self):
        self.grant_release()
        tag_ref = "refs/tags/v1.2.3"

        def revoke(args, result):
            if args[:2] == ["git", "push"] and args[-1].endswith(":" + tag_ref):
                self.assertEqual(result.returncode, 0, result.stderr)
                relay_state.set_mode(self.ws, "auto")
            return result

        self.after_command = revoke
        self.assertEqual(publish.release(self.ws, "1.2.3", "Notes"), (False, publish.RELEASE_PERMISSION))
        first_tag = self.remote_ref(tag_ref)
        self.assertTrue(first_tag)
        self.assertFalse((self.root / "release-v1.2.3").exists())
        relay_state.set_mode(self.ws, "full")
        (self.root / "lose-response").touch()
        self.assertTrue(publish.release(self.ws, "1.2.3", "- Notes")[0])
        self.assertEqual(publish.release(self.ws, "1.2.3", "Different notes"), (True, "The release already exists."))
        self.assertEqual((self.root / "release-v1.2.3").read_text(encoding="utf-8"), "- Notes")
        self.assertEqual(self.count("push"), 1)
        self.assertEqual(self.remote_ref(tag_ref), first_tag)
        self.assertEqual(self.remote_ref(tag_ref + "^{}"), self.base)
        self.assertEqual((self.root / "gh.calls").read_text().splitlines().count("create v1.2.3"), 1)


if __name__ == "__main__":
    unittest.main()
