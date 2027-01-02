"""Connection cards, budget accounting and offline client trials."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).parent))
from test_resolve_lanes import authorized_lane, fresh_state, profile_text, resolve_lanes
import unit

MODEL = "lab-model"
KEY = "quebee-dummy-" + "x" * 18
POOL = ["--pool", "lab"]
TRIAL = ["trial", *POOL, "--model", MODEL]
MONEY = ["--limit", "money", "--monthly-usd", "1", "--input-usd", "10", "--output-usd", "20"]


class Server(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path.split("?")[0], body.get("model"),
                                  self.headers.get("Authorization") == "Bearer " + KEY))
        usage = {"input_tokens": 100, "output_tokens": 10}
        if self.path.startswith("/v1/messages"):
            done = "tool_result" in json.dumps(body["messages"])
            tool = {"type": "tool_use", "id": "toolu_1", "name": "Edit",
                    "input": {"file_path": "qb.txt", "old_string": "", "new_string": "OK\n"}}
            reason = "end_turn" if done else "tool_use"
            block = {"type": "text", "text": "done"} if done else tool
            msg = dict(type="message", id="msg_1", role="assistant", model=MODEL, content=[],
                       stop_reason=None, stop_sequence=None, usage=usage)
            if not body.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(dict(msg, content=[block], stop_reason=reason)).encode())
                return
            delta = (dict(type="text_delta", text="done") if done else
                     dict(type="input_json_delta", partial_json=json.dumps(tool["input"])))
            events = [("message_start", dict(message=msg)),
                      ("content_block_start", dict(index=0, content_block=dict(block, text="") if done
                                                   else dict(tool, input={}))),
                      ("content_block_delta", dict(index=0, delta=delta)), ("content_block_stop", dict(index=0)),
                      ("message_delta", dict(delta=dict(stop_reason=reason, stop_sequence=None), usage=usage)),
                      ("message_stop", {})]
        elif self.path == "/v1/responses":
            done = "function_call_output" in json.dumps(body["input"])
            command = "test -z \"$QUEBEE_API_KEY$LAB_KEY$OPENAI_API_KEY\" && printf 'OK\\n' > qb.txt"
            item = (dict(type="message", id="msg_1", role="assistant",
                         content=[dict(type="output_text", text="done")]) if done else
                    dict(type="function_call", id="fc_1", call_id="call_1", name="exec_command",
                         arguments=json.dumps({"cmd": command, "login": False})))
            response = dict(id="resp_2" if done else "resp_1", model=MODEL, output=[item],
                            status="completed", usage=dict(usage, total_tokens=110))
            events = [("response.created", dict(response=dict(response, output=[], status="in_progress"))),
                      ("response.output_item.done", dict(output_index=0, item=item)),
                      ("response.completed", dict(response=response))]
        else:
            self.send_error(400)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for name, fields in events:
            data = json.dumps(dict(type=name, **fields))
            self.wfile.write(f"event: {name}\ndata: {data}\n\n".encode())


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name).resolve()
        self.folder = self.ws / ".orchestration"
        self.cards = self.folder / "ai-connections.json"
        env = patch.dict(os.environ, LAB_KEY=KEY, ANTHROPIC_API_KEY="wrong", OPENAI_API_KEY="wrong",
                         CODEX_HOME="wrong", CLAUDE_CODE_OAUTH_TOKEN="wrong",
                         ORCHESTRATION_SHARED_QUOTA=str(self.ws / "shared.json"))
        env.start()
        self.addCleanup(env.stop)

    def cli(self, *args, ok=True):
        import connect_ai
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            rc = connect_ai.main(["--workspace", str(self.ws), *args])
        result = output.getvalue()
        self.assertNotIn(KEY, result)
        self.assertEqual(rc == 0, ok, result)
        return result

    def add(self, *args, url="http://127.0.0.1:9876", runner="claude", key="LAB_KEY", ok=True):
        return self.cli("add", *POOL, "--model", MODEL, "--runner", runner, "--key-env", key,
                        "--base-url", url, *(args or ["--limit", "local"]), ok=ok)

    def test_card_and_rejected_credentials(self):
        for key in (KEY, "sk_abcdefghijk", "x" * 48, "LAB_KEY=value"):
            self.add(key=key, ok=False)
        for url in ("http://remote.invalid", "http://127.0.0.1.example", "https://me:pass@host",
                    "https://host/?key=" + KEY, "https://host/" + KEY, "https://host/#token"):
            self.add("--limit", "percent", url=url, ok=False)
        self.add(url="https://remote.invalid", ok=False)
        self.add("--limit", "percent", url="https://remote.invalid", key="none", ok=False)
        self.add("--limit", "money", ok=False)
        self.add(*MONEY[:3], "nan", *MONEY[4:], ok=False)
        self.assertFalse(self.cards.exists())
        self.add("--limit", "percent", "--model", "other", url="https://host/v1")
        self.assertIn("lab", self.cli("list"))
        self.assertIn("other", self.cli("show", *POOL))
        self.assertIn("LAB_KEY", self.cards.read_text())
        self.cli("remove", *POOL)
        self.assertNotIn("lab", json.loads(self.cards.read_text()))

    def profile(self):
        lane = dict(authorized_lane(MODEL, "medium", "lab"), runner="claude")
        (self.folder / "project-profile.md").write_text(profile_text(lane))

    def reserve(self):
        self.profile()
        return resolve_lanes.resolve_from_paths(workspace=self.ws, candidate=MODEL + ":medium",
                                                difficulty="easy", unit_size="xs", unit="u1")

    def fake(self, cmd, **kwargs):
        if cmd[0] != "claude":
            self.assertNotIn(KEY, kwargs["env"].values())
            return self.real(cmd, **kwargs)
        env = kwargs["env"]
        self.assertNotIn(KEY, str(cmd))
        self.assertNotIn("wrong", env.values())
        self.assertNotIn("LAB_KEY", env)
        self.assertNotIn(KEY, str(env))
        self.assertRegex(env["ANTHROPIC_BASE_URL"], r"^http://127\.0\.0\.1:\d+$")
        self.assertTrue(env["ANTHROPIC_AUTH_TOKEN"])
        self.assertEqual(env["ANTHROPIC_SMALL_FAST_MODEL"], MODEL)
        self.assertNotEqual(env["HOME"], os.environ["HOME"])
        if Path(kwargs["cwd"]) != self.ws:
            self.assertTrue((Path(kwargs["cwd"]) / ".git").exists())
            if self.content is not None:
                (Path(kwargs["cwd"]) / "qb.txt").write_text(self.content)
        self.starts += 1
        self.client_command = cmd
        return subprocess.CompletedProcess(cmd, 0, json.dumps(self.response).encode(), b"")

    def client(self):
        self.starts = 0
        self.real = subprocess.run
        self.content = "OK\n"
        self.response = dict(type="result", subtype="success", result="done", is_error=False,
                             usage=dict(input_tokens=100, output_tokens=10, cache_read_input_tokens=20))
        return patch.object(subprocess, "run", side_effect=self.fake)

    def test_key_in_invalid_port_does_not_reach_diagnostics(self):
        self.add("--limit", "percent", url="https://host:" + KEY, ok=False)

    def test_long_addresses_and_models_are_not_keys(self):
        url = "https://abcdefghijklmnopqrstuvwxyz123456.example.com/v1"
        model = "deepseekcoderv3instructquantizedawq4bit"
        self.add("--limit", "percent", "--model", model, url=url)
        for value in ("sk-" + "a" * 35, "AIza" + "b" * 35, "github_pat_" + "c" * 32, KEY):
            with self.subTest(value=value):
                self.add("--limit", "percent", url=url + "/" + value, ok=False)
                self.add("--model", value, "--limit", "percent", ok=False)

    def test_manual_launch_claims_the_connection_only_once(self):
        self.add()
        self.profile()
        with self.client():
            self.cli(*TRIAL)
        with patch.object(unit.receipt, "git", return_value=str(self.ws).encode()), \
                patch.object(unit.receipt, "commit", return_value="a" * 40), redirect_stdout(io.StringIO()):
            args = ["--workspace", str(self.ws)]
            self.assertEqual(unit.main([*args, "start", "--unit", "u1", "--role", "coding", "--unit-size", "xs",
                                        "--difficulty", "easy", "--candidate", MODEL + ":medium"]), 0)
            self.assertEqual(unit.main([*args, "launched", "--unit", "u1"]), 0)
        with self.client():
            self.cli("run", "--unit", "u1", "--prompt", "go")
            self.cli("run", "--unit", "u1", "--prompt", "again", ok=False)
            self.assertEqual(self.starts, 1)
        pending = unit.pending_unit(self.ws, "u1")
        self.assertIn("started_at", pending)
        self.assertNotIn("finished_at", pending)

    def test_trial_rejects_key_in_file_before_check(self):
        self.add()
        with self.client():
            self.content = KEY
            self.assertIn("key", self.cli(*TRIAL, ok=False).lower())

    def test_budget_counts_usage_reserves_and_keeps_missing_usage(self):
        self.add(*MONEY)
        with self.client():
            self.assertIn("estimate", self.cli(*TRIAL, ok=False).lower())
            self.assertEqual(self.starts, 0)
            self.cli(*TRIAL, "--yes")
            self.assertIn("0.0014", self.cli("show", *POOL))
            self.assertTrue(self.reserve()["decision"]["reserved"])
            del self.response["usage"]
            self.cli("run", "--unit", "u1", "--prompt", "go")
            self.cli("run", "--unit", "u1", "--prompt", "go", ok=False)
            self.assertEqual(self.starts, 2)
            self.assertIn("0.0364", self.cli("show", *POOL))
            self.add(*MONEY[:3], "0.09", *MONEY[4:])
            self.assertIn("budget", self.cli(*TRIAL, "--yes", ok=False).lower())
            self.assertEqual(self.starts, 2)

    def test_cache_prices_and_failed_turns(self):
        import connect_ai
        import runners

        for client, event in (("claude", dict(type="result", subtype="error", usage=dict(
                input_tokens=50, output_tokens=10, cache_read_input_tokens=40, cache_creation_input_tokens=10))),
                              ("codex", dict(type="turn.failed", usage=dict(
                input_tokens=100, output_tokens=10, cached_input_tokens=40, cache_write_input_tokens=10)))):
            line = json.dumps(event)
            result = runners.Result()
            runners._Events(client, result).read(line)
            self.assertEqual(result.usage, (100, 10))
            self.assertEqual(result.billable(), (50, 10, 40, 10))
            self.assertEqual(connect_ai.result(client, line), (False, "", result.billable()))
            prices = dict(limit="money", input_usd=10, output_usd=20, cache_read_usd=1, cache_write_usd=15)
            self.assertEqual(float(connect_ai.cost(prices, result.billable())), 0.00089)

    def test_a_trial_is_small_but_has_the_tools_that_create_files(self):
        import connect_ai

        for runner in ("claude", "codex"):
            commands = []
            for trial in (False, True):
                with tempfile.TemporaryDirectory() as home:
                    commands.append(connect_ai.client(dict(runner=runner, base_url="http://x"), "m", Path(home), "k", None, trial=trial)[0])
            job, small = commands
            if runner == "claude":
                self.assertNotIn("--bare", job + small)
                self.assertIn("--restricted", small)
                self.assertEqual([c[c.index("--tools") + 1] for c in commands], ["Read,Edit,Write,Glob,Grep", "Read,Edit,Write"])
                self.assertNotIn("--system-prompt", job)
                self.assertIn(connect_ai.TRIAL_RULES, small)
            else:
                for command in commands:
                    self.assertIn("features.multi_agent=false", command)
                self.assertFalse(any("instructions" in part for part in job))
                self.assertTrue(any(part.startswith("model_instructions_file=") for part in small))

    def test_launch_rechecks_profile_and_spending_after_reservation(self):
        self.add(*MONEY[:3], "0.15", *MONEY[4:])
        with self.client():
            self.cli(*TRIAL, "--yes")
            self.assertTrue(self.reserve()["decision"]["reserved"])
            (self.folder / "project-profile.md").write_text(profile_text())
            self.cli("run", "--unit", "u1", "--prompt", "go", ok=False)
            self.profile()
            self.response["usage"]["input_tokens"] = 20000
            self.cli(*TRIAL, "--yes")
            self.cli("run", "--unit", "u1", "--prompt", "go", ok=False)
            self.assertEqual(self.starts, 2)
            report = resolve_lanes.resolve_from_paths(workspace=self.ws, candidate=MODEL + ":medium", difficulty="easy")
            self.assertFalse(report["decision"]["can_start"])
            self.assertIn("budget", " ".join(report["candidate"]["reasons"]))

    def test_reserved_worker_stops_at_projected_move_line(self):
        self.add("--limit", "tokens", "--total-tokens", "40000")
        with self.client():
            self.cli(*TRIAL, "--yes")
            self.profile()
            for uid in ("first", "second", "third"):
                report = resolve_lanes.resolve_from_paths(workspace=self.ws, candidate=MODEL + ":medium",
                                                          difficulty="easy", unit_size="xs", unit=uid)
                self.assertTrue(report["decision"]["reserved"])
            self.response["usage"] = dict(input_tokens=32870, output_tokens=0)
            self.cli("run", "--unit", "first", "--prompt", "go")
            self.assertIn("33000", self.cli("budget"))
            self.cli("run", "--unit", "second", "--prompt", "go", ok=False)
            self.assertEqual(self.starts, 2)

    def test_worker_budget_uses_size_and_caps_claude(self):
        self.add(*MONEY)
        with self.client():
            self.cli(*TRIAL, "--yes")
            self.assertTrue(self.reserve()["decision"]["reserved"])
            del self.response["usage"]
            self.cli("run", "--unit", "u1", "--prompt", "go")
            flag = self.client_command.index("--max-budget-usd")
            self.assertEqual(self.client_command[flag + 1], "0.9486")
            self.assertIn("0.0364", self.cli("show", *POOL))

    def test_budget_raise_keeps_trial_and_reservation(self):
        self.add(*MONEY)
        with self.client():
            self.cli(*TRIAL, "--yes")
            self.assertTrue(self.reserve()["decision"]["reserved"])
            self.cli("budget", *POOL, "--set", "2")
            self.cli("run", "--unit", "u1", "--prompt", "go")
            self.assertEqual(self.starts, 2)

    def test_connection_leaves_completion_for_unit_finish(self):
        self.add()
        with self.client():
            self.cli(*TRIAL)
            self.assertTrue(self.reserve()["decision"]["reserved"])
            self.cli("run", "--unit", "u1", "--prompt", "go")
        self.assertNotIn("finished_at", unit.pending_unit(self.ws, "u1"))

    def test_spend_at_move_line_is_deprioritized(self):
        import connect_ai
        self.add(*MONEY)
        with self.client():
            self.cli(*TRIAL, "--yes")
        self.profile()
        card = connect_ai.load(self.ws)["lab"]
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        connect_ai.charge(self.ws, "lab", card, month)
        connect_ai.charge(self.ws, "lab", card, month, (89860, 0))
        report = resolve_lanes.resolve_from_paths(workspace=self.ws, candidate=MODEL + ":medium", difficulty="easy")
        self.assertTrue(report["candidate"]["deprioritized"])
        self.assertEqual(report["candidate"]["headroom"], 10.0)

    def test_failure_steps_invalidate_approval_and_do_not_echo_the_key(self):
        self.add()
        with self.client():
            self.cli(*TRIAL)
            for self.content, step in ((None, "file"), ("bad", "check")):
                self.assertIn(step, self.cli(*TRIAL, ok=False).lower())
                self.assertFalse(self.reserve()["decision"]["can_start"])
            self.content = "OK"
            self.response["result"] = KEY
            self.assertIn("key", self.cli(*TRIAL, ok=False).lower())
        for path in self.folder.iterdir():
            self.assertNotIn(KEY, path.read_text())

    def test_percent_stops_before_launch_and_card_change_blocks_reserved_unit(self):
        self.add("--limit", "percent")
        with self.client():
            path = self.ws / resolve_lanes.WORKSPACE_STATE
            for pct in (100, 0):
                state = fresh_state(datetime.now(timezone.utc).isoformat(), five_hour_pct=pct)
                path.write_text(json.dumps({"lab": state}))
                self.cli(*TRIAL, ok=pct == 0)
            self.assertEqual(self.starts, 1)
            self.assertTrue(self.reserve()["decision"]["reserved"])
            self.add(url="http://localhost:9876")
            self.cli(*TRIAL)
            self.cli("run", "--unit", "u1", "--prompt", "go", ok=False)
            self.assertEqual(self.starts, 2)

    def test_replay_after_card_removal_does_not_say_yes(self):
        lane = dict(authorized_lane(MODEL, "medium", "lab"), connection="old")
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaises(ValueError):
            unit.describe_start(self.ws, dict(id="u1", lane=lane, account="lab"))
        self.assertNotIn("Can start: yes", output.getvalue())

    def test_server_failure_and_missing_key(self):
        self.add()
        with self.client():
            self.response.update(is_error=True, subtype="error")
            self.assertIn("server", self.cli(*TRIAL, ok=False).lower())
            del os.environ["LAB_KEY"]
            self.assertIn("key", self.cli(*TRIAL, ok=False).lower())
            self.assertEqual(self.starts, 1)

    def test_keyless_local_client_and_monthly_reservations(self):
        import connect_ai
        self.add(key="none")
        card = connect_ai.load(self.ws)["lab"]
        self.assertIsNone(card["key_env"])
        self.add(*MONEY[:3], "0.14", *MONEY[4:])
        cards = json.loads(self.cards.read_text())
        cards["lab"].pop("budget", None)
        self.cards.write_text(json.dumps(cards))
        card = connect_ai.load(self.ws)["lab"]
        connect_ai.charge(self.ws, "lab", card, "2026-12")
        with self.assertRaisesRegex(ValueError, "budget"):
            connect_ai.charge(self.ws, "lab", card, "2026-12")
        connect_ai.charge(self.ws, "lab", card, "2027-01")
        connect_ai.charge(self.ws, "lab", card, "2026-12", (100, 10))
        ledger = json.loads((self.folder / "ai-spend.json").read_text())
        self.assertEqual(float(ledger["2026-12"]["lab"]), 0.0012)
        self.assertEqual(float(ledger["2027-01"]["lab"]), 0.14)

    def test_quoted_key_cannot_be_a_check_argument(self):
        import connect_ai
        self.add()
        with self.assertRaisesRegex(ValueError, "key"):
            connect_ai.check_env(self.ws, checks=["check " + KEY[:5] + "''" + KEY[5:]])

    def test_check_and_worker_permissions_are_separate_and_fail_closed(self):
        (self.ws / "auth.json").write_text(json.dumps({"tokens": {"access_token": "subscription"}}))
        import connect_ai
        import run
        self.cli("checks", "allow", "DATABASE_URL")
        self.cli("workers", "allow", "OPENAI_API_KEY")
        self.assertIn("DATABASE_URL", self.cli("checks"))
        self.assertNotIn("OPENAI_API_KEY", self.cli("checks"))
        env = dict(DATABASE_URL="db", OPENAI_API_KEY="paid", CODEX_HOME=str(self.ws))
        self.assertEqual(set(connect_ai.check_env(self.ws, env)), {"DATABASE_URL", "CODEX_HOME"})
        self.assertEqual(set(run.worker_env(self.ws, "codex", env)), {"DATABASE_URL", "OPENAI_API_KEY", "CODEX_HOME"})
        path = self.folder / "check-env.json"
        for text in ("{", '{"version":1,"allow":["DATABASE_URL"],"workers":"OPENAI_API_KEY"}',
                     '{"version":true,"allow":["DATABASE_URL"]}'):
            path.write_text(text)
            with redirect_stderr(io.StringIO()) as err:
                self.assertEqual(set(connect_ai.check_env(self.ws, env)), {"CODEX_HOME"})
                self.assertEqual(set(run.worker_env(self.ws, "codex", env)), {"CODEX_HOME"})
            self.assertIn("check-env.json", err.getvalue())
            self.assertNotIn("paid", err.getvalue())

    def test_unit_checks_never_inherit_keys(self):
        self.add()
        self.profile()
        with self.client():
            self.cli(*TRIAL)
        with patch.object(unit.receipt, "git", return_value=str(self.ws).encode()), \
                patch.object(unit.receipt, "commit", return_value="a" * 40), redirect_stdout(io.StringIO()):
            self.assertEqual(unit.main(["--workspace", str(self.ws), "start", "--unit", "u1", "--role", "coding",
                                        "--unit-size", "xs", "--difficulty", "easy", "--candidate", MODEL + ":medium"]), 0)

        def check(*args, **kwargs):
            self.assertNotIn("LAB_KEY", kwargs["env"])
            self.assertEqual(os.environ["LAB_KEY"], KEY)
            return {"verdict": "proven", "checks": [{"argv": ["check"]}]}

        with patch.object(unit.receipt, "run", side_effect=check), redirect_stdout(io.StringIO()):
            self.assertEqual(unit.main(["--workspace", str(self.ws), "finish", "--unit", "u1",
                                        "--result", "accepted", "--check", "check"]), 0)
        self.assertEqual(os.environ["LAB_KEY"], KEY)

    def connect(self, pool, *models, url="https://api.gateway.example/v1"):
        self.cli("add", "--pool", pool, "--runner", "claude", "--key-env", "LAB_KEY", "--base-url", url,
                 *(part for model in models for part in ("--model", model)), "--limit", "percent")

    def names(self):
        import connect_ai
        return connect_ai.display_names(connect_ai.load(self.ws))

    def test_a_connection_is_named_after_its_ai(self):
        import connect_ai
        host = "https://host.example"
        for models, url, name in (
                (["deepseek-v4.1"], host, "DeepSeek"), (["claude-opus-5-6", "odd"], host, "Claude"),
                (["vendor/gpt-6.3-astra"], host, "OpenAI"), (["neon"], host, "Gemini"),
                (["glm-5"], host, "GLM"), (["qwen-4"], host, "Qwen"),
                (["claude-opus-5-6", "glm-5"], "https://api.router.example/v1", "Router"),
                (["odd"], "https://api.deepseek.com", "DeepSeek"), (["odd"], "https://eu.api.lab.co.uk/v1", "Lab"),
                (["odd"], "https://lab.example", "Lab"), (["odd"], "https://intranet", "Intranet"),
                (["odd"], "https://10.0.0.5:8443/v1", "10.0.0.5"), (["odd"], "http://127.0.0.1:1", "Local"),
                (["odd"], "http://localhost:1", "Local"), (["odd"], "http://[::1]:1", "Local")):
            with self.subTest(models=models, url=url):
                self.assertEqual(connect_ai.ai_name({"models": models, "base_url": url}), name)

    def test_numbers_stay_when_another_connection_goes(self):
        for pool, model in (("b", "claude-opus-5-6"), ("a", "claude-opus-5-6"), ("c", "deepseek-v4.1")):
            self.connect(pool, model)
        self.assertEqual(self.names(), {"b": "Claude-1", "a": "Claude-2", "c": "DeepSeek-1"})
        self.cli("remove", "--pool", "b")
        self.connect("d", "claude-opus-5-6")
        self.connect("a", "claude-sonnet-5-6")  # The same AI keeps its number.
        self.assertEqual(self.names(), {"a": "Claude-2", "c": "DeepSeek-1", "d": "Claude-3"})
        self.connect("a", "deepseek-v4.1")
        self.assertEqual(self.names()["a"], "DeepSeek-2")

    def test_old_cards_are_numbered_in_order_and_only_written_by_a_command(self):
        for pool in ("b", "a"):
            self.connect(pool, "claude-opus-5-6")
        cards = json.loads(self.cards.read_text())
        for card in cards.values():
            del card["auto_name"]
        self.cards.write_text(json.dumps(cards))
        self.assertEqual(self.names(), {"b": "Claude-1", "a": "Claude-2"})
        self.assertEqual(json.loads(self.cards.read_text()), cards)
        self.cli("remove", "--pool", "b")
        self.assertEqual(self.names(), {"a": "Claude-2"})

    def test_rename_changes_only_the_shown_name(self):
        import connect_ai
        self.add(*MONEY)
        with self.client():
            self.cli(*TRIAL, "--yes")
        before, rows = connect_ai.load(self.ws)["lab"], connect_ai.budgets(self.ws)
        self.assertIn("My name", self.cli("rename", *POOL, "--name", " My name "))
        card = connect_ai.load(self.ws)["lab"]
        self.assertEqual((connect_ai.digest(card), card["trials"]), (connect_ai.digest(before), before["trials"]))
        self.assertTrue(connect_ai.approved(card, MODEL))
        self.assertEqual(connect_ai.budgets(self.ws), rows)
        shown = json.JSONDecoder().raw_decode(self.cli("show", *POOL))[0]
        self.assertEqual((shown["pool"], shown["display_name"]), ("lab", "My name"))
        self.assertTrue(self.cli("budget").startswith("My name (lab) · "))
        self.add(*MONEY)  # The same card again keeps the name and the trial.
        self.assertEqual(self.names(), {"lab": "My name"})
        self.assertTrue(connect_ai.approved(connect_ai.load(self.ws)["lab"], MODEL))
        self.assertIn("Local-1", self.cli("rename", *POOL, "--name", ""))
        self.assertEqual(self.names(), {"lab": "Local-1"})

    def test_a_name_is_short_printable_and_unique(self):
        self.connect("a", "claude-opus-5-6")
        self.connect("b", "claude-opus-5-6")
        before = self.cards.read_text()
        for name in ("x" * 25, "a\nb", "a\x1b[31m", "a\u202eb", "claude-1", "sk-abc"):
            with self.subTest(name=name):
                self.cli("rename", "--pool", "b", "--name", name, ok=False)
        self.cli("rename", "--pool", "missing", "--name", "x", ok=False)
        self.assertEqual(self.cards.read_text(), before)
        self.cli("rename", "--pool", "a", "--name", "ş" * 24)
        self.cli("rename", "--pool", "b", "--name", "Claude-1", ok=False)  # Pool a can go back to it.
        self.cli("rename", "--pool", "b", "--name", "DeepSeek-1")
        self.connect("c", "deepseek-v4.1")
        self.assertEqual(self.names(), {"a": "ş" * 24, "b": "DeepSeek-1", "c": "DeepSeek-2"})

    def installed_trial(self, runner, suffix, endpoint):
        with ThreadingHTTPServer(("127.0.0.1", 0), Server) as server:
            server.calls = []
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                self.add(*MONEY, url=f"http://127.0.0.1:{server.server_port}{suffix}", runner=runner)
                self.cli(*TRIAL, "--yes")
                self.assertIn("0.0024", self.cli("show", *POOL))
                self.assertGreaterEqual(len(server.calls), 2)
                self.assertEqual(set(server.calls), {(endpoint, MODEL, True)})
                self.assertTrue(json.loads(self.cards.read_text())["lab"]["trials"][MODEL]["passed"])
            finally:
                server.shutdown()
                thread.join()

    @unittest.skipUnless(shutil.which("claude"), "Claude Code is not installed")
    def test_installed_claude(self):
        self.installed_trial("claude", "", "/v1/messages")

    @unittest.skipUnless(shutil.which("codex"), "Codex is not installed")
    def test_installed_codex(self):
        self.installed_trial("codex", "/v1", "/v1/responses")

    def test_git_settings_stay_whole(self):
        import connect_ai
        def env(value):
            return dict(PWD="/x", GH_TOKEN="hidden", GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.extraheader",
                        GIT_CONFIG_VALUE_0=value)
        plain = connect_ai.check_env(self.ws, env("X-Id: 1"))
        self.assertEqual(plain.keys(), env("").keys() - {"GH_TOKEN"})
        self.assertEqual(connect_ai.check_env(self.ws, env("Authorization: Basic c2VjcmV0")), {"PWD": "/x"})


if __name__ == "__main__":
    unittest.main()
