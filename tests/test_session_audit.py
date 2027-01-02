"""Unit tests for one-command session, context-budget, and HEALTH-7D audit (session_audit.py)."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "qb-benchmarks" / "scripts"
SCRIPT = SCRIPTS_DIR / "session_audit.py"
RESOLVE_LANES_SCRIPT = SCRIPTS_DIR / "resolve_lanes.py"
REJECT_TRACKER_SCRIPT = SCRIPTS_DIR / "reject_tracker.py"

sys.path.insert(0, str(SCRIPTS_DIR))
import resolve_lanes  # noqa: E402

VALID_LANES_BLOCK = (
    "\n<!-- orchestration-lanes:v1 -->\n"
    "```json\n"
    "[\n"
    '  {"model": "gpt-6.2-sol", "effort": "high", "pool": "codex", "runner": "codex exec", "roles": ["coding", "review"]}\n'
    "]\n"
    "```\n"
)


def run_cli(workspace, *args, env_extra=None):
    cmd = [sys.executable, "-I", "-B", str(SCRIPT), "--workspace", str(workspace), *args]
    env = os.environ.copy()
    env.setdefault("ORCHESTRATION_NO_UPDATE_CHECK", "1")
    if env_extra:
        env.update(env_extra)
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env)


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


def _init_git_repo(ws):
    subprocess.run(["git", "init", "-q"], cwd=ws, check=True)


def _git_commit(ws, paths, message, extra_env=None):
    env = _git_env()
    if extra_env:
        env.update(extra_env)
    subprocess.run(["git", "add", *paths], cwd=ws, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", message], cwd=ws, check=True, env=env)


class SessionAuditTests(unittest.TestCase):
    def test_isolated_help_exits_0(self):
        res = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), "--help"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--strict", res.stdout)
        self.assertIn("--prune-pending", res.stdout)
        self.assertIn("--autonomous-plan", res.stdout)
        self.assertIn("--no-stamp", res.stdout)

    def test_discovers_custom_backlog_and_verification_queue_from_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / ".orchestration").mkdir()
            (ws / "docs").mkdir()
            (ws / "docs" / "todo.md").write_text(
                "# Tasks\n\n## §0. Focus\n- WIP: 1\n\n## §1. Queue\n- [ ] Build parser\n",
                encoding="utf-8",
            )
            (ws / "docs" / "verify.md").write_text("# Verification\n- [ ] Browser audit\n", encoding="utf-8")
            (ws / ".orchestration" / "project-profile.md").write_text(
                "| Setting | Config |\n| --- | --- |\n"
                "| Task backlog | `docs/todo.md` |\n"
                "| Deferred verification queue | `docs/verify.md` |\n"
                + VALID_LANES_BLOCK,
                encoding="utf-8",
            )
            (ws / ".orchestration" / "orchestration-checkpoint.md").write_text(
                "Goal: Ship v2.0\n", encoding="utf-8"
            )

            res = run_cli(ws, "--strict", "--format", "json")
            self.assertEqual(res.returncode, 0, res.stderr)
            report = json.loads(res.stdout)
            self.assertEqual(report["configured_docs"]["backlog"], "docs/todo.md")
            self.assertEqual(report["configured_docs"]["verification_queue"], "docs/verify.md")
            self.assertEqual(report["context_budget"]["over"], [])
            self.assertIn("docs/todo.md (§0)", report["context_budget"]["startup_parts"])

    def test_missing_orchestration_lanes_marker_fails_strict(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / ".orchestration").mkdir()
            (ws / ".orchestration" / "project-profile.md").write_text(
                "| Setting | Config |\n| --- | --- |\n"
                "| Task backlog | `.orchestration/backlog.md` |\n",
                encoding="utf-8",
            )

            res = run_cli(ws, "--strict", "--format", "json")
            self.assertEqual(res.returncode, 1)
            report = json.loads(res.stdout)
            self.assertTrue(
                any("orchestration-lanes:v1" in item for item in report["context_budget"]["over"]),
                report["context_budget"]["over"],
            )

            # Marker inside a fenced code block does not satisfy the structural check.
            (ws / ".orchestration" / "project-profile.md").write_text(
                "```markdown\n<!-- orchestration-lanes:v1 -->\n```\n",
                encoding="utf-8",
            )
            res_fenced = run_cli(ws, "--strict", "--format", "json")
            self.assertEqual(res_fenced.returncode, 1)

    def test_strict_exits_1_when_checkpoint_or_startup_budget_exceeded(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / ".orchestration").mkdir()
            # Exceeds 8 KB checkpoint budget
            (ws / ".orchestration" / "orchestration-checkpoint.md").write_text("a" * 9000 + "\n", encoding="utf-8")

            non_strict = run_cli(ws)
            self.assertEqual(non_strict.returncode, 0, non_strict.stderr)
            self.assertIn("[OVER]", non_strict.stdout)

            strict = run_cli(ws, "--strict")
            self.assertEqual(strict.returncode, 1)
            self.assertIn("8192 B", strict.stdout)

    def test_startup_counts_gemini_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / ".orchestration").mkdir()
            (ws / "GEMINI.md").write_bytes(b"x" * 46081)
            report = json.loads(run_cli(ws, "--dry-run", "--format", "json").stdout)
            self.assertEqual(report["context_budget"]["startup_bytes"], 46081)
            self.assertTrue(report["context_budget"]["over"])

    def test_tracked_run_and_account_files(self):
        import session_audit
        for name in ("runs/a/job.json", "receipts/a.json", "units.jsonl", "work-queue.json", "ai-connections.json"):
            with self.subTest(name=name):
                self.assertTrue(session_audit._is_tracked_local_or_secret(".orchestration/" + name))

    def test_prune_releases_shared_reservation(self):
        import session_audit
        import shared_quota
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            path = ws / "private/shared.json"
            with patch.dict(os.environ, ORCHESTRATION_SHARED_QUOTA=str(path)):
                shared_quota.main(["enable"])
                rid = shared_quota.reserve(ws, "claude", "old", 1, 1)
                state = ws / resolve_lanes.WORKSPACE_STATE
                state.parent.mkdir()
                state.write_text(json.dumps({"_pending": {"old": {"created_at": "2020-01-01T00:00:00Z"}}}))
                session_audit.inspect_or_prune_pending(ws, prune=True, dry_run=True)
                self.assertIn(rid, json.loads(path.read_bytes())["reservations"])
                session_audit.inspect_or_prune_pending(ws, prune=True)
                self.assertNotIn(rid, json.loads(path.read_bytes())["reservations"])

    def test_prune_pending_dry_run_and_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            orch = ws / ".orchestration"
            orch.mkdir()
            state_path = orch / "provider-state.json"
            fresh_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            state_path.write_text(
                json.dumps(
                    {
                        "codex": {"status": "up", "five_hour_pct": 12, "weekly_pct": 30, "observed_at": fresh_ts},
                        "_pending": {
                            "stale-unit": {"created_at": "2020-01-01T00:00:00Z", "provider": "codex"},
                            "fresh-unit": {"created_at": fresh_ts, "provider": "codex"},
                        },
                    }
                ),
                encoding="utf-8",
            )

            dry = run_cli(ws, "--prune-pending", "--dry-run", "--format", "json")
            self.assertEqual(dry.returncode, 0, dry.stderr)
            dry_data = json.loads(dry.stdout)
            self.assertEqual(dry_data["quota"]["stale"], ["stale-unit"])
            self.assertEqual(dry_data["quota"]["kept"], ["fresh-unit"])
            self.assertEqual(dry_data["quota"]["pruned"], 0)
            self.assertIn("stale-unit", json.loads(state_path.read_text(encoding="utf-8"))["_pending"])

            real = run_cli(ws, "--prune-pending", "--format", "json")
            self.assertEqual(real.returncode, 0, real.stderr)
            real_data = json.loads(real.stdout)
            self.assertEqual(real_data["quota"]["pruned"], 1)
            updated = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertNotIn("stale-unit", updated["_pending"])
            self.assertIn("fresh-unit", updated["_pending"])

    def test_roundtrip_resolve_lanes_pending_observed_at_prune_backup_and_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            orch = ws / ".orchestration"
            orch.mkdir()
            (orch / "project-profile.md").write_text(
                "# Profile\n" + VALID_LANES_BLOCK,
                encoding="utf-8",
            )
            now_utc = datetime.now(timezone.utc)
            fresh_ts = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
            state_path = orch / "provider-state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "codex": {
                            "status": "up",
                            "five_hour_pct": 15,
                            "weekly_pct": 25,
                            "observed_at": fresh_ts,
                        },
                        "_pending": {
                            "U-STALE": {
                                "pool": "codex",
                                "model": "gpt-6.2-sol",
                                "effort": "high",
                                "unit_size": "m",
                                "five_hour_pct": 10,
                                "weekly_pct": 20,
                                "observed_at": "2020-01-01T00:00:00Z",
                                "created_at": "2020-01-01T00:04:00Z",
                            }
                        },
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            if os.name == "posix":
                os.chmod(state_path, 0o644)

            rl = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    str(RESOLVE_LANES_SCRIPT),
                    "--workspace",
                    str(ws),
                    "--role",
                    "coding",
                    "--unit-size",
                    "m",
                    "--unit",
                    "U-REAL",
                    "--format",
                    "json",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(rl.returncode, 0, rl.stderr)
            rl_report = json.loads(rl.stdout)
            self.assertTrue(rl_report["pending_unit"]["stored"])
            self.assertIn("observed_at", rl_report["pending_unit"]["snapshot"])

            after_rl = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertIn("U-REAL", after_rl["_pending"])
            self.assertIn("observed_at", after_rl["_pending"]["U-REAL"])
            self.assertIn("U-STALE", after_rl["_pending"])

            audit = run_cli(ws, "--prune-pending", "--format", "json")
            self.assertEqual(audit.returncode, 0, audit.stderr)
            report = json.loads(audit.stdout)
            self.assertEqual(report["quota"]["kept"], ["U-REAL"])
            self.assertEqual(report["quota"]["stale"], ["U-STALE"])
            self.assertEqual(report["quota"]["pruned"], 1)

            backup_rel = report["quota"]["backup"]
            self.assertIsNotNone(backup_rel)
            self.assertTrue(backup_rel.startswith(".orchestration/pending-backups/"))
            backup_path = ws / backup_rel
            self.assertTrue(backup_path.is_file())
            backup_data = json.loads(backup_path.read_text(encoding="utf-8"))
            self.assertIn("U-STALE", backup_data["_pending"])
            self.assertIn("U-REAL", backup_data["_pending"])

            updated = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertIn("U-REAL", updated["_pending"])
            self.assertNotIn("U-STALE", updated["_pending"])

            if os.name == "posix":
                mode = stat.S_IMODE(state_path.stat().st_mode)
                self.assertEqual(mode, 0o644)
                self.assertNotEqual(mode, 0o600)

    def test_fenced_code_blocks_do_not_shadow_backlog_sec0_or_autonomous_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            orch = ws / ".orchestration"
            orch.mkdir()
            (ws / "docs").mkdir()

            (orch / "project-profile.md").write_text(
                "```markdown\n"
                "| Task backlog | `docs/fake-backlog.md` |\n"
                "```\n"
                "| Setting | Config |\n| --- | --- |\n"
                "| Task backlog | `docs/real-backlog.md` |\n"
                + VALID_LANES_BLOCK,
                encoding="utf-8",
            )
            (ws / "docs" / "real-backlog.md").write_text(
                "# Backlog\n\n"
                "```markdown\n"
                "## §0. Fake Section Inside Fence\n"
                + ("x" * 2000 + "\n")
                + "```\n\n"
                "## §0. Real Focus\n"
                "- WIP: 1\n\n"
                "## §1. Later\n"
                + ("y" * 3000 + "\n"),
                encoding="utf-8",
            )

            recent_ts = (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
            (orch / "update-check.json").write_text(
                json.dumps(
                    {
                        "latest_version": "9.9.9",
                        "checked_at": recent_ts,
                        "last_attempt_at": recent_ts,
                    }
                ),
                encoding="utf-8",
            )

            # AUTONOMOUS ACTIVE only inside fenced code block -> must NOT trigger autonomous mode.
            (orch / "orchestration-checkpoint.md").write_text(
                "Goal: Regular session\n"
                "```markdown\n"
                "- **AUTONOMOUS ACTIVE** · end `2026-12-21 07:00`\n"
                "```\n",
                encoding="utf-8",
            )
            normal_res = run_cli(
                ws,
                "--no-update-check",
                "--format",
                "json",
                env_extra={"ORCHESTRATION_NO_UPDATE_CHECK": "0"},
            )
            self.assertEqual(normal_res.returncode, 0, normal_res.stderr)
            normal_report = json.loads(normal_res.stdout)
            self.assertEqual(normal_report["configured_docs"]["backlog"], "docs/real-backlog.md")
            sec0_bytes = normal_report["context_budget"]["startup_parts"]["docs/real-backlog.md (§0)"]
            self.assertLess(sec0_bytes, 100)
            self.assertIn("[Update available]", normal_report["update"]["notice"])
            self.assertNotIn("Morning Queue", normal_report["update"]["notice"])

            # Line-anchored AUTONOMOUS ACTIVE outside fences -> MUST trigger autonomous mode.
            (orch / "orchestration-checkpoint.md").write_text(
                "- **AUTONOMOUS ACTIVE** · end `2026-12-21 07:00`\nGoal: Overnight run\n",
                encoding="utf-8",
            )
            auto_res = run_cli(
                ws,
                "--no-update-check",
                "--format",
                "json",
                env_extra={"ORCHESTRATION_NO_UPDATE_CHECK": "0"},
            )
            self.assertEqual(auto_res.returncode, 0, auto_res.stderr)
            auto_report = json.loads(auto_res.stdout)
            self.assertIn("Morning Queue", auto_report["update"]["notice"])

    def test_broken_archive_link_fails_strict_and_valid_link_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            orch = ws / ".orchestration"
            orch.mkdir()
            (orch / "project-profile.md").write_text("# Profile\n" + VALID_LANES_BLOCK, encoding="utf-8")
            (orch / "orchestration-checkpoint.md").write_text(
                "See `.orchestration/archive/2026-12-20-old.md` for details.\n",
                encoding="utf-8",
            )

            broken = run_cli(ws, "--strict", "--format", "json")
            self.assertEqual(broken.returncode, 1)
            broken_report = json.loads(broken.stdout)
            self.assertTrue(
                any("missing archive target" in item for item in broken_report["context_budget"]["over"]),
                broken_report["context_budget"]["over"],
            )

            (orch / "archive").mkdir()
            (orch / "archive" / "2026-12-20-old.md").write_text("# Archived\n", encoding="utf-8")
            ok = run_cli(ws, "--strict", "--format", "json")
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(json.loads(ok.stdout)["context_budget"]["over"], [])

    def test_stale_checkpoint_header_date_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _init_git_repo(ws)
            orch = ws / ".orchestration"
            orch.mkdir()
            (orch / "project-profile.md").write_text("# Profile\n" + VALID_LANES_BLOCK, encoding="utf-8")
            cp = orch / "orchestration-checkpoint.md"
            cp.write_text("**Last updated:** 2020-01-01\nGoal: Test\n", encoding="utf-8")
            _git_commit(ws, [".orchestration/orchestration-checkpoint.md"], "docs: checkpoint")

            res = run_cli(ws, "--format", "json")
            self.assertEqual(res.returncode, 0, res.stderr)
            warnings = json.loads(res.stdout)["context_budget"]["warnings"]
            self.assertTrue(any("stale header date" in w for w in warnings), warnings)

    def test_verification_queue_over_five_closed_items_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            orch = ws / ".orchestration"
            orch.mkdir()
            (ws / "docs").mkdir()
            (orch / "project-profile.md").write_text(
                "| Setting | Config |\n| --- | --- |\n"
                "| Deferred verification queue | `docs/verify.md` |\n"
                + VALID_LANES_BLOCK,
                encoding="utf-8",
            )
            closed_lines = "\n".join(f"- [x] Verified item {i}" for i in range(6))
            (ws / "docs" / "verify.md").write_text(f"# Verify\n{closed_lines}\n", encoding="utf-8")

            res = run_cli(ws, "--format", "json")
            self.assertEqual(res.returncode, 0, res.stderr)
            warnings = json.loads(res.stdout)["context_budget"]["warnings"]
            self.assertTrue(any("6 closed - [x] items" in w for w in warnings), warnings)

    def test_tracked_local_and_secret_files_warn(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _init_git_repo(ws)
            orch = ws / ".orchestration"
            orch.mkdir()
            (ws / ".env").write_text("SECRET=1\n", encoding="utf-8")
            (ws / ".env.example").write_text("SECRET=placeholder\n", encoding="utf-8")
            (orch / "provider-state.json").write_text("{}\n", encoding="utf-8")
            _git_commit(ws, [".env", ".env.example", ".orchestration/provider-state.json"], "chore: initial")

            res = run_cli(ws, "--format", "json")
            self.assertEqual(res.returncode, 0, res.stderr)
            report = json.loads(res.stdout)
            tracked = report["git"]["tracked_local_files"]
            self.assertIn(".env", tracked)
            self.assertIn(".orchestration/provider-state.json", tracked)
            self.assertNotIn(".env.example", tracked)
            self.assertTrue(
                any("Tracked local/secret file(s)" in w for w in report["context_budget"]["warnings"]),
                report["context_budget"]["warnings"],
            )

    def test_discovers_skill_local_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            local_dir = ws / ".orchestration" / "skill-local"
            local_dir.mkdir(parents=True)
            (local_dir / "qb-astra.md").write_text("# Local override\n", encoding="utf-8")
            (local_dir / "notes.txt").write_text("ignored\n", encoding="utf-8")

            res_json = run_cli(ws, "--format", "json")
            self.assertEqual(res_json.returncode, 0, res_json.stderr)
            self.assertEqual(
                json.loads(res_json.stdout)["skill_overrides"],
                [".orchestration/skill-local/qb-astra.md"],
            )

            res_text = run_cli(ws)
            self.assertEqual(res_text.returncode, 0, res_text.stderr)
            self.assertIn("Skill overrides: .orchestration/skill-local/qb-astra.md", res_text.stdout)

    def test_session_stamp_write_vs_no_stamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _init_git_repo(ws)
            (ws / ".orchestration").mkdir()
            (ws / "README.md").write_text("hello\n", encoding="utf-8")
            _git_commit(ws, ["README.md"], "init")
            stamp_path = ws / ".orchestration" / "session-stamp.json"

            no_stamp = run_cli(ws, "--no-stamp", "--format", "json")
            self.assertEqual(no_stamp.returncode, 0, no_stamp.stderr)
            self.assertFalse(stamp_path.exists())
            self.assertEqual(json.loads(no_stamp.stdout)["session_stamp"]["status"], "skipped")

            with_stamp = run_cli(ws, "--format", "json")
            self.assertEqual(with_stamp.returncode, 0, with_stamp.stderr)
            self.assertTrue(stamp_path.is_file())
            stamp_data = json.loads(stamp_path.read_text(encoding="utf-8"))
            head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ws, capture_output=True, text=True, check=True).stdout.strip()
            self.assertEqual(stamp_data["head"], head)
            self.assertIn("stamped_at", stamp_data)

    def test_autonomous_plan_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            orch = ws / ".orchestration"
            orch.mkdir()
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    str(REJECT_TRACKER_SCRIPT),
                    "--workspace",
                    str(ws),
                    "lock",
                    "--target",
                    "billing-parser",
                    "--status",
                    "PARKED",
                    "--date",
                    "2026-12-20",
                ],
                check=True,
                capture_output=True,
                text=True,
            )

            plan_none = orch / "plan-none.md"
            plan_none.write_text("# Overnight Plan\nTarget: none\n", encoding="utf-8")
            r_none = run_cli(ws, "--autonomous-plan", str(plan_none), "--format", "json")
            self.assertEqual(r_none.returncode, 0, r_none.stderr)
            self.assertTrue(json.loads(r_none.stdout)["read_only"])
            self.assertEqual(json.loads(r_none.stdout)["plan_complete"]["status"], "unknown")

            plan_open = orch / "plan-open.md"
            plan_open.write_text("# Overnight Plan\nTarget: search-indexer\n", encoding="utf-8")
            r_open = run_cli(ws, "--autonomous-plan", str(plan_open), "--format", "json")
            self.assertEqual(r_open.returncode, 0, r_open.stderr)
            self.assertTrue(json.loads(r_open.stdout)["valid"])

            plan_blocked = orch / "plan-blocked.md"
            plan_blocked.write_text("# Overnight Plan\nTarget: billing-parser\n", encoding="utf-8")
            r_blocked = run_cli(ws, "--autonomous-plan", str(plan_blocked), "--format", "json")
            self.assertEqual(r_blocked.returncode, 1)
            self.assertFalse(json.loads(r_blocked.stdout)["valid"])

            plan_harm_none = orch / "plan-harm-none.md"
            plan_harm_none.write_text(
                "# Overnight Plan\nTarget: billing-parser\nHarm class: none\n",
                encoding="utf-8",
            )
            r_harm = run_cli(ws, "--autonomous-plan", str(plan_harm_none), "--format", "json")
            self.assertEqual(r_harm.returncode, 1, r_harm.stdout)
            self.assertIn("reject_tracker.py approve", json.loads(r_harm.stdout)["error"])

            plan_approved = orch / "plan-approved.md"
            plan_approved.write_text(
                "# Overnight Plan\nTarget: billing-parser\nOperator approval: 2026-12-20\n",
                encoding="utf-8",
            )
            r_self = run_cli(ws, "--autonomous-plan", str(plan_approved), "--format", "json")
            self.assertEqual(r_self.returncode, 1, "a date typed in the plan is not a recorded approval")
            subprocess.run(
                [sys.executable, "-I", "-B", str(SCRIPTS_DIR / "reject_tracker.py"), "--workspace", str(ws),
                 "approve", "--target", "billing-parser", "--date", "2026-12-20"],
                check=True, capture_output=True, text=True,
            )
            r_appr = run_cli(ws, "--autonomous-plan", str(plan_approved), "--format", "json")
            self.assertEqual(r_appr.returncode, 0, r_appr.stderr)
            self.assertTrue(json.loads(r_appr.stdout)["valid"])

    def test_malformed_pending_timestamp_and_nonfinite_max_age_hours_do_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            orch = ws / ".orchestration"
            orch.mkdir()
            (orch / "provider-state.json").write_text(
                json.dumps(
                    {
                        "_pending": {
                            "bad-ts": {"created_at": "not-a-timestamp", "pool": "codex"},
                        }
                    }
                ),
                encoding="utf-8",
            )

            res = run_cli(ws, "--format", "json")
            self.assertEqual(res.returncode, 0, res.stderr)
            report = json.loads(res.stdout)
            self.assertEqual(report["quota"]["stale"], [])
            self.assertEqual(report["quota"]["unknown_age"], ["bad-ts"])

            for bad_age in ("inf", "nan", "-1"):
                with self.subTest(max_age=bad_age):
                    bad = run_cli(ws, "--max-age-hours", bad_age)
                    self.assertEqual(bad.returncode, 2)
                    self.assertIn("ERROR:", bad.stderr)
                    self.assertNotIn("Traceback", bad.stderr)

    def test_health_7d_detects_records_only_commits_and_parked_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _init_git_repo(ws)
            (ws / ".orchestration").mkdir()
            (ws / "src").mkdir()

            # 1 product commit + 4 records-only commits => 20% product share (< 25% -> RED)
            (ws / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
            _git_commit(ws, ["src/app.py"], "feat: app")

            for i in range(4):
                (ws / ".orchestration" / "orchestration-checkpoint.md").write_text(f"Note {i}\n", encoding="utf-8")
                _git_commit(ws, [".orchestration/orchestration-checkpoint.md"], f"docs: checkpoint {i}")

            res = run_cli(ws, "--format", "json")
            self.assertEqual(res.returncode, 0, res.stderr)
            h = json.loads(res.stdout)["health"]
            self.assertEqual(h["total_commits"], 5)
            self.assertEqual(h["product_commits"], 1)
            self.assertEqual(h["records_only_commits"], 4)
            self.assertEqual(h["product_share_pct"], 20.0)
            self.assertEqual(h["level"], "RED")


class AuditInputTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ws = Path(self._tmp.name)
        (self.ws / ".orchestration").mkdir()

    def test_malformed_lock_timestamp_is_reported_with_the_rest_of_the_audit(self):
        (self.ws / ".orchestration" / "manager-lock.json").write_text(
            json.dumps({"holder": "x", "heartbeat_at": "garbage"}), encoding="utf-8"
        )
        res = run_cli(self.ws)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Manager lock: error (Invalid ISO-8601 heartbeat_at", res.stdout)
        self.assertIn("HEALTH-7D", res.stdout)

    LANE = {"model": "claude-opus-5-6", "effort": "high", "pool": "claude", "runner": "claude", "roles": ["coding"]}

    def _write_profile(self, lanes):
        (self.ws / ".orchestration" / "project-profile.md").write_text(
            f"<!-- orchestration-lanes:v1 -->\n```json\n{json.dumps(lanes)}\n```\n", encoding="utf-8",
        )

    def _write_state(self, **extra):
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        path = self.ws / ".orchestration" / "provider-state.json"
        path.write_text(json.dumps({"claude": {
            "status": "up", "five_hour_pct": 10, "weekly_pct": 20, "observed_at": now,
        }, **extra}, indent=2), encoding="utf-8")
        return path

    def test_autonomous_audit_requires_routable_lanes(self):
        self._write_state()
        profile = self.ws / ".orchestration" / "project-profile.md"
        self._write_profile([self.LANE])
        good = run_cli(self.ws, "--strict", "--autonomous")
        self.assertEqual(good.returncode, 0, good.stdout + good.stderr)
        self.assertIn("Plan complete: unknown: the plan lists no units", good.stdout)
        for lanes, reason in (
            ([{}], "requires model, effort, pool, runner and roles"),
            ([self.LANE, self.LANE], "Duplicate authorized lane"),
            ([], "authorizes no lane with measurements"),
            ([{**self.LANE, "model": "claude-unmeasured-9"}], "authorizes no lane with measurements"),
            ([{**self.LANE, "model": "gpt-6.2-sol", "pool": "codex"}], "No authorized lane can take work now. gpt-6.2-sol:high (codex)"),
        ):
            with self.subTest(reason=reason):
                self._write_profile(lanes)
                res = run_cli(self.ws, "--autonomous")
                self.assertEqual(res.returncode, 1, res.stdout)
                self.assertIn(reason, res.stderr)
        self._write_profile([{}])
        strict = run_cli(self.ws, "--strict", "--format", "json")
        self.assertEqual(strict.returncode, 1)
        self.assertIn("requires model, effort", json.loads(strict.stdout)["context_budget"]["over"][0])
        profile.unlink()
        self.assertIn("declares no authorized lanes", run_cli(self.ws, "--autonomous").stderr)

        self._write_profile([self.LANE])
        measurements = self.ws / ".orchestration" / "model-measurements.md"
        measurements.write_text("<!-- workspace-measurements:v1 -->\n<!-- observations:start -->\n", encoding="utf-8")
        self.assertEqual(run_cli(self.ws, "--autonomous").returncode, 1)
        measurements.unlink()
        (self.ws / ".orchestration" / "codex-pool.json").write_text("{", encoding="utf-8")
        self.assertIn("Failed to read config", run_cli(self.ws, "--autonomous").stderr)

    def test_autonomous_audit_needs_one_lane_that_can_take_work(self):
        now = datetime.now(timezone.utc)
        good = {"five_hour_pct": 10, "weekly_pct": 10, "observed_at": now.isoformat()}
        codex = {**self.LANE, "model": "gpt-6.2-sol", "pool": "codex", "runner": "codex"}
        unmeasured = {**self.LANE, "model": "claude-unmeasured-9"}
        for name, lanes, state, code in (
            ("healthy", [codex], {"codex": good}, 0),
            ("split facts", [codex, unmeasured], {"claude": good}, 1),
            ("outage", [codex], {"codex": {**good, "status": "down", "down_until": (now + timedelta(hours=1)).isoformat()}}, 1),
            ("limit", [codex], {"codex": {**good, "weekly_pct": 98}}, 1),
            ("no room for a unit", [codex], {"codex": {**good, "weekly_pct": 89.99}}, 1),
            ("stale", [codex], {"codex": {**good, "observed_at": (now - timedelta(hours=1)).isoformat()}}, 1),
            ("second lane works", [codex, self.LANE], {"codex": {**good, "weekly_pct": 98}, "claude": good}, 0),
            ("review only", [{**codex, "roles": ["review"]}], {"codex": good}, 0),
        ):
            with self.subTest(name=name):
                self._write_profile(lanes)
                (self.ws / ".orchestration" / "provider-state.json").write_text(json.dumps(state), encoding="utf-8")
                res = run_cli(self.ws, "--autonomous")
                self.assertEqual(res.returncode, code, res.stdout + res.stderr)

    def test_autonomous_audit_considers_only_configured_seats(self):
        self._write_profile([{**self.LANE, "model": "gpt-6.2-sol", "pool": "codex", "runner": "codex"}])
        entry = {"five_hour_pct": 10, "weekly_pct": 10, "observed_at": datetime.now(timezone.utc).isoformat()}
        (self.ws / ".orchestration" / "codex-pool.json").write_text(json.dumps({
            "thresholds": {"five_hour": 90, "weekly": 90},
            "homes": [{"name": "Work", "path": str(self.ws / "home"), "tier": "business"}],
        }), encoding="utf-8")
        for seat, code in (("codex-work", 0), ("codex-removed", 1)):
            with self.subTest(seat=seat):
                (self.ws / ".orchestration" / "provider-state.json").write_text(json.dumps({seat: entry}), encoding="utf-8")
                res = run_cli(self.ws, "--autonomous")
                self.assertEqual(res.returncode, code, res.stdout + res.stderr)

    def test_autonomous_audit_agrees_with_the_resolver_about_measured_pools(self):
        self._write_profile([{**self.LANE, "model": "gpt-6.2-sol", "pool": "codex", "runner": "codex"}])
        now = datetime.now(timezone.utc).isoformat()
        path = self.ws / ".orchestration" / "provider-state.json"
        for keys in (["codex"], ["OpenAI"], ["codex-work"], ["codex", "codex-work"], ["gpt-6.2-sol"], ["claude"],
                     ["claude", "gpt-6.2-sol"], ["claude", "codex"]):
            with self.subTest(keys=keys):
                path.write_text(json.dumps({
                    key: {"five_hour_pct": 5, "weekly_pct": 5, "observed_at": now} for key in keys
                }), encoding="utf-8")
                gate = resolve_lanes.resolve_from_paths(
                    workspace=self.ws, candidate="gpt-6.2-sol:high",
                    account="codex-work" if "codex-work" in keys else None,
                )["candidate"]["dispatch_ok"]
                self.assertEqual(run_cli(self.ws, "--autonomous").returncode, 0 if gate else 1)

    def test_unit_history_does_not_use_up_the_state_budget(self):
        self._write_profile([self.LANE])
        history = {f"review-module-{number:05d}-attempt-01": "completed" for number in range(5000)}
        path = self._write_state(_finished_units=history)
        for number in range(12):
            gate = resolve_lanes.resolve_from_paths(
                workspace=self.ws, candidate="claude-opus-5-6:high", unit_size="xs", unit=f"active-{number}",
            )
            self.assertTrue(gate["pending_unit"]["stored"], gate["pending_unit"])
        self.assertGreater(path.stat().st_size, 200_000)
        res = run_cli(self.ws, "--strict", "--autonomous", "--prune-pending")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        with self.assertRaisesRegex(ValueError, "terminal status 'completed'"):
            resolve_lanes.resolve_from_paths(
                workspace=self.ws, candidate="claude-opus-5-6:high", unit_size="xs", unit="review-module-00000-attempt-01",
            )
        # Oversized quota entries still count.
        self._write_state(codex={"note": "x" * 21_000})
        self.assertIn("provider-state.json", run_cli(self.ws, "--strict").stdout)
        self.assertEqual(run_cli(self.ws, "--strict").returncode, 1)

    def test_autonomous_audit_fails_on_an_unreadable_lock_or_reject_registry(self):
        orch = self.ws / ".orchestration"
        self._write_profile([self.LANE])
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        (orch / "provider-state.json").write_text(json.dumps({"claude": {
            "status": "up", "five_hour_pct": 10, "weekly_pct": 20, "observed_at": now,
        }}), encoding="utf-8")
        ready = run_cli(self.ws, "--autonomous")
        self.assertEqual(ready.returncode, 0, ready.stdout + ready.stderr)
        (orch / "manager-lock.json").write_text("{", encoding="utf-8")
        broken = run_cli(self.ws, "--autonomous")
        self.assertEqual(broken.returncode, 1, broken.stdout)
        self.assertIn("manager lock is unreadable", broken.stderr)
        self.assertIn("HEALTH-7D", broken.stdout)
        self.assertEqual(run_cli(self.ws, "--require-ready").returncode, 0)
        (orch / "manager-lock.json").unlink()
        (orch / "target-rejects.json").write_text("{", encoding="utf-8")
        unknown = run_cli(self.ws, "--autonomous")
        self.assertEqual(unknown.returncode, 1, unknown.stdout)
        self.assertIn("target-rejects.json is unreadable", unknown.stderr)
        self.assertEqual(run_cli(self.ws, "--require-ready").returncode, 0)

    def test_oversized_health_window_is_an_error(self):
        for days in ("9999999", "99999999999999999999"):
            res = run_cli(self.ws, "--health-days", days)
            self.assertEqual(res.returncode, 1, res.stderr)
            self.assertIn("--health-days is too large", res.stderr)

    def test_undecodable_and_spaced_tracked_names(self):
        _init_git_repo(self.ws)
        blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.ws, input=b"x",
                              capture_output=True, check=True).stdout.strip()
        entries = b"".join(b"100644 " + blob + b" 0\t" + name + b"\0" for name in (b"caf\xe9.txt", b"a b/.env"))
        subprocess.run(["git", "update-index", "-z", "--index-info"], cwd=self.ws, input=entries, check=True)
        res = run_cli(self.ws)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("git rm --cached 'a b/.env'", res.stdout)

    def test_markdown_around_a_locked_plan_target_does_not_hide_it(self):
        subprocess.run([sys.executable, "-I", "-B", str(REJECT_TRACKER_SCRIPT), "--workspace", str(self.ws),
                        "lock", "--target", "slow-query"], check=True, capture_output=True)
        plan = self.ws / "plan.md"
        plan.write_text("Target: `slow-query`\n", encoding="utf-8")
        res = run_cli(self.ws, "--autonomous-plan", str(plan))
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertIn("requires operator approval", res.stderr)


if __name__ == "__main__":
    unittest.main()
