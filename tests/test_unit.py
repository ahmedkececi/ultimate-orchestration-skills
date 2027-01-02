"""One command per end of a delegated unit."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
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

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_resolve_lanes import REPO_ROOT, SCRIPTS_DIR, authorized_lane, fresh_state, profile_text, resolve_lanes  # noqa: E402
import read_quota
import reject_tracker
import shared_quota

MODEL = "gpt-6.2-sol"
START = ["start", "--unit", "u1", "--role", "coding", "--unit-size", "m"]
FINISH = ["finish", "--unit", "u1", "--result"]
CHECK = shlex.join([sys.executable, "-B", "-c", "print('private check')"])


class Workspace(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.shared = self.root / "private/shared.json"
        env = patch.dict(os.environ, ORCHESTRATION_SHARED_QUOTA=str(self.shared),
                         CODEX_HOME=str(self.root / "empty"))
        env.start()
        self.addCleanup(env.stop)
        self.ws = self.project("one")
        self.log = self.ws / ".orchestration/units.jsonl"
        self.state = self.ws / resolve_lanes.WORKSPACE_STATE

    def project(self, name, pct=20):
        ws = self.root / name
        (ws / ".orchestration").mkdir(parents=True)
        lane = authorized_lane(MODEL, "high", "codex", roles=["coding", "review"])
        (ws / resolve_lanes.WORKSPACE_PROFILE).write_text(profile_text(lane), encoding="utf-8")
        state = fresh_state(datetime.now(timezone.utc).isoformat(), five_hour_pct=pct)
        (ws / resolve_lanes.WORKSPACE_STATE).write_text(json.dumps({"codex": state}), encoding="utf-8")
        return ws

    def enable(self):
        with redirect_stdout(io.StringIO()):
            shared_quota.main(["enable"])

    def read(self, path):
        return json.loads(path.read_text(encoding="utf-8"))


class QuotaTests(Workspace):
    def test_local_gemini_answer_is_dropped_if_the_login_changes(self):
        import unit

        with patch.object(unit, "login_of", side_effect=["gemini||a", "gemini||b"]), \
                patch.object(unit.live_quota, "nearby", return_value={"five_hour_pct": 97}), \
                patch.object(unit, "store_reading") as store:
            unit.keep_fresh(self.ws, "gemini", ask=False)
            store.assert_not_called()


    def test_switching_back_asks_once_even_if_the_login_is_not_due(self):
        import unit

        other = self.project("two")
        readings = iter(((10, 3), (80, 2), (12, 1)))

        def read(ws, pool):
            pct, age = next(readings)
            return read_quota.read_manual(pool, five_hour=pct, now=datetime.now(timezone.utc) - timedelta(seconds=age))

        with patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(self.root)), \
                patch.object(unit, "read_pool", side_effect=read) as ask:
            for account, pct in (("a", 10), ("b", 80), ("a", 12)):
                (self.root / ".claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": account}}))
                unit.keep_fresh(self.ws, "claude", ask=False)
                for ws in (self.ws, other, self.ws):
                    unit.keep_fresh(ws, "claude")
                    self.assertEqual(self.read(ws / resolve_lanes.WORKSPACE_STATE)["claude"]["five_hour_pct"], pct)
            self.assertEqual(ask.call_count, 3)


class SharedTests(Workspace):
    def test_standalone_cancel_and_burn_release_shared_hold(self):
        self.enable()
        for uid in ("cancel", "complete"):
            resolve_lanes.resolve_from_paths(workspace=self.ws, unit_size="m", unit=uid)
            self.assertEqual(len(self.read(self.shared)["reservations"]), 1)
            if uid == "cancel":
                resolve_lanes.cancel_unit(self.state, unit=uid)
            else:
                resolve_lanes.record_burn(self.state, unit=uid, after_5h=24, after_weekly=32)
            self.assertEqual([r["status"] for r in self.read(self.shared)["reservations"].values()],
                             [] if uid == "cancel" else ["finished"])

    def test_shared_finish_uses_the_saved_boundary_before_and_after_burn(self):
        self.enable()
        other = self.project("two", 80)
        now = datetime.now(timezone.utc)
        finish = now + timedelta(minutes=1)
        later = finish + timedelta(seconds=30)
        resolve_lanes.resolve_from_paths(workspace=self.ws, unit_size="m", unit="job", now=now)
        resolve_lanes.mark_unit_finished(self.state, unit="job", finished_at=finish.isoformat(), now=later)
        with self.subTest(reading="after finish"):
            self.assertEqual(shared_quota.others(other, "codex", later, source_time=later)["units"], 0)
        resolve_lanes.record_burn(self.state, unit="job", after_5h=24, after_weekly=32, now=later)
        with self.subTest(reading="before finish"):
            report = resolve_lanes.resolve_from_paths(workspace=other, unit_size="m", now=later)
            self.assertFalse(report["decision"]["can_start"])
        row, = self.read(self.shared)["reservations"].values()
        self.assertEqual(datetime.fromisoformat(row["expires"]), finish + shared_quota.FINISHED_TTL)

    def test_external_projection_and_unreadable_store(self):
        self.enable()
        other = self.project("two")
        shared_quota.reserve(other, "codex", "other", 8, 3)
        options = dict(workspace=self.ws, candidate=MODEL + ":high", unit_size="m")
        row = resolve_lanes.resolve_from_paths(**options)["candidate"]
        self.assertIn("another project reserved 8%", " ".join(row["reasons"]))
        self.assertEqual(row["projected_five_hour_pct"], 35)
        self.shared.write_text("{", encoding="utf-8")
        with self.assertRaises(ValueError):
            resolve_lanes.resolve_from_paths(**options, unit="new")
        self.assertNotIn("_pending", self.read(self.state))

    def test_shared_hold_explains_a_blocked_recommendation(self):
        self.enable()
        other = self.project("busy", 80)
        shared_quota.reserve(self.ws, "codex", "other", 8, 3)
        report = resolve_lanes.resolve_from_paths(workspace=other, unit_size="s")
        self.assertFalse(report["decision"]["can_start"])
        self.assertIn("another project reserved 8%", resolve_lanes.render_markdown(report))

    def test_two_projects_cannot_both_pass(self):
        self.enable()
        workspaces = [self.project(name, 81) for name in ("left", "right")]
        cmd = [sys.executable, "-I", "-B", str(SCRIPTS_DIR / "resolve_lanes.py"), "--unit", "same",
               "--role", "coding", "--unit-size", "m", "--format", "json"]
        processes = [subprocess.Popen(cmd, cwd=ws, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for ws in workspaces]
        results = [proc.communicate(timeout=60) for proc in processes]
        self.assertEqual([proc.returncode for proc in processes], [0, 0], results)
        reports = [json.loads(out) for out, _ in results]
        self.assertEqual(sum(r["decision"]["can_start"] for r in reports), 1)
        self.assertEqual(sum("_pending" in self.read(ws / resolve_lanes.WORKSPACE_STATE) for ws in workspaces), 1)
        self.assertEqual(len(self.read(self.shared)["reservations"]), 1)

    def test_failed_local_write_releases_shared_hold(self):
        self.enable()
        with patch.object(resolve_lanes, "_write_json_atomic", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                resolve_lanes.resolve_from_paths(workspace=self.ws, unit_size="m", unit="u1")
        self.assertFalse(self.read(self.shared)["reservations"])


class UnitWorkspace(Workspace):
    def setUp(self):
        super().setUp()
        # Reuse the checkout's committed tree as a detached base in a private work directory.
        subprocess.run(["git", "init", "-q"], cwd=self.ws, check=True)
        objects = subprocess.check_output(["git", "rev-parse", "--git-path", "objects"], cwd=REPO_ROOT, text=True)
        (self.ws / ".git/objects/info/alternates").write_bytes(
            ((REPO_ROOT / objects.strip()).resolve().as_posix() + "\n").encode("utf-8"))
        self.base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True).strip()
        (self.ws / ".git/HEAD").write_bytes((self.base + "\n").encode("ascii"))
        subprocess.run(["git", "read-tree", "--reset", "-u", "HEAD"], cwd=self.ws, check=True)
        self.path = self.ws / ".orchestration/receipts/u1.json"

    def cli(self, *args, ok=True):
        import unit
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code = unit.main(["--workspace", str(self.ws), *args])
        self.assertEqual(code == 0, ok, out.getvalue())
        return out.getvalue()


class UnitTests(UnitWorkspace):
    def test_start_explains_missing_first_commit(self):
        empty = self.project("empty")
        subprocess.run(["git", "init", "-q"], cwd=empty, check=True)
        self.assertIn("git commit", self.cli(*START, "--workspace", str(empty), ok=False))

    def test_start_explains_missing_profile(self):
        (self.ws / resolve_lanes.WORKSPACE_PROFILE).unlink()
        self.assertIn("$qb-sol", self.cli(*START, ok=False))

    def test_ownership_matches_both_unicode_forms(self):
        import receipt
        self.assertTrue(receipt.owns("güneş/file", ["gu\u0308nes\u0327"]))
        self.assertTrue(receipt.owns("gu\u0308nes\u0327/file", ["güneş"]))
        self.cli(*START, "--owns", "gu\u0308nes\u0327")
        second = [*START[:2], "u2", *START[3:], "--owns", "güneş/file"]
        self.assertIn("conflict", self.cli(*second, ok=False))
        (self.ws / "güneş").mkdir()
        (self.ws / "güneş/file").write_text("new")
        self.cli(*FINISH, "accepted", "--check", CHECK)

    def test_finish_refuses_shell_words_before_recording_finish(self):
        self.cli(*START)
        text = self.cli(*FINISH, "accepted", "--check", CHECK, "--check", "true && false", ok=False)
        self.assertIn("Repeat --check", text)
        self.assertEqual(text.strip(), "Repeat --check for each command, or use sh -c '...'.")
        self.assertFalse(self.path.exists())
        self.assertEqual(len(self.log.read_text().splitlines()), 1)

    def test_finish_shows_redacted_failure_tail(self):
        self.cli(*START)
        (self.ws / "fail.py").write_text("for i in range(20): print('line', i)\nprint('token=private-value')\nexit(1)")
        check = shlex.join([sys.executable, "fail.py"])
        text = self.cli(*FINISH, "accepted", "--check", check, ok=False)
        self.assertIn("line 6\nline 7", text)
        self.assertIn("line 19\n[REDACTED]", text)
        self.assertNotIn("line 5", text)
        self.assertNotIn("private-value", text)

    def test_proof_ignores_only_unchanged_files_outside_ownership(self):
        (self.ws / "README.md").write_text("draft")
        (self.ws / "LICENSE").unlink()
        (self.ws / "notes").write_text("mine")
        (self.ws / "owned").write_text("started")
        answer = self.cli(*START, "--owns", "owned")
        proof = [sys.executable, "-I", "-B", str(SCRIPTS_DIR / "receipt.py"), "run", "--unit", "u1",
                 "--base", self.base, "--owned", "owned", "--check", CHECK]
        result = subprocess.run(proof, cwd=self.ws, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Already changed: 4", answer)
        self.cli(*FINISH, "accepted")
        self.assertEqual(list(self.read(self.path)["fingerprints"]), ["owned"])

    def test_proof_matches_the_units_unicode_paths(self):
        import receipt
        (self.ws / "notes").write_text("mine")
        self.cli(*START, "--owns", "gu\u0308nes\u0327")
        with redirect_stdout(io.StringIO()):
            code = receipt.main(["--workspace", str(self.ws), "run", "--unit", "u1", "--base", self.base,
                                 "--owned", "güneş", "--check", CHECK])
        self.assertEqual(code, 0)
        self.cli(*FINISH, "accepted")

    def test_a_nested_repository_does_not_stop_the_start(self):
        nested = self.ws / "vendor/tool"
        nested.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(nested)], check=True)
        (nested / "file").write_text("mine")
        (self.ws / "owned").write_text("started")
        self.cli(*START, "--owns", "owned")
        # It cannot be compared, so it still needs a decision.
        self.assertIn("vendor/tool", self.cli(*FINISH, "accepted", "--check", CHECK, ok=False))

    def test_deleted_file_replaced_by_a_directory_before_start(self):
        path = self.ws / "LICENSE"
        path.unlink()
        path.mkdir()
        (path / "draft").write_text("mine")
        self.cli(*START, "--owns", "src")
        self.cli(*FINISH, "accepted", "--no-receipt", "read only")

    def test_restoring_a_dirty_file_and_removing_a_draft_count(self):
        path = self.ws / "LICENSE"
        original = path.read_bytes()
        path.unlink()
        (self.ws / "notes").write_text("mine")
        self.cli(*START, "--owns", "src")
        path.write_bytes(original)
        (self.ws / "notes").unlink()
        self.cli(*FINISH, "accepted", "--check", CHECK, ok=False)
        self.assertEqual(self.read(self.path)["outside_owned"], ["LICENSE", "notes"])

    def test_staged_file_uses_the_git_blob_and_many_drafts_take_no_extra_git_calls(self):
        import receipt
        import unit
        (self.ws / "large").write_bytes(b"x" * 1024 * 1024)
        receipt.git(self.ws, "add", "--", "large")
        for i in range(1000):
            (self.ws / f"draft-{i}").write_text("draft")
        with patch.object(receipt, "fingerprint", wraps=receipt.fingerprint) as read, \
                patch.object(receipt, "git", wraps=receipt.git) as git:
            self.cli(*START, "--owns", "src")
            item = unit.load_units(self.log)["u1"]
            self.assertEqual(unit.unit_changes(self.ws, item)[0], {})
            self.assertLess(git.call_count, 15)
            self.assertNotIn("large", [call.args[1] for call in read.call_args_list])

    def test_empty_ownership_cannot_prove_edits(self):
        import receipt
        (self.ws / "draft").write_text("earlier")
        self.cli(*START)
        (self.ws / "new").write_text("worker")
        self.assertIn("Outside owned paths", self.cli(*FINISH, "accepted", "--check", CHECK, ok=False))
        data = receipt.read_receipt(self.path, "u1")
        self.assertEqual(data["outside_owned"], ["new"])
        # Old receipts with no owned paths had no outside list entries.
        data.update(outside_owned=[], verdict="proven")
        self.path.write_text(json.dumps(data))
        self.assertEqual(receipt.read_receipt(self.path, "u1"), data)
        self.cli(*FINISH, "accepted", "--check", CHECK, ok=False)

    def test_review_path_categories(self):
        import unit
        item = {"lane": {"model": MODEL}}
        groups = {
            "required": ("session.ts", "middleware.ts", "stripe.ts", "prisma/schema.prisma", "firestore.rules",
                         "Dockerfile", ".gitlab-ci.yml", ".codex/hooks.json", ".agents/hooks.json",
                         ".orchestration/action-gate.json", "api/crypto.ts", "refreshToken.ts", "webhooks/index.js",
                         "secrets.py", "data.sql", "supabase/config.toml", "docker-compose.dev.yml", "fly.toml",
                         "vercel.json", "netlify.toml", ".npmrc", ".git/hooks/pre-commit", ".claude/hooks/x.py",
                         "src/token/session/secret.py", r"src\db\schema.sql"),
            "recommended": ("package.json", "app/pyproject.toml"),
            "not-required": ("src/hooks/useCart.ts", "PaymentButton.css", "login-bg.svg", "tokens.css",
                             "tokenizer.py", "package-lock.json", "poetry.lock", "yarn.lock", "pnpm-lock.yaml"),
        }
        for state, paths in groups.items():
            for path in paths:
                with self.subTest(path=path):
                    details = unit.review_details(self.ws, item, [path])
                    self.assertEqual(details["review_state"], state)
                    self.assertEqual(details["review_required"], state == "required")

    def test_sensitive_file_matches_words_within_path_parts(self):
        import unit
        cases = {
            True: ("src/login.py", "src/payment.py", "src/LoginForm.tsx", "lib/payment_service.rb",
                   "db/migration.sql", "db/migrate/1_users.rb", "src/signOut.ts", "lib/paymentService.rb", "src/OAuthCallback.tsx", "src/JWTAuth.ts",
                   "src/oauth2.py", "src/signIn.ts", "src/sign-up/form.tsx", "src/log_in.py", "src/sign.in",
                   "src/éLogin form.tsx", "src/réglage login.py", "src/hooks/pre-commit", "src/hooks.py",
                   ".githooks/pre-commit", ".githooks.py", ".GitHub/Workflows/check.yml", ".claude/settings.local.json",
                   "db/MiGRaTions/read.sql"),
            False: ("src/author.py", "authors/list.py", "src/tokenizer.py", "src/blogin.py", "src/paymentless.py",
                    "db/immigrations.py", "src/useHooks.ts", "src/ui-hooks/index.ts", "src/use.hooks",
                    "src/sign/in.ts", "src/prélogin.py"),
        }
        for sensitive, paths in cases.items():
            for name in paths:
                with self.subTest(name=name):
                    self.assertEqual(unit.sensitive_file([name]), name if sensitive else None)

    def test_finish_requires_independent_review_for_login_changes(self):
        self.cli(*START, "--owns", "src")
        path = self.ws / "src/login.py"
        path.parent.mkdir(exist_ok=True)
        path.write_text("new")
        result = subprocess.run([sys.executable, "-I", "-B", str(SCRIPTS_DIR / "unit.py"),
                                 *FINISH, "accepted", "--check", CHECK],
                                cwd=self.ws, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Sensitive file 'src/login.py' needs independent review.", result.stderr)

    def test_dirty_sensitive_file_changed_again_is_reported(self):
        draft = self.ws / "auth.py"
        draft.write_text("mine")
        (self.ws / "notes").write_text("keep")
        self.cli(*START, "--owns", "src")
        draft.write_text("edit")
        self.cli(*FINISH, "accepted", "--check", CHECK, ok=False)
        self.assertEqual(self.read(self.path)["outside_owned"], ["auth.py"])
        self.assertIn("Sensitive file: 'auth.py'", self.cli("show", "u1"))

    def test_staged_delete_with_an_untracked_replacement_is_still_checked(self):
        import receipt
        receipt.git(self.ws, "update-index", "--force-remove", "--", "LICENSE")
        self.cli(*START, "--owns", "src")
        (self.ws / "LICENSE").write_text("changed")
        self.cli(*FINISH, "accepted", "--check", CHECK, ok=False)
        self.assertEqual(self.read(self.path)["outside_owned"], ["LICENSE"])

    def test_mode_changes_on_dirty_files_count(self):
        if os.name == "nt":
            return
        path = self.ws / "LICENSE"
        path.chmod(path.stat().st_mode ^ 0o111)
        draft = self.ws / "notes"
        draft.write_text("mine")
        self.cli(*START, "--owns", "src")
        draft.chmod(draft.stat().st_mode ^ 0o111)
        self.cli(*FINISH, "accepted", "--check", CHECK, ok=False)
        self.assertEqual(self.read(self.path)["outside_owned"], ["notes"])

    def test_launch_marks_shared_reservation_started(self):
        self.enable()
        self.cli(*START)
        self.cli("launched", "--unit", "u1")
        row, = self.read(self.shared)["reservations"].values()
        self.assertEqual(row["status"], "started")

    def test_start_replay_identity_and_path_components(self):
        args = [*START, "--owns", "lib/src", "main", "--candidate", MODEL + ":high"]
        answer = self.cli(*args)
        self.assertLessEqual(len(answer.splitlines()), 8, answer)
        for part in (self.base, "codex runner", MODEL, "high", "u1"):
            self.assertIn(part, answer)
        self.assertEqual(self.cli(*args), answer)
        self.cli(*args, "--high-stakes", ok=False)
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        second = [*START[:2], "u2", *START[3:], "--owns"]
        for path in ("lib", "lib/src", "lib/src/x", "./main", "."):
            self.assertIn("conflict", self.cli(*second, path, ok=False))
        self.assertEqual(list(self.read(self.state)["_pending"]), ["u1"])
        self.cli(*second, "lib/src2")

    def test_failed_checks_leave_no_reservation(self):
        self.enable()
        brief = self.ws / ".orchestration/brief.md"
        brief.write_text("private instruction")
        self.cli(*START, "--brief", str(brief), ok=False)
        reject_tracker.set_lock_status(self.ws, target="api", status="LOCKED")
        self.cli(*START, "--target", "API", ok=False)
        self.cli(*START, "--restricted-data", ok=False)
        self.assertNotIn("_pending", self.read(self.state))
        self.assertFalse(self.read(self.shared)["reservations"])
        self.assertFalse(self.log.exists())

    def test_shared_hold_explains_a_refusal_and_bad_state_blocks_replay(self):
        self.enable()
        self.cli(*START)
        shared_quota.reserve(self.project("two"), "codex", "other", 80, 3)
        self.assertIn("another project reserved 80%", self.cli(*START[:2], "u2", *START[3:], ok=False))
        self.shared.write_text("{")
        self.cli(*START, ok=False)
        self.assertEqual(list(self.read(self.state)["_pending"]), ["u1"])

    def test_named_account_holds_only_its_shared_login(self):
        self.enable()
        self.state.write_text(json.dumps({"codex-work": self.read(self.state)["codex"]}))
        answer = self.cli(*START, "--candidate", MODEL + ":high", "--account", "codex-work")
        self.assertIn("Account: codex-work", answer)
        other = self.project("two")
        now = datetime.now(timezone.utc)
        self.assertEqual(shared_quota.others(other, "codex-work", now)["units"], 1)
        self.assertEqual(shared_quota.others(other, "codex", now)["units"], 0)
        self.cli(*FINISH, "cancelled")
        self.assertFalse(self.read(self.shared)["reservations"])

    def test_target_defaults_to_unit_and_no_receipt_is_recorded(self):
        reject_tracker.set_lock_status(self.ws, target="U1", status="PARKED")
        self.cli(*START, ok=False)
        brief = self.ws / ".orchestration/brief.md"
        brief.write_text("Target: review\nGoal: Faster search\nPrivate material\nSTATUS:\nRESULT:\nEVIDENCE:\nNOT DONE:\n")
        self.cli(*START, "--brief", str(brief))
        self.assertEqual(json.loads((self.ws / ".orchestration/units.jsonl").read_text().splitlines()[0])["goal"], "Faster search")
        self.cli(*FINISH, "accepted", "--no-receipt", "read only")
        self.assertIn("read only", self.cli("show", "u1"))
        self.assertNotIn("Private material", self.log.read_text())
        self.assertNotIn("reservations", self.read(self.state)["_pending"]["u1"])

    def test_locked_target_needs_both_registry_and_brief_approval(self):
        reject_tracker.set_lock_status(self.ws, target="api", status="LOCKED")
        brief = self.ws / ".orchestration/brief.md"
        brief.write_text(f"Target: api\nOperator approval: {reject_tracker.local_today()}\n"
                         "STATUS:\nRESULT:\nEVIDENCE:\nNOT DONE:\n")
        self.cli(*START, "--brief", str(brief), ok=False)
        reject_tracker.approve_target(self.ws, target="api")
        self.cli(*START, "--target", "api", ok=False)
        self.cli(*START, "--brief", str(brief))

    def test_retry_uses_the_refresh_saved_before_burn(self):
        self.cli(*START)
        args = [*FINISH, "accepted", "--no-receipt", "review"]

        def reading(home, now, **kwargs):
            return read_quota.read_manual("codex", five_hour=25, weekly=31, now=now)

        with patch.object(read_quota, "read_codex", side_effect=reading) as probe:
            with patch.object(resolve_lanes, "record_burn", side_effect=OSError("interrupted")):
                self.cli(*args, ok=False)
            self.assertIn("recorded burn", self.cli(*args))
            self.assertEqual(probe.call_count, 1)
        self.assertIn("already complete", self.cli(*args))
        self.assertEqual(len(self.read(self.ws / ".orchestration/lane-outcomes.json")), 1)
        row, = self.read(self.ws / ".orchestration/lane-outcomes.json")
        self.assertEqual(row.get("size"), "m")

    def expire(self, uid):
        state = self.read(self.state)
        created = datetime.now(timezone.utc) - timedelta(hours=50)
        state["_pending"][uid]["created_at"] = created.isoformat()
        self.state.write_text(json.dumps(state))

    def test_expired_snapshot_does_not_block_finish_or_reuse_of_paths(self):
        self.enable()
        for result, options in (("accepted", ["--no-receipt", "review"]),
                                ("rejected", ["--reject-type", "env", "--reason", "offline"]),
                                ("cancelled", [])):
            with self.subTest(result=result):
                self.cli(*START[:2], result, *START[3:], "--owns", result)
                self.expire(result)
                when = resolve_lanes.format_iso_precise(datetime.now(timezone.utc) - timedelta(hours=1))
                args = ["finish", "--unit", result, "--result", result, "--finished-at", when, *options]
                self.assertIn("burn expired", self.cli(*args))
                row, = json.loads(self.cli("show", result, "--format", "json"))
                self.assertEqual((row["status"], row["finished_at"], row["event"]), (result, when, "closed"))
                self.assertNotIn(result, self.read(self.state).get("_pending", {}))
                self.assertFalse(self.read(self.shared)["reservations"])
        self.cli(*START, "--owns", "accepted", "rejected", "cancelled")

    def test_finish_after_standalone_quota_settlement(self):
        for uid, result in (("cancel", "cancelled"), ("burn", "accepted")):
            with self.subTest(uid=uid):
                self.cli(*START[:2], uid, *START[3:], "--owns", uid)
                args = ["finish", "--unit", uid, "--result", result]
                if uid == "cancel":
                    resolve_lanes.cancel_unit(self.state, unit=uid)
                else:
                    resolve_lanes.record_burn(self.state, unit=uid, after_5h=24, after_weekly=32)
                    args.extend(["--check", CHECK])
                state = self.state.read_bytes()
                self.assertIn("burn already settled", self.cli(*args))
                self.assertIn("already complete", self.cli(*args))
                self.assertEqual(self.state.read_bytes(), state)
                self.assertIn(f"{uid} {result}", self.cli("resume"))
        self.cli(*START, "--owns", "cancel", "burn")

    def test_expired_burn_retry_keeps_the_result(self):
        self.cli(*START)
        args = [*FINISH, "accepted", "--no-receipt", "review"]
        self.assertIn("burn pending", self.cli(*args))
        self.expire("u1")
        before = self.log.read_bytes()
        self.assertIn("burn expired", self.cli(*args))
        self.assertNotIn("burn pending", self.cli("resume"))
        self.assertEqual(before, self.log.read_bytes())

    def test_a_review_can_acknowledge_the_saved_checks(self):
        self.cli(*START, "--owns", "review.snap")
        (self.ws / "review.snap").write_text("new")
        self.cli(*FINISH, "accepted", "--check", CHECK, ok=False)
        data = self.read(self.path)
        self.cli(*FINISH, "accepted", "--accept-flag", data["flags"][0]["id"], "--reason", "verified")
        self.assertEqual(self.read(self.path)["checks"], data["checks"])

    def start_pair(self):
        self.cli(*START, "--owns", "a.txt")
        self.cli(*START[:2], "u2", *START[3:], "--owns", "b.txt")
        for name in ("a.txt", "b.txt"):
            (self.ws / name).write_text("first")

    def accept_pair(self, order):
        self.start_pair()
        names = {"u1": "a.txt", "u2": "b.txt"}
        for uid in order:
            self.cli("finish", "--unit", uid, "--result", "accepted", "--check", CHECK)
            data = self.read(self.path.with_name(uid + ".json"))
            self.assertEqual(data["other_units"], {names[other]: other for other in names if other != uid})
            self.assertEqual(data["outside_owned"], [])
            self.assertEqual(list(data["fingerprints"]), [names[uid]])
        (self.ws / "b.txt").write_text("second")
        rows = json.loads(self.cli("resume", "--format", "json"))
        self.assertEqual([(r["status"], r["changed"]) for r in rows], [("accepted", []), ("stale", ["b.txt"])])
        check = ["python3", "-I", "-B", str(SCRIPTS_DIR / "receipt.py"), "check", "--unit"]
        self.assertEqual(shlex.split(rows[1]["next"]), [*check, "u2"])
        result = subprocess.run([*check, "u1"], cwd=self.ws, capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), "valid")

    def test_accept_in_start_order(self):
        self.accept_pair(("u1", "u2"))

    def test_accept_in_reverse_order(self):
        self.accept_pair(("u2", "u1"))

    def start_during_sibling_edit(self):
        self.cli(*START, "--owns", "a.txt")
        (self.ws / "a.txt").write_text("first")
        self.cli(*START[:2], "u2", *START[3:], "--owns", "b.txt")
        (self.ws / "a.txt").write_text("second")
        (self.ws / "b.txt").write_text("done")

    def test_dirty_file_still_belongs_to_open_sibling(self):
        self.start_during_sibling_edit()
        self.cli("finish", "--unit", "u2", "--result", "accepted", "--check", CHECK)
        data = self.read(self.path.with_name("u2.json"))
        self.assertEqual(data["other_units"], {"a.txt": "u1"})
        self.assertEqual(data["outside_owned"], [])

    def test_dirty_file_still_belongs_to_accepted_sibling_in_both_proofs(self):
        import receipt
        self.start_during_sibling_edit()
        self.cli(*FINISH, "accepted", "--check", CHECK)
        with redirect_stdout(io.StringIO()):
            code = receipt.main(["--workspace", str(self.ws), "run", "--unit", "u2", "--base", self.base,
                                 "--owned", "b.txt", "--check", CHECK])
        self.assertEqual(code, 0)
        data = self.read(self.path.with_name("u2.json"))
        self.assertEqual(data["other_units"], {"a.txt": "u1"})
        self.assertEqual(data["outside_owned"], [])
        self.cli("finish", "--unit", "u2", "--result", "accepted")

    def test_restoring_an_earlier_owners_proof_still_counts(self):
        self.cli(*START, "--owns", "a.txt")
        (self.ws / "a.txt").write_text("first")
        self.cli(*FINISH, "accepted", "--check", CHECK)
        (self.ws / "a.txt").write_text("draft")
        self.cli(*START[:2], "u2", *START[3:], "--owns", "b.txt")
        (self.ws / "a.txt").write_text("first")
        self.cli("finish", "--unit", "u2", "--result", "accepted", "--check", CHECK, ok=False)
        self.assertEqual(self.read(self.path.with_name("u2.json"))["outside_owned"], ["a.txt"])

    def test_unowned_change_blocks_both_units(self):
        self.start_pair()
        (self.ws / "c.txt").write_text("unowned")
        for uid in ("u1", "u2"):
            with self.subTest(uid=uid):
                self.cli("finish", "--unit", uid, "--result", "accepted", "--check", CHECK, ok=False)
                self.assertEqual(self.read(self.path.with_name(uid + ".json"))["outside_owned"], ["c.txt"])

    def test_closed_units_only_cover_files_still_matching_accepted_proof(self):
        self.cli(*START[:2], "a", *START[3:], "--owns", "payments")
        self.cli("finish", "--unit", "a", "--result", "cancelled")
        self.cli(*START[:2], "b", *START[3:], "--owns", "rejected")
        self.cli("finish", "--unit", "b", "--result", "rejected", "--reject-type", "env", "--reason", "offline")
        self.cli(*START[:2], "c", *START[3:], "--owns", "pkg")
        (self.ws / "pkg").mkdir()
        for name in ("same", "changed"):
            (self.ws / "pkg" / name).write_text("first")
        self.cli("finish", "--unit", "c", "--result", "accepted", "--check", CHECK)
        self.cli(*START, "--owns", "docs")
        (self.ws / "payments").mkdir()
        outside = ["payments/charge.py", "pkg/changed", "pkg/new", "rejected"]
        for name in [*outside, "docs/new.txt"]:
            (self.ws / name).write_text("second")
        self.cli(*FINISH, "accepted", "--check", CHECK, ok=False)
        data = self.read(self.path)
        self.assertEqual(data["outside_owned"], outside)
        self.assertEqual(data["other_units"], {"pkg/same": "c"})

    def test_review_ignores_changes_in_another_units_directory(self):
        self.cli(*START, "--owns", "review.snap")
        self.cli(*START[:2], "u2", *START[3:], "--owns", "pkg")
        (self.ws / "review.snap").write_text("new")
        self.cli(*FINISH, "accepted", "--check", CHECK, ok=False)
        data = self.read(self.path)
        (self.ws / "pkg").mkdir()
        (self.ws / "pkg/other.snap").write_text("new")
        self.cli(*FINISH, "accepted", "--accept-flag", data["flags"][0]["id"], "--reason", "verified")
        self.assertEqual(self.read(self.path)["checks"], data["checks"])
        self.assertEqual(self.read(self.path)["other_units"], {"pkg/other.snap": "u2"})

    def test_finished_owner_and_read_only_unit(self):
        self.cli(*START, "--owns", "a.txt")
        (self.ws / "a.txt").write_text("new")
        self.cli(*FINISH, "accepted", "--check", CHECK)
        self.cli(*START[:2], "u2", *START[3:], "--owns", "b.txt")
        self.cli("finish", "--unit", "u2", "--result", "accepted", "--no-receipt", "review")

    def test_only_overlapping_or_earlier_bases_count(self):
        import receipt
        import unit
        for uid, base in (("earlier", "1" * 40), ("unrelated", "2" * 40), ("running", "3" * 40)):
            unit.append_event(self.log, uid, "started", base=base, owned=[uid])
            if uid != "running":
                unit.append_event(self.log, uid, "finished")
                unit.append_event(self.log, uid, "result", result="accepted")
            (self.ws / uid).write_text("new")
        self.cli(*START, "--owns", "a.txt")
        # A unit opened before start recorded dirty files still checks every change.
        rows = list(map(json.loads, self.log.read_text().splitlines()))
        rows[-1].pop("initial")
        rows[-1].pop("dirty_count")
        self.log.write_text("".join(json.dumps(row) + "\n" for row in rows))
        git = receipt.git

        def history(ws, *args):
            if args[0] == "merge-base" and args[-2:] == ("1" * 40, self.base):
                return b""
            return git(ws, *args)

        with patch.object(receipt, "git", side_effect=history):
            self.cli(*FINISH, "accepted", "--check", CHECK, ok=False)
        data = self.read(self.path)
        self.assertEqual(data["outside_owned"], ["earlier", "unrelated"])
        self.assertEqual(data["other_units"], {"running": "running"})

    def test_finish_timeout_and_next_command(self):
        import receipt
        self.cli(*START)
        with patch.dict(os.environ, GH_TOKEN="private"), patch.object(receipt, "run_check", wraps=receipt.run_check) as run:
            self.cli(*FINISH, "accepted", "--timeout", "4.5", "--check", CHECK)
            run.assert_called_once()
            self.assertEqual(run.call_args.args, (self.ws, shlex.split(CHECK), 4.5))
            self.assertNotIn("GH_TOKEN", run.call_args.kwargs["env"])
        command = self.cli("show", "u1").split("Next: ")[1].strip()
        self.assertEqual(shlex.split(command),
                         ["python3", "-I", "-B", str(SCRIPTS_DIR / "unit.py"), *FINISH, "accepted"])
        subprocess.run(shlex.split(command), cwd=self.ws, capture_output=True, check=True)

    def test_a_new_check_cannot_be_bypassed_by_a_previous_receipt(self):
        self.cli(*START)
        import receipt
        with redirect_stdout(io.StringIO()):
            receipt.main(["--workspace", str(self.ws), "run", "--unit", "u1", "--check", CHECK, "--base", self.base])
        failing = shlex.join([sys.executable, "-B", "-c", "raise SystemExit(1)"])
        self.cli(*FINISH, "accepted", "--check", failing, ok=False)
        self.assertEqual(self.read(self.path)["verdict"], "failed")

    def test_resume_after_rejection_keeps_the_receipt_and_first_delivery(self):
        self.cli(*START)
        import unit
        args = [*FINISH, "rejected", "--reject-type", "impl", "--reason", "failed check",
                "--check", shlex.join([sys.executable, "-B", "-c", "raise SystemExit(1)"])]
        with patch.object(unit.reject_tracker, "record_rejection", side_effect=OSError("interrupted")):
            self.cli(*args, ok=False)
        data = self.read(self.path)
        self.cli(*args)
        self.assertEqual(self.read(self.path), data)
        rows = self.read(self.ws / ".orchestration/lane-outcomes.json")
        self.assertEqual([row["result"] for row in rows], ["fail"])

    def test_interrupted_rejection_does_not_repeat_a_redacted_check(self):
        self.cli(*START)
        import receipt
        args = [*FINISH, "rejected", "--reject-type", "impl", "--reason", "wrong output",
                "--check", CHECK + " --token private-value"]
        with patch.object(receipt, "run_check", wraps=receipt.run_check) as run:
            with patch.object(reject_tracker, "record_rejection", side_effect=OSError("interrupted")):
                self.cli(*args, ok=False)
            self.cli(*args)
            self.assertEqual(run.call_count, 1)
        self.assertNotIn("private-value", self.path.read_text() + self.log.read_text())

    def test_receipt_recovery_burn_and_stale_files(self):
        self.enable()
        self.cli(*START, "--owns", "new.txt")
        (self.ws / "new.txt").write_text("v1")
        self.cli(*FINISH, "accepted", "--no-receipt", "review", ok=False)
        self.cli(*FINISH, "accepted", ok=False)
        self.assertIn("finished", self.cli("resume"))
        with patch.object(read_quota, "read_codex", side_effect=read_quota.QuotaError("unavailable")):
            self.assertIn("burn pending", self.cli(*FINISH, "accepted", "--check", CHECK))
        data = self.read(self.path)
        self.assertEqual((data["base"], data["owned"], data["verdict"]), (self.base, ["new.txt"], "proven"))
        self.assertNotIn("private check", self.log.read_text())
        self.assertEqual([r["status"] for r in self.read(self.shared)["reservations"].values()], ["finished"])
        self.assertIn("do not redo", self.cli("resume"))
        with patch("receipt.commit", side_effect=ValueError("Unknown Git base")):
            self.assertIn("stale", self.cli("resume"))
        reading = read_quota.read_manual("codex", five_hour=25, weekly=31, now=datetime.now(timezone.utc))
        with patch.object(read_quota, "read_codex", return_value=reading):
            self.cli(*FINISH, "accepted", "--check", CHECK)
        self.assertNotIn("_pending", self.read(self.state))
        self.assertEqual(self.read(self.path), data)
        self.assertEqual(len(self.read(self.ws / ".orchestration/lane-outcomes.json")), 1)
        (self.ws / "new.txt").write_text("v2")
        before = self.log.read_bytes()
        row, = json.loads(self.cli("list", "--format", "json"))
        self.assertEqual((row["status"], row["changed"]), ("stale", ["new.txt"]))
        self.assertIn("new.txt", self.cli("show", "u1"))
        self.assertEqual(self.log.read_bytes(), before)

    def test_review_flag_required(self):
        self.cli(*START, "--owns", "demo.snap")
        (self.ws / "demo.snap").write_text("changed")
        args = [*FINISH, "accepted", "--check", CHECK]
        self.assertIn("needs-review", self.cli(*args, ok=False))
        row, = json.loads(self.cli("list", "--format", "json"))
        self.assertEqual(shlex.split(row["next"]),
                         ["python3", "-I", "-B", str(SCRIPTS_DIR / "receipt.py"), "show", "--unit", "u1"])
        flag = self.read(self.path)["flags"][0]["id"]
        self.cli(*args, "--accept-flag", flag, ok=False)
        self.cli(*args, "--accept-flag", flag, "--reason", "checked")
        self.assertEqual(self.read(self.path)["verdict"], "proven")

    def test_rejection_retry_and_cancellation(self):
        self.enable()
        self.cli(*START, "--target", "api")
        args = [*FINISH, "rejected", "--reject-type", "env", "--reason", "missing runtime"]
        with patch.object(shared_quota, "release", side_effect=OSError("interrupted")):
            self.cli(*args, ok=False)
        self.cli(*args)
        self.cli(*args)
        self.assertEqual(len(reject_tracker.load_registry(self.ws)["api"]["rejects"]), 1)
        self.assertFalse((self.ws / ".orchestration/lane-outcomes.json").exists())
        self.cli(*FINISH, "accepted", ok=False)
        self.cli(*START[:2], "u2", *START[3:])
        self.cli("finish", "--unit", "u2", "--result", "cancelled")
        self.assertNotIn("u2", self.read(self.state).get("_pending", {}))
        self.assertEqual([r["status"] for r in self.read(self.shared)["reservations"].values()], ["finished"])

    def test_concurrent_append_and_cut_tail(self):
        cmd = [sys.executable, "-I", "-B", str(SCRIPTS_DIR / "unit.py")]
        processes = [subprocess.Popen([*cmd, *START[:2], uid, *START[3:]], cwd=self.ws,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE) for uid in ("a", "b")]
        output = [proc.communicate(timeout=60) for proc in processes]
        self.assertEqual([proc.returncode for proc in processes], [0, 0], output)
        self.assertEqual({json.loads(line)["id"] for line in self.log.read_bytes().splitlines()}, {"a", "b"})
        with self.log.open("ab") as stream:
            stream.write(b'{"cut":"\xc3')
        before = self.log.read_bytes()
        summary = self.cli("resume")
        self.assertIn("warning", summary.lower())
        self.assertEqual(summary.count("reserved"), 2)
        self.assertEqual(self.log.read_bytes(), before)
        self.cli(*START)
        self.assertEqual(self.cli("list").count("reserved"), 3)

    def test_cut_json_before_trailing_newline(self):
        self.cli(*START)
        with self.log.open("ab") as stream:
            stream.write(b'{"schema_version":1,"id":\n')
        before = self.log.read_bytes()
        self.assertIn("warning", self.cli("resume").lower())
        self.assertEqual(before, self.log.read_bytes())
        self.cli(*FINISH, "cancelled")
        self.assertTrue(self.log.read_bytes().startswith(before))
        self.assertIn("cancelled", self.cli("resume"))
