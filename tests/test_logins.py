"""Logins of this computer are found, shown and listed without a question to the user."""

import base64
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "qb-benchmarks" / "scripts"))

import accounts
import codex_pool
import dashboard
import logins
import web_panel

NOW = datetime.now(timezone.utc)


class LoginTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.home, self.ws = root / "home", root / "shop"
        self.home.mkdir()
        self.ws.mkdir()
        clean = {key: value for key, value in os.environ.items()
                 if key not in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "GEMINI_DAEMON_DIR", "CODEX_POOL_CONFIG")}
        for change in (patch.dict(os.environ, {**clean, "HOME": str(self.home), "USERPROFILE": str(self.home)}, clear=True),
                       patch.object(logins.read_quota, "find_agy", return_value=None),
                       patch.object(logins.read_quota, "_resolve_antigravity_daemon_dir", return_value=root / "none")):
            change.start()
            self.addCleanup(change.stop)

    def codex(self, folder, user, plan="plus", pct=None):
        path = self.home / folder
        path.mkdir()
        claims = {"https://api.openai.com/auth": {"chatgpt_plan_type": plan, "chatgpt_user_id": user,
                                                  "chatgpt_account_id": "team"}}
        body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
        (path / "auth.json").write_text(json.dumps({"tokens": {"id_token": f"x.{body}.x", "account_id": "team"}}))
        if pct is not None:
            day = path / "sessions" / NOW.strftime("%Y/%m/%d")
            day.mkdir(parents=True)
            window = {"resets_at": int((NOW + timedelta(hours=3)).timestamp())}
            event = {"timestamp": NOW.isoformat(), "type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
                "limit_id": "codex", "primary": {**window, "used_percent": pct, "window_minutes": 300},
                "secondary": {**window, "used_percent": 5, "window_minutes": 10080}}}}
            (day / "rollout-a.jsonl").write_text(json.dumps(event) + "\n")

    def claude(self, folder=None):
        path = self.home / folder if folder else self.home
        path.mkdir(exist_ok=True)
        (path / ".claude.json").write_text('{"oauthAccount": {"id": 1}}')

    def names(self):
        return [f"{login['pool']}:{login['name']}" for login in logins.find()]

    def test_number_repeated_names(self):
        for ending in ("", "_", "--"):
            self.claude(".claude-work" + ending)
        self.assertEqual(self.names(), ["claude:work", "claude:work-2", "claude:work-3"])

    def test_skip_accepts_old_duplicate_name(self):
        for ending in ("", "_", "--"):
            self.claude(".claude-work" + ending)
        with patch.object(logins, "add", return_value=[]) as add:
            logins.main(["--workspace", str(self.ws), "--add", "--skip", "claude:work-2-2"])
        self.assertEqual([row["name"] for row in add.call_args.args[1]], ["work", "work-2"])

    def test_finds_each_login_once(self):
        self.assertEqual(self.names(), [])
        self.codex(".codex", "a")
        self.codex(".codex-Work", "b", "team")
        self.codex(".codex-copy", "a")  # The same login again.
        (self.home / ".codex-empty").mkdir()
        self.claude()
        self.claude(".claude-lab")
        (self.home / ".claude-notes").mkdir()
        self.assertEqual(self.names(), ["claude:main", "claude:lab", "codex:main", "codex:work"])
        self.assertEqual([login["tier"] for login in logins.find()][2:], ["personal", "business"])
        with patch.dict(os.environ, {"CODEX_HOME": str(self.home / ".codex-Work")}):
            self.assertEqual(self.names()[2:], ["codex:main", "codex:home"])

    def test_add_writes_lists_that_the_other_scripts_accept(self):
        self.codex(".codex", "a")
        self.assertEqual(logins.add(self.ws, logins.find()), [])  # One ordinary login needs no list.
        self.assertEqual(list(self.ws.iterdir()), [])
        self.codex(".codex-work", "b", "team")
        self.claude()
        self.claude(".claude-lab")
        state = self.ws / ".orchestration" / "provider-state.json"
        state.parent.mkdir()
        state.write_text('{"codex": {"status": "up", "five_hour_pct": 5}}')
        with patch("builtins.print") as output:
            self.assertEqual(logins.main(["--workspace", str(self.ws), "--add", "--skip", "claude:lab"]), 0)
        self.assertIn("/qb-panel", output.call_args.args[0])  # The manager then shows a new user the panel.
        homes = codex_pool.load_config(state.parent / "codex-pool.json")["homes"]
        self.assertEqual([(home["name"], home["tier"]) for home in homes], [("main", "personal"), ("work", "business")])
        self.assertEqual(Path(homes[1]["path"]), self.home / ".codex-work")
        # A leftover "codex" entry would limit every account and grow old.
        self.assertEqual(json.loads(state.read_text()), {"codex-main": {"status": "up", "five_hour_pct": 5}})
        self.assertEqual(accounts.load_all(self.ws), {})
        self.assertEqual(logins.add(self.ws, logins.find()), ["claude:main", "claude:lab"])
        self.assertEqual(accounts.load_all(self.ws)["claude"], [{"name": "main"}, {"name": "lab", "home": "~/.claude-lab"}])
        self.assertEqual(logins.add(self.ws, logins.find()), [])

    def test_add_moves_legacy_codex_aliases_out_of_the_shared_pool(self):
        self.codex(".codex", "a")
        self.codex(".codex-work", "b")
        state = self.ws / ".orchestration" / "provider-state.json"
        state.parent.mkdir()
        reading = {"status": "up", "five_hour_pct": 98}
        other = {"gemini": {"status": "up"}, "codex-work": {"five_hour_pct": 10}}
        state.write_text(json.dumps({"ChatGPT": reading, "openai / codex": reading, **other}))
        self.assertEqual(logins.add(self.ws, logins.find()), ["codex:main", "codex:work"])
        self.assertEqual(json.loads(state.read_text()), {"codex-main": reading, **other})

    def test_quota_can_be_read_right_after_adding(self):
        self.codex(".codex", "a", pct=20)
        self.codex(".codex-work", "b", pct=40)
        logins.add(self.ws, logins.find())
        self.assertEqual(dashboard.refresh([self.ws]), [])
        state = json.loads((self.ws / ".orchestration" / "provider-state.json").read_text())
        self.assertEqual([state[key]["five_hour_pct"] for key in ("codex-main", "codex-work")], [20, 40])

    def test_add_waits_for_open_work(self):
        self.codex(".codex", "a")
        self.codex(".codex-work", "b")
        state = self.ws / ".orchestration" / "provider-state.json"
        state.parent.mkdir()
        state.write_text('{"codex": {}, "_pending": {"u": {}}}')
        with self.assertRaisesRegex(ValueError, "open units"):
            logins.add(self.ws, logins.find())
        self.assertFalse((state.parent / "codex-pool.json").exists())

    def test_a_new_project_shows_the_logins_and_stays_untouched(self):
        self.codex(".codex", "a")
        self.codex(".codex-work", "b", pct=40)
        found = dashboard.find_unlisted([self.ws])
        self.assertEqual([(row[1], row[2]) for row in found], [("codex", ""), ("codex-work", "work")])
        reader = web_panel.Reader(self.ws, False)
        reader.screen.unlisted = json.loads(json.dumps(found))
        data = reader.snapshot(datetime.now().astimezone())
        self.assertEqual([a["windows"]["five_hour"]["pct"] for a in data["groups"]["codex"]], [None, 40])
        self.assertIn("/qb-opus", data["hints"]["tr"])
        self.assertFalse(any(a["next"] for a in data["groups"]["codex"]))
        self.assertEqual(list(self.ws.iterdir()), [])
        (self.ws / ".orchestration").mkdir()
        (self.ws / ".orchestration" / "project-profile.md").write_text("")
        self.assertEqual(dashboard.find_unlisted([self.ws]), [])  # The operator chose the accounts.

    def test_the_panel_reads_by_itself_and_looks_again_without_a_login(self):
        screen = dashboard.Dashboard([self.ws], settings={"notify": False, "seen": {}})
        now = datetime.now().astimezone()
        with patch.object(screen, "start") as start:
            screen.poll(now)
            screen.poll(now)
        self.assertEqual([call.args[0] for call in start.call_args_list], ["spend", "quota"])
        screen.update(now)
        self.assertEqual(screen.hint(), dashboard.EN["no logins"])
        screen.processes["quota"] = None
        self.assertEqual(screen.hint(), dashboard.EN["reading"])


if __name__ == "__main__":
    unittest.main()
