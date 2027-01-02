"""Offline Quebee setup checks."""

from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "qb-benchmarks" / "scripts"))

import doctor
import manager_lock
import resolve_lanes as lanes


class DoctorTests(unittest.TestCase):
    def test_the_phone_connection_is_checked_only_when_a_phone_is_paired(self):
        import phone_link

        rows = []
        say, add = lambda en, tr: en, lambda *row: rows.append(row)
        folder = self.root / "config"
        with patch.object(phone_link, "config_dir", return_value=folder), patch.object(phone_link, "status") as status:
            doctor.check_phone(add, say)
            self.assertFalse(folder.exists())
            status.assert_not_called()
            folder.mkdir()
            with patch.object(phone_link, "_read", return_value={"devices": [{}]}):
                (folder / "phone.json").touch()
                doctor.check_phone(add, say)
                (folder / "phone-server.lock").touch()
                doctor.check_phone(add, say)
                with doctor.file_mutex(folder / "phone-server.lock", timeout_sec=0):
                    doctor.check_phone(add, say)
                status.side_effect = phone_link.PhoneError("Install Tailscale on this computer. {0}", "https://tailscale.com/download")
                doctor.check_phone(add, say)
        self.assertEqual([row[0] for row in rows], ["ok", "note", "note", "ok", "note"])
        self.assertIn("https://tailscale.com/download", rows[-1][2])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.now = datetime.now(timezone.utc)
        self.write(str(lanes.WORKSPACE_PROFILE), lanes.PROFILE_MARKER + '\n```json\n'
                   '{"extends":"default","pools":["codex"]}\n```\n')
        self.state = {"codex": {"five_hour_pct": 5, "weekly_pct": 10, "observed_at": self.now.isoformat()}}
        self.write(str(lanes.WORKSPACE_STATE), json.dumps(self.state))
        for mock in (
            patch.dict(doctor.os.environ, {"CODEX_POOL_CONFIG": str(self.root / ".orchestration/codex-pool.json"),
                                             "XDG_CONFIG_HOME": str(self.root / "config")}),  # No phone of the person who tests.
            patch.object(doctor, "git", side_effect=lambda ws, *args: str(ws) if "--show-toplevel" in args else "head"),
            patch.object(doctor.logins, "find", return_value=[{"pool": "codex"}]),
            patch.object(doctor.shutil, "which", side_effect=lambda name: name if name == "codex" else None),
            patch.object(doctor.read_quota, "find_agy", return_value=None),
            patch.object(doctor.read_quota, "_resolve_claude_credentials_path", return_value=self.root / "absent"),
            patch.object(doctor.check_updates, "fetch_latest_release", side_effect=AssertionError),
            patch.object(doctor.logins, "read", side_effect=AssertionError),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_doctor(self, *args, lang="en"):
        out = StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code = doctor.main(["--workspace", str(self.root), "--lang", lang, *args])
        return code, out.getvalue()

    def test_healthy_text_has_one_line_and_all_has_details(self):
        code, output = self.run_doctor()
        self.assertEqual(code, 0)
        self.assertEqual(output.splitlines(), ["Quebee setup looks good."])
        code, output = self.run_doctor("--all", "--format", "json")
        self.assertEqual(code, 0)
        rows = json.loads(output)["checks"]
        self.assertTrue(all(row["status"] == "ok" for row in rows))
        self.assertTrue(any("One signed-in client is enough" in row["message"] for row in rows))
        codex = next(row for row in rows if "gpt-6.2-sol:medium" in row["message"])
        for word in ("supported", "allowed", "measured"):
            self.assertIn(word, codex["message"])
        unused = next(row for row in rows if "claude-opus-5-6:medium" in row["message"])
        self.assertIn("allowed no", unused["message"])

    def add_codex_seats(self):
        homes = {name: self.root / f"codex {name}" for name in ("main", "work")}
        doctor.logins.add(self.root, [{"pool": "codex", "name": name, "folder": str(home),
                                      "tier": "personal", "own": name != "main"} for name, home in homes.items()])
        return homes

    def test_healthy_codex_seats_need_no_shared_reading(self):
        self.add_codex_seats()
        state = doctor.read_quota.load_state(self.root / lanes.WORKSPACE_STATE)
        self.assertNotIn("codex", state)
        state["codex-work"] = self.state["codex"].copy()
        self.write(str(lanes.WORKSPACE_STATE), json.dumps(state))
        self.assertEqual(self.run_doctor(), (0, "Quebee setup looks good.\n"))
        code, output = self.run_doctor("--all", "--format", "json")
        self.assertEqual(code, 0)
        rows = json.loads(output)["checks"]
        for key in state:
            self.assertEqual(sum(row["message"].startswith(key + " ") for row in rows), 2)

    def test_codex_quota_repairs_keep_seat_and_shared_readings_distinct(self):
        homes = self.add_codex_seats()
        state = doctor.read_quota.load_state(self.root / lanes.WORKSPACE_STATE)
        state["codex-main"]["observed_at"] = (self.now - timedelta(minutes=20)).isoformat()
        state["codex"] = state["codex-main"].copy()
        self.write(str(lanes.WORKSPACE_STATE), json.dumps(state))
        code, output = self.run_doctor("--format", "json")
        self.assertEqual(code, 0)
        rows = json.loads(output)["checks"]
        for name, home in homes.items():
            with self.subTest(seat=name):
                key = f"codex-{name}"
                seat_rows = [row for row in rows if row["message"].startswith(key + " ")]
                self.assertEqual(len(seat_rows), 2)
                command = doctor.script(self.root, "read_quota.py", "--source", "codex", "--write",
                                        "--codex-home", str(home), "--codex-pool", key)
                self.assertTrue(all(row["repair"] == command for row in seat_rows))
        shared = [row for row in rows if row["message"].startswith("codex ")]
        self.assertEqual(len(shared), 2)
        self.assertTrue(all("shared Codex quota" in row["repair"] for row in shared))

    def test_saved_codex_seat_without_pool_config_needs_no_shared_reading(self):
        self.write(str(lanes.WORKSPACE_STATE), json.dumps({"codex-work": self.state["codex"]}))
        self.assertEqual(self.run_doctor(), (0, "Quebee setup looks good.\n"))

    def test_invalid_codex_pool_does_not_offer_an_unscoped_write(self):
        self.write(".orchestration/codex-pool.json", "{")
        self.write(str(lanes.WORKSPACE_STATE), "{}")
        code, output = self.run_doctor()
        self.assertEqual(code, 4)
        self.assertIn("codex-pool.json", output)
        self.assertNotIn("read_quota.py", output)

    def test_repairs_and_diagnostics_are_offline_and_do_not_echo_keys(self):
        self.write("AGENTS.md", "Rule\n" + "x" * 8192 + "\napi_key = 'diagnosis-test-value-123456'\n")
        self.write(".orchestration/notes/note.txt", "Example\nsk-ant-" + "x" * 30 + "\n")
        self.write(".codex/hooks.json", json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command",
            "command": 'python3 -I -B "$(git rev-parse --show-toplevel 2>/dev/null || pwd)/.agents/skills/qb-benchmarks/scripts/orchestration_hook.py"'}]}]}}))
        self.write(".agents/hooks.json", json.dumps({"name": [{"hooks": [{"command":
            "python3 -I -B ./skills/qb-benchmarks/scripts/orchestration_hook.py"}]}]}))
        self.write(".claude/settings.json", json.dumps({"hooks": {"Stop": [{"hooks": [{"command":
            'python3 -I -B "${CLAUDE_PROJECT_DIR}/.claude/hooks/missing.py"'}]}]}}))
        self.write(".agents/skills/qb-benchmarks/scripts/orchestration_hook.py", "")
        self.write(".agents/skills/qb-benchmarks/VERSION", "1.0.0")
        self.write(".claude/skills/qb-benchmarks/VERSION", "2.0.0")
        self.write(str(manager_lock.WORKSPACE_LOCK), json.dumps({"holder": "test", "ttl_minutes": 30,
                   "claimed_at": (self.now - timedelta(hours=1)).isoformat()}))
        self.state["codex"]["five_hour_observed_at"] = (self.now - timedelta(minutes=20)).isoformat()
        self.state["claude"] = {"status": "down", "limit": "Claude login expired"}
        self.state["_pending"] = {"old": {"pool": "codex", "model": "gpt-6.2-sol", "effort": "high",
                                         "unit_size": "m", "created_at": (self.now - timedelta(days=2)).isoformat()}}
        self.write(str(lanes.WORKSPACE_STATE), json.dumps(self.state))
        self.write(".orchestration/update-check.json", '{"latest_version": "9.9.9"}')
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        installed_version = doctor.check_updates.read_installed_version
        with patch.object(doctor.check_updates, "read_installed_version",
                          side_effect=lambda *args, **kw: installed_version(*args, **kw) if args else "1.0.0"):
            code, output = self.run_doctor("--format", "json")
        self.assertEqual(code, 4)
        checks = json.loads(output)["checks"]
        self.assertTrue(all(row.get("repair") for row in checks))
        for value in ("AGENTS.md:3", ".orchestration/notes/note.txt:2", "8 KB", "Claude login expired",
                      "claude auth login", "20.0 min", "five-hour", "old", "24 hours", "manager_lock.py",
                      "different versions", "9.9.9", ".claude/settings.json", ".claude/hooks/missing.py"):
            self.assertIn(value, output)
        self.assertNotIn(".agents/hooks.json", output)  # Both template paths resolve to the existing script.
        self.assertNotIn(".codex/hooks.json", output)
        self.assertNotIn("diagnosis-test-value", output)
        self.assertNotIn("sk-ant-", output)
        self.assertEqual({p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}, before)

    def test_first_commit_and_bad_profile_are_problems_in_turkish(self):
        self.write(str(lanes.WORKSPACE_PROFILE), lanes.PROFILE_MARKER + "\ninvalid")
        with patch.object(doctor, "git", side_effect=lambda ws, *args: str(ws) if "--show-toplevel" in args else ""):
            code, output = self.run_doctor(lang="tr")
        self.assertEqual(code, 4)
        self.assertIn("İlk Git kaydı", output)
        self.assertIn("git commit", output)
        self.assertIn("proje profili", output.lower())

    def test_git_is_missing_or_not_initialized(self):
        with patch.object(doctor, "git", return_value=""):
            code, output = self.run_doctor()
        self.assertEqual(code, 4)
        self.assertIn("git init", output)

    def test_expired_local_claude_credentials_and_old_python(self):
        credentials = self.write(".claude/.credentials.json", json.dumps({"claudeAiOauth": {
            "accessToken": "fake-oauth-value", "expiresAt": int(self.now.timestamp() - 60) * 1000}}))
        with patch.object(doctor.read_quota, "_resolve_claude_credentials_path", return_value=credentials), \
                patch.object(doctor.sys, "version_info", (3, 8, 0)):
            code, output = self.run_doctor()
        self.assertEqual(code, 4)
        self.assertIn("Claude login expired", output)
        self.assertIn("claude auth login", output)
        self.assertIn("Python 3.9", output)
        self.assertNotIn("fake-oauth-value", output)

    def test_missing_workspace_cannot_run(self):
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(doctor.main(["--workspace", str(self.root / "absent"), "--format", "json"]), 1)
        self.assertIn("error", json.loads(output.getvalue()))


if __name__ == "__main__":
    unittest.main()
