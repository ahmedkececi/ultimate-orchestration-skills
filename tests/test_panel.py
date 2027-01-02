"""Read-only panel frames from local state."""

from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "qb-benchmarks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import panel  # noqa: E402
import receipt
import shared_quota
import unit

NOW = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
READ = "2026-12-20T11:57:00Z"
HISTORY = """## Historical routing reference

| Model (effort) | Coding | Reasoning | Accuracy | s/task |
| --- | ---: | ---: | ---: | ---: |
| Opus 5.6 `high` | 95 | 90 | 81 | 366 |
"""


def write(folder, name, data):
    (folder / name).write_text(json.dumps(data), encoding="utf-8")


def connection(model="deepseek-v4.1", **fields):
    return {"runner": "claude", "base_url": "https://host.example", "key_env": "LAB_KEY", "models": [model],
            "limit": "percent", "data_class": "publishable", "trials": {}, **fields}


def tree(root):
    return {path.relative_to(root): hashlib.sha256(path.read_bytes()).digest() if path.is_file() else None
            for path in root.rglob("*")}


def attempt(pool, amount=6):
    return {"pool": pool, "model": "demo", "effort": "high", "started_at": "2026-12-20T11:49:00Z",
            "created_at": "2026-12-20T11:45:00Z", "reservations": {
                pool: {"five_hour": {"pct": 39, "remaining": amount}, "weekly": {"pct": 20, "remaining": 2}}}}


class PanelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ws = self.root / "alpha"
        self.state = self.ws / ".orchestration"
        self.state.mkdir(parents=True)
        self.shared = self.root / "private" / "shared.json"
        env = patch.dict(os.environ, ORCHESTRATION_SHARED_QUOTA=str(self.shared))
        env.start()
        self.addCleanup(env.stop)
        self.panel = panel.Panel([self.ws], ascii=True)

    def log_unit(self, uid, result=None, *, start="2026-12-20T11:53:00Z", finish=READ, result_at=READ, target="api"):
        path = self.ws / unit.LOG
        lane = {"model": "demo", "effort": "high", "pool": "claude", "runner": "claude"}
        unit.append_event(path, uid, "started", time=start, lane=lane, target=target,
                          account="claude", role="coding", base="a" * 40, owned=["src"])
        if finish:
            unit.append_event(path, uid, "finished", time=finish)
        if result:
            unit.append_event(path, uid, "result", time=result_at, result=result,
                              receipt=f".orchestration/receipts/{uid}.json")
            unit.append_event(path, uid, "closed", time=result_at)

    def proof(self, uid, review=False):
        path = receipt.receipt_path(self.ws, uid)
        path.parent.mkdir(exist_ok=True)
        stamp = "2026-12-20T11:57:00.000000Z"
        data = {"schema_version": 1, "unit": uid, "base": "a" * 40, "head": "b" * 40,
                "started_at": stamp, "finished_at": stamp, "owned": ["src"], "outside_owned": [],
                "fingerprints": {"src": receipt.fingerprint(self.ws, "src")},
                "checks": [{"argv": ["test"], "exit_code": 0, "timed_out": False, "duration": 1, "output_tail": ""}],
                "flags": [{"id": "abc", "kind": "skip", "file": "src", "line": 1}] if review else []}
        write(path.parent, path.name, dict(data, verdict=receipt.verdict(data)))

    def test_log_wins_and_fallback_units_appear_once(self):
        self.log_unit("active", finish=None, target="search")
        self.log_unit("waiting")
        self.log_unit("merged", "accepted")
        self.proof("merged")
        self.log_unit("declined", "rejected")
        self.log_unit("previous", "accepted", start="2026-12-19T22:00:00Z", finish="2026-12-19T23:00:00Z",
                      result_at="2026-12-19T23:59:00Z")
        self.log_unit("stopped", "cancelled")
        write(self.state, "provider-state.json", {
            "_pending": {uid: attempt("codex") for uid in ("waiting", "merged", "legacy", "scored")},
            "_finished_units": {"active": "expired", "pending-proof": "completed"}})
        write(self.state, "lane-outcomes.json", [
            {"unit": uid, "model": "other", "effort": "low", "role": "coding", "result": "pass", "date": "2026-12-20"}
            for uid in ("merged", "previous", "scored", "scored")])
        before = tree(self.root)
        frame = self.panel.frame(NOW, 80)
        self.assertEqual(tree(self.root), before)
        running, rest = frame.split("Running\n")[1].split("Waiting\n")
        waiting, done = rest.split("Done today\n")
        for word in ("active", "demo:high", "search", "7m", "legacy"):
            self.assertIn(word, running)
        for uid in ("waiting", "pending-proof"):
            self.assertIn(uid + "  no result", waiting)
        for word in ("merged  accepted  proven", "declined  rejected", "scored  accepted"):
            self.assertIn(word, done)
        for uid in ("active", "waiting", "merged", "declined", "legacy", "scored", "pending-proof"):
            self.assertEqual(frame.count(uid), 1)
        for uid in ("previous", "stopped"):
            self.assertNotIn(uid, frame)

    def test_done_today_includes_overnight_work_reviewed_today(self):
        for uid, result in (("night", "accepted"), ("redo", "rejected")):
            self.log_unit(uid, result, start="2026-12-19T22:00:00Z", finish="2026-12-19T23:00:00Z")
        self.proof("night")
        write(self.state, "lane-outcomes.json", [
            {"unit": "night", "model": "demo", "effort": "high", "role": "coding", "result": "pass", "date": "2026-12-20"}])
        frame = self.panel.frame(NOW, 80)
        done = frame.split("Done today\n")[1].split("Manager\n")[0]
        for uid, detail in (("night", "accepted  proven"), ("redo", "rejected")):
            with self.subTest(uid=uid):
                self.assertIn(uid + "  " + detail, done)
                self.assertEqual(frame.count(uid), 1)

    def test_six_units_fit_with_receipts_and_pool_warnings(self):
        self.log_unit("editing", finish=None, target="界" * 90)
        self.log_unit("checking")
        self.log_unit("returned", "rejected")
        for uid in ("changed", "green", "flagged"):
            self.log_unit(uid, "accepted")
        self.proof("changed")
        (self.ws / "src").write_text("new", encoding="utf-8")
        self.proof("green")
        self.proof("flagged", review=True)
        write(self.state, "provider-state.json", {"claude": {"status": "down"},
              "codex": {"five_hour_pct": 79, "observed_at": "2026-12-20T10:00:00Z"}})
        write(self.state, "pool-limits.json", {"codex": {"mode": "protect", "until": None},
                                               "gemini": {"mode": "close", "until": None}})
        rejects = [{"type": "scope", "date": "2026-12-20", "unit": uid, "reason": "scope"} for uid in ("a", "b")]
        write(self.state, "target-rejects.json", {"db": {"status": "open", "rejects": rejects, "events": []}})
        for lang, words in [
                ("en", ("green  accepted  proven", "flagged  accepted  needs review", "changed  accepted  stale",
                        "returned  rejected", "checking  no result", "down", "protected", "closed", "old", "db  operator")),
                ("tr", ("green  kabul  kanıtlandı", "flagged  kabul  inceleme gerekli", "changed  kabul  güncel değil",
                        "returned  ret", "checking  sonuç yok", "devre dışı", "korumalı", "kapalı", "eski", "db  operatör"))]:
            with self.subTest(lang=lang):
                frame = panel.Panel([self.ws], lang=lang).frame(NOW, 80)
                self.assertLessEqual(len(frame.splitlines()), 24)
                for line in frame.splitlines():
                    self.assertLessEqual(sum(map(panel.cell_width, line)), 80)
                for word in (*words, "editing", "界", "demo:high"):
                    self.assertIn(word, frame)

    def reserve(self, uid, **fields):
        unit.append_event(self.ws / unit.LOG, uid, "started", time="2026-12-20T11:53:00Z", target="api",
                          lane={"model": "demo", "effort": "high", "pool": "claude", "runner": "claude"}, account="claude",
                          role="coding", base="a" * 40, owned=["src"], reservation_only=True, **fields)

    def test_a_reserved_unit_does_not_look_like_a_running_one(self):
        self.reserve("held")
        self.reserve("begun")
        unit.append_event(self.ws / unit.LOG, "begun", "launched", time=READ)
        self.reserve("connected")
        self.reserve("lapsed")
        waiting = {key: value for key, value in attempt("claude").items() if key != "started_at"}
        write(self.state, "provider-state.json", {
            "_pending": {"connected": attempt("claude"), "unlogged": waiting}, "_finished_units": {"lapsed": "expired"}})
        frame = self.panel.frame(NOW, 100)
        self.assertIn("Reserved\n", frame)
        running, rest = frame.split("Running\n")[1].split("Reserved\n")
        reserved, rest = rest.split("Waiting\n")
        self.assertRegex(running, r"begun .*  3m")  # Since the launch.
        self.assertRegex(running, r"connected .*  11m")
        for uid in ("held", "unlogged"):
            self.assertIn(uid + "  demo:high", reserved)
            self.assertEqual(frame.count(uid), 1)
        self.assertIn("lapsed  expired", rest)
        self.assertIn("Ayrılanlar", panel.Panel([self.ws], lang="tr").frame(NOW, 100))

    def test_a_worker_end_in_the_quota_state_counts_as_finished(self):
        self.reserve("ended")
        unit.append_event(self.ws / unit.LOG, "ended", "launched", time="2026-12-20T11:54:00Z")
        write(self.state, "provider-state.json", {"_pending": {"ended": dict(attempt("claude"), finished_at=READ)}})
        found = panel.read_units(self.ws, *panel.read_work(self.ws)[1:], NOW)
        self.assertEqual((found["running"], found["waiting"]), ([], [("ended", ["no result"])]))
        self.assertEqual(found["units"]["ended"]["finished_at"], READ)

    def test_a_finished_unit_says_that_its_review_is_due(self):
        lane = {"model": "claude-opus-5-6", "effort": "high", "pool": "claude", "runner": "claude"}
        for uid, quality in (("risky", None), ("reviewed", "pass"), ("refused", "fail")):
            self.reserve(uid, high_stakes=True)
            unit.append_event(self.ws / unit.LOG, uid, "finished", time=READ)
            if quality:
                unit.append_event(self.ws / unit.LOG, uid, "review", lane=lane, review={
                    "model": "other", "effort": None, "family": "codex", "scope": "pass", "quality": quality,
                    "fingerprints": {"src": None}})
        frame = self.panel.frame(NOW, 80)
        self.assertIn("risky  no result  review due", frame)
        self.assertIn("refused  no result  review due", frame)
        self.assertIn("reviewed  no result", frame)
        self.assertNotIn("reviewed  no result  review due", frame)

    def test_a_changed_sensitive_file_makes_the_review_due_without_touching_git(self):
        def git(*args):
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=self.ws,
                                  capture_output=True, text=True, check=True).stdout.strip()

        git("init", "-q")
        for name in ("src/auth", "docs"):
            (self.ws / name).mkdir(parents=True)
            (self.ws / name / "a.py").write_text("old", encoding="utf-8")
        git("add", "src", "docs")
        git("commit", "-qm", "base")
        base = git("rev-parse", "HEAD")
        for uid, folder in (("login", "src"), ("text", "docs")):
            self.reserve(uid)
            unit.append_event(self.ws / unit.LOG, uid, "finished", time=READ, base=base, owned=[folder])
        for name in ("src/auth", "docs"):
            (self.ws / name / "a.py").write_text("new", encoding="utf-8")
        os.utime(self.ws / "docs" / "a.py", (1, 1))
        before = tree(self.ws)
        frame = self.panel.frame(NOW, 80)
        self.assertIn("login  no result  review due", frame)
        self.assertRegex(frame, r"text  no result *\n")
        self.assertEqual(tree(self.ws), before)
        self.assertNotIn("GIT_ALLOW_PROTOCOL", os.environ)

    def test_a_base_from_the_log_never_becomes_a_git_option(self):
        self.reserve("odd", high_stakes=True)
        unit.append_event(self.ws / unit.LOG, "odd", "finished", time=READ, base="--output=stolen")
        with patch.object(receipt, "git", side_effect=AssertionError):
            self.assertIn("odd  no result  review due", self.panel.frame(NOW, 80))

    def test_budgets_and_queue_appear_only_when_they_exist(self):
        self.assertNotIn("Queue", self.panel.frame(NOW, 80))
        self.log_unit("first", "accepted")
        write(self.state, "work-queue.json", {"units": [
            {"unit": "first"}, {"unit": "second", "after": ["first"]}, {"unit": "third", "after": ["second"]}, 7]})
        rows = [{"pool": "lab", "name": "lab", "spent": 27.0, "limit": 50.0, "unit": "USD", "pct": 54.0, "period": "total"}]
        with patch.object(panel.unit.connect_ai, "budgets", return_value=rows), \
                patch.object(panel.unit.connect_ai, "load", return_value={"lab": {"auto_name": "lab"}}):
            frame = self.panel.frame(NOW, 80)
        self.assertIn("[#####.....] 27 / 50 USD, 54%  total", frame)
        self.assertRegex(frame, r"Queue\nsecond *\nthird  after second\nDone today")
        for name in ("work-queue.json", "ai-connections.json"):
            (self.state / name).write_text("{", encoding="utf-8")
        frame = self.panel.frame(NOW, 80)
        self.assertIn("API budgets  unreadable", frame)
        self.assertIn("Queue\nunreadable", frame)
        self.assertNotIn("Invalid state", frame)

    def test_large_numbers_are_short(self):
        for value, text in ((0, "0"), (999, "999"), (1000, "1K"), (84230, "84.2K"), (999949, "999.9K"), (999950, "1M"),
                            (1640000, "1.6M"), (2000000, "2M"), (999950000, "1B"), (1250000000, "1.3B")):
            with self.subTest(value=value):
                self.assertEqual(panel.short(value), text)
                self.assertEqual(panel.short(value, "tr"), text.replace(".", ","))
        self.assertEqual([panel.short(value, exact="as it is") for value in (9999.99, 10000, 12500.0)],
                         ["as it is", "10K", "12.5K"])

    def test_connections_have_the_name_of_their_ai(self):
        write(self.state, "ai-connections.json", {
            "lab": connection(), "spare": connection("claude-opus-5-6", name="Night shift"),
            "words": connection(limit="tokens", total_tokens=2000000, budget="words")})
        budgets = self.shared.with_name("api-budgets.json")
        budgets.parent.mkdir(mode=0o700)
        budgets.write_text(json.dumps({"limits": {"words": {"kind": "total_tokens", "amount": 2000000}},
                                       "total": {"words": "1640000"}}), encoding="utf-8")
        budgets.chmod(0o600)
        write(self.state, "provider-state.json", {
            "lab": {"observed_at": READ, "five_hour_pct": 40}, "spare": {"observed_at": READ, "five_hour_pct": 10},
            "_pending": {"u1": attempt("lab")}})
        before = tree(self.root)
        for lang, amount in (("en", "1.6M / 2M tokens, 82%"), ("tr", "1,6M / 2M tokens, 82%")):
            frame = panel.Panel([self.ws], lang=lang).frame(NOW, 100)
            for part in ("DeepSeek-1  5", "Night shift  5", "DeepSeek-2  [", amount, "u1  demo:high (DeepSeek-1)"):
                self.assertIn(part, frame)
            self.assertNotIn("lab", frame)
        self.assertEqual(tree(self.root), before)

    def test_ended_units_show_their_connection(self):
        write(self.state, "ai-connections.json", {"api-lab": connection(name="Night shift for all shop")})
        for uid, result in (("u1", None), ("u2", "rejected")):
            unit.append_event(self.ws / unit.LOG, uid, "started", time=READ, target="api", account="api-lab",
                              lane={"model": "demo", "effort": "high", "pool": "api-lab", "runner": "claude"},
                              role="coding", base="a" * 40, owned=["src"])
            unit.append_event(self.ws / unit.LOG, uid, "finished", time=READ)
            if result:
                unit.append_event(self.ws / unit.LOG, uid, "result", time=READ, result=result)
        write(self.state, "provider-state.json", {"_pending": {"u3": {**attempt("api-lab"), "finished_at": READ}}})
        frame = self.panel.frame(NOW, 80)
        for uid, word in (("u1", "no result"), ("u2", "rejected"), ("u3", "no result")):
            self.assertIn(f"{uid} (Night shift for all shop)  {word}", frame)

    def test_goal_comes_from_a_brief_inside_the_project(self):
        self.reserve("u1", brief="brief.md")
        outside = self.root / "outside.md"
        outside.write_text("Goal: private", encoding="utf-8")
        item = unit.load_units(self.ws / unit.LOG)["u1"]
        self.assertEqual(panel.brief_goal(self.ws, item), "")
        (self.ws / "brief.md").write_text("```\nGoal: example\n```\n**Goal:** Faster search\n", encoding="utf-8")
        self.assertEqual(panel.brief_goal(self.ws, item), "Faster search")
        for name in ("../outside.md", str(outside)):
            self.assertEqual(panel.brief_goal(self.ws, dict(item, brief=name)), "")
        kept = self.state / "runs" / "u1" / "brief.md"
        kept.parent.mkdir(parents=True)
        kept.write_text("Amaç: Hızlı arama", encoding="utf-8")
        self.assertEqual(panel.brief_goal(self.ws, dict(item, brief=None)), "Hızlı arama")
        self.assertEqual(panel.brief_goal(self.ws, dict(item, goal="Saved at the start")), "Saved at the start")

    def test_torn_log_and_broken_receipt_are_not_repaired(self):
        self.log_unit("saved", "accepted")
        self.proof("saved")
        receipt.receipt_path(self.ws, "saved").write_bytes(b"{")
        path = self.ws / unit.LOG
        with path.open("ab") as stream:
            stream.write(b'{"id":')
        before = tree(self.root)
        with patch("sys.stderr", io.StringIO()):
            frame = self.panel.frame(NOW, 80)
        self.assertIn("saved  accepted  stale", frame)
        self.assertEqual(tree(self.root), before)
        path.write_bytes(b'{"schema_version":2}\n')
        self.assertIn("last good frame", self.panel.frame(NOW, 80))

    def test_linked_computer_quota_and_reading_are_read_only(self):
        now = datetime.now(timezone.utc)
        reset = (now + timedelta(hours=1)).isoformat()
        folder = self.root / "sync"
        folder.mkdir()
        args = ["link", "--folder", str(folder)]
        with patch("sys.stdout", io.StringIO()):
            shared_quota.main(args)
            with patch.dict(os.environ, ORCHESTRATION_SHARED_QUOTA=str(self.root / "other/shared.json")):
                shared_quota.main(args)
                shared_quota.reserve(self.ws, "codex", "away", 8, 0, now)
                shared_quota.share_readings(self.ws, {"codex": {"observed_at": now.isoformat(),
                                            "five_hour_pct": 55, "resets_at": reset}}, now)
        write(self.state, "provider-state.json", {"codex": {"observed_at": (now - timedelta(minutes=1)).isoformat(),
                                                           "five_hour_pct": 25, "resets_at": reset}})
        before = tree(self.root)
        with patch.object(shared_quota, "state_lock", side_effect=AssertionError("panel took a lock")):
            frame = self.panel.frame(now, 100)
        self.assertIn("+8% other projects", frame)
        self.assertIn("55%", frame)
        self.assertEqual(tree(self.root), before)

    def test_other_projects_use_private_snapshot_without_lock_or_pruning(self):
        write(self.state, "provider-state.json", {"claude": {"observed_at": READ, "five_hour_pct": 40},
                                                "_pending": {"here": attempt("claude")}})
        self.assertNotIn("other projects", self.panel.frame(NOW, 80))
        self.assertFalse(self.shared.parent.exists())
        with patch("sys.stdout", io.StringIO()):
            shared_quota.main(["enable"])
        other = self.root / "beta"
        shared_quota.reserve(self.ws, "claude", "here", 6, 2, NOW)
        shared_quota.reserve(other, "claude", "there", 8, 0, NOW)
        shared_quota.reserve(other, "claude", "expired", 5, 0, NOW - timedelta(days=3))
        before = tree(self.root)
        with patch.object(shared_quota, "state_lock", side_effect=AssertionError("panel took a lock")):
            frame = self.panel.frame(NOW, 80)
            self.assertIn("40%+6%", frame)
            self.assertIn("+8% other projects", frame)
            self.assertIn("+8% diğer projeler", panel.Panel([self.ws], lang="tr").frame(NOW, 80))
        self.assertEqual(tree(self.root), before)
        self.shared.write_bytes(b"{")
        self.assertIn("Invalid state", self.panel.frame(NOW, 80))

    def test_shared_aliases_and_finished_reservations_per_window(self):
        other = self.root / "beta"
        (other / ".orchestration").mkdir(parents=True)
        with patch("sys.stdout", io.StringIO()):
            shared_quota.main(["enable"])
            for ws in (self.ws, other):
                shared_quota.main(["map", "--workspace", str(ws), "--pool", "claude", "--account", "team"])
                write(ws / ".orchestration", "provider-state.json", {
                    "claude": {"account": "same", "observed_at": READ, "five_hour_pct": 40,
                               "weekly_source_time": "2026-12-20T11:50:00Z", "weekly_pct": 20},
                    "_pending": {"local": attempt("claude")}})
                shared_quota.reserve(ws, "claude", "local", 6, 2, NOW)
        shared_quota.reserve(self.root, "claude", "unmapped", 11, 3, NOW)
        shared_quota.reserve(other, "claude", "finished", 7, 1, NOW - timedelta(minutes=10))
        shared_quota.update(other, "finished", "finished", NOW - timedelta(minutes=5))
        frame = panel.Panel([self.ws, other]).frame(NOW, 80)
        self.assertEqual(frame.count("40%+6%"), 2)
        self.assertIn("+6%/3% other projects", frame)
        self.assertIn("+6%/2% other projects", frame)
        self.assertNotIn("team", frame)

    def test_frame(self):
        write(self.state, "provider-state.json", {
            "claude": {"observed_at": READ, "five_hour_pct": 40, "weekly_pct": 20,
                       "five_hour_resets_at": "2026-12-20T14:00:00Z", "weekly_resets_at": "2026-12-23T12:00:00Z"},
            "_pending": {"u3": attempt("claude"), "u4": {"pool": "claude", "finished_at": READ}},
            "_finished_units": {"u1": "completed", "u2": "completed", "u5": "cancelled", "u6": "completed"},
        })
        timing = {"model": "demo", "effort": "high", "metric": "seconds-per-task", "value": 300,
                  "unit": "seconds", "cohort": "sample", "date": "2026-12-19", "source": "local",
                  "url": "https://example.com/"}
        (self.state / "model-measurements.md").write_text(
            "<!-- observations:start -->\n```json\n" + json.dumps({"measurements": [timing]})
            + "\n```\n<!-- observations:end -->", encoding="utf-8")
        write(self.state, "lane-outcomes.json", [
            {"unit": unit, "role": "coding", "model": "demo", "effort": "high", "result": result, "date": day}
            for unit, result, day in [("u1", "pass", "2026-12-20"), ("u2", "fail", "2026-12-20"),
                                      ("old", "pass", "2026-12-19")]])
        write(self.state, "target-rejects.json", {"db": {"status": "PARKED", "rejects": [], "events": []}})
        write(self.state, "manager-lock.json", {"holder": "day", "claimed_at": READ, "token": "private"})
        (self.state / "orchestration-checkpoint.md").write_text(
            "- **AUTONOMOUS ACTIVE**\nIndependent review status: due for u3\n## Morning Queue\n"
            "- [ ] Approve deploy\n- [x] Done\n", encoding="utf-8")
        before = tree(self.root)
        frame = self.panel.frame(NOW, 100)
        self.assertEqual(tree(self.root), before)
        self.assertEqual(frame.splitlines(), [
            "Pools   5h / week   used +reserved   reset / age",
            "claude  5h [####+.....] 40%+6% 2h/3m  week [##+.......] 20%+2% 3d/3m",
            "Running",
            "u3  demo:high  11m  reserved 6%/2%  expected 5m  late",
            "Waiting",
            "db  PARKED",
            "u4  no result",
            "u6  no result",
            "review due  u3",
            "operator  Approve deploy",
            "Done today",
            "coding demo:high  accepted 1  rejected 1",
            "Manager",
            "day  since 2026-12-20 11:57 UTC  autonomous",
            "To do",
            "No items.",
        ])

    def test_historical_alias_matches_pending_model(self):
        work = dict(attempt("claude"), model="claude-opus-5-6", started_at="2026-12-20T11:40:00Z")
        write(self.state, "provider-state.json", {"_pending": {"u1": work}})
        bundled = self.root / "bundled.md"
        bundled.write_text(HISTORY.replace("366", "480"), encoding="utf-8")
        with patch.object(panel.lanes, "BUNDLED_MEASUREMENTS", bundled):
            with self.subTest(source="bundled"):
                self.assertIn("expected 8m  late", self.panel.frame(NOW, 120))
            (self.state / "model-measurements.md").write_text(HISTORY, encoding="utf-8")
            with self.subTest(source="workspace"):
                self.assertIn("expected 6m  late", self.panel.frame(NOW, 120))

    def test_aliases_in_observations_and_pending_units(self):
        for measured, pending in [("opus-5.6", "claude-opus-5-6"), ("claude-opus-5-6", "opus-5.6")]:
            with self.subTest(measured=measured):
                timing = {"model": measured, "effort": "high", "metric": "seconds-per-task", "value": 300,
                          "unit": "seconds", "cohort": "sample", "date": "2026-12-19", "source": "local",
                          "url": "https://example.com/"}
                (self.state / "model-measurements.md").write_text(
                    HISTORY + "\n<!-- observations:start -->\n```json\n" + json.dumps({"measurements": [timing]})
                    + "\n```\n<!-- observations:end -->", encoding="utf-8")
                write(self.state, "provider-state.json", {"_pending": {"u1": dict(attempt("claude"), model=pending)}})
                self.assertIn("expected 5m  late", self.panel.frame(NOW, 120))

    def test_done_today_combines_aliases(self):
        write(self.state, "lane-outcomes.json", [
            {"unit": unit, "role": "coding", "model": model, "effort": "high", "result": result, "date": "2026-12-20"}
            for unit, model, result in [("u1", "opus-5.6", "pass"), ("u2", "claude-opus-5-6", "fail")]])
        self.assertIn("coding claude-opus-5-6:high  accepted 1  rejected 1", self.panel.frame(NOW, 120))

    def test_each_window_has_its_own_age_and_reset(self):
        write(self.state, "provider-state.json", {
            "claude": {"observed_at": READ, "five_hour_pct": 81, "weekly_pct": 91,
                       "five_hour_source_time": "2026-12-20T11:44:59Z", "weekly_resets_at": "2026-12-20T11:58:00Z"},
            "codex": {"observed_at": "2026-12-20T11:45:00Z", "five_hour_pct": 25},
        })
        write(self.state, "codex-pool.json", {"homes": [{"name": "spare", "path": "/unused"}]})
        write(self.state, "pool-limits.json", {"claude": {"mode": "protect", "until": None},
                                               "codex": {"mode": "close", "until": None},
                                               "expired": {"mode": "close", "until": READ}})
        frame = self.panel.frame(NOW, 120)
        for word in ("old", "reset since", "protected", "closed", "codex-spare", "no reading", "25%"):
            self.assertIn(word, frame)
        for word in ("81%", "91%", "0%", "expired"):
            self.assertNotIn(word, frame)

    def test_two_projects_one_account(self):
        other = self.root / "beta"
        (other / ".orchestration").mkdir(parents=True)
        for ws, key in [(self.ws, "codex-red"), (other, "codex-blue")]:
            reading = {"account": "private-id", "observed_at": READ, "five_hour_pct": 45, "weekly_pct": 27}
            work = attempt(key)
            work["reservations"]["codex"] = work["reservations"][key]
            write(ws / ".orchestration", "provider-state.json",
                  {key: reading, "codex": reading, "_pending": {"same-unit": work}})
        frame = panel.Panel([self.ws, other]).frame(NOW, 120)
        self.assertEqual(frame.count("45%+12%"), 4)
        self.assertEqual(frame.count("27%+4%"), 4)
        self.assertNotIn("private-id", frame)
        for line in frame.splitlines():
            if "45%" in line or "same-unit" in line or "unlocked" in line:
                self.assertTrue(line.startswith(("alpha ", "beta ")), line)

    def test_optional_files_and_expired_lock(self):
        write(self.state, "provider-state.json", {"codex": {"observed_at": READ, "weekly_pct": 32}})
        self.log_unit("u7")
        self.proof("u7", review=True)
        write(self.state, "manager-lock.json", {"holder": "night", "claimed_at": READ, "ttl_minutes": 1})
        (self.state / "orchestration-checkpoint.md").write_text("```\n- **AUTONOMOUS ACTIVE**\n```", encoding="utf-8")
        frame = self.panel.frame(NOW, 80)
        for word in ("32%", "u7  no result  needs review", "u7  no result", "expired"):
            self.assertIn(word, frame)
        self.assertNotIn("autonomous", frame)

    def test_narrow_projects_keep_late_and_ignore_pruned_attempts(self):
        projects = [self.root / name for name in ("long-project", "second-project")]
        for ws in projects:
            folder = ws / ".orchestration"
            folder.mkdir(parents=True)
            (folder / "model-measurements.md").write_text(HISTORY.replace("366", "300"), encoding="utf-8")
            write(folder, "provider-state.json", {"_finished_units": {"pruned": "expired"},
                                                  "_pending": {"u3": dict(attempt("claude"), model="opus-5.6")}})
        frame = panel.Panel(projects).frame(NOW, 60)
        self.assertEqual(frame.count("late"), 2)
        self.assertNotIn("pruned", frame)

    def test_profile_pool_and_old_log_event(self):
        lane = {"model": "demo", "effort": "high", "pool": "custom", "runner": "local", "roles": ["coding"]}
        (self.state / "project-profile.md").write_text(
            "<!-- orchestration-lanes:v1 -->\n```json\n" + json.dumps([lane]) + "\n```\n", encoding="utf-8")
        write(self.state, "provider-state.json", {
            "codex": {"origin": "session_log", "observed_at": READ, "source_time": "2026-12-20T10:00:00Z",
                      "weekly_pct": 78}})
        frame = self.panel.frame(NOW, 100)
        self.assertIn("custom  5h no reading", frame)
        self.assertIn("old", frame)
        self.assertNotIn("78%", frame)

    def test_long_labels_leave_room_for_status(self):
        write(self.state, "provider-state.json", {"claude": {"five_hour_pct": 75,
              "observed_at": "2026-12-20T10:00:00Z", "five_hour_resets_at": READ}})
        write(self.state, "manager-lock.json", {"holder": "界" * 60, "claimed_at": READ})
        (self.state / "orchestration-checkpoint.md").write_text("- **AUTONOMOUS ACTIVE**", encoding="utf-8")
        write(self.state, "lane-outcomes.json", [{"model": "long" * 16, "effort": "high", "role": "coding",
                                                 "unit": "u9", "result": "fail", "date": "2026-12-20"}])
        frame = panel.Panel([self.ws]).frame(NOW, 60)
        for word in ("old", "reset since", "autonomous", "rejected 1"):
            self.assertIn(word, frame)

    def test_bad_json_keeps_one_good_frame_then_recovers(self):
        path = self.state / "provider-state.json"
        path.write_text("{", encoding="utf-8")
        self.assertIn("Invalid", self.panel.frame(NOW, 80))
        write(self.state, path.name, {"claude": {}})
        good = self.panel.frame(NOW, 80)
        for bad in (b'{"codex":', b'{"_pending":[1]}', b'\xff', b'[' * 2000):
            path.write_bytes(bad)
            warning, saved = self.panel.frame(NOW, 80).split("\n", 1)
            self.assertIn("last good frame", warning)
            self.assertEqual(saved, good)
        write(self.state, path.name, {"codex": {}})
        self.assertIn("codex", self.panel.frame(NOW, 80))
        self.assertNotIn("last good", self.panel.frame(NOW, 80))

    def test_narrow_output_and_controls(self):
        attack = "\x1b]8;;url\x07\n\r\x9b2J\u202e"
        write(self.state, "manager-lock.json", {"holder": attack + "界" * 70, "claimed_at": READ})
        write(self.state, "provider-state.json", {attack + "界" * 60: {"five_hour_pct": 24, "weekly_pct": 76,
                                                                      "observed_at": READ}})
        for width in (60, 80, 200):
            frame = panel.Panel([self.ws]).frame(NOW, width)
            self.assertIn("界", frame)
            self.assertIn("24%", frame)
            self.assertIn("76%", frame)
            for line in frame.split("\n"):
                self.assertTrue(line.isprintable() or not line)
                self.assertLessEqual(sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in line), width)
        self.assertTrue(self.panel.frame(NOW, 60).isascii())

    def test_once_and_pipe_are_plain_and_read_only(self):
        before = tree(self.root)
        for extra in ([], ["--once", "--no-color"]):
            result = subprocess.run([sys.executable, "-I", "-B", str(SCRIPTS / "panel.py"), "--workspace",
                                     str(self.ws), "--lang", "tr", "--width", "60", *extra],
                                    capture_output=True, encoding="utf-8", timeout=30, check=True)
            self.assertEqual(result.stdout.count("Havuzlar"), 1)
            self.assertIn("Yönetici", result.stdout)
            self.assertNotIn("\x1b", result.stdout)
        self.assertEqual(tree(self.root), before)

    def test_todo_once_lists_and_keeps_an_unreadable_backlog_in_its_section(self):
        import todo

        self.assertIn("No items.", self.panel.frame(NOW, 80))
        todo.add(self.ws, "Write the plan", when="after lunch", by="manager")
        todo.add(self.ws, "Check the plan")
        todo.set_state(self.ws, 2, "done")
        before = tree(self.root)
        frame = panel.Panel([self.ws], lang="tr").frame(NOW, 80)
        for value in ("Yapılacaklar", "1", "Write the plan", "after lunch", "yönetici", "Check the plan"):
            self.assertIn(value, frame)
        self.assertEqual(tree(self.root), before)
        (self.ws / todo.DEFAULT).write_bytes(b"\xff")
        frame = self.panel.frame(NOW, 80)
        self.assertEqual(frame.count("The to-do list cannot be read."), 1)
        self.assertIn("Manager", frame)


if __name__ == "__main__":
    unittest.main()
