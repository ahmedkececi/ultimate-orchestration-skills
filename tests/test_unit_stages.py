"""Worker stages and reviews of the files a unit delivers."""

import json
import os
from pathlib import Path
import shlex
import sys
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_unit import CHECK, FINISH, MODEL, START, UnitWorkspace, authorized_lane, profile_text
import receipt
import unit


LAUNCH = ("launched", "--unit", "u1")
REVIEW = ("review", "--unit", "u1")
INDEPENDENT = "anthropic/claude-opus-5-6:high"


class UnitStageTests(UnitWorkspace):
    def test_launch_cannot_be_cancelled_as_unstarted(self):
        self.cli(*START)
        self.cli(*LAUNCH)
        self.assertEqual(self.read(self.state)["_pending"]["u1"]["started_at"], self.row()["launched_at"])
        with self.assertRaisesRegex(ValueError, "was started"):
            unit.lanes.cancel_unit(self.state, unit="u1", unstarted=True)

    def test_old_launch_record_also_blocks_unstarted_cancel(self):
        self.cli(*START)
        unit.append_event(self.log, "u1", "launched")
        with self.assertRaisesRegex(ValueError, "was started"):
            unit.lanes.cancel_unit(self.state, unit="u1", unstarted=True)

    def test_replay_and_local_launch_recheck_limits_and_permissions(self):
        self.cli(*START)
        limits = self.state.with_name("pool-limits.json")
        limits.write_text(json.dumps({"codex": {"mode": "close", "until": None}}))
        for args in (START, LAUNCH):
            with self.subTest(args=args):
                self.assertIn("closed", self.cli(*args, ok=False))
        limits.write_text("{}")
        (self.ws / unit.lanes.WORKSPACE_PROFILE).write_text("No lanes")
        self.cli(*LAUNCH, ok=False)
        self.assertEqual(self.row()["status"], "reserved")

    def test_launch_counts_its_own_reservation_once(self):
        state = self.read(self.state)
        state["codex"]["five_hour_pct"] = 78
        self.state.write_text(json.dumps(state))
        self.cli(*START)
        self.cli(*START)
        self.cli(*LAUNCH)

    def test_protected_reservation_needs_no_other_available_lane(self):
        self.cli(*START)
        self.state.with_name("pool-limits.json").write_text('{"codex":{"mode":"protect","until":null}}')
        self.cli(*START)
        (self.ws / unit.lanes.WORKSPACE_PROFILE).write_text(profile_text(
            authorized_lane(MODEL, "high", "codex"), authorized_lane("claude-opus-5-6", "medium", "claude")))
        state = self.read(self.state)
        state["claude"] = state["codex"]
        self.state.write_text(json.dumps(state))
        self.assertIn("protected", self.cli(*LAUNCH, ok=False))

    def row(self):
        row, = json.loads(self.cli("show", "u1", "--format", "json"))
        return row

    def write(self, name, text="new"):
        path = self.ws / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def review(self, by=INDEPENDENT, scope="pass", quality="pass", *options, ok=True):
        return self.cli(*REVIEW, "--by", by, "--scope", scope, "--quality", quality, *options, ok=ok)

    def test_reserved_launched_finished_and_duplicate_launch(self):
        self.cli(*START)
        self.assertIn("u1 reserved", self.cli("resume"))
        self.assertEqual(self.row()["status"], "reserved")
        self.assertIn("Can start: yes", self.cli(*START))
        self.cli(*LAUNCH)
        self.assertEqual(self.row()["status"], "running")
        self.assertIn("u1 running", self.cli("list"))
        before = self.log.read_bytes()
        self.assertIn("already launched", self.cli(*LAUNCH, ok=False))
        self.assertNotIn("Can start: yes", self.cli(*START, ok=False))
        self.assertEqual(self.log.read_bytes(), before)
        self.cli(*FINISH, "accepted", ok=False)
        self.assertIn("u1 finished", self.cli("resume"))
        self.assertEqual(self.row()["status"], "finished")

    def test_launch_is_importable_and_can_record_metadata(self):
        self.cli(*START)
        row = unit.record_launch(self.ws, "u1", worker="example")
        self.assertEqual((row["event"], row["worker"]), ("launched", "example"))
        self.assertEqual(self.row()["launched_at"], row["time"])

    def test_legacy_started_row_still_looks_running(self):
        self.cli(*START)
        row = json.loads(self.log.read_text())
        self.assertTrue(row.pop("reservation_only"))
        self.log.write_text(json.dumps(row) + "\n")
        self.assertEqual(self.row()["status"], "running")
        self.assertIn("Can start: yes", self.cli(*START))

    def test_review_requires_changes_and_records_the_reviewers_verdicts(self):
        self.cli(*START, "--owns", "code.txt")
        self.assertIn("no changed files", self.review(ok=False))
        self.write("code.txt")
        unit.record_review(self.ws, "u1", by=INDEPENDENT, scope="pass", quality="fail", note="See tests")
        row = self.row()
        review = row["review"]
        self.assertEqual((review["model"], review["effort"], review["family"]),
                         ("anthropic/claude-opus-5-6", "high", "claude"))
        self.assertEqual((review["scope"], review["quality"], review["note"]), ("pass", "fail", "See tests"))
        self.assertEqual(review["fingerprints"], {"code.txt": receipt.fingerprint(self.ws, "code.txt")})
        self.assertEqual(row["review_state"], "failed")
        self.assertIn("Review: failed", self.cli("list"))

    def test_high_stakes_requires_both_passes_and_a_different_family(self):
        self.cli(*START, "--high-stakes", "--owns", "code.txt")
        self.write("code.txt")
        args = (*FINISH, "accepted", "--check", CHECK)
        self.assertIn("unit.py review", self.cli(*args, ok=False))
        self.assertEqual(self.row()["review_state"], "required")
        self.review(MODEL)
        self.assertIn("same family", self.cli(*args, ok=False))
        self.assertEqual(self.row()["review_state"], "same-family")
        for scope, quality in (("fail", "pass"), ("pass", "fail")):
            with self.subTest(scope=scope, quality=quality):
                self.review(INDEPENDENT, scope, quality)
                self.assertIn("Both verdicts must pass", self.cli(*args, ok=False))
        self.review()
        self.cli(*args)
        self.assertEqual((self.row()["status"], self.row()["review_state"]), ("accepted", "passed"))

    def test_stale_review_names_changed_added_and_removed_files(self):
        self.cli(*START, "--high-stakes", "--owns", "feature")
        self.write("feature/edited")
        removed = self.write("feature/removed")
        self.review()
        self.write("feature/edited", "edited")
        self.write("feature/added")
        removed.unlink()
        answer = self.cli(*FINISH, "accepted", "--check", CHECK, ok=False)
        names = ["feature/added", "feature/edited", "feature/removed"]
        for name in names:
            self.assertIn(name, answer)
        row, = json.loads(self.cli("resume", "--format", "json"))
        self.assertEqual((row["review_state"], row["review_changed"]), ("stale", names))
        self.assertIn("Review: stale", self.cli("resume"))

    def test_review_covers_the_execute_bit(self):
        if os.name == "nt":
            self.skipTest("No executable bit on Windows")
        self.cli(*START, "--owns", "login.py")
        path = self.write("login.py")
        self.review()
        path.chmod(0o755)
        self.assertEqual(self.row()["review_state"], "stale")
        self.assertIn("changed since review", self.cli(*FINISH, "accepted", "--check", CHECK, ok=False))
        self.review()
        self.cli(*FINISH, "accepted")

    def test_checks_that_change_reviewed_content_require_another_review(self):
        self.cli(*START, "--high-stakes", "--owns", "code.txt")
        self.write("code.txt")
        self.review()
        edit = shlex.join([sys.executable, "-B", "-c", "open('code.txt', 'w').write('edited')"])
        self.assertIn("code.txt", self.cli(*FINISH, "accepted", "--check", edit, ok=False))
        self.assertEqual(self.read(self.path)["verdict"], "proven")
        self.review()
        self.cli(*FINISH, "accepted")

    def test_risk_raises_review_and_operator_can_waive_same_family(self):
        self.cli(*START, "--owns", "src")
        self.write("src/auth/login.py")
        args = (*FINISH, "accepted", "--check", CHECK)
        answer = self.cli(*args, ok=False)
        for part in ("src/auth/login.py", "unit.py review", "operator", "--review-waived"):
            self.assertIn(part, answer)
        self.review(MODEL)
        self.cli(*args, "--review-waived", " ", ok=False)
        self.cli(*args, "--review-waived", "operator checked the migration plan")
        row = self.row()
        self.assertEqual(row["review_state"], "waived")
        self.assertEqual(row["review_waived"], "operator checked the migration plan")
        self.assertIn(row["review_waived"], self.cli("show", "u1"))

    def test_review_mode_is_per_project_and_damaged_settings_require_review(self):
        path = self.ws / ".orchestration/review-mode.json"
        self.assertEqual(self.cli("review-mode", "status").strip(), "Independent review is on by default.")
        self.assertFalse(path.exists())
        answer = self.cli("review-mode", "off")
        self.assertEqual(len(answer.splitlines()), 1)
        self.assertIn("Risky work", answer)
        self.assertIn("off since " + self.read(path)["since"], self.cli("review-mode", "status"))
        self.assertEqual(self.cli("review-mode", "status", "--workspace", str(self.project("two"))).strip(),
                         "Independent review is on by default.")
        self.cli("review-mode", "on")
        self.assertIn("on since " + self.read(path)["since"], self.cli("review-mode", "status"))
        self.cli(*START, "--high-stakes")
        for damaged in ("{", '{"mode":"off","since":"bad"}', '{"mode":"other","since":null}'):
            with self.subTest(damaged=damaged):
                path.write_text(damaged, encoding="utf-8")
                self.assertIn("damaged", self.cli("review-mode", "status"))
                self.assertIn("on", self.cli("review-mode", "status"))
                self.assertIn("Independent review required", self.cli(*FINISH, "accepted", "--check", CHECK, ok=False))

    def test_review_off_keeps_proof_and_is_saved_only_for_new_results(self):
        self.cli(*START, "--high-stakes", "--owns", "code.txt")
        self.cli(*START[:2], "u2", *START[3:], "--owns", "payments")
        self.write("code.txt")
        self.write("payments/charge.py")
        self.cli("review-mode", "off")
        self.assertIn("Supply --check", self.cli(*FINISH, "accepted", ok=False))
        failure = shlex.join([sys.executable, "-B", "-c", "raise SystemExit(1)"])
        self.assertIn("proven receipt", self.cli(*FINISH, "accepted", "--check", failure, ok=False))
        self.assertNotIn("result", self.row())
        self.assertIn("Risky work accepted without a passing independent review.",
                      self.cli(*FINISH, "accepted", "--check", CHECK).splitlines())
        result, = (row for row in map(json.loads, self.log.read_text().splitlines()) if row["event"] == "result")
        self.assertEqual(result["review_mode"], "off")
        self.assertNotIn("review_waived", result)
        self.cli("review-mode", "on")
        self.assertIn("Sensitive file 'payments/charge.py'", self.cli(
            *FINISH[:2], "u2", *FINISH[3:], "accepted", "--check", CHECK, ok=False))
        for args in (("show", "u1"), ("list",)):
            self.assertIn("Review: not reviewed · Requirement off", self.cli(*args))
        first, second = json.loads(self.cli("list", "--format", "json"))
        self.assertEqual((first["review_mode"], first["review_state"], first["review_required"]),
                         ("off", "not-reviewed", False))
        self.assertEqual((second["review_mode"], second["review_state"]), ("on", "required"))

    def test_review_off_keeps_failed_and_stale_reviews_visible(self):
        self.cli("review-mode", "off")
        for uid, verdict, scope, quality in (("u1", "failed", "fail", "pass"),
                                              ("u2", "failed", "pass", "fail"),
                                              ("u3", "stale", "pass", "pass"),
                                              ("u4", "passed", "pass", "pass")):
            with self.subTest(uid=uid):
                name = f"auth/{uid}.py"
                self.cli(*START[:2], uid, *START[3:], "--owns", name)
                self.write(name)
                self.cli("review", "--unit", uid, "--by", INDEPENDENT, "--scope", scope, "--quality", quality)
                if verdict == "stale":
                    self.write(name, "changed after review")
                answer = self.cli(*FINISH[:2], uid, *FINISH[3:], "accepted", "--check", CHECK)
                self.assertEqual("Risky work" in answer, verdict != "passed")
                self.assertIn(f"Review: {verdict} · Requirement off", self.cli("show", uid))
                row, = json.loads(self.cli("show", uid, "--format", "json"))
                self.assertEqual((row["review_mode"], row["review_state"], row["review_changed"]),
                                 ("off", verdict, [name] if verdict == "stale" else []))

    def test_other_units_files_do_not_count_for_retry_risk_or_review(self):
        self.cli(*START, "--owns", "code.txt")
        self.cli(*START[:2], "u2", *START[3:], "--owns", "payments")
        self.write("code.txt")
        self.write("payments/other")
        self.review()
        edit = shlex.join([sys.executable, "-B", "-c", "open('payments/other', 'a').write('x')"])
        with patch.object(receipt, "run_check", wraps=receipt.run_check) as run:
            self.cli(*FINISH, "accepted", "--check", edit)
            self.assertEqual(run.call_count, 1)
        self.assertEqual(self.row()["review_state"], "passed")
        self.assertFalse(self.row()["review_required"])
        self.assertEqual(list(self.read(self.path)["fingerprints"]), ["code.txt"])
        self.assertEqual(self.read(self.path)["other_units"], {"payments/other": "u2"})

    def test_choice_contains_only_compact_resolver_details(self):
        brief = self.write(".orchestration/brief.md", "Private material\nSTATUS:\nRESULT:\nEVIDENCE:\nNOT DONE:\n")
        self.cli(*START, "--brief", str(brief), "--candidate", MODEL + ":high")
        choice = self.row()["choice"]
        chosen = choice["chosen"]
        self.assertEqual((chosen["model"], chosen["effort"], chosen["pool"]), (MODEL, "high", "codex"))
        self.assertEqual(chosen["headroom"], 70)
        self.assertIsNotNone(chosen["score"])
        self.assertIn("ready", chosen["reason_codes"])
        self.assertEqual(len(choice["others"]), 3)
        for lane in [chosen, *choice["others"]]:
            self.assertEqual(set(lane), {"model", "effort", "pool", "score", "headroom", "reason_codes"})
        self.assertNotIn("Private material", self.log.read_text())
