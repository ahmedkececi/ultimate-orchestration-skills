"""Offline integration tests with real child processes and private relay files."""

from contextlib import ExitStack, nullcontext, redirect_stdout, redirect_stderr
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import threading
import unittest
from unittest.mock import Mock, patch

import _test_env

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/qb-benchmarks/scripts"
sys.path.insert(0, str(SCRIPTS))

import manager_lock
import relay
import relay_state as store
import runners
import unit


CLIENT = r'''
import json, sys, time
from pathlib import Path
client, session, scripts = sys.argv[1:]
prompt = sys.stdin.buffer.read().decode()
if client == "agy":
    prompt = json.loads(prompt)["message"]["content"][0]["text"]
path = Path("calls")
with path.open("a", encoding="utf8") as log:
    print(json.dumps([client, session, prompt]), file=log)
n = len(path.read_text(encoding="utf8").splitlines())
reply = json.loads(Path("steps").read_text(encoding="utf8"))[n-1]
if reply == "crash":
    sys.exit(2)
if reply == "now":
    sys.path.insert(0, scripts)
    import relay_state
    Path("read").write_text(str(relay_state.state(Path.cwd())["read"]))
    relay_state.post(Path.cwd(), "user", "message", "urgent change", now=True, place="panel")
    time.sleep(10)
if reply in ("quota", "network", "login"):
    print(json.dumps({"type":"error", "error":{"code":{"quota":402,"login":401,"network":0}[reply],
                                                "message": "Connection reset" if reply == "network" else ""}}))
    sys.exit(1)
if reply == "refused":
    print(json.dumps({"type":"result","subtype":"success","result":"","session_id":client+"-session","denied_actions":["read_file"]}))
    sys.exit(0)
message = json.dumps(reply) if isinstance(reply, dict) else reply
if client == "codex":
    print(json.dumps({"type":"thread.started", "thread_id":"codex-session"}))
    print(json.dumps({"type":"item.completed", "item":{"type":"agent_message","text":message}}))
    print(json.dumps({"type":"turn.completed"}))
else:
    print(json.dumps({"type":"result","subtype":"success","result":message,"session_id":client+"-session"}))
'''

CHECK = {"do": "check", "command": "python3 -B -m unittest"}
START = dict(do="start", unit="job", role="coding", size="s", owns=["src/a.py"],
             brief="Test a small change.", checks=[CHECK["command"]])


def reply(*actions, status="working", say=""):
    return dict(say=say, note="STATUS: " + ("finished" if status == "finished" else "open") + "\nnotes",
                status=status, actions=list(actions))


DONE = reply(status="finished", say="All done.")
COMMIT = {"do": "commit", "paths": ["a.py"], "message": "Add a"}
QUESTION = dict(text="Which color?", options=["Blue", "Red"])


def fake_command(*args, **kwargs):
    spec = real_command(*args, **kwargs)
    assert not kwargs["write"]
    spec.argv = [sys.executable, "-I", "-B", "client.py", spec.client, spec.session or "", str(SCRIPTS)]
    return spec


real_command = runners.command


class RelayTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.stack = stack
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.ws = root / "project"
        (self.ws / ".orchestration").mkdir(parents=True)
        (self.ws / ".orchestration/project-profile.md").touch()
        self.home = root / "home"
        self.home.mkdir()
        env = dict(HOME=str(self.home), USERPROFILE=str(self.home), XDG_CONFIG_HOME=str(self.home),
                   QUEBEE_RELAY_HOME=str(self.home / "relay"), PATH=os.environ["PATH"])
        self.wake = stack.enter_context(patch.object(relay, "wake_codex"))
        for name in ("SYSTEMROOT", "TEMP", "TMP", "WINDIR", "PATHEXT"):
            if name in os.environ:
                env[name] = os.environ[name]
        stack.enter_context(patch.dict(os.environ, env, clear=True))
        (self.ws / "client.py").write_text(CLIENT, encoding="utf-8")
        self.pools = [dict(pool=pool, label=label, model=model, effort="high", on=True, place=i, fast=False,
                           models=list(store.MODELS[pool]), efforts=list(store.efforts(pool)),
                           status="ready", pct=10, reset=None, client=client)
                      for i, (pool, label, client, model) in enumerate([
                          ("codex", "One", "codex", "gpt-6.3-astra"),
                          ("claude", "Two", "claude", "claude-opus-5-6"),
                          ("gemini", "Three", "agy", "gemini-4-neon")], 1)]
        stack.enter_context(patch.object(store, "candidates", return_value=self.pools))
        stack.enter_context(patch.object(relay, "git_status", return_value="clean"))
        stack.enter_context(patch.object(unit, "keep_fresh"))
        stack.enter_context(patch.object(relay.logins, "read_paced"))
        self.size = stack.enter_context(patch.object(relay.read_quota, "claude_window", return_value=None))
        self.notify = stack.enter_context(patch.object(relay.notify, "send"))
        self.network = stack.enter_context(patch.object(relay, "network", return_value=True))
        stack.enter_context(patch.object(runners, "command", fake_command))
        store.set_enabled(self.ws, True)
        self.watcher = relay.Watcher(self.ws, "en")

    def steps(self, *rows):
        (self.ws / "steps").write_text(json.dumps(rows), encoding="utf-8")

    def calls(self):
        path = self.ws / "calls"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def prompt_data(self):
        return json.loads(self.calls()[-1][2].split("Project data (JSON)\n", 1)[1])

    def post(self, text, kind="message", **kwargs):
        return store.post(self.ws, "user", kind, text, **kwargs)

    def tick(self, command=None):
        if command:
            self.post(command, "control")
        self.watcher.tick()
        return store.state(self.ws)

    def test_worker_paths_exclude_publish_secrets(self):
        import relay_publish

        for path in ("secrets", r"src\Secrets\test", "server.PEM", "app.key", "id.p12", "id.pfx",
                     "service-account-prod.json", ".npmrc", ".pypirc", ".netrc", ".git-credentials"):
            with self.subTest(path=path):
                self.assertTrue(relay_publish._secret_path(path))
                with self.assertRaises(ValueError):
                    relay.project_path(self.ws, path)
        for path in ("src/secrets.py", "docs/server.pem.example", "README.md"):
            self.assertEqual(relay.project_path(self.ws, path), path)

    def test_three_pools_quota_mid_turn_back_and_panel(self):
        self.steps(reply(say="Getting started."), "quota", "quota", DONE, DONE)
        self.post("start here", place="chat")
        first = self.tick("handover")
        self.assertEqual(first["session"], "codex-session")
        self.post("more detail", place="panel")
        self.assertEqual(self.tick()["manager"]["pool"], "claude")
        self.assertEqual(self.tick()["manager"]["pool"], "gemini")
        self.watcher.data["worked"] = True
        end = self.tick()
        self.assertEqual(end["phase"], "finished")
        self.assertEqual(end["generation"], 3)
        self.assertEqual(end["first"], first["manager"])
        self.assertEqual([r["why"] for r in end["handovers"]], ["quota", "quota"])
        calls = self.calls()
        self.assertEqual([c[:2] for c in calls], [["codex", ""], ["codex", "codex-session"],
                                                   ["claude", ""], ["agy", ""]])
        self.assertIn("start here", calls[0][2])
        self.assertNotIn("start here", calls[1][2])
        self.assertIn("more detail", calls[3][2])
        self.assertIn("notes", calls[3][2])
        question = store.snapshot(self.ws)["question"]
        self.assertIn("All done.", question["text"])
        self.post(question["options"][0], "answer", to=question["id"])
        self.assertEqual(self.tick()["phase"], "watching")
        self.assertFalse(manager_lock.get_status(self.ws)["active"])
        self.post("one more", place="panel")
        self.assertEqual(self.tick()["phase"], "running")
        self.tick()
        self.assertEqual(self.calls()[-1][:2], ["codex", ""])
        self.assertIn("one more", self.calls()[-1][2])

    def api(self, client="claude"):
        ai = relay.connect_ai
        card = dict(runner=client, models=["deepseek-one"], trials={}, key_env="QUEBEE_PANEL_0123456789abcdef",
                    base_url="http://127.0.0.1:1234", data_class="publishable", limit="tokens", budget="lab", total_tokens=100000)
        card["trials"]["deepseek-one"] = dict(passed=True, date="2026-01-01", digest=ai.digest(card))
        ai.register_budget(self.ws, card, None)
        (self.ws / ai.CARDS).write_text(json.dumps({"lab": card}))
        self.pools.insert(0, dict(self.pools[0], pool="api:lab", api=True, label="Lab", model="deepseek-one", client=client,
                                  effort="default", efforts=["default"], models=card["models"]))
        store.switch(self.ws, "api:lab", True)
        self.stack.enter_context(patch.object(ai, "key_for", return_value="invented"))
        self.stack.enter_context(patch.object(runners, "command", real_command))
        local = dict(card, base_url="http://127.0.0.1:1235", refused=[], answered=lambda: False)
        self.stack.enter_context(patch.object(relay.api_bridge, "worker", return_value=nullcontext((local, "temporary"))))
        self.stack.enter_context(patch.object(relay.cloud_unit, "login", side_effect=AssertionError))
        return local

    def test_api_manager_resumes_privately_and_pays_only_for_this_turn(self):
        self.api()
        store.set_adapt(self.ws, True)
        homes = []

        def run(spec, **kwargs):
            homes.append(Path(spec.env["HOME"]))
            self.assertEqual(homes[-1].parent, store.folder(self.ws))
            self.assertEqual(spec.env["CLAUDE_CONFIG_DIR"], str(homes[-1]))
            self.assertEqual(spec.env["ANTHROPIC_AUTH_TOKEN"], "temporary")
            self.assertEqual(spec.env["ANTHROPIC_BASE_URL"], "http://127.0.0.1:1235")
            for word in ("invented", "private-login", "--effort", "Write", "Edit"):
                self.assertNotIn(word, str((spec.argv, spec.env)))
            self.assertNotIn(b"optional field \"effort\"", spec.stdin)
            if len(homes) == 1:
                self.assertIn(b"# Opus main loop", spec.stdin)
            else:
                self.assertEqual(spec.session, "mine")
            self.assertEqual(relay.connect_ai.budgets(self.ws)[0]["spent"], 12000 + (len(homes) - 1) * 100)
            return runners.Result(completed=True, exit_code=0, session="mine", usage=(90, 10), cached=(50, 10),
                                  message=json.dumps(dict(reply(), effort="high")), context=(100, None))

        with patch.dict(os.environ, ANTHROPIC_API_KEY="invented", CLAUDE_CODE_OAUTH_TOKEN="private-login"), \
                patch.object(runners, "run", side_effect=run):
            self.tick("handover")
            self.go_on()
            self.watcher.learn(dict(home="ignored", past=True))
        self.assertEqual(len(homes), 2)
        self.assertEqual(homes[0], homes[1])
        self.assertNotIn("effort", self.watcher.data)
        self.assertEqual(relay.connect_ai.budgets(self.ws)[0]["spent"], 200)
        self.size.assert_not_called()
        unit.keep_fresh.assert_not_called()
        store.remove_api(self.ws, "lab")
        (self.ws / relay.connect_ai.CARDS).unlink()
        self.pools.pop(0)
        self.assertEqual(self.tick()["handovers"][-1]["why"], "login")

    def test_api_manager_keeps_working_until_the_limit_that_the_user_chose(self):
        self.api()
        result = runners.Result(completed=True, exit_code=0, session="mine", usage=(80, 10), message=json.dumps(reply()))
        with patch.object(runners, "run", return_value=result):
            self.tick("handover")
            self.pools[0].update(pct=93, status="full")
            with patch.object(self.watcher, "candidate", wraps=self.watcher.candidate) as candidate:
                self.assertEqual(self.go_on()["manager"]["pool"], "api:lab")
                candidate.assert_called_once_with()
            self.pools[0].update(pct=96)
            self.assertNotEqual(self.go_on()["manager"]["pool"], "api:lab")

    def test_codex_api_is_read_only_and_never_bills_an_old_thread(self):
        self.api("codex")
        result = runners.Result(completed=True, exit_code=0, session="old", usage=(80, 10), message=json.dumps(reply()))
        with patch.dict(os.environ, OPENAI_API_KEY="invented", CODEX_HOME="private-login"), \
                patch.object(runners, "run", return_value=result) as run:
            self.tick("handover")
            self.go_on()
        self.assertEqual(run.call_count, 2)
        for call in run.call_args_list:
            spec = call.args[0]
            self.assertIn(b"# Sol main loop", spec.stdin)
            self.assertEqual(spec.argv[-1], "-")
            self.assertIn('model_providers.quebee.base_url="http://127.0.0.1:1235"', spec.argv)
            self.assertIn('sandbox_mode="read-only"', spec.argv)
            self.assertEqual(spec.env["QUEBEE_API_KEY"], "temporary")
            for word in ("resume", "model_reasoning_effort", "invented", "private-login"):
                self.assertNotIn(word, str((spec.argv, spec.env)))
        self.assertEqual(relay.connect_ai.budgets(self.ws)[0]["spent"], 180)

    def test_api_refusals_and_failed_turn_with_usage(self):
        local = self.api()
        self.watcher.takeover("asked")
        result = runners.Result(exit_code=1)
        with patch.object(runners, "run", return_value=result) as run:
            for code, name, kind in ((401, "", "login"), (402, "", "quota"), (429, "insufficient_quota", "quota"),
                                     (429, "", "rate"), (503, "", "server")):
                local["refused"] = [code, name]
                if code == 503:
                    result.usage = (40, 10)
                self.assertEqual(self.watcher.client([], 0)[0], kind)
            ai = relay.connect_ai
            self.assertEqual(ai.budgets(self.ws)[0]["spent"], 50)
            ai.set_budget(self.ws, "lab", ai.load(self.ws)["lab"], 1000)
            self.assertEqual(self.watcher.client([], 0)[0], "quota")
            self.pools[0]["on"] = False
            self.assertEqual(self.watcher.client([], 0)[0], "asked")
            self.assertEqual(run.call_count, 5)

    def test_every_new_manager_gets_the_quebee_guide_of_its_model(self):
        (self.ws / ".orchestration/project-profile.md").write_text("Short answers only.", encoding="utf-8")
        self.steps("quota", "quota", reply(), reply())
        self.post("start here", place="chat")
        for _ in range(3):
            self.tick("handover" if not self.calls() else None)
        self.go_on()
        calls = self.calls()
        self.assertEqual([c[0] for c in calls], ["codex", "claude", "agy", "agy"])
        for call, title in zip(calls, ("# Astra main loop", "# Opus main loop", "# Neon main loop")):
            rules = call[2].split("Project data (JSON)")[0]
            self.assertTrue(rules.index(title) < rules.index("## The hard rules") < rules.index("You manage this project."))
            self.assertIn("project_profile", rules)
            self.assertIn("Short answers only.", call[2])
            self.assertNotIn("manager_lock.py", rules)
        self.assertNotIn("main loop", calls[3][2])  # The same session knows it already.

    def test_the_guide_fits_the_model_and_is_found_beside_another_clients_skills(self):
        for model, title in (("gpt-6.2-sol", "Sol"), ("gpt-6.1-terra", "Sol"), ("claude-sonnet-5-6", "Opus"),
                             ("claude-fable-5-2", "Mythos/Fable"), ("gemini-4-hydrogen", "Neon")):
            self.assertIn(f"# {title} main loop", relay.guide(self.ws, model))
        self.assertEqual(relay.guide(self.ws, "other"), "")
        with patch.object(relay, "__file__", str(self.ws / ".claude/skills/qb-benchmarks/scripts/relay.py")):
            self.assertEqual(relay.guide(self.ws, "gpt-6.3-astra"), "")  # The relay works without it.
            path = self.ws / ".agents/skills/qb-astra/SKILL.md"
            path.parent.mkdir(parents=True)
            path.write_text("---\nname: qb-astra\n---\n\n# Mine\n\n## Running a session\n\nLocks\n", encoding="utf-8")
            text = relay.guide(self.ws, "gpt-6.3-astra")
            self.assertIn("# Mine", text)
            self.assertNotIn("Locks", text)

    def test_messages_reach_every_client_again_after_a_quota_handover(self):
        path = store._path(self.ws, "interactive.json")
        for row in self.pools:
            with self.subTest(client=row["client"]):
                manager = {key: row[key] for key in ("pool", "model", "effort", "label")}
                client = {"agy": "antigravity"}.get(row["client"], row["client"])
                store.save_state(self.ws, phase="finished", manager=dict(manager, label="other"), first=manager)
                store.write_file(path, dict(client=client, session="s", home="h", manager=manager, open=True, failure="quota",
                                            delivered=store.interactive(self.ws).get("delivered", 0)))
                self.watcher = relay.Watcher(self.ws, "en")
                with patch.object(self.watcher, "send_panel"), patch.object(self.watcher, "quota", return_value=(10, None)):
                    self.tick("back")
                    row = self.post("hello", place="panel")
                    self.tick()
                state, turn = store.state(self.ws), store.interactive(self.ws)
                self.assertEqual((state["phase"], state["manager"]), ("watching", manager))
                self.assertEqual([r["id"] for r in store.inbox(self.ws, turn)], [row["id"]])
                store.write_file(path, dict(turn, delivered=row["id"]))

    def commands(self):
        """Record what each turn starts. The recorder stands between the relay and the fake client."""
        seen = []

        def command(client, model, effort, *args, **kwargs):
            seen.append((model, effort, kwargs["session"], kwargs["fast"]))
            return fake_command(client, model, effort, *args, **kwargs)
        patcher = patch.object(runners, "command", command)
        patcher.start()
        self.addCleanup(patcher.stop)
        return seen

    def go_on(self):
        self.watcher.data["idle"] = False  # These short replies start no work.
        self.post("go on")
        return self.tick()

    def test_model_level_and_speed_count_from_the_next_turn(self):
        seen = self.commands()
        self.steps(*[reply() for _ in range(5)])
        self.tick("handover")
        row = self.pools[0]
        for change in (dict(effort="max", fast=True), dict(model="gpt-6.2-sol", effort="xhigh")):
            row.update(change)
            state = self.go_on()
        self.assertEqual((state["manager"]["model"], state["manager"]["effort"]), ("gpt-6.2-sol", "xhigh"))
        self.watcher.data["warned"] = True  # No double use of the last tenth of the quota.
        with patch.object(self.watcher, "quota", return_value=(91, None)):
            self.go_on()
        self.assertEqual(seen, [("gpt-6.3-astra", "high", None, False), ("gpt-6.3-astra", "max", "codex-session", True),
                                ("gpt-6.2-sol", "xhigh", None, True), ("gpt-6.2-sol", "xhigh", "codex-session", False)])
        self.pools[0]["on"] = self.pools[1]["on"] = False
        self.pools[2]["effort"] = "low"
        self.tick("handover")
        self.tick()
        self.assertEqual(seen[-1][:2], ("gemini-4-neon-low", "low"))

    def test_a_manager_changes_its_level_only_if_allowed(self):
        seen = self.commands()
        self.steps(*[dict(reply(), effort="xhigh") for _ in range(4)], dict(reply(), effort="ultra"))
        self.tick("handover")
        self.assertNotIn('"effort"', self.calls()[-1][2].split("Project data")[0])
        self.go_on()
        store.set_adapt(self.ws, True)
        for _ in range(2):
            state = self.go_on()
        self.assertIn("You think at level high", self.calls()[2][2])
        self.assertEqual([row[1] for row in seen], ["high", "high", "high", "xhigh"])
        self.assertEqual(state["manager"]["effort"], "xhigh")
        self.assertEqual([r["text"] for r in store.chat(self.ws) if r["kind"] == "step"], ["xhigh"])
        store.set_adapt(self.ws, False)  # Any newer choice of the user ends it.
        self.go_on()
        self.assertEqual(seen[-1][1], "high")
        self.assertIn("effort must be", self.watcher.data["repair"])

    def test_full_context_goes_on_in_a_fresh_session(self):
        self.steps(*[reply() for _ in range(5)])
        sizes = [(100_000, 258_400), (207_000, 258_400), (299_999, 1_000_000), (300_000, None), None]
        run = runners.run

        def measured(*args, **kwargs):
            result = run(*args, **kwargs)
            result.context = sizes.pop(0)
            return result
        states = []
        with patch.object(runners, "run", measured), patch.object(relay.orchestration_hook, "read_context",
                                                                  side_effect=AssertionError):
            for i in range(5):
                states.append(self.go_on() if i else self.tick("handover"))
        self.assertEqual([s["session"] is None for s in states], [False, True, False, True, False])
        self.assertEqual(states[0]["context"], [100_000, 258_400])
        self.assertIsNone(states[1]["context"])
        self.assertEqual([c[1] for c in self.calls()], ["", "codex-session", "", "codex-session", ""])
        self.assertIn("already_handled", self.prompt_data())
        notices = [r["text"] for r in store.chat(self.ws) if "Context refreshed" in r["text"]]
        self.assertEqual(len(notices), 2)

    def test_claude_shows_the_part_of_the_context_that_it_uses(self):
        self.size.return_value = 400_000
        home, model = str(self.home / ".claude"), "claude-opus-5-6"
        turn = dict(client="claude", home=home, model=model, window=1_000_000, transcript=None)
        with patch("hook_events.read_context", side_effect=lambda *_: (used, None, None)):
            used = 61_000
            self.assertEqual(store._context(self.ws, turn), (61_000, 1_000_000))
            for _ in range(2):  # Once a day is enough.
                self.watcher.look_up_window(home, model)
                self.watcher.sizing.join()
            self.size.assert_called_once_with(home, model)
            self.assertEqual(store._context(self.ws, turn), (61_000, 400_000))
            self.assertEqual(store._context(self.ws, dict(turn, window=200_000)), (61_000, 200_000))
            self.assertEqual(store._context(self.ws, dict(turn, fixed=True)), (61_000, 1_000_000))  # The user has chosen it.
            self.assertEqual(store._context(self.ws, dict(turn, home="other")), (61_000, 1_000_000))
            used = 500_000  # A chat that is already larger keeps the whole window.
            self.assertEqual(store._context(self.ws, turn), (500_000, 1_000_000))

    def test_the_user_can_refresh_the_context(self):
        self.steps(reply(), reply())
        self.tick("handover")
        self.watcher.data["idle"] = False
        self.assertEqual(self.tick("fresh")["phase"], "running")
        self.assertEqual([c[1] for c in self.calls()], ["", ""])

    def test_the_user_hands_over_to_a_chosen_account_even_after_the_work(self):
        self.steps(DONE, reply(), reply())
        self.assertEqual(self.tick("handover")["phase"], "finished")
        with self.assertRaisesRegex(store.RelayError, "manages the project already"):
            store.manage(self.ws, "codex")
        self.pools[1]["on"] = False
        for pool in ("claude", "unknown"):
            with self.assertRaisesRegex(store.RelayError, "cannot take over now"):
                store.manage(self.ws, pool)
        store.manage(self.ws, "gemini")  # Not the next one in order.
        self.assertEqual(self.tick()["manager"]["pool"], "gemini")
        self.pools[1]["on"] = True
        self.assertEqual(self.tick("handover")["manager"]["pool"], "claude")  # A later request follows the order again.
        with self.assertRaises(store.RelayError):
            store.post(self.ws, "user", "message", "Hello", pool="gemini")

    def test_the_last_choice_counts_and_a_lost_one_changes_nothing(self):
        self.steps(DONE, DONE)
        self.tick("handover")
        store.manage(self.ws, "claude")
        store.manage(self.ws, "gemini")
        self.assertEqual(self.tick()["manager"]["pool"], "gemini")
        self.assertEqual(len(store.state(self.ws)["handovers"]), 1)  # Not by way of the first choice.
        store.manage(self.ws, "claude")
        self.pools[1]["on"] = False  # Switched off before the watcher looked.
        state = self.tick()
        self.assertEqual((state["phase"], state["manager"]["pool"]), ("finished", "gemini"))
        self.assertIn("Nothing has changed", store.chat(self.ws)[-1]["text"])

    def test_a_choice_made_offline_is_kept_after_finished_work(self):
        self.steps(DONE, DONE)
        self.tick("handover")
        store.manage(self.ws, "gemini")
        with patch.object(relay, "network", return_value=False):
            self.assertEqual(self.tick()["manager"]["pool"], "codex")
        self.watcher.next_check = 0
        self.assertEqual(self.tick()["manager"]["pool"], "gemini")

    def test_an_older_watcher_or_a_relay_that_is_off_takes_no_choice(self):
        self.steps(DONE)
        self.tick("handover")
        with patch.object(store, "file_mutex", side_effect=TimeoutError):
            for call in (lambda: store.manage(self.ws, "claude"), lambda: store.compact(self.ws)):
                with patch.object(store, "_locked", return_value=nullcontext()), self.assertRaisesRegex(store.RelayError, "older version"):
                    call()
        store.set_enabled(self.ws, False)
        with self.assertRaisesRegex(store.RelayError, "Turn this on"):
            store.manage(self.ws, "claude")

    def test_compact_respects_the_limit_and_a_crash_asks_for_nothing(self):
        self.steps(DONE, DONE)
        self.tick("handover")
        store.manage(self.ws, "claude")
        self.tick()
        store.compact(self.ws)
        self.watcher.next_check = 0
        with patch.object(self.watcher, "quota", return_value=(97, None)), patch.object(self.watcher, "client") as client:
            self.tick()
        client.assert_not_called()
        self.assertFalse(store.snapshot(self.ws)["compacting"])
        self.watcher.data.update(asking=True, compacts=True, ready=False)
        store.save_state(self.ws, phase="running")
        self.watcher.state = store.state(self.ws)
        with patch.object(self.watcher, "turn") as turn:
            self.tick()
        turn.assert_not_called()
        self.assertFalse(self.watcher.data["ready"])

    def test_a_full_context_is_refreshed_after_finished_work_too(self):
        self.steps(DONE)
        run = runners.run

        def full(*args, **kwargs):
            result = run(*args, **kwargs)
            result.context = 300_000, 1_000_000
            return result
        with patch.object(runners, "run", full), patch.object(relay.orchestration_hook, "read_context", return_value=(None,) * 3):
            state = self.tick("handover")
        self.assertEqual((state["phase"], state["session"], state["context"]), ("finished", None, None))

    def test_only_claude_code_compacts_and_keeps_its_session(self):
        self.steps(DONE, DONE)
        self.tick("handover")
        with self.assertRaisesRegex(store.RelayError, "Refresh instead"):
            store.compact(self.ws)
        for good in (True, False):
            if good:
                store.manage(self.ws, "claude")
                self.tick()
            session = store.state(self.ws)["session"]
            store.compact(self.ws)
            self.assertTrue(store.snapshot(self.ws)["compacting"])
            result = runners.Result(completed=good, exit_code=0 if good else 1, session=session)
            with patch.object(runners, "command", real_command), patch.object(runners, "run", return_value=result) as client:
                self.tick()
                self.tick()  # Only once.
            spec = client.call_args.args[0]
            self.assertEqual(client.call_count, 1)
            self.assertEqual(spec.stdin, b"/compact")
            self.assertNotIn("--disable-slash-commands", spec.argv)
            state = store.state(self.ws)
            self.assertEqual((state["phase"], state["session"]), ("finished", session))
            self.assertFalse(store.snapshot(self.ws)["compacting"])
            self.assertIn("compacted" if good else "did not work", store.chat(self.ws)[-1]["text"])

    def test_codex_context_comes_from_its_session_file(self):
        folder = self.home / ".codex/sessions/2026/12/29"
        folder.mkdir(parents=True)
        info = dict(last_token_usage=dict(input_tokens=61_000), model_context_window=258_400)
        (folder / "rollout-1-codex-session.jsonl").write_text(json.dumps(
            dict(type="event_msg", payload=dict(type="token_count", info=info))) + "\n", encoding="utf-8")
        self.steps(reply())
        self.assertEqual(self.tick("handover")["context"], [61_000, 258_400])

    def test_steps_reach_the_chat_but_not_the_manager(self):
        self.steps(reply(dict(do="check", command="python3 -B -m unittest missing_tests")), reply())
        self.tick("handover")
        self.tick()
        steps = [r for r in store.chat(self.ws) if r["kind"] == "step"]
        self.assertEqual([(r["do"], r["ok"]) for r in steps], [("check", False)])
        self.assertIn("missing_tests", steps[0]["text"])
        self.tick("fresh")
        self.post("go on")
        self.steps(reply())
        self.tick()
        self.assertFalse([r for r in self.prompt_data()["already_handled"] if r["kind"] == "step"])

    def test_bad_json_one_repair_then_next(self):
        self.steps("not JSON", "{} trailing", "```json\n" + json.dumps(DONE) + "\n```")
        self.tick("handover")
        self.assertEqual(self.tick()["manager"]["pool"], "claude")
        self.assertIn("Invalid reply", self.calls()[1][2])
        self.assertEqual(self.tick()["phase"], "finished")
        self.assertEqual(self.calls()[2][1], "")

    def test_crash_retries_fresh_once(self):
        self.steps(reply(), "crash", "crash", DONE)
        self.tick("handover")
        self.post("continue")
        self.assertIsNone(self.tick()["session"])
        self.assertEqual(self.tick()["manager"]["pool"], "claude")
        self.tick()
        self.assertEqual([call[1] for call in self.calls()], ["", "codex-session", "", ""])

    def test_a_refused_tool_is_explained_to_the_same_manager(self):
        del self.pools[:2]
        self.steps("refused", DONE)
        self.assertEqual(self.tick("handover")["manager"]["pool"], "gemini")
        now = self.tick()
        self.assertEqual((now["phase"], now["manager"]["pool"], now["empty"]), ("finished", "gemini", 0))
        self.assertIn(relay.REFUSED, self.calls()[1][2])
        self.assertIn('"git": "clean"', self.calls()[1][2])

    def test_now_interrupts_a_silent_manager_and_preserves_worker(self):
        self.steps(reply(say="I chose a red header."), "now", DONE)
        self.post("Use a colored header")
        self.tick("handover")
        sent = self.post("initial request")
        worker = subprocess.Popen([sys.executable, "-I", "-B", "-c", "import time; time.sleep(10)"],
                                  **relay.work_queue.GROUP)
        try:
            start = time.monotonic()
            self.tick()
            self.assertNotIn("already_handled", self.prompt_data())
            self.assertEqual(self.tick()["phase"], "finished")
            self.assertLess(time.monotonic() - start, 6)
            self.assertIsNone(worker.poll())
            self.assertGreaterEqual(int((self.ws / "read").read_text()), sent["id"])
            self.assertEqual(self.calls()[-1][1], "")
            data = self.prompt_data()
            self.assertEqual([r["text"] for r in data["messages"]], ["urgent change", "initial request"])
            history = [r["text"] for r in data["already_handled"]]
            self.assertIn("I chose a red header.", history)
            self.assertIn("Use a colored header", history)
            self.assertNotIn("initial request", history)
        finally:
            worker.kill()
            worker.wait()

    def test_a_new_session_gets_the_users_messages_and_a_small_history(self):
        self.post("Use port 4417.")
        for i in range(24):
            store.post(self.ws, "manager", "message", f"{i} " + 'Ö"\\' * 2000)
        self.steps(reply(), reply())
        self.tick("handover")
        self.tick("fresh")
        self.post("go on")
        self.tick()
        data = self.prompt_data()
        history = data["already_handled"]
        self.assertIn("Use port 4417.", [row["text"] for row in history])
        self.assertNotIn("go on", [row["text"] for row in history])
        self.assertEqual(data["older_user_messages"], 0)
        self.assertLessEqual(len(json.dumps(history, ensure_ascii=False).encode()), 14 * 1024)

    def test_restart_delivers_a_waiting_quote_even_outside_recent_history(self):
        self.steps(reply(), reply())
        self.tick("handover")
        old = store.post(self.ws, "manager", "message", "ö" * 5000 + " Keep **seven days**. Then delete.", who="One")
        with (store.folder(self.ws) / "chat.jsonl").open("a", encoding="utf-8") as stream:
            for i in range(1, 205):
                stream.write(json.dumps(dict(old, id=old["id"] + i, text="More")) + "\n")
        quote = dict(id=old["id"], text="Keep seven days.", reply="Too short.")
        waiting = self.post("Make it thirty?", quote=quote, now=True, place="panel")
        with patch.object(runners, "run", side_effect=RuntimeError("restart")), self.assertRaises(RuntimeError):
            self.tick()
        self.assertEqual(store.state(self.ws)["read"], waiting["id"])
        self.watcher = relay.Watcher(self.ws, "en")
        self.tick()
        self.assertEqual(self.calls()[-1][1], "")
        message, = self.prompt_data()["messages"]
        source = message["quote"].pop("original")
        self.assertEqual(message, waiting)
        self.assertEqual((source["from"], source["who"], source["at"]), ("manager", "One", old["at"]))
        self.assertIn("Keep seven days. Then delete.", source["text"])
        self.assertLessEqual(len(source["text"].encode()), 2048)
        self.assertEqual(store.originals(self.ws, {waiting["id"]})[waiting["id"]], waiting)

    def test_a_manager_gets_only_the_edited_version(self):
        self.steps(reply())
        old = self.post("Paint it red", place="panel")
        new = self.post("Paint it blue", place="panel", edit=old["id"])
        self.tick("handover")
        self.assertEqual(self.prompt_data()["messages"], [new])
        self.assertIn('with "edit" replaces', self.calls()[0][2])

    def test_a_quoted_answer_includes_the_whole_short_message(self):
        self.steps(dict(reply(), question=QUESTION), reply())
        old = self.post("Use blue for the background. The text should be white.")
        question = self.tick("handover")["question"]
        self.post("Blue", "answer", to=question, quote=dict(id=old["id"], text="blue"))
        self.tick()
        answer, = self.prompt_data()["messages"]
        self.assertEqual(answer["quote"]["original"], {k: old[k] for k in ("from", "at", "text")})
        row = self.post("Both", quote=[dict(id=old["id"], text="blue", reply="Keep it."), dict(id=question, text="color")])
        found = json.loads(self.watcher.prompt([row], "session").split("Project data (JSON)\n", 1)[1])["messages"][0]["quote"]
        self.assertEqual([(part["id"], "text" in part["original"]) for part in found], [(old["id"], True), (question, True)])
        self.assertEqual(found[0]["reply"], "Keep it.")
        self.assertNotIn("reply", found[1])
        self.assertEqual(relay.original(row, "Keep it.")["text"], "Keep it.\n\nBoth")
        self.assertEqual(answer["to"], question)

    def test_panel_and_phone_read_ten_full_replies_and_refuse_oversize_requests(self):
        from email.message import Message
        import phone_server
        import web_panel

        reader = web_panel.Reader(self.ws, True)
        reader.relay_action("say", text="End", quote=dict(id=2, text="checkout", reply="token=example"))
        single = reader.messages(reader.relay.chat[-2:])[0]
        self.assertEqual(single["quote"], dict(id=2, text="checkout", reply="[REDACTED]"))
        self.assertEqual(single["source"]["from"], "manager")
        quote = dict(id=2, text="😀" * 1000, reply="😀" * 2000)
        fields = dict(action="say", now=False, text="x" * 16384, quote=[quote] * 10)
        for cls in (web_panel.Handler, phone_server.Handler):
            handler = cls.__new__(cls)
            handler.connection, handler.server, handler.reply = Mock(), Mock(), Mock()
            for body in (json.dumps(fields, ensure_ascii=False).encode(), json.dumps(fields).encode(), b"x" * (512 * 1024 + 1)):
                handler.headers, handler.rfile = Message(), io.BytesIO(body)
                handler.headers["Content-Type"] = "application/json"
                handler.headers["Content-Length"] = str(len(body))
                handler.panel_action(reader, True)
                code, result, _ = handler.reply.call_args.args
                if body.startswith(b"{"):
                    self.assertEqual(code, 200)
                    parts = json.loads(result)["relay"]["chat"][-2]["quote"]
                    self.assertEqual([part["reply"] for part in parts], [quote["reply"]] * 10)
                else:
                    self.assertEqual((code, handler.rfile.tell()), (400, 0))
                    self.assertIn("512 KB", json.loads(result)["message"])

    def test_work_question_allows_actions_news_and_panel_messages_then_waits(self):
        self.steps(dict(reply(CHECK, say="Checking the rest."), question=QUESTION),
                   reply(status="waiting"), reply(status="waiting"), reply())
        with patch.object(self.watcher, "act", return_value=(True, "Tests passed.")) as act:
            state = self.tick("handover")
            act.assert_called_once_with(CHECK)
        card = store.snapshot(self.ws)["question"]
        self.assertEqual(card["id"], state["question"])
        self.assertEqual((card["kind"], card["who"], card["options"]), ("question", "One", QUESTION["options"]))
        self.notify.assert_called_with("Quebee", QUESTION["text"], question=card["id"])
        self.assertIn("Checking the rest.", [row["text"] for row in store.chat(self.ws)])
        self.assertEqual(self.tick()["question"], card["id"])
        self.assertIn("Tests passed.", self.calls()[-1][2])
        self.tick()
        self.assertEqual(len(self.calls()), 2)
        message = self.post("Also check the title", place="panel")
        self.assertEqual(self.tick()["question"], card["id"])
        self.assertEqual(self.prompt_data()["messages"], [message])
        answer = self.post("stop", "answer", to=card["id"], place="panel")
        state = self.tick()
        self.assertEqual((state["phase"], state["question"]), ("running", None))
        self.assertEqual(self.prompt_data()["messages"], [answer])

    def test_replacement_and_handover_keep_one_work_question(self):
        second = dict(text="Which button?", options=["Go back", "Stay"])
        self.steps(dict(reply(), question=QUESTION), dict(reply(), question=second),
                   reply(status="waiting"), reply())
        old = self.tick("handover")["question"]
        self.post("Decide the color yourself.")
        new = self.tick()["question"]
        self.assertNotEqual(old, new)
        self.assertTrue(any(r["kind"] == "notice" and "replaced" in r["text"] for r in store.chat(self.ws)))
        with self.assertRaises(store.RelayError):
            self.post("Red", "answer", to=old)
        card = store.snapshot(self.ws)["question"]
        for i in range(21):
            store.post(self.ws, "system", "notice", str(i))
        self.watcher = relay.Watcher(self.ws, "en")
        self.assertEqual(self.tick("handover")["question"], new)
        self.assertEqual(self.calls()[-1][:2], ["claude", ""])
        self.assertEqual(self.prompt_data()["open_question"], card)
        answer = self.post("Go back", "answer", to=new)
        self.assertIsNone(self.tick()["question"])
        self.assertEqual(self.prompt_data()["messages"], [answer])
        self.assertEqual(store.state(self.ws)["phase"], "running")

    def test_plain_reply_survives_exit_before_checking_the_original_chat(self):
        self.steps(DONE, DONE)
        self.tick("handover")
        row = self.post("again", place="panel")
        with patch.object(self.watcher, "own_chat_full", side_effect=SystemExit), self.assertRaises(SystemExit):
            self.tick()
        state = store.state(self.ws)
        self.assertEqual((state["phase"], state["read"], state["session"]), ("finished", row["id"], "codex-session"))
        self.assertFalse(manager_lock.get_status(self.ws)["active"])
        self.assertEqual(store.note(self.ws), DONE["note"])
        self.watcher = relay.Watcher(self.ws, "en")
        self.tick()
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual([r["text"] for r in store.chat(self.ws, after=row["id"])], [DONE["say"]])

    def test_an_answer_is_no_finished_work(self):
        hello = reply(status="finished", say="Fine, and you?")
        self.steps(DONE, hello, reply(CHECK), hello, reply(COMMIT), DONE, hello)
        with patch.object(self.watcher, "act", return_value=(True, "ok")), patch.object(
                self.watcher, "needs_yes", return_value=False), patch.object(relay, "validate"):
            self.tick("handover")
            for text in ("How are you?", "Do the tests pass?"):
                self.assertEqual((store.state(self.ws)["phase"], store.state(self.ws)["question"]), ("finished", None))
                self.post(text)
                while self.tick()["phase"] == "running":
                    pass
                self.assertEqual(store.chat(self.ws)[-1]["text"], "Fine, and you?")
                self.notify.assert_called_with("Quebee", "Fine, and you?")
            self.post("Save the file.")
            while self.tick()["phase"] == "running":
                pass
        card = store.snapshot(self.ws)["question"]
        self.assertIn("The work is finished. Who should manage", card["text"])
        self.post("How are you?", "answer", to=card["id"])  # A typed text instead of a choice.
        self.tick()
        end = self.tick()
        self.assertEqual((end["phase"], end["question"], store.chat(self.ws)[-1]["text"]), ("finished", None, "Fine, and you?"))

    def test_an_answer_keeps_quiet_while_the_own_chat_is_full_but_a_renewal_is_asked(self):
        self.interactive()
        self.pools[0].update(status="full", pct=100, reset="2099-01-02T03:04:00Z")
        self.steps(DONE, reply(status="finished", say="Fine."))
        self.tick()
        self.tick()
        self.assertIn("no quota yet", store.chat(self.ws)[-1]["text"])
        self.post("How are you?")
        self.tick()
        self.tick()
        self.assertEqual(store.chat(self.ws)[-1]["text"], "Fine.")
        self.pools[0].update(status="ready", pct=5)
        self.watcher.next_return = 0
        self.tick()
        self.assertIn("has quota again", store.snapshot(self.ws)["question"]["text"])

    def test_work_question_outranks_finished_and_bad_options_get_a_repair(self):
        bad = dict(QUESTION, options=["Only"])
        self.steps(dict(reply(), question=bad), dict(DONE, question=QUESTION), DONE)
        self.assertIsNone(self.tick("handover")["question"])
        self.assertEqual(self.tick()["phase"], "running")
        self.assertIn("Invalid reply", self.calls()[-1][2])
        card = store.snapshot(self.ws)["question"]
        self.assertEqual(card["text"], QUESTION["text"])
        self.post("Blue", "answer", to=card["id"])
        self.watcher.data["worked"] = True
        self.assertEqual(self.tick()["phase"], "finished")
        self.assertEqual(store.snapshot(self.ws)["question"]["options"], ["My own chat", "Keep this manager"])
        self.assertLessEqual(len(self.notify.call_args.args[1]), relay.notify.LONGEST)
        self.assertIn("your own chat or", self.notify.call_args.args[1])
        self.post("My own chat", "answer", to=store.state(self.ws)["question"])
        self.assertEqual(self.tick()["phase"], "watching")

    def test_the_return_question_waits_for_the_quota_of_the_own_chat(self):
        self.interactive()
        self.steps(DONE)
        first = self.pools[0]
        first.update(status="full", pct=100, reset="2099-01-02T03:04:00Z")
        self.tick()
        end = self.tick()
        self.assertEqual((end["phase"], end["question"]), ("finished", None))
        self.assertRegex(store.chat(self.ws)[-1]["text"], r"no quota yet\. It renews at 0[1-3]\.01 \d\d:\d\d\. Then you are asked")
        for status in ("full", "unknown", "login"):  # Only a known quota is a renewal.
            first.update(status=status, pct=100 if status == "full" else None)
            self.watcher.next_return = 0
            self.assertIsNone(self.tick()["question"])
        first.update(status="ready", pct=0)
        self.assertIsNone(self.tick()["question"])  # Once a minute is enough.
        self.watcher.next_return = 0
        self.assertTrue(self.tick()["question"])
        card = store.snapshot(self.ws)["question"]
        self.assertIn("has quota again", card["text"])
        self.post("My own chat", "answer", to=card["id"])
        self.assertEqual(self.tick()["phase"], "watching")

    def repository(self):
        """A project with one accepted file that is not saved yet."""
        for argv in (["init", "-q", "-b", "main"], ["config", "user.name", "T"], ["config", "user.email", "t@example.invalid"],
                     ["commit", "-q", "--allow-empty", "-m", "Start"]):
            subprocess.run(["git", *argv], cwd=self.ws, check=True)
        (self.ws / "a.py").write_text("one\ntwo\n", encoding="utf-8")
        self.stack.enter_context(patch.object(relay, "proven", lambda ws, paths: paths))
        return lambda: subprocess.run(["git", "log", "--format=%s"], cwd=self.ws, check=True, capture_output=True,
                                      encoding="utf-8").stdout.split("\n")[:-1]

    def test_ask_mode_saves_only_after_a_yes_and_only_once(self):
        log = self.repository()
        self.steps(reply(COMMIT, CHECK, say="Ready."), reply(status="waiting"), reply(status="waiting"))
        with patch.object(relay.receipt, "run_check", return_value=dict(exit_code=0, output_tail="Tests passed.")):
            self.tick("handover")
        view = store.snapshot(self.ws)
        self.assertEqual(view["approval"]["approve"],
                         dict(do="commit", message="Add a", files=["a.py"], count=1, lines=[2, 0], checked=True))
        self.assertIsNone(view["question"])
        self.notify.assert_called_with("Quebee", "May I save this work (commit)?", question=view["approval"]["id"])
        self.tick()  # The check went on without the answer.
        self.assertIn("Tests passed.", self.calls()[-1][2])
        self.tick()
        self.assertEqual((len(self.calls()), log()), (2, ["Start"]))
        self.post("Allow", "answer", to=view["approval"]["id"], place="panel")
        self.tick()
        self.assertEqual(log(), ["Add a", "Start"])
        self.assertIsNone(store.state(self.ws)["approval"])
        self.assertTrue(any(row.get("do") == "commit" and row["ok"] for row in store.chat(self.ws)))
        self.tick()
        self.assertEqual(log(), ["Add a", "Start"])

    def test_a_new_empty_file_can_be_saved(self):
        self.repository()
        for text, lines in (("", 0), ("no newline", 1)):
            (self.ws / "a.py").write_text(text, encoding="utf-8")
            facts, _ = relay.proposal(self.ws, COMMIT)
            self.assertEqual((facts["count"], facts["lines"]), (1, [lines, 0]))
        relay.commit(self.ws, ["a.py"], "Add a")
        with self.assertRaisesRegex(ValueError, "no changes"):
            relay.proposal(self.ws, COMMIT)

    def test_a_crash_after_the_last_step_wakes_the_manager(self):
        self.steps(reply(status="waiting"), DONE)
        self.tick("handover")
        self.watcher.data.update(ready=False, results=[], idle=False)
        self.watcher.record()
        self.watcher = relay.Watcher(self.ws, "en")
        self.assertEqual(self.tick()["phase"], "finished")

    def test_a_no_and_a_changed_file_save_nothing(self):
        log = self.repository()
        self.steps(reply(COMMIT), reply(COMMIT), reply(status="waiting"), reply(status="waiting"))
        self.tick("handover")
        source = store.post(self.ws, "manager", "message", "Keep this file?")
        self.post("No", "answer", to=store.state(self.ws)["approval"], place="panel",
                  quote=dict(id=source["id"], text="Keep this file?", reply="Allow"))
        self.tick()
        self.assertIn("The user said no.", self.calls()[-1][2])
        self.post("Allow", "answer", to=store.state(self.ws)["approval"])
        (self.ws / "a.py").write_text("changed\n", encoding="utf-8")
        self.tick()
        self.assertIn("The work changed after the question.", self.calls()[-1][2])
        self.assertEqual(log(), ["Start"])

    def test_an_open_approval_survives_pause_and_handover_and_blocks_finishing(self):
        log = self.repository()
        self.steps(reply(COMMIT), DONE, reply(status="waiting"), reply(status="waiting"), DONE)
        self.tick("handover")
        number = store.state(self.ws)["approval"]
        self.post("Anything else?")
        self.assertEqual(self.tick()["phase"], "running")
        self.assertEqual(self.tick("handover")["approval"], number)
        self.assertIn("waits_for_yes", self.calls()[-1][2])
        self.watcher = relay.Watcher(self.ws, "en")
        self.assertEqual((self.tick("pause")["phase"], store.state(self.ws)["approval"]), ("stopped", number))
        self.post("Allow", "answer", to=number)
        self.assertEqual(self.tick()["phase"], "running")
        self.tick()
        self.assertEqual(log(), ["Add a", "Start"])

    def test_more_freedom_answers_an_open_approval(self):
        log = self.repository()
        self.steps(reply(COMMIT), reply(status="waiting"))
        self.tick("handover")
        store.set_mode(self.ws, "auto")
        self.tick()
        self.assertEqual(log(), ["Add a", "Start"])

    def test_push_asks_outside_full_access_and_uses_a_permission_for_one_time(self):
        self.repository()
        remote = self.ws.parent / "remote.git"
        for argv in (["init", "-q", "--bare", str(remote)], ["remote", "add", "origin", str(remote)],
                     ["push", "-q", "-u", "origin", "main"], ["commit", "-q", "--allow-empty", "-m", "Next"]):
            subprocess.run(["git", *argv], cwd=self.ws, check=True)
        store.set_mode(self.ws, "auto")
        self.steps(reply({"do": "push"}), reply(status="waiting"))
        self.tick("handover")
        card = store.snapshot(self.ws)["approval"]
        self.assertEqual({key: card["approve"][key] for key in ("do", "branch", "commits", "checked")},
                         dict(do="push", branch="main", commits=1, checked=True))
        self.post("Allow", "answer", to=card["id"])
        self.tick()
        head = lambda folder: subprocess.run(["git", "rev-parse", "main"], cwd=folder, check=True, capture_output=True).stdout
        self.assertEqual(head(remote), head(self.ws))
        self.assertIsNone(store.grants(self.ws))
        self.assertTrue(self.watcher.needs_yes({"do": "push"}))

    def test_a_message_to_a_paused_manager_goes_on(self):
        self.steps(reply(), DONE)
        self.tick("handover")
        self.assertEqual(self.tick("pause")["phase"], "stopped")
        self.post("Also the title", place="panel")
        self.assertEqual(self.tick()["phase"], "running")
        self.tick()
        self.assertIn("Also the title", self.calls()[-1][2])

    def test_an_inherited_job_blocks_finishing(self):
        unit.append_event(self.ws / unit.LOG, "earlier", "started", owned=["target"])
        self.steps(DONE)
        self.assertEqual(self.tick("handover")["phase"], "running")

    def test_paid_keys_never_reach_a_manager_or_worker(self):
        env = dict(ANTHROPIC_API_KEY="a", ANTHROPIC_AUTH_TOKEN="b", OPENAI_API_KEY="c", CODEX_API_KEY="d", GEMINI_API_KEY="e",
                   CLAUDE_CODE_USE_BEDROCK="1", ANTHROPIC_BASE_URL="kept", CLAUDE_CODE_OAUTH_TOKEN="kept", PATH="kept")
        self.assertEqual(set(relay.subscription_env(self.ws, env).values()), {"kept"})
        with patch.object(relay.connect_ai, "load", return_value={"x": {"key_env": "OPENAI_API_KEY"}}):
            self.assertIn("OPENAI_API_KEY", relay.subscription_env(self.ws, env))
            self.assertNotIn("OPENAI_API_KEY", relay.subscription_env(self.ws, env, connected=False))
        (self.ws / "test_key.py").write_text(
            "import os, unittest\nclass Key(unittest.TestCase):\n"
            "    def test_key(self): self.assertIsNone(os.environ.get('GEMINI_API_KEY'))\n", encoding="utf-8")
        with patch.dict(os.environ, GEMINI_API_KEY="AIza" + "a" * 35):
            ok, text = self.watcher.act(dict(do="check", 
                command=("python" if os.name == "nt" else "python3") + " -B -m unittest test_key"))
        self.assertTrue(ok, text)

    def test_checks_and_commit_hooks_hide_credentials_but_keep_system_settings(self):
        keep = dict.fromkeys(("PATH HOME LANG TMPDIR CI XDG_CONFIG_HOME NODE_OPTIONS PYTHONPATH TERM_SESSION_ID SSH_AUTH_SOCK "
                             "KEYBOARD_LAYOUT DESKTOP_KEYBOARD_ID SystemRoot COMSPEC PATHEXT SESSIONNAME APPDATA").split(), "ok")
        keep["HTTPS_PROXY"] = "http://proxy.example"
        hidden = dict.fromkeys(("GH_TOKEN AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN NPM_TOKEN "
                               "STRIPE_SECRET_KEY SUPABASE_SERVICE_ROLE_KEY DATABASE_URL CREDENTIALS "
                               "APP_PASSWORD db_passwd PWD_TEST PAT SENTRY_DSN PRIVATE_DATA COOKIE SESSION WEBHOOK").split(), "x")
        hidden.update(HTTP_PROXY="http://user:" + "x@proxy.example", DATA="sk-" + "x" * 40)
        self.assertEqual(relay.subscription_env(self.ws, {**keep, **hidden}, connected=False), keep)

    def test_relay_manager_does_not_keep_keys_for_disabled_cloud_routes(self):
        self.pools[:] = [self.pools[1]]  # Claude
        self.steps(DONE)
        with patch.dict(os.environ, CLAUDE_CODE_USE_BEDROCK="1", AWS_SECRET_ACCESS_KEY="private",
                        CLAUDE_CODE_USE_VERTEX="1", GOOGLE_APPLICATION_CREDENTIALS="file"), \
                patch.object(runners, "run", wraps=runners.run) as launch:
            self.tick("handover")
        child = launch.call_args.args[0]
        self.assertEqual(child.client, "claude")
        self.assertFalse({"AWS_SECRET_ACCESS_KEY", "GOOGLE_APPLICATION_CREDENTIALS"} & child.env.keys())

    def test_another_setting_keeps_the_level_a_manager_chose(self):
        store.set_adapt(self.ws, True)
        self.steps(dict(reply(), effort="xhigh"), *[reply(status="waiting")] * 3)
        self.tick("handover")
        self.assertEqual(self.watcher.data["effort"], "xhigh")
        store.set_mode(self.ws, "auto")
        self.go_on()
        self.assertEqual(self.watcher.data.get("effort"), "xhigh")
        store.choose_effort(self.ws, "codex", "high")
        self.go_on()
        self.assertNotIn("effort", self.watcher.data)

    def test_idle_manager_is_told_once_then_stops_and_a_message_wakes_it(self):
        self.steps(reply(status="waiting"), reply(), DONE)
        self.assertEqual(self.tick("handover")["phase"], "running")
        self.assertIn("Go on with it at once", self.calls()[0][2])
        state = self.tick()
        self.assertIn("Nothing runs", self.calls()[1][2])
        self.assertEqual(state["phase"], "stopped")
        self.notify.assert_called_with("Quebee", state["reason"][0])
        self.tick()
        self.assertEqual(len(self.calls()), 2)
        self.post("Add the title", place="panel")
        self.tick()
        self.assertEqual(self.tick()["phase"], "finished")
        self.assertIn("Add the title", self.calls()[2][2])

    def test_the_same_words_after_the_reminder_are_not_shown_twice(self):
        first, again = "I am fine. No job is open, I wait for your choice.", "I am fine. No job is open; I wait for you to choose."
        self.steps(reply(status="waiting", say=first), dict(reply(status="waiting", say=again), question=QUESTION),
                   reply(status="waiting", say=first))
        self.tick("handover")
        self.assertIn("The user has written nothing new", self.calls()[0][2])
        self.assertEqual(self.tick()["phase"], "running")
        self.assertIn("Do not repeat it", self.calls()[1][2])
        said = [(row["kind"], row["text"]) for row in store.chat(self.ws) if row["from"] == "manager"]
        self.assertEqual(said, [("message", first), ("question", "Which color?")])
        self.post("Both", "answer", to=store.state(self.ws)["question"])
        self.tick()  # Later the same words can be a real answer.
        self.assertNotIn("nothing new", self.calls()[2][2])
        self.assertEqual([row["text"] for row in store.chat(self.ws) if row["from"] == "manager"][-1], first)

    def unanswered(self, *way):
        """The user answers, gets nothing for a long time, pauses and lets somebody go on."""
        self.steps(dict(reply(status="waiting"), question=QUESTION), DONE)
        self.tick("handover")
        self.post("What happened?", "answer", to=store.state(self.ws)["question"])
        with patch.object(runners, "run", return_value=runners.Result(reason="killed")):
            self.tick()
        self.assertEqual(self.tick("pause")["phase"], "stopped")
        for command in way:
            self.tick(command)
        self.tick()
        self.assertEqual([row["text"] for row in self.prompt_data()["messages"]], ["What happened?"])
        self.tick()
        self.assertEqual(len(self.calls()), 2)  # Once, not again.
        self.assertNotIn("handed", self.watcher.data)

    def test_an_unanswered_answer_reaches_the_manager_after_the_own_chat(self):
        self.unanswered("back", "handover")

    def test_an_unanswered_answer_reaches_the_next_manager(self):
        self.unanswered("handover")

    def test_an_unanswered_answer_reaches_the_same_manager_again(self):
        self.unanswered("resume")

    def test_own_chat_after_a_stop_keeps_the_user_in_charge(self):
        self.steps(reply(), reply())
        self.tick("handover")
        self.assertEqual(self.tick()["phase"], "stopped")
        manager_lock.claim_lock(self.ws, who="user chat")
        self.post("I'll take it from here", place="chat")
        self.interactive()
        self.watcher = relay.Watcher(self.ws, "en")
        for _ in range(2):
            state = self.tick()
            self.assertEqual(state["phase"], "watching")
            self.assertFalse(any(state[k] for k in ("reason", "question", "session")))
            self.assertEqual(manager_lock.get_status(self.ws)["lock"]["holder"], "user chat")
        self.assertEqual(len(self.calls()), 2)

    def test_autonomous_idle_replies_change_manager_twice_then_stop(self):
        store.set_mode(self.ws, "auto")
        self.steps(*[reply(status="waiting")] * 6)
        for n, pool in enumerate(("codex", "claude", "gemini"), 1):
            self.assertEqual(self.tick("handover" if n == 1 else None)["manager"]["pool"], pool)
            state = self.tick()
            hint = self.prompt_data()["results"][0]["text"]
            self.assertIn("Nothing runs", hint)
            self.assertNotIn("ask", hint)
            self.assertEqual((state["empty"], state["phase"]), (n, "running" if n < 3 else "stopped"))
        self.assertEqual(len(self.calls()), 6)

    def test_autonomous_never_asks(self):
        store.set_mode(self.ws, "auto")
        question = dict(text="A suggestion?", options=["yes"])
        self.steps(dict(reply(status="waiting"), question=question), dict(DONE, question=question))
        self.tick("handover")
        self.assertEqual(self.tick()["phase"], "finished")
        self.assertFalse(any(row["kind"] == "question" for row in store.chat(self.ws)))
        self.assertEqual(sum(row["kind"] == "message" and row["text"] == question["text"]
                             for row in store.chat(self.ws)), 2)
        for _, _, prompt in self.calls():
            self.assertIn("Do not ask", prompt)
            self.assertIn("safe choice", prompt)
            self.assertIn("record it in the note", prompt)

    def test_turning_on_autonomy_resolves_an_open_question_without_an_answer(self):
        self.steps(dict(reply(status="waiting"), question=QUESTION), DONE)
        self.tick("handover")
        store.set_mode(self.ws, "auto")
        self.assertEqual(self.tick()["phase"], "finished")
        self.assertIsNone(store.snapshot(self.ws)["question"])
        self.assertIn("safe choice", self.calls()[-1][2])

    def test_read_only_manager_cannot_resume_another_login(self):
        self.steps(reply(), DONE)
        with patch.object(relay.cloud_unit, "login", side_effect=[{"CODEX_HOME": str(self.home / key)}
                                                                 for key in ("a", "b")]):
            self.tick("handover")
            self.post("new account")
            self.tick()
        self.assertEqual(self.calls()[1][1], "")
        self.assertIn("Read only", self.calls()[1][2])

    def test_inherited_job_wakes_idle_manager_once(self):
        unit.append_event(self.ws / unit.LOG, "earlier", "started", owned=["target"])
        self.steps(reply(status="waiting"), reply(status="waiting"))
        self.tick("handover")
        self.tick()
        self.assertEqual(len(self.calls()), 1)
        folder = self.ws / relay.run.RUNS / "earlier"
        folder.mkdir(parents=True)
        (folder / "result.txt").write_text("prior worker report", encoding="utf-8")
        self.tick()
        self.assertEqual(len(self.calls()), 2)
        self.assertIn("prior worker report", self.calls()[-1][2])
        self.assertNotIn("Read only", self.calls()[-1][2])

    def test_a_live_runner_gets_ninety_minutes_from_its_last_step(self):
        now = time.time()
        stamp = lambda minutes: relay.lanes.format_iso_utc(relay.datetime.fromtimestamp(now - 60 * minutes, relay.timezone.utc))
        item = {"started_at": stamp(200), "run": {"at": stamp(85)}}
        self.assertEqual(relay.job_report(self.ws, "earlier", item), "")
        item["run"]["at"] = stamp(91)
        self.assertIn("No report arrived", relay.job_report(self.ws, "earlier", item))

    def test_inherited_unit_without_report_wakes_manager_after_one_hour(self):
        event = unit.append_event(self.ws / unit.LOG, "earlier", "started", owned=["target"])
        start = relay.lanes.parse_iso_utc(event["time"]).timestamp()
        self.steps(reply(status="waiting"), reply(status="waiting"))
        self.tick("handover")
        self.watcher = relay.Watcher(self.ws, "en")
        with patch.object(time, "time", return_value=start + 3599) as clock:
            self.tick()
            self.assertEqual(len(self.calls()), 1)
            clock.return_value += 1
            self.tick()
        result, = self.prompt_data()["results"]
        self.assertEqual(result["unit"], "earlier")
        self.assertIn("No report arrived", result["report"])
        self.assertFalse(self.watcher.data["inherited"])

    def test_resume_while_watching_never_claims_the_project(self):
        manager_lock.claim_lock(self.ws, who="user chat")
        self.interactive(open=False)
        self.tick()
        for command in ("resume", "pause", "resume"):
            state = self.tick(command)
            if command == "resume":
                self.assertEqual(state["phase"], "watching")
            self.assertEqual(manager_lock.get_status(self.ws)["lock"]["holder"], "user chat")
        self.assertFalse(self.calls())

    def test_stop_reports_workers_that_keep_running(self):
        self.watcher.data["jobs"]["job"] = dict(pid=os.getpid())
        stopped = self.tick("stop")
        self.assertEqual(stopped["phase"], "stopped")
        self.assertIn("still finish", stopped["reason"][0])
        self.assertIn("job", self.watcher.data["jobs"])

    def test_pause_resume_stop_and_stay(self):
        self.steps(reply(), DONE, reply())
        self.tick("handover")
        self.assertEqual(self.tick("pause")["phase"], "stopped")
        self.post("queued while paused", place="panel")
        self.tick()
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.tick("resume")["phase"], "finished")
        self.assertIn("queued while paused", self.calls()[-1][2])
        self.assertIsNone(self.tick("stay")["question"])
        self.post("more", place="panel")
        self.tick()
        self.tick()
        self.assertEqual(self.calls()[-1][0], "codex")
        self.assertEqual(self.tick("stop")["phase"], "stopped")
        self.assertFalse(manager_lock.get_status(self.ws)["active"])

    def test_empty_handovers_stop_and_notify(self):
        self.pools.append(dict(self.pools[0], pool="codex:four", label="Four"))
        self.steps("quota", "login", "quota")
        self.tick("handover")
        self.tick()
        stopped = self.tick()
        self.assertEqual((stopped["phase"], stopped["empty"]), ("stopped", 3))
        self.assertEqual(self.notify.call_args.args[1], stopped["reason"][0])
        self.assertEqual(len(self.calls()), 3)
        self.assertFalse(manager_lock.get_status(self.ws)["active"])
        self.post("I look at it myself", place="chat")
        state = self.tick()
        self.assertEqual((state["phase"], state["empty"]), ("watching", 0))
        self.steps(reply(status="waiting"))
        self.assertEqual(self.tick("handover")["phase"], "running")  # The next handover works again.
        self.assertEqual(len(self.calls()), 4)

    def test_same_account_counts_failed_rounds_but_not_network_or_quota_waits(self):
        del self.pools[1:]
        self.post("Continue", place="panel")
        self.steps("network", "quota", "crash", "crash", "invalid", "invalid")
        self.assertEqual(self.tick("handover")["empty"], 0)
        store.save_state(self.ws, until=relay.after(-1))
        self.assertEqual(self.tick()["phase"], "waiting")
        for n in range(3):
            store.save_state(self.ws, until=relay.after(-1))
            self.assertEqual(self.tick()["empty"], n)
            if n == 2:
                with patch.object(self.watcher, "client", return_value=("timeout", None)):
                    self.tick()
                    waiting = self.tick()
            else:
                self.tick()
                waiting = self.tick()
            self.assertEqual(waiting["phase"], "waiting")
        store.save_state(self.ws, until=relay.after(-1))
        stopped = self.tick()
        self.assertEqual((stopped["phase"], stopped["empty"]), ("stopped", 3))
        self.assertEqual(self.tick()["phase"], "stopped")
        self.notify.assert_called_with("Quebee", stopped["reason"][0])

    def test_accepted_unit_resets_counter(self):
        self.steps("quota", "quota", DONE)
        self.tick("handover")
        unit.append_event(self.ws / unit.LOG, "ok", "result", result="accepted")
        self.assertEqual(self.tick()["empty"], 0)
        self.assertEqual(self.tick()["phase"], "finished")

    def test_all_full_wait_for_earliest_reset(self):
        for i, row in enumerate(self.pools):
            row.update(pct=99, status="full", reset=relay.after(3600 - i * 100))
        waiting = self.tick("handover")
        self.assertEqual(waiting["phase"], "waiting")
        self.assertEqual(waiting["until"], self.pools[2]["reset"])
        self.assertTrue(manager_lock.get_status(self.ws)["active"])
        self.tick()
        self.assertFalse(self.calls())
        self.pools[2].update(pct=0, status="ready")
        store.save_state(self.ws, until=relay.after(-1))
        self.assertEqual(self.tick()["manager"]["pool"], "gemini")

    def test_quota_wait_checks_after_ten_minutes_and_on_settings_change(self):
        store.switch(self.ws, "gemini", False)
        for row in self.pools:
            row.update(pct=99, status="full", reset=relay.after(86400))
        self.assertEqual(self.tick("handover")["phase"], "waiting")
        check = relay.lanes.parse_iso_utc(self.watcher.recheck)
        self.assertAlmostEqual(check.timestamp() - time.time(), 600, delta=2)
        self.pools[1].update(pct=0, status="ready")
        self.assertEqual(self.tick()["phase"], "waiting")
        self.watcher.recheck = relay.after(-1)
        self.assertEqual(self.tick()["manager"]["pool"], "claude")
        self.pools[1].update(pct=99, status="full")
        self.assertEqual(self.tick()["phase"], "waiting")
        self.pools[2].update(pct=0, status="ready", on=False)
        store.switch(self.ws, "gemini", True)
        self.assertEqual(self.tick()["manager"]["pool"], "gemini")

    def test_network_backoff_does_not_change_manager(self):
        self.steps("network", "network", "network", "network", DONE)
        for n, delay in enumerate((10, 20, 40, 60)):
            current = self.tick("handover" if not n else None)
            self.assertEqual(current["generation"], 1)
            self.assertAlmostEqual(relay.lanes.parse_iso_utc(current["until"]).timestamp(), time.time() + delay, delta=2)
            self.tick()
            self.assertEqual(len(self.calls()), n + 1)
            store.save_state(self.ws, until=relay.after(-1))
        self.assertEqual(current["phase"], "waiting")
        self.assertEqual(self.tick()["phase"], "finished")

    def interactive(self, age=0, **changes):
        turn = dict(manager=relay.manager(self.pools[0]), open=True, at=relay.after(-age), failure=None)
        path = store.folder(self.ws) / "interactive.json"
        path.write_text(json.dumps({**turn, **changes}), encoding="utf-8")
        stamp = time.time() - age
        os.utime(path, (stamp, stamp))

    def desktop(self, client="claude", **changes):
        pool = {"claude": 1, "codex": 0, "antigravity": 2}[client]
        self.interactive(**dict(dict(client=client, session="desk", manager=relay.manager(self.pools[pool]),
                              home=str(self.home / "my account"), open=False, pid=99999999, permission="plan",
                              desktop=True), **changes))
        self.watcher.next_check = 0
        self.watcher.next_send = 0

    def test_watcher_follows_all_answers_between_hooks_even_during_quota_backoff(self):
        path = self.ws / "t.jsonl"
        path.touch()
        self.desktop(transcript=str(path), open=True)
        self.tick()
        with path.open("a") as stream:
            for word in ("hello", "news", "all done"):
                print(json.dumps(dict(type="assistant", message=dict(content=[dict(type="text", text=word)]))), file=stream)
        self.tick()
        self.tick()
        self.assertEqual([row["text"] for row in store.chat(self.ws)], ["hello", "news", "all done"])
        self.assertFalse(self.calls())

    def test_chat_changes_wake_delivery_and_mirror_only_complete_lines_before_stop(self):
        path = self.ws / "chat.jsonl"
        path.touch()
        self.desktop(pid=os.getpid(), transcript=str(path))
        self.tick()
        changed = Mock()
        answer = json.dumps(dict(type="assistant", message={"content": [dict(type="text", text="early")]}))

        def steps():
            yield False
            yield False
            changed.set.assert_not_called()
            row = self.post("question", place="panel")
            yield False
            changed.set.assert_called_once()
            turn = store.interactive(self.ws)
            store.delivered(turn, row["id"])
            store.write_file(store._path(self.ws, "interactive.json"), turn)
            path.write_text(answer)
            yield False
            yield False
            self.assertEqual(store.chat(self.ws), [row])
            with path.open("a") as stream:
                stream.write("\n")
            yield False
            self.assertTrue(store.interactive(self.ws)["open"])
            self.assertEqual(store.chat(self.ws)[-1]["text"], "early")
            self.desk_hook("claude", "stop", last_assistant_message="early")
            yield False
            yield True

        done = Mock()
        done.wait.side_effect = steps()
        with patch.object(relay, "read_chat", wraps=relay.read_chat) as read:
            relay.watch_chat(self.ws, self.watcher.home, changed, done)
        self.assertEqual(read.call_count, 2)
        self.assertTrue(all(0 < call.args[0] <= .2 for call in done.wait.call_args_list))
        self.assertEqual([r["text"] for r in store.chat(self.ws)], ["question", "early"])

    def test_panel_message_uses_a_changed_chat_without_waiting_for_the_quota_timer(self):
        self.tick()
        self.desktop("codex", pid=os.getpid())
        self.watcher.next_check = time.monotonic() + 15
        self.post("go", place="panel")
        with patch.object(relay.live_quota, "codex_request") as queue:
            self.tick()
            self.tick()
        queue.assert_called_once()
        self.assertEqual(queue.call_args.args[2]["input"][0]["text"], "go")

    def test_unchanged_transcript_needs_no_lock_and_a_handover_stops_live_reads(self):
        path = self.ws / "chat.jsonl"
        path.touch()
        self.desktop(open=True, transcript=str(path))
        self.tick()
        with patch.object(store, "_locked", side_effect=AssertionError):
            self.assertEqual(relay.read_chat(self.ws)["offset"], 0)
        path.write_text(json.dumps(dict(type="assistant", message={"content": [dict(type="text", text="late")]})) + "\n")
        store.save_state(self.ws, phase="running")
        relay.read_chat(self.ws, active_only=True)
        self.assertEqual(store.chat(self.ws), [])
        self.assertEqual(store.interactive(self.ws)["offset"], 0)

    def test_fast_mirror_during_background_client_keeps_the_result_once(self):
        path = self.ws / "chat.jsonl"
        path.touch()
        self.desktop("codex", transcript=str(path))
        row = self.post("continue", place="panel")

        def run(spec, on_start, **kwargs):
            self.assertTrue(on_start(12345))
            path.write_text(json.dumps(dict(type="event_msg", payload=dict(type="agent_message", message="done"))) + "\n")
            done = Mock()
            done.wait.side_effect = [False, True]
            relay.watch_chat(self.ws, self.watcher.home, Mock(), done)
            self.assertEqual(store.chat(self.ws)[-1]["text"], "done")
            self.assertLess(store.state(self.ws)["read"], row["id"])
            return runners.Result(exit_code=0, completed=True, message="done", session="desk")

        with patch.object(runners, "run", side_effect=run):
            self.assertEqual(self.tick()["read"], row["id"])
        self.assertEqual([r["text"] for r in store.chat(self.ws)], ["continue", "done"])

    def test_idle_codex_shows_the_users_words_and_takes_them_once(self):
        def hook(event, prompt=None):
            with patch.dict(os.environ, CODEX_HOME=str(self.home / "my account")):
                return relay.orchestration_hook._relay_event(
                    "codex", event, dict(session_id="desk", interactive=True, prompt=prompt), self.ws,
                    send=lambda text, warning: sent.append(text))[0]
        for early in (False, True):
            sent = []
            self.desktop("codex", pid=os.getpid(), delivered=store.interactive(self.ws).get("delivered", 0))
            self.tick()
            row = self.post(f"- from the phone {early}", place="panel")
            with patch.object(relay.live_quota, "codex_request") as queue, patch.object(subprocess, "run") as command:
                self.tick()
                self.tick()
            queue.assert_called_once()
            command.assert_not_called()  # Other programs can read a command line.
            home, method, params = queue.call_args.args
            self.assertEqual((home, method, params["threadId"], params["input"]), (
                str(self.home / "my account"), "thread/queue/add", "desk", [dict(type="text", text=row["text"])]))
            self.assertEqual(store.delivery(self.ws)["wait"], "queue")
            if early:  # The user wrote in the app first, so that turn takes both messages.
                hook("user-prompt-submit", "typed at the desk")
                self.assertIn(row["text"], sent[0])
            count = len(store.chat(self.ws))
            answer = hook("user-prompt-submit", row["text"] + "\n")
            self.assertEqual(answer, relay.orchestration_hook.ALREADY if early else None)
            self.assertEqual(len(sent), early)
            self.assertEqual(len(store.chat(self.ws)), count)
            self.assertEqual(store.delivery(self.ws)["delivered"], row["id"])
            hook("stop")

    def test_no_resume_without_proof_and_no_takeover_of_an_idle_app(self):
        with patch.object(runners, "run", side_effect=AssertionError):
            for client in ("claude", "antigravity"):
                for pid in (None, os.getpid()):
                    self.desktop(client, pid=pid)
                    self.post("from phone", place="panel")
                    self.assertEqual(self.tick()["phase"], "watching")
                    self.assertEqual(store.delivery(self.ws)["delivered"], 0)
            self.assertEqual(store.delivery(self.ws)["wait"], "antigravity")

    def antigravity(self):
        """Start the real helper with a stand-in for the app: its port and the program that writes to a chat."""
        gemini = self.home / ".gemini"
        (gemini / "antigravity").mkdir(parents=True)
        (gemini / "config").mkdir()
        (gemini / "config/config.json").write_text('{"plugins": {"mine": {"enabled": false}}}', encoding="utf-8")
        self.assertTrue(relay.antigravity_link.install())
        app = self.stack.enter_context(socket.create_server(("127.0.0.1", 0)))
        sent = self.home / "sent.json"
        helper = relay.antigravity_link.folder() / "helper.py"
        code = ("import json, runpy, subprocess, sys\n"
                "def run(argv, **options):\n"
                f"    open({str(sent)!r}, 'a').write(json.dumps(argv[1:]) + chr(10))\n"
                "    return subprocess.CompletedProcess(argv, 1 if argv[-2] == 'gone' else 0)\n"
                f"subprocess.run = run\nrunpy.run_path({str(helper)!r}, run_name='__main__')\n")
        child = subprocess.Popen([sys.executable, "-I", "-B", "-c", code], env=dict(
            os.environ, ANTIGRAVITY_AGENTAPI_EXE="app", ANTIGRAVITY_LS_ADDRESS="localhost:%d" % app.getsockname()[1]))
        self.addCleanup(child.wait, 10)
        self.addCleanup(child.kill)
        for _ in range(100):
            if relay.antigravity_link.beat():
                return child, sent
            time.sleep(0.1)
        self.fail("The helper did not start.")

    def test_open_antigravity_before_the_hook_update_gets_only_a_call(self):
        child, sent = self.antigravity()
        config = json.loads((self.home / ".gemini/config/config.json").read_text(encoding="utf-8"))
        self.assertEqual(config, dict(plugins=dict(mine=dict(enabled=False)), sidecars={"qb-panel": dict(enabled=True)}))
        with patch.object(runners, "run", side_effect=AssertionError):
            self.desktop("antigravity", home=str(self.home))  # The app restarted, so the old PID has gone.
            text = "- Türkçe \"alıntı\"\nikinci satır"
            row = self.post(text, place="panel")
            self.tick()
            argv = json.loads(sent.read_text(encoding="utf-8"))
            self.assertEqual(argv[:-1], ["agentapi", "send-message", "--as-user", "desk"])
            self.assertNotIn(text, argv[-1])
            self.assertEqual(store.delivery(self.ws)["delivered"], 0)
            self.assertIn([store.digest(argv[-1]), 0], store.interactive(self.ws)["sent"])
            hook = relay.orchestration_hook._relay_event
            data = dict(conversationId="desk", interactive=True, lastUserInput=argv[-1], modelName="gemini-4-neon-low")
            send = Mock()
            hook("antigravity", "user-prompt-submit", data, self.ws, send=send)
            self.assertIn(text, send.call_args.args[0])
            self.assertEqual(store.delivery(self.ws)["delivered"], row["id"])
            self.assertEqual(store.chat(self.ws), [row])
            turn = store.interactive(self.ws)
            self.assertTrue(turn["open"])
            self.assertEqual(turn["model"], "gemini-4-neon-low")
            shown = store.delivery(self.ws)
            self.assertEqual((shown["model"], shown["effort"]), ("gemini-4-neon", "low"))
            hook("antigravity", "user-prompt-submit", dict(data, lastUserInput=text), self.ws)
            self.assertEqual([r["place"] for r in store.chat(self.ws)], ["panel", "chat"])

            self.desktop("antigravity", home=str(self.home), session="gone")
            self.post("no such chat", place="panel")
            self.tick()
            self.assertEqual(store.delivery(self.ws)["wait"], "antigravity")
        child.kill()
        child.wait()
        self.watcher.next_send = 0
        with patch.object(runners, "run", return_value=runners.Result(errors=[dict(code="launch_config")])) as launch:
            self.tick()
        self.assertIn("--app_data_dir=antigravity", launch.call_args.args[0].argv)

    def test_the_panel_sets_the_model_of_the_users_own_chat(self):
        _, sent = self.antigravity()
        path = self.ws / "t.jsonl"
        path.write_text(json.dumps(dict(type="PLANNER_RESPONSE", source="MODEL", input_tokens=1000, cache_read_tokens=4000)) + "\n")
        self.desktop("antigravity", home=str(Path.home().resolve()), knock=True, model="gemini-4-neon-high", transcript=str(path))
        self.assertEqual(store.delivery(self.ws)["context"], [5000, runners.AGY_WINDOW])
        self.tick()
        store.tune(self.ws, "effort", "low")
        self.post("go on", place="panel")
        self.tick()
        call = json.loads(sent.read_text(encoding="utf-8"))
        self.assertEqual(call[:-1], ["agentapi", "send-message", "--as-user", "--model=gemini-4-neon-low", "desk"])
        self.assertEqual(store.delivery(self.ws)["want"], {"effort": "low"})  # Until it has arrived.
        self.desk_hook("antigravity", "user-prompt-submit", call[-1], invocationNum=0, modelName="gemini-4-neon-low")
        shown = store.delivery(self.ws)
        self.assertEqual((shown["want"], shown["model"], shown["effort"]), ({}, "gemini-4-neon", "low"))

        self.desktop("codex", model="gpt-6.2-sol", effort="high")
        with patch.object(store, "process_alive", return_value=False), \
                patch.object(relay.live_quota, "codex_request", side_effect=ValueError):  # An older Codex.
            store.tune(self.ws, "effort", "low")
            self.post("next", place="panel")
            with patch.object(runners, "run", return_value=runners.Result(errors=[dict(code="launch_config")])) as launch:
                self.tick()
        self.assertIn('model_reasoning_effort="low"', launch.call_args.args[0].argv)

    def test_codex_takes_the_choice_from_the_panel(self):
        path = self.ws / "t.jsonl"
        row = dict(type="event_msg", payload=dict(type="thread_settings_applied", thread_settings=dict(
            model="gpt-6.2-sol", reasoning_effort="xhigh", service_tier="priority")))
        count = dict(type="event_msg", payload=dict(type="token_count", info=dict(
            last_token_usage=dict(input_tokens=350000), model_context_window=400000)))
        path.write_text(json.dumps(row) + "\n" + json.dumps(count) + "\n", encoding="utf-8")
        self.desktop("codex", model="gpt-6.2-sol", effort="high", transcript=str(path), prompt=4)

        def shown(*keys):
            found = store.delivery(self.ws)
            return [found[key] for key in keys]

        def tick():
            self.tick()
            if self.watcher.asking:
                self.watcher.asking.join(10)
        chosen = dict(threadId="desk", effort="low", serviceTier="default")
        compact = ("thread/compact/start", dict(threadId="desk"))
        with patch.object(store, "process_alive", return_value=True), patch.object(relay.live_quota, "codex_request") as ask:
            tick()
            self.assertEqual(shown("effort", "fast", "context"), ["xhigh", True, [350000, 400000]])
            store.tune(self.ws, "effort", "low")
            store.tune(self.ws, "speed", "normal")
            tick()
            self.assertEqual([call.args[1:] for call in ask.call_args_list], [("thread/settings/update", chosen)])
            self.assertTrue(ask.call_args.kwargs["shared"])
            self.assertEqual(shown("effort", "fast", "want", "tunable"), ["low", False, {}, True])
            store.tune(self.ws, "compact", "now")
            tick()
            tick()
            self.assertEqual([call.args[1:] for call in ask.call_args_list[1:]], [compact])
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(dict(type="compacted", payload={})) + "\n")
            self.assertEqual(shown("context", "refreshing"), [None, False])

            ask.reset_mock()
            ask.side_effect = lambda *args, shared, **more: None if not shared else {}["thread not found"]
            store.tune(self.ws, "compact", "now")  # The app runs, but holds another chat.
            tick()
            self.assertEqual([(call.kwargs["shared"], call.kwargs["first"], call.kwargs["until"]) for call in ask.call_args_list],
                             [(True, None, None), (False, ("thread/resume", {"threadId": "desk"}), "turn/completed")])
            ask.side_effect = KeyError("already has an active writer")
            store.tune(self.ws, "effort", "high")
            tick()
            self.assertEqual(shown("effort", "want", "tunable", "compactable", "freshable"), ["low", {}, False, False, True])
            with self.assertRaises(store.RelayError):
                store.tune(self.ws, "effort", "high")

    def test_codex_shortens_a_chat_only_once_and_the_watcher_goes_on(self):
        self.desktop("codex", model="gpt-6.2-sol", effort="high", prompt=4)
        go, asked = threading.Event(), []

        def request(home, method, params, *, shared, **more):
            asked.append((method, shared))
            if shared:
                raise KeyError("no such chat")
            go.wait(10)
            raise relay.live_quota.Unanswered("gone")
        self.tick()
        with patch.object(store, "process_alive", return_value=False), \
                patch.object(relay.live_quota, "codex_request", side_effect=request), patch.object(subprocess, "Popen") as launch:
            store.tune(self.ws, "compact", "now")
            self.tick()
            self.post("wait for it")
            self.tick()  # The message waits until Codex is done, everything else goes on.
            self.assertTrue(store.delivery(self.ws)["refreshing"])
            relay.Watcher(self.ws, "en").tune_codex()  # Another watcher after a crash.
            launch.assert_not_called()
            go.set()
            self.watcher.asking.join(10)
            self.assertEqual(asked, [("thread/compact/start", True), ("thread/compact/start", False)])
            self.assertFalse(store.delivery(self.ws)["refreshing"])

    def test_codex_goes_on_in_a_new_chat_with_the_handover(self):
        old, new = self.ws / "old.jsonl", self.ws / "new.jsonl"
        old.write_text(json.dumps(dict(type="turn_context", payload=dict(
            model="gpt-6.2-sol", effort="high", approval_policy="on-request", approvals_reviewer="user",
            sandbox_policy=dict(type="workspace-write")))) + "\n", encoding="utf-8")
        new.touch()
        self.desktop("codex", model="gpt-6.2-sol", effort="high", transcript=str(old), prompt=4, sandbox="workspace-write")
        self.tick()
        self.post("Use port 4417.", place="chat")
        self.post("Not read yet.", place="panel")
        store.save_note(self.ws, "STATUS: open\nThe login page is next.")
        with patch.object(store, "process_alive", return_value=True), patch.object(relay, "at_work", return_value=True), \
                patch.object(relay.live_quota, "codex_request", return_value=dict(id="next", path=str(new))) as ask:
            store.tune(self.ws, "effort", "low")
            store.tune(self.ws, "fresh", "now")
            self.watcher.tune_codex()
            self.watcher.asking.join(10)
            self.assertEqual([call.args[1] for call in ask.call_args_list], ["thread/settings/update"])
            self.assertEqual(store.delivery(self.ws)["want"], {"fresh": "now"})  # A unit still runs.
            relay.at_work.return_value = False
            path = store._path(self.ws, "interactive.json")
            store.write_file(path, dict(store.interactive(self.ws), wait="uncertain"))
            self.watcher.tune_codex()  # Codex may still open the last panel message in the old chat.
            self.assertEqual(ask.call_count, 1)
            store.write_file(path, dict(store.interactive(self.ws), wait=None))

            def wrote(*args, **kwargs):  # The user goes on in the old window in the meantime.
                store.write_file(path, dict(store.interactive(self.ws), prompt=5))
                return dict(id="lost", path=str(new))
            ask.side_effect = wrote
            self.watcher.tune_codex()
            self.watcher.asking.join(10)
            self.assertEqual((store.interactive(self.ws)["session"], store.delivery(self.ws)["want"]), ("desk", {"fresh": "now"}))
            ask.side_effect = None
            self.watcher.tune_codex()
            self.watcher.asking.join(10)
        turn, call = store.interactive(self.ws), ask.call_args
        self.assertEqual((turn["session"], turn["transcript"], turn["model"], turn["effort"]), ("next", str(new), "gpt-6.2-sol", "low"))
        self.assertEqual(call.kwargs["first"], ("thread/start", dict(
            cwd=str(self.ws), model="gpt-6.2-sol", sandbox="workspace-write", approvalPolicy="on-request", approvalsReviewer="user",
            config={"model_reasoning_effort": "low"})))
        item, = call.args[2]["items"]
        text = item["content"][0]["text"]
        for part in ("qb-sol", "Use port 4417.", "The login page is next.", str(old)):
            self.assertIn(part, text)
        self.assertNotIn("Not read yet.", text)
        self.assertEqual(store.chat(self.ws)[-1]["text"], "Context refreshed. The chat goes on in a new conversation.")
        self.assertEqual(store.delivery(self.ws)["want"], {})

    def test_codex_gets_no_new_chat_when_its_permissions_are_unknown(self):
        self.desktop("codex", model="gpt-6.2-sol", effort="high", prompt=4, sandbox="workspace-write")
        self.tick()
        with patch.object(store, "process_alive", return_value=True), patch.object(relay.live_quota, "codex_request") as ask:
            store.tune(self.ws, "fresh", "now")
            self.tick()
            self.watcher.asking.join(10)
            ask.assert_not_called()
        self.assertIn("could not be refreshed", store.chat(self.ws)[-1]["text"])
        self.assertEqual(store.interactive(self.ws)["session"], "desk")

    def test_a_small_model_reads_the_rest_in_the_background(self):
        self.desktop("codex", model="gpt-6.2-sol", prompt=1)
        self.post("Never use red.", place="chat")
        for number in range(40):
            self.post(f"Step {number}: " + "look at every part of this page again " * 12, place="chat")
        self.tick()
        answer = runners.Result(exit_code=0, completed=True, message='{"decisions":[{"id":1,"quote":"Never use red."}],"ended":[]}')
        turn = dict(store.interactive(self.ws), open=False)
        with patch.object(runners, "run", return_value=answer) as ask, \
                patch.object(runners, "command", wraps=runners.command) as command:
            self.watcher.learn(turn)
            self.assertFalse(ask.called)  # This chat has never been refreshed, so it still knows everything.
            turn["past"] = dict(through=5, told=[])
            with patch.object(self.watcher, "candidate", return_value={"pct": 95}):
                self.watcher.learn(turn)
            self.assertFalse(ask.called)
            self.watcher.learn(turn)
            self.watcher.learning.join(10)
        spec = ask.call_args.args[0]
        self.assertEqual(command.call_args.args[:3], ("codex", "gpt-6-luna", "low"))
        self.assertEqual((spec.env["CODEX_HOME"], spec.env["QUEBEE_RELAY_TURN"]), (turn["home"], "learn"))
        self.assertIn("Never use red.", spec.stdin.decode())
        text = relay.handover(self.ws, turn)
        data = json.loads(text.split("Project data (JSON)\n", 1)[1])
        self.assertEqual([item["text"] for item in data["older_decisions"]], ["Never use red."])
        self.assertIn("recall", text)

    def test_the_handover_stays_small(self):
        for number in range(120):
            self.post(f"Message {number} " + "ş" * 900, place="chat")
        store.save_note(self.ws, "n" * 6000)
        with patch.object(relay, "project_data", return_value=dict(units=[dict(id=str(n), brief="b" * 5000) for n in range(90)])), \
                patch.object(relay, "git_status", return_value="g" * 8000):
            text = relay.handover(self.ws, dict(model="claude-opus-5-6", transcript="old", delivered=0))
        self.assertLess(len(text.encode()), 36 * 1024)
        self.assertIn("Message 119", text)
        self.assertGreater(json.loads(text.split("Project data (JSON)\n", 1)[1])["older_user_messages"], 100)
        self.assertIn("qb-opus", text)
        note = json.loads(text.split("Project data (JSON)\n", 1)[1])["note"]  # It can name a manager of an earlier day.
        self.assertEqual(note["text"], "n" * 6000)
        self.assertRegex(note["saved"], r"^\d{4}-\d\d-\d\dT.*Z$")
        self.assertIn("This chat manages the project now", text)

    def test_the_same_choice_counts_again_after_another_one(self):
        self.desktop("codex", model="gpt-6.2-sol", effort="high", prompt=4)
        self.tick()
        with patch.object(store, "process_alive", return_value=False), \
                patch.object(relay.live_quota, "codex_request", side_effect=KeyError) as ask:
            for refuse, level in ((True, "low"), (False, "high"), (False, "low")):
                ask.side_effect = KeyError if refuse else None
                store.tune(self.ws, "effort", level)
                self.watcher.data["back"] = True  # Just back from another manager.
                self.tick()
                self.watcher.asking.join(10)
            self.assertEqual(store.delivery(self.ws)["effort"], "low")
            self.assertEqual(store.delivery(self.ws)["want"], {})

    def test_antigravity_gets_a_call_and_its_hook_brings_the_message(self):
        _, sent = self.antigravity()
        self.desktop("antigravity", home=str(Path.home().resolve()), knock=True)
        row = self.post("my secret plan", place="panel")
        self.tick()
        self.tick()  # The hook has not come yet, so nothing is sent twice.
        call = json.loads(sent.read_text(encoding="utf-8"))
        self.assertNotIn("secret", " ".join(call))
        self.assertEqual(store.delivery(self.ws)["delivered"], 0)
        with patch.object(relay.orchestration_hook, "_agy_woken", return_value=False):
            self.assertEqual(self.desk_hook("antigravity", "user-prompt-submit", "typed first", invocationNum=0), (None, []))
            answer, texts = self.desk_hook("antigravity", "user-prompt-submit", call[-1], invocationNum=0)
        self.assertIsNone(answer)
        self.assertEqual([text.count("my secret plan") for text in texts], [1])
        self.assertEqual(store.delivery(self.ws)["delivered"], row["id"])
        self.assertEqual([r["text"] for r in store.chat(self.ws)], ["my secret plan", "typed first"])

        self.desk_hook("antigravity", "stop")
        self.post("again", place="panel")
        self.watcher.next_send = 0
        self.tick()
        turn = store.interactive(self.ws)
        self.assertTrue(turn["knocked"])
        for _ in range(4):  # No hook answers. A call holds no message, so it is repeated twice.
            store.write_file(store._path(self.ws, "interactive.json"), dict(turn, knocked=relay.after(-1)))
            self.watcher.next_send = 0
            self.tick()
            turn = store.interactive(self.ws)
        self.assertEqual(store.delivery(self.ws)["wait"], "antigravity")
        self.assertEqual(len(sent.read_text(encoding="utf-8").splitlines()), 4)
        self.assertEqual(len(self.desk_hook("antigravity", "user-prompt-submit", "later step", invocationNum=1)[1]), 1)
        call = json.loads(sent.read_text(encoding="utf-8").splitlines()[-1])[-1]
        with patch.object(relay.orchestration_hook, "_agy_woken", return_value=False):  # The call comes after all.
            warning, texts = self.desk_hook("antigravity", "user-prompt-submit", call, invocationNum=0)
        self.assertEqual((texts, warning), ([], relay.orchestration_hook.ALREADY))
        self.assertEqual([r["text"] for r in store.chat(self.ws)], ["my secret plan", "typed first", "again"])

    def test_codex_message_without_an_answer_is_not_sent_twice(self):
        path = self.home / "rollout.jsonl"
        path.write_text('{"type":"response_item","payload":{"role":"user","content":'
                        '[{"type":"input_text","text":"Create task x"}]}}\n')
        self.desktop("codex", pid=os.getpid(), transcript=str(path), offset=0)
        row = self.post("Create task x", place="panel")
        with patch.object(relay.live_quota, "codex_request", side_effect=relay.live_quota.Unanswered("gone")) as queue:
            for _ in range(3):
                self.watcher.next_send = 0
                self.tick()
        queue.assert_called_once()
        self.desk_hook("codex", "stop")  # The same words from a previous turn do not confirm this request.
        self.assertEqual(store.delivery(self.ws)["delivered"], 0)
        self.assertEqual(store.delivery(self.ws)["wait"], "uncertain")
        self.assertEqual(self.desk_hook("codex", "user-prompt-submit", "Create task x"), (None, []))
        self.assertEqual(store.delivery(self.ws)["delivered"], row["id"])

    def test_codex_read_a_message_although_its_prompt_hook_never_ran(self):
        self.missed_submit(first="one", second="two")

    def test_codex_tool_does_not_repeat_a_transcript_confirmed_message(self):
        self.missed_submit()

    def missed_submit(self, first=None, second=None):
        path = self.home / "rollout.jsonl"
        path.touch()
        self.desktop("codex", pid=os.getpid(), transcript=str(path), offset=0)
        with patch.object(relay.orchestration_hook, "_relay_client_command", return_value=os.getpid()):
            self.desk_hook("codex", "user-prompt-submit", "previous", turn_id=first)
        self.desk_hook("codex", "stop", turn_id=first)
        row = self.post("Move the last row up", place="panel")
        with patch.object(relay.live_quota, "codex_request"):
            self.tick()

        def said(role, kind, text):
            with path.open("a", encoding="utf-8") as stream:
                print(json.dumps(dict(type="response_item", payload=dict(
                    role=role, content=[dict(type=kind, text=text)]))), file=stream)

        said("user", "input_text", row["text"])
        if not second:
            self.assertEqual(self.desk_hook("codex", "pre-tool-use")[1], [])
        said("assistant", "output_text", "Moved up.")
        for _ in range(2):
            self.desk_hook("codex", "stop", turn_id=second, last_assistant_message="Moved up.")
        self.assertEqual([r["text"] for r in store.chat(self.ws, after=row["id"])], ["Moved up."])
        self.assertEqual(store.delivery(self.ws)["delivered"], row["id"])
        self.assertEqual(store.state(self.ws)["read"], row["id"])
        self.post("Then show it", place="panel")
        _, texts = self.desk_hook("codex", "user-prompt-submit", "typed")
        self.assertEqual(len(texts), 1)
        self.assertIn("Then show it", texts[0])
        self.assertNotIn(row["text"], texts[0])

    def test_panel_waits_for_the_old_watcher_before_publishing(self):
        import web_panel

        reader = web_panel.Reader.__new__(web_panel.Reader)
        reader.workspace, reader.relay = self.ws, store
        store.save_state(self.ws, phase="watching", pid=os.getpid(), beat=store.utc_now())
        prior = self.post("prior", place="panel")
        self.desktop("codex", sent=[[store.digest("prior"), prior["id"]]], queued=True, queue_sent=True)

        def finish(_):
            self.assertEqual(self.desk_hook("codex", "user-prompt-submit", "prior")[1], [])
            self.desk_hook("codex", "stop")
            old.close()  # Another post arrives before the new watcher takes the lock.
            self.assertIn("waiting", reader.relay_message("say", "Next"))
            self.assertEqual(store.inbox(self.ws, {}), [])

        with ExitStack() as old, ExitStack() as new, patch.object(relay, "start_watch") as start:
            old.enter_context(relay.file_mutex(store.folder(self.ws) / store.WATCH_LOCK))
            self.assertIn("waiting", reader.relay_message("say", "Private release plan"))
            start.assert_called_once_with(self.ws)
            with patch.object(relay, "time") as clock:
                clock.sleep.side_effect = finish
                self.assertTrue(relay.take_watch(self.ws, new))
            self.assertEqual([row["text"] for row in store.inbox(self.ws, {})], ["Private release plan", "Next"])

    def test_a_reused_watcher_pid_does_not_own_the_project_lock(self):
        child = subprocess.Popen([sys.executable, "-I", "-B", "-c", "import time; time.sleep(30)"])
        self.addCleanup(child.wait, 5)
        self.addCleanup(child.kill)
        with relay.file_mutex(store.folder(self.ws) / store.WATCH_LOCK):
            store.save_state(self.ws, phase="watching", pid=child.pid, beat=store.utc_now())
            store.write_file(store._path(self.ws, "watch.json"), dict(pid=os.getpid(), version="4.8.1"))
            self.assertFalse(relay.replace_older(self.ws))
            self.assertIsNone(child.poll())

    def test_a_new_version_replaces_a_waiting_watcher(self):
        code = ("import os, sys, time\nsys.path.insert(0, sys.argv[1])\nimport relay_state as s\n"
                "from state_lock import file_mutex\nwith file_mutex(s.folder(sys.argv[2]) / s.WATCH_LOCK, timeout_sec=5):\n"
                "    s.save_state(sys.argv[2], pid=os.getpid(), beat=s.utc_now())\n    print(1, flush=True)\n    time.sleep(60)")
        with subprocess.Popen([sys.executable, "-B", "-c", code, str(Path(relay.__file__).parent), str(self.ws)],
                              stdout=subprocess.PIPE) as old:
            self.addCleanup(old.kill)
            old.stdout.readline()
            for data, free in (({}, True), ({"jobs": {}, "pending": []}, True), ({"jobs": {"a": 1}}, False), ({"inherited": ["a"]}, False),
                               ({"pending": [1]}, False), ({"switch": "asked"}, False), ({"asking": True}, False), ([], False)):
                store.write_file(store._path(self.ws, "turn.json"), data)
                for phase, question, rests in (("stopped", None, True), ("running", 7, True), ("running", None, False), ("waiting", 7, False)):
                    store.save_state(self.ws, phase=phase, question=question, beat=store.utc_now())
                    with patch.object(relay, "owns_watch", return_value=True), patch.object(relay.os, "kill") as kill:
                        self.assertIs(relay.replace_older(self.ws), True if free and rests else None)
                        self.assertEqual(kill.called, free and rests)
            store.save_state(self.ws, question=None)
            for changes in (dict(phase="running"), dict(phase="watching", beat=relay.after(-90))):
                store.save_state(self.ws, **changes)
                self.assertFalse(relay.replace_older(self.ws))  # It works, or its PID may belong to another program.
            store.save_state(self.ws, beat=store.utc_now())
            with relay.ExitStack() as stack:
                self.assertTrue(relay.take_watch(self.ws, stack))
                store.save_state(self.ws, pid=os.getpid(), beat=store.utc_now())
                self.assertFalse(relay.replace_older(self.ws))  # The same version stays.
                with patch.object(store, "built", return_value=store.built() + 1), \
                        patch.object(relay, "owns_watch", return_value=True), patch.object(relay.os, "kill") as kill:
                    self.assertTrue(relay.replace_older(self.ws))  # Unless its files are newer, as in a trial.
                    kill.assert_called_once()
            old.wait(10)

    def test_antigravity_helper_stays_off_and_a_message_can_be_taken_back(self):
        link = relay.antigravity_link
        self.assertFalse(link.install())
        (self.home / ".gemini/antigravity").mkdir(parents=True)
        self.assertTrue(link.install())
        config = self.home / ".gemini/config/config.json"
        config.write_text('{"sidecars": {"qb-panel": {"enabled": false}}}', encoding="utf-8")
        link.install()
        self.assertFalse(json.loads(config.read_text(encoding="utf-8"))["sidecars"]["qb-panel"]["enabled"])
        self.assertIsNone(link.beat())
        self.assertIs(link.send("desk", "text", wait=0.2), False)
        self.assertEqual(os.listdir(link.folder() / "mail"), [])

    def test_antigravity_in_a_terminal_wakes_up_when_its_task_ends(self):
        path = relay.antigravity_link.listener(self.ws, write=True)
        task = subprocess.Popen([sys.executable, "-I", "-B", str(path)], stdout=subprocess.PIPE, text=True)
        self.addCleanup(task.communicate)
        self.addCleanup(task.kill)
        with self.assertRaises(subprocess.TimeoutExpired):
            task.wait(1)
        self.desktop("antigravity", desktop=False, listening=True, pid=os.getpid())
        self.post("from phone", place="panel")
        with patch("relay.runners.run") as launch:
            self.tick()
            self.assertIn("Quebee", task.communicate(timeout=10)[0])
            self.assertNotEqual(store.delivery(self.ws)["wait"], "antigravity")
            self.watcher.next_send = 0
            self.tick()  # The chat did not wake up.
        launch.assert_not_called()
        self.assertEqual(store.delivery(self.ws)["wait"], "antigravity")

    def test_antigravity_checks_for_new_mail_before_the_next_directory_scan(self):
        link = relay.antigravity_link
        script = self.home / "helper.py"
        script.touch()
        box = self.home / "mail"
        box.mkdir()
        letter = box / "test.json"

        def arrival(delay):
            self.assertGreater(delay, 0)
            self.assertLess(delay, .3)
            letter.touch()
            os.utime(box, (1, 1))

        with patch.object(link, "__file__", str(script)), patch.dict(os.environ, ANTIGRAVITY_LS_ADDRESS="localhost:1"), \
                patch.object(socket, "create_connection"), patch.object(time, "sleep", side_effect=arrival) as sleep, \
                patch.object(link, "_deliver", side_effect=KeyboardInterrupt) as deliver:
            self.assertRaises(KeyboardInterrupt, link.serve)
        sleep.assert_called_once()
        deliver.assert_called_once_with(letter)

    def test_closed_clients_same_account_permissions_and_stdin(self):
        run = runners.run
        seen = []

        def fake(spec, **kwargs):
            seen.append((spec.argv, spec.env))
            script = ('import json, sys; assert b"private phone" in sys.stdin.buffer.read(); '
                      'print(json.dumps({"type":"result","subtype":"success","result":"reply","session_id":"desk"}))')
            if spec.client == "codex":
                script = ('import json, sys; assert b"private phone" in sys.stdin.buffer.read(); '
                          'print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":"reply"}})); '
                          'print(json.dumps({"type":"turn.completed"}))')
            spec.argv = [sys.executable, "-I", "-B", "-c", script]
            return run(spec, **kwargs)
        with patch.object(runners, "run", side_effect=fake), patch.dict(os.environ, ANTHROPIC_API_KEY="private"):
            for client, variable, flags in (
                ("claude", "CLAUDE_CONFIG_DIR", ["--resume", "--permission-mode", "plan"]),
                ("codex", "CODEX_HOME", ["resume", 'sandbox_mode="read-only"', 'approval_policy="never"']),
                ("antigravity", "HOME", ["--app_data_dir=antigravity", "--conversation", "--no-server", "--mode", "plan"]),
            ):
                self.desktop(client, model="model-1", effort="low")
                row = self.post("private phone", place="panel")
                self.assertEqual(self.tick()["phase"], "watching")
                argv, env = seen[-1]
                for flag in (*flags, "desk", "model-1"):
                    self.assertIn(flag, argv)
                self.assertNotIn("--ignore-user-config", argv)
                self.assertNotIn("private phone", str(argv))
                self.assertNotIn("ANTHROPIC_API_KEY", env)
                self.assertEqual(env[variable], str(self.home / "my account"))
                self.assertEqual(store.state(self.ws)["read"], row["id"])
                self.tick()
        self.assertEqual(len(seen), 3)
        self.assertEqual([r["text"] for r in store.chat(self.ws) if r["from"] == "manager"], ["reply"] * 3)

    def test_closed_claim_recovers_before_stdin_and_never_starts_over_a_live_child(self):
        self.desktop(background="old", dispatch=1, child=os.getpid())
        self.post("retry", place="panel")
        with patch.object(runners, "run") as launch:
            self.tick()
            launch.assert_not_called()
            self.desktop(background="old", dispatch=1)
            launch.return_value = runners.Result(errors=[{"code": "launch_config"}])
            self.tick()
            launch.assert_called_once()
            self.assertIn(b"retry", launch.call_args.args[0].stdin)
            self.assertFalse(store.delivery(self.ws)["background"])
            self.assertEqual(store.delivery(self.ws)["delivered"], 0)

    def test_closed_codex_refuses_second_writer_and_queues_once(self):
        self.desktop("codex")
        self.post("hello", place="panel")

        def busy(spec, on_start, **kwargs):
            self.assertTrue(on_start(12345))
            return runners.Result(errors=[dict(code=-32600)])
        with patch.object(runners, "run", side_effect=busy) as launch, \
                patch.object(relay.live_quota, "codex_request") as queue:
            self.tick()
            self.tick()
        launch.assert_called_once()
        queue.assert_called_once()
        self.assertEqual(store.delivery(self.ws)["wait"], "queue")

    def test_background_request_reaches_a_separate_hook_and_chat_continues(self):
        # Real hook subprocess, fake host. Nothing starts a CLI or sends a real notice.
        program = """
import json, sys, types
sys.path.insert(0, sys.argv[1])
sys.modules["notify"] = types.SimpleNamespace(send=lambda *args, **kwargs: None)
import orchestration_hook as hook
hook.PERMISSION_WAIT = 8
sys.exit(hook.main(["--client", sys.argv[2], "--event", "permission-request"]))
"""
        def fake(spec, on_start, should_stop, waiting, **kwargs):
            self.assertTrue(on_start(os.getpid()))
            payload = dict(session_id=spec.session, cwd=str(self.ws), permission_mode="default",
                           hook_event_name="PermissionRequest", tool_name="Bash", tool_input={"command": "echo okay"})
            with patch.dict(os.environ, spec.env):
                relay.orchestration_hook._relay_event(spec.client, "user-prompt-submit", payload, self.ws)
            with subprocess.Popen([sys.executable, "-I", "-B", "-c", program, str(SCRIPTS), spec.client],
                                  env=spec.env, cwd=self.ws, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
                proc.stdin.write(json.dumps(payload).encode())
                proc.stdin.close()
                deadline = time.monotonic() + 6
                while not store.state(self.ws)["approval"] and proc.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertFalse(should_stop())
                self.assertTrue(waiting())
                card = store.snapshot(self.ws)["approval"]
                store.panel_permission(self.ws, card["id"], "Allow", card["approve"]["request"])
                self.assertEqual(proc.wait(4), 0)
                answer = json.loads(proc.stdout.read())["hookSpecificOutput"]["decision"]
                self.assertEqual(answer, {"behavior": "allow"})
            return runners.Result(completed=True, exit_code=0, session=spec.session, message="continued")
        with patch.object(runners, "run", side_effect=fake) as launch:
            for client in ("claude", "codex"):
                self.desktop(client, permission="default", ended=True)
                row = self.post("go", place="panel")
                self.assertEqual(self.tick()["read"], row["id"])
                self.assertEqual(store.chat(self.ws)[-1]["text"], "continued")
                self.assertIsNone(self.tick()["approval"])
            self.assertEqual(launch.call_count, 2)

    def test_watcher_preserves_open_chat_permission_and_clears_it_on_handover(self):
        self.desktop(open=True, panel=True, pid=os.getpid(), permission="default")
        self.tick()
        payload = dict(session_id="desk", cwd=str(self.ws), permission_mode="default",
                       hook_event_name="PermissionRequest", tool_name="Bash", tool_input={"command": "echo okay"})
        def change(*args, question):
            self.assertEqual(self.tick()["approval"], question)
            store.save_state(self.ws, phase="running")
            self.assertIsNone(store.state(self.ws)["approval"])
        self.notify.side_effect = change
        with patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(self.home / "my account")), \
                patch.object(relay.orchestration_hook, "PERMISSION_WAIT", 2):
            self.assertFalse(relay.orchestration_hook._permission_request("claude", payload, self.ws, self.ws, None))
        self.notify.assert_called_once()

    def test_background_permission_denial_unsupported_version_and_desk_overlap(self):
        def fake(spec, on_start, should_stop, **kwargs):
            self.assertTrue(on_start(12345))
            if spec.client == "agy":
                return runners.Result(stderr="flags provided but not defined: --app_data_dir")
            if b"overlap" in spec.stdin:
                with patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(self.home / "my account")):
                    owner, _ = relay.orchestration_hook._relay_event("claude", "user-prompt-submit",
                                                       dict(session_id="desk", prompt="also here"), self.ws)
                    self.assertIsNone(owner)
                self.assertTrue(should_stop())
            return runners.Result(denied=True)
        with patch.object(runners, "run", side_effect=fake):
            self.desktop()
            self.post("needs approval", place="panel")
            self.tick()
            self.assertIn("permission", store.chat(self.ws)[-1]["text"])
            self.desktop("antigravity")
            self.post("unsupported", place="panel")
            self.tick()
            self.assertEqual(store.delivery(self.ws)["wait"], "version")
            self.desktop()
            self.post("overlap", place="panel")
            self.tick()
            self.assertIn("still working", store.chat(self.ws)[-2]["text"])
            self.assertEqual(store.chat(self.ws)[-1]["text"], "also here")

    def desk_hook(self, client, event, text=None, **fields):
        """What the hook answers, and the messages it hands to the chat."""
        sent, home = [], str(self.home / "my account")
        name = "lastUserInput" if client == "antigravity" else "prompt"
        with patch.dict(os.environ, CODEX_HOME=home, CLAUDE_CONFIG_DIR=home):
            answer, warning = relay.orchestration_hook._relay_event(
                client, event, {"session_id": "desk", "conversationId": "desk", "interactive": True, name: text, **fields},
                self.ws, send=lambda text, warning: sent.append(text))
        return answer or warning, sent

    def test_messages_that_overtake_each_other_arrive_once(self):
        already = relay.orchestration_hook.ALREADY
        self.desktop("codex", pid=os.getpid())
        first = self.post("first", place="panel")["text"]
        with patch.object(relay.live_quota, "codex_request") as queue, \
                patch.object(relay.orchestration_hook, "_relay_client_command", return_value=os.getpid()):
            self.tick()
            _, sent = self.desk_hook("codex", "user-prompt-submit", "typed at the desk")
            self.assertIn(first, sent[0])
            self.desk_hook("codex", "stop")
            second = self.post("second", place="panel")
            self.watcher.next_send = 0
            self.tick()
        self.assertEqual([call.args[2]["input"][0]["text"] for call in queue.call_args_list], ["first", "second"])
        self.assertEqual(self.wake.call_args.args, (os.getpid(), "desk"))
        rows = len(store.chat(self.ws))
        self.assertEqual(self.desk_hook("codex", "user-prompt-submit", first), (already, []))
        self.assertEqual(store.delivery(self.ws)["wait"], "queue")
        self.assertEqual(self.desk_hook("codex", "user-prompt-submit", "second"), (None, []))
        self.assertEqual(store.delivery(self.ws)["delivered"], second["id"])
        self.assertEqual(len(store.chat(self.ws)), rows)

        self.desktop("antigravity", home=str(Path.home().resolve()), delivered=second["id"])
        self.post("from the phone", place="panel")

        calls = []

        def send(session, text, wait=15):  # The user writes in the app while the helper is sending.
            calls.append(text)
            self.assertEqual(self.desk_hook("antigravity", "user-prompt-submit", "typed", invocationNum=0), (None, []))
            return True
        with patch.multiple(relay.antigravity_link, install=Mock(), send=send), \
                patch.object(relay.Watcher, "antigravity_open", return_value=True):
            self.tick()
        _, texts = self.desk_hook("antigravity", "user-prompt-submit", calls[0], invocationNum=0)
        self.assertIn("from the phone", texts[0])
        self.assertEqual([r["text"] for r in store.chat(self.ws)][-2:], ["from the phone", "typed"])

    def test_only_the_mac_app_of_codex_gets_the_wake_link(self):
        self.stack.close()
        app = "/Applications/My GPT.app/Contents/Resources/codex -c a=1 app-server --x"
        for platform, pid, args, woken in (("darwin", 7, app, True), ("darwin", 7, "/opt/homebrew/bin/codex", False),
                                           ("darwin", 7, "/x/.vscode/extensions/openai/bin/codex app-server", False),
                                           ("darwin", None, app, False), ("win32", 7, app, False), ("linux", 7, app, False)):
            with self.subTest(platform=platform, args=args), patch.object(relay.sys, "platform", platform), \
                    patch.object(relay.subprocess, "run", return_value=Mock(stdout=args + "\n")) as run:
                relay.wake_codex(pid, "id")
                self.assertEqual([c.args[0] for c in run.call_args_list if c.args[0][0] == "open"],
                                 [["open", "-g", "-a", "/Applications/My GPT.app", "codex://threads/wake/id"]] * woken)
        with patch.object(relay.sys, "platform", "darwin"), patch.object(relay.subprocess, "run", side_effect=OSError):
            relay.wake_codex(7, "id")

    def test_late_and_failed_receipts_never_touch_newer_messages(self):
        self.desktop("codex", pid=os.getpid())
        self.post("continue", place="panel")

        def refuse(home, method, params, **kwargs):  # The user writes while the app refuses the queue request.
            self.assertEqual(params["input"][0]["text"], "continue")
            self.desk_hook("codex", "user-prompt-submit", "typed")
            self.desk_hook("codex", "stop")
            raise ValueError("refused")

        with patch.object(relay.live_quota, "codex_request", side_effect=refuse) as queue, \
                patch.object(relay.orchestration_hook, "_relay_client_command", return_value=os.getpid()):
            self.tick()
            queue.assert_called_once()
            self.assertIsNone(self.desk_hook("codex", "user-prompt-submit", "continue")[0])
        turn = dict(delivered=3)
        store.delivered(turn, 1)
        self.assertEqual(turn["delivered"], 3)

    def test_failed_background_turn_does_not_hold_later_messages(self):
        def fake(spec, on_start, **kwargs):
            self.assertTrue(on_start(12345))
            with patch.dict(os.environ, QUEBEE_RELAY_TURN=spec.env["QUEBEE_RELAY_TURN"]):
                self.desk_hook("claude", "user-prompt-submit", spec.stdin.decode())
            return runners.Result(exit_code=1, stderr="HTTP 503")
        self.desktop()
        with patch.object(runners, "run", side_effect=fake) as launch:
            for text in ("first", "second"):
                row = self.post(text, place="panel")
                self.watcher.next_send = 0
                self.tick()
                self.assertEqual(store.delivery(self.ws)["delivered"], row["id"])
                self.assertIn("stopped before it finished", store.chat(self.ws)[-1]["text"])
        self.assertEqual(launch.call_count, 2)
        self.assertNotIn(b"first", launch.call_args.args[0].stdin)

    def test_write_protection_needs_no_lock_and_covers_an_overtaken_turn(self):
        write = dict(tool_name="Write", tool_input=dict(file_path=str(self.ws / "a.py"), content="x"))
        self.desktop(background="token", overlap=True)
        with patch.dict(os.environ, QUEBEE_RELAY_TURN="token"):
            self.assertEqual(self.desk_hook("claude", "pre-tool-use", **write)[0], relay.orchestration_hook.STOPPED)
            self.assertIsNone(self.desk_hook("claude", "pre-tool-use", tool_name="Read", tool_input=dict(file_path="a.py"))[0])
        self.assertIsNone(self.desk_hook("claude", "pre-tool-use", **write)[0])
        turns = [dict(store.interactive(self.ws), overlap=late) for late in (False, True)]
        with patch.dict(os.environ, QUEBEE_RELAY_TURN="token"), patch.object(store, "interactive", side_effect=turns):
            self.assertEqual(self.desk_hook("claude", "pre-tool-use", **write)[0], relay.orchestration_hook.STOPPED)
        store.save_state(self.ws, phase="running", manager=relay.manager(self.pools[0]))
        with patch.object(store, "_locked", side_effect=store.RelayError(store.BROKEN)):
            self.assertIn("manag", self.desk_hook("claude", "pre-tool-use", **write)[0])

    def test_delivered_message_reaches_the_next_manager_after_quota(self):
        self.desktop()
        row = self.post("finish my request", place="panel")

        def quota(spec, on_start, **kwargs):
            self.assertTrue(on_start(12345))
            return runners.Result(errors=[{"code": "quota_exceeded"}])
        with patch.object(runners, "run", side_effect=quota):
            self.tick()
        self.assertEqual(store.delivery(self.ws)["delivered"], row["id"])
        self.assertLess(store.state(self.ws)["read"], row["id"])
        self.steps(DONE)
        self.assertEqual(self.tick()["phase"], "running")
        self.assertEqual(self.tick()["phase"], "finished")
        self.assertEqual([r["text"] for r in self.prompt_data()["messages"]], ["finish my request"])

    def test_closed_turn_waiting_for_workers_is_never_a_hang(self):
        manager_lock.claim_lock(self.ws, who="original", now=relay.after(-7200))
        self.interactive(age=7200, open=False)
        unit.append_event(self.ws / unit.LOG, "job", "started", owned=["target"])
        store.save_note(self.ws, "STATUS: open")
        self.assertEqual(self.tick()["phase"], "watching")
        self.assertEqual(manager_lock.get_status(self.ws)["lock"]["holder"], "original")

    def test_unanswered_tool_calls_are_not_model_silence(self):
        path = self.home / "session.jsonl"
        manager_lock.claim_lock(self.ws, who="user chat", now=relay.after(-2100))
        stamp = time.time() - 1900
        for client, call, result in (
                ("claude", dict(type="assistant", message=dict(content=[dict(type="tool_use", name="Agent", id="a")])),
                 dict(type="user", message=dict(content=[dict(type="tool_result", tool_use_id="a")]))),
                ("codex", dict(type="response_item", payload=dict(type="function_call", name="wait_agent", call_id="a")),
                 dict(type="response_item", payload=dict(type="function_call_output", call_id="a"))),
                ("codex", dict(type="response_item", payload=dict(type="custom_tool_call", name="apply_patch", call_id="a")),
                 dict(type="response_item", payload=dict(type="custom_tool_call_output", call_id="a")))):
            self.interactive(age=2100, client=client, transcript=str(path))
            for rows, hung in (([call], False), ([call, result], True)):
                with self.subTest(client=client, rows=rows):
                    path.write_text("".join(json.dumps(dict(row, timestamp=relay.after(-1900))) + "\n"
                                            for row in rows), encoding="utf-8")
                    os.utime(path, (stamp, stamp))
                    self.assertEqual(relay.hung(self.ws, relay.interactive(self.ws)), hung)

    def test_open_turn_needs_a_whole_ttl_without_activity(self):
        transcript = self.home / "session.jsonl"
        transcript.touch()
        _, claim = manager_lock.claim_lock(self.ws, who="original", ttl_minutes=2, now=relay.after(-180))
        for changes in (dict(at=relay.after(-90)), dict(last_event_at=relay.after(-90)),
                        dict(age=90, at=relay.after(-180)), dict(transcript=str(transcript))):
            self.interactive(**{"age": 180, **changes})
            self.watcher.next_check = 0
            self.assertEqual(self.tick()["phase"], "watching", changes)
        stamp = time.time() - 180
        os.utime(transcript, (stamp, stamp))
        manager_lock.heartbeat_lock(self.ws, token=claim["token"], now=relay.after(-90))
        self.watcher.next_check = 0
        self.assertEqual(self.tick()["phase"], "watching")
        manager_lock.claim_lock(self.ws, who="stale", force=True, ttl_minutes=2, now=relay.after(-180))
        self.watcher.next_check = 0
        self.assertEqual(self.tick()["handovers"][-1]["why"], "hang")

    def test_user_stop_suppresses_quota_and_hang_even_with_open_work(self):
        self.interactive(age=1900, open=False, stopped=True, failure="quota")
        manager_lock.claim_lock(self.ws, who="original", now=relay.after(-1900))
        store.save_note(self.ws, "STATUS: open\nContinue.")
        self.pools[0]["pct"] = 96
        with patch.object(self.watcher, "takeover") as takeover:
            self.assertEqual(self.tick()["phase"], "watching")
            takeover.assert_not_called()
            self.tick("handover")
            takeover.assert_called_once_with("asked", target=None)
            takeover.reset_mock()
            self.interactive()
            self.watcher.next_check = 0
            self.tick()
            takeover.assert_called_once_with("quota", early=False)

    def test_watch_finished_chat_quota_error_sleep_and_stale_claim(self):
        self.interactive(open=False, failure="quota")
        self.post("already finished", place="chat")
        manager_lock.claim_lock(self.ws, who="original", now=relay.after(-1900))
        self.assertEqual(self.tick()["phase"], "watching")
        self.assertEqual(self.watcher.state["first"]["label"], "One")
        self.interactive(age=1900)
        self.watcher.offset -= 100
        self.assertEqual(self.tick()["phase"], "watching")
        self.assertEqual(manager_lock.get_status(self.ws)["lock"]["holder"], "original")
        self.watcher.woke_at = time.monotonic() - 1799
        self.watcher.next_check = 0
        self.assertEqual(self.tick()["phase"], "watching")
        self.watcher.woke_at = time.monotonic() - 1800
        self.watcher.next_check = 0
        current = self.tick()
        self.assertEqual(current["phase"], "running")
        self.assertEqual(current["handovers"][-1]["why"], "hang")
        self.assertEqual(manager_lock.get_status(self.ws)["lock"]["holder"], "Quebee relay")

    def test_turning_back_on_uses_the_current_chat_as_first_manager(self):
        self.interactive()
        self.assertEqual(self.tick()["first"]["label"], "One")
        store.set_enabled(self.ws, False)
        self.assertFalse(self.watcher.tick())
        store.set_enabled(self.ws, True)
        self.watcher = relay.Watcher(self.ws, "en")
        self.interactive(manager=relay.manager(self.pools[1]))
        self.steps(DONE)
        self.assertEqual(self.tick("handover")["first"]["label"], "Two")

    def test_watch_quota_warning_and_handover(self):
        self.interactive()
        self.pools[0]["pct"] = 85
        self.tick()
        self.assertAlmostEqual(self.watcher.next_check - time.monotonic(), 15, delta=2)
        self.pools[0]["pct"] = 95
        self.watcher.next_check = 0
        self.assertEqual(self.tick()["manager"]["label"], "Two")
        self.pools[1]["pct"] = 91
        self.steps(reply(START), reply())
        self.tick()
        self.assertIn("Start nothing new", self.calls()[0][2])
        self.assertFalse(self.watcher.children)
        self.tick()
        self.assertIn("Quota is nearly full", self.calls()[1][2])
        self.pools[1]["pct"] = 95
        self.watcher.next_check = 0
        self.assertEqual(self.tick()["manager"]["label"], "Three")

    def test_chat_target_and_high_manager_limit_with_five_point_warning(self):
        self.interactive()
        store.set_limit(self.ws, "codex", 15, "gemini")
        store.set_limit(self.ws, "gemini", 50, "claude")
        self.pools[0]["pct"] = 84
        self.assertEqual(self.tick()["phase"], "watching")
        self.pools[0]["pct"] = 85
        self.watcher.next_check = 0
        self.assertEqual(self.tick()["manager"]["pool"], "gemini")
        self.steps(dict(reply(), question=QUESTION), reply())
        self.pools[2]["pct"] = 44
        self.tick()
        self.assertNotIn("Start nothing new", self.calls()[-1][2])
        self.pools[2]["pct"] = 45
        self.watcher.next_check = 0
        self.assertTrue(self.watcher.stop_turn())
        self.tick()
        self.assertIn("Refresh the handover note. Start nothing new", self.calls()[-1][2])
        self.pools[2]["pct"] = 50
        self.watcher.next_check = 0
        self.assertTrue(self.watcher.stop_turn())
        self.assertEqual(self.tick()["manager"]["pool"], "claude")

    def test_quota_target_falls_back_to_order_and_manual_handover_uses_order(self):
        self.interactive()
        store.set_limit(self.ws, "codex", 20, "gemini")
        store.set_limit(self.ws, "gemini", 30)
        self.pools[0]["pct"] = 80
        for changes in (dict(status="full"), dict(status="login"), dict(status="closed"), dict(on=False), dict(pct=70)):
            with self.subTest(changes=changes):
                self.pools[2].update(dict(dict(status="ready", pct=10, on=True), **changes))
                self.watcher.next_check = 0
                self.assertEqual(self.tick()["manager"]["pool"], "claude")
                self.tick("back")
                self.watcher.data["back"] = False
                self.watcher.save(empty=0)
        self.pools[2].update(status="ready", pct=10)
        self.assertEqual(self.tick("handover")["manager"]["pool"], "claude")

    def test_changing_the_limit_while_working_can_return_to_a_renewed_account(self):
        self.interactive()
        self.pools[0]["pct"] = 95
        self.assertEqual(self.tick()["manager"]["pool"], "claude")
        self.pools[1]["pct"] = 70
        self.steps(dict(reply(), question=QUESTION))
        self.tick()
        self.pools[0]["pct"] = 0
        store.set_limit(self.ws, "claude", 30, "codex")
        self.assertEqual(self.tick()["manager"]["pool"], "codex")

    def test_automatic_looks_at_every_quota_again_before_each_handover(self):
        self.assertEqual(relay.main(["--workspace", str(self.ws), "automatic", "on"]), 0)
        self.interactive()

        def renewed(ws, pool, ask=True):
            if ask:
                asked.append(pool)
                next(row for row in self.pools if row["pool"] == pool).update(quota.get(pool, {}))

        full, ready = dict(status="full", pct=99), dict(status="ready", pct=10)
        with patch.object(unit, "keep_fresh", side_effect=renewed), \
                patch.object(relay.logins, "read_paced", side_effect=lambda row: asked.append("codex")):
            for quota, chosen in (({"claude": full, "gemini": ready}, "gemini"), ({"claude": ready}, "claude"),
                                  ({"gemini": ready}, "gemini")):  # An account that was left can take over again.
                asked = []
                self.pools[0].update(full)
                self.watcher.takeover("quota")
                self.assertEqual(store.state(self.ws)["manager"]["pool"], chosen)
                self.assertLessEqual({"claude", "gemini"}, set(asked))
            quota = {"claude": full, "gemini": full}
            self.watcher.takeover("quota")
            self.assertEqual(store.state(self.ws)["phase"], "waiting")
            quota = {"gemini": ready}  # The last manager itself can go on when its quota is back.
            self.watcher.takeover("quota")
            self.assertEqual(store.state(self.ws)["manager"]["pool"], "gemini")

    def test_an_account_at_zero_percent_works_until_its_quota_has_ended(self):
        store.set_limit(self.ws, "codex", 0)
        self.watcher.limits = store.handover_limits(self.ws)
        self.interactive()
        self.pools[0]["pct"] = 99
        self.assertEqual(self.tick()["phase"], "watching")
        store.set_limit(self.ws, "claude", 0)
        self.pools[0].update(status="full", pct=100)
        self.watcher.next_check = 0
        self.assertEqual(self.tick()["manager"]["pool"], "claude")
        self.pools[1]["pct"] = 97
        self.steps(dict(reply(), question=QUESTION))
        self.watcher.next_check = 0
        self.assertEqual(self.tick()["manager"]["pool"], "claude")
        self.assertIn("Go on working", self.calls()[-1][2])
        self.assertNotIn("Start nothing new", self.calls()[-1][2])
        self.pools[1].update(status="full", pct=100)
        self.watcher.next_check = 0
        self.assertEqual(self.tick()["manager"]["pool"], "gemini")

    def test_last_resort_works_without_switching_back_until_an_account_recovers(self):
        self.interactive()
        store.set_limit(self.ws, "codex", 15, "claude")
        store.set_limit(self.ws, "claude", 20, "codex")
        self.pools[0]["pct"] = 85
        self.pools[1]["pct"] = 81
        self.pools[2]["on"] = False
        self.assertEqual(self.tick()["phase"], "watching")  # Nobody has more quota left, so the chat goes on.
        self.pools[0]["pct"] = 95
        self.watcher.next_check = 0
        first = self.tick()
        self.assertEqual(first["manager"]["pool"], "claude")
        self.steps(dict(reply(), question=QUESTION))
        self.assertEqual(self.tick()["generation"], first["generation"])
        self.assertNotIn("Start nothing new", self.calls()[-1][2])
        self.watcher.next_check = 0
        self.assertEqual(self.tick()["generation"], first["generation"])
        self.pools[2]["on"] = True
        self.watcher.next_check = 0
        self.assertEqual(self.tick()["manager"]["pool"], "gemini")

    def test_a_limit_stops_nobody_without_a_successor_or_without_automatic_handover(self):
        store.set_limit(self.ws, "claude", 50)
        self.pools[1]["pct"] = 60
        for changes in (dict(status="full", pct=100), dict(status="login")):
            self.pools[0].update(changes)
            self.pools[2].update(changes)
            self.watcher.limits = store.handover_limits(self.ws)
            self.assertEqual(self.watcher.cutoff("claude", 60), 95)
        self.pools[2].update(status="ready", pct=10)
        self.assertEqual(self.watcher.cutoff("claude", 60), 50)
        store.set_enabled(self.ws, True, handover=False)
        self.assertEqual(self.watcher.cutoff("claude", 60), 95)

    def test_the_chosen_account_is_left_out_after_a_crash(self):
        self.interactive()
        store.set_limit(self.ws, "claude", 15, "codex")
        self.tick()
        self.watcher.takeover("crash")
        self.assertEqual(store.state(self.ws)["manager"]["pool"], "claude")
        self.pools[1]["pct"] = 86
        self.tick()
        current = store.state(self.ws)
        self.assertEqual(current["manager"]["pool"], "gemini")
        self.assertEqual(store._early(self.ws), [current["handovers"][-1]["at"]])

    def test_without_handover_the_chat_waits_for_its_own_quota(self):
        store.set_enabled(self.ws, True, handover=False)
        store.set_limit(self.ws, "codex", 50, "gemini")
        self.interactive()
        self.pools[0]["pct"] = 50
        self.assertEqual(self.tick()["phase"], "watching")
        self.watcher.next_check = 0
        self.interactive(open=False, failure="quota")
        self.post("go on", place="panel")
        self.pools[0]["pct"] = 96
        self.assertEqual(self.tick()["phase"], "watching")
        self.assertEqual(relay.interactive(self.ws)["failure"], "quota")
        self.pools[0]["pct"] = 3
        self.watcher.next_check = 0
        self.assertEqual(self.tick()["phase"], "watching")
        self.assertIsNone(relay.interactive(self.ws)["failure"])
        self.assertFalse(store.state(self.ws)["handovers"])
        self.assertEqual(self.tick("handover")["manager"]["label"], "Two")  # The user can still choose it.
        self.pools[1]["pct"] = 95
        self.watcher.next_check = 0
        current = self.tick()
        self.assertEqual((current["phase"], current["manager"]["label"]), ("stopped", "Two"))
        self.assertIn("Automatic handover is off", current["reason"][0])

    def test_quota_error_with_unfinished_work_and_closed_prompt(self):
        self.interactive(open=False, failure="quota")
        store.save_note(self.ws, "STATUS: open\nContinue.")
        self.assertEqual(self.tick()["handovers"][-1]["why"], "quota")

    def test_fresh_quota_error_wins_over_cached_candidate(self):
        self.interactive()
        error = relay.read_quota.QuotaError("Usage limit reached", kind="quota")
        with patch.object(unit, "keep_fresh", side_effect=error), patch.object(relay.logins, "read_paced", side_effect=error):
            self.assertEqual(self.tick()["handovers"][-1]["why"], "quota")

    def test_bad_actions_never_run_and_results_reach_the_manager(self):
        self.steps(reply({"do": "delete"}, dict(START, owns=["../outside"]), dict(CHECK, command="sh -c bad"),
                         dict(START, checks=["git push"]), {"do": "commit", "paths": ["x"], "message": "no"}),
                   reply(*([CHECK] * 11)), DONE)
        with patch.object(relay.receipt, "run_check", side_effect=AssertionError):
            self.tick("handover")
            self.tick()
            self.tick()
        self.assertFalse(self.watcher.children)
        self.assertIn("Unknown action", self.calls()[1][2])
        self.assertIn("Invalid workspace-relative", self.calls()[1][2])
        self.assertIn("Missing current accepted proof", self.calls()[1][2])
        self.assertIn("Too many actions", self.calls()[2][2])

    def test_rejects_ambiguous_reply_and_unsafe_paths(self):
        for text in ('{"say":"hello","say":"extra","note":"text","status":"working","actions":[]}',
                     "text before " + json.dumps(DONE), json.dumps(dict(DONE, actions=[float("nan")]))):
            with self.assertRaises(ValueError):
                relay.parse_reply(text)
        for path in ("../other", "/absolute", "C:/other", ".git/index", "--accept"):
            with self.assertRaises(ValueError):
                relay.validate(self.ws, dict(START, owns=[path]))
        if os.name != "nt":
            (self.ws / "link").symlink_to(self.home, target_is_directory=True)
            with self.assertRaises(ValueError):
                relay.validate(self.ws, dict(START, owns=["link/new"]))

    def test_common_checks_accept_only_simple_targets(self):
        commands = ("npm test", "npm run build", "npm run lint:ci", "npm run typecheck", "pnpm test",
                    "yarn lint", "bun run test:unit", "npx vitest run", "pnpm exec jest tests",
                    "npx tsc --noEmit", "npx playwright test", "pnpm exec eslint .", "npx biome check .",
                    "make test", "make check", "make lint", "make build", "cargo test --workspace", "cargo clippy",
                    "go test ./...", "go vet ./...", "go build ./...", "pytest tests", "python3 -m unittest",
                    "python3 -m pytest tests -k name", "uv run pytest", "poetry run ruff check .",
                    "uv run mypy src", "ruff check .", "python3 manage.py test", "./gradlew test", "gradlew.bat test",
                    "gradle check", "mvn build", "dotnet test", "dotnet build", "swift test", "swift build",
                    "bundle exec rspec", "rake test", "php artisan test", "flutter test", "deno test",
                    "composer test", "node --test", "git diff --check")
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(relay.check_command(self.ws, command), command.split())
        for command in ("npm run deploy", "npm run test:publish", "yarn publish", "bun run shell",
                        "npx curl", "npx vitest --config x", "pnpm exec sh", "uv run python -c pass",
                        "cargo run", "cargo publish", "go run x", "go test https://example.invalid",
                        "make test deploy", "gradle test publish", "mvn test -Dexec=bad",
                        "dotnet test ../other", "python3 -m pytest -p bad", "npx eslint .env", "swift test | sh",
                        "node --test -e bad", "deno test --allow-all", "pytest --help", "npm run lint && sh"):
            with self.subTest(command=command), self.assertRaises(ValueError):
                relay.check_command(self.ws, command)

    def test_start_forwards_optional_routing_and_review(self):
        action = dict(START, restricted_data=True, high_stakes=True, review=False, checks=["pytest", "npm test"])
        with patch.object(relay.subprocess, "Popen") as launch:
            self.watcher.act(action)
        args = launch.call_args.args[0]
        for flag in ("--copy", "--restricted-data", "--high-stakes", "--check=pytest", "--check=npm test"):
            self.assertIn(flag, args)
        self.assertNotIn("--review", args)
        self.assertEqual(launch.call_args.kwargs["env"]["QUEBEE_AUTO_LAND"], "1")
        for bad in (dict(START, review="no"), dict(START, high_stakes=1), dict(START, extra=True)):
            with self.assertRaises(ValueError):
                relay.validate(self.ws, bad)

    def test_watch_and_status_warn_about_missing_manager_hooks(self):
        store.save_state(self.ws, phase="watching", manager=relay.manager(self.pools[0]))
        with patch.object(relay.Watcher, "tick", return_value=False), patch.object(relay, "watch_chat"):
            relay.watch(self.ws, "en")
        warnings = [row for row in store.chat(self.ws) if "hooks missing" in row["text"]]
        self.assertEqual(len(warnings), 1)
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(relay.main(["--workspace", str(self.ws), "--lang", "tr"]), 0)
        self.assertIn("kanca", output.getvalue().lower())
        self.assertIn("--client codex", output.getvalue())  # No Quebee folder for Codex here yet.
        script = self.ws / ".agents/skills/qb-benchmarks/scripts/auto_update.py"
        script.parent.mkdir(parents=True)
        script.touch()
        with redirect_stdout(output):
            relay.main(["--workspace", str(self.ws), "--lang", "tr"])
        self.assertIn(f'"{script}" hooks on', output.getvalue())
        path = self.ws / ".codex/hooks.json"
        path.parent.mkdir()
        path.write_bytes((SCRIPTS.parents[2] / "examples/hooks/codex-hooks.json").read_bytes())
        with redirect_stdout(io.StringIO()) as clean:
            self.assertEqual(relay.main(["--workspace", str(self.ws), "--lang", "en"]), 0)
        self.assertNotIn("hooks missing", clean.getvalue())

    def test_job_limit_checks_review_and_reports_across_restart(self):
        script = self.ws / "fake_run.py"
        script.write_text("""
import sys
from pathlib import Path
assert "--copy" in sys.argv and "--review" in sys.argv and "--check=python3 -B -m unittest" in sys.argv
assert "small change" in Path(sys.argv[sys.argv.index("--brief")+1]).read_text()
print("verified report")
""", encoding="utf-8")
        self.steps(reply(*(dict(START, unit=f"job{i}") for i in range(4))), DONE)
        with patch.object(relay.run, "__file__", str(script)):
            self.tick("handover")
        self.assertEqual(len(self.watcher.children), 3)
        for proc in self.watcher.children.values():
            self.assertEqual(proc.wait(timeout=5), 0)
        self.watcher = relay.Watcher(self.ws, "en")
        self.assertEqual(self.tick()["phase"], "finished")
        prompt = self.calls()[1][2]
        self.assertEqual(prompt.count("verified report"), 3)
        self.assertIn("At most three", prompt)

    def test_commit_requires_proven_unchanged_exact_files(self):
        def git(*args):
            return subprocess.run(["git", *args], cwd=self.ws, check=True, capture_output=True, encoding="utf-8").stdout

        path = self.ws / "name[1].txt"
        path.write_text("proof")
        for argv in (["init", "-q", "-b", "main"], ["config", "user.name", "T"], ["config", "user.email", "t@example.invalid"],
                     ["commit", "-q", "--allow-empty", "-m", "Start"], ["branch", "other"]):
            git(*argv)
        (self.ws / "mine.txt").write_text("staged by the user")
        git("add", "mine.txt")
        unit.append_event(self.ws / unit.LOG, "ok", "result", result="accepted", owned=[path.name], receipt="proof")
        data = dict(verdict="proven", fingerprints={path.name: relay.receipt.fingerprint(self.ws, path.name)})
        run, write = relay.receipt.git, lambda: path.write_text("written meanwhile")

        def late(ws, *args, **kwargs):
            result = run(ws, *args, **kwargs)
            if "add" in args:
                write()
            return result

        with patch.object(unit, "current_receipt", return_value=data):
            seen = relay.content(self.ws, [path.name])
            git("checkout", "-q", "other")
            with self.assertRaisesRegex(ValueError, "changed after the question"):
                relay.commit(self.ws, [path.name], "title", seen)
            git("checkout", "-q", "main")
            with patch.object(relay.receipt, "git", late), self.assertRaises(ValueError):
                relay.commit(self.ws, [path.name], "title", seen)
            self.assertEqual(git("log", "--all", "--format=%s"), "Start\n")
            path.write_text("proof")
            relay.commit(self.ws, [path.name], "title", seen)
            self.assertEqual(git("show", "--format=%s", "--name-only").split(), ["title", path.name])
            self.assertEqual(git("status", "--porcelain", "--", path.name, "mine.txt"), "A  mine.txt\n")
            path.write_text("new")
            for paths in ([path.name], ["other"], ["../escape"], ["."]):
                with self.assertRaises(ValueError):
                    relay.commit(self.ws, paths, "title")
            self.assertEqual(git("log", "--all", "--format=%s"), "title\nStart\n")

            # Someone else saves or switches the branch at the last moment, and a project hook rewrites the file.
            data["fingerprints"] = {path.name: relay.receipt.fingerprint(self.ws, path.name)}
            other = lambda: git("commit", "-q", "--only", "-m", "Theirs", "--", "mine.txt")

            def between(action):
                def step(ws, *args, **kwargs):
                    if "commit" in args:
                        action()
                    return run(ws, *args, **kwargs)
                return patch.object(relay.receipt, "git", step)

            with between(other), self.assertRaises(ValueError):
                relay.commit(self.ws, [path.name], "again")
            self.assertEqual(git("log", "-1", "--format=%s", "--name-only").split(), ["Theirs", "mine.txt"])
            git("stash", "push", "-q", "--", path.name)
            git("branch", "-f", "other")
            git("stash", "pop", "-q")
            with between(lambda: git("checkout", "-q", "other")):
                relay.commit(self.ws, [path.name], "again")
            self.assertEqual((git("log", "-1", "--format=%s", "main"), git("log", "-1", "--format=%s", "other")), ("again\n", "Theirs\n"))
            git("checkout", "-q", "-f", "main")
            hook = self.ws / ".git/hooks/pre-commit"
            hook.parent.mkdir(exist_ok=True)
            hook.write_bytes(b'#!/bin/sh\ntest -z "$GH_TOKEN$AWS_SECRET_ACCESS_KEY" || exit 1\n'
                             b"printf formatted > 'name[1].txt'\ngit --literal-pathspecs add 'name[1].txt'\n")
            hook.chmod(0o755)
            path.write_text("newest")
            data["fingerprints"] = {path.name: relay.receipt.fingerprint(self.ws, path.name)}
            with patch.dict(os.environ, GH_TOKEN="private", AWS_SECRET_ACCESS_KEY="private"), \
                    self.assertRaisesRegex(ValueError, "hook"):
                relay.commit(self.ws, [path.name], "third")
            self.assertEqual(git("log", "-1", "--format=%s"), "again\n")
            hook.write_bytes(b"#!/bin/sh\ntest \"$(git symbolic-ref --short HEAD)\" != main\n")
            with self.assertRaises(ValueError):  # The user's own rule: nothing is saved on main.
                relay.commit(self.ws, [path.name], "third")
            self.assertEqual(git("log", "-1", "--format=%s"), "again\n")
            hook.unlink()

            # A different version that the user staged stays staged.
            path.write_text("staged by hand")
            git("--literal-pathspecs", "add", path.name)
            path.write_text("newest")
            relay.commit(self.ws, [path.name], "third")
            self.assertEqual((git("show", ":" + path.name), git("show", "HEAD:" + path.name)), ("staged by hand", "newest"))

    def test_actions_use_unit_and_publisher(self):
        publish = Mock()
        publish.push.return_value = publish.release.return_value = (True, "ok")
        with patch.dict(sys.modules, relay_publish=publish), patch.object(subprocess, "run") as child:
            child.return_value = subprocess.CompletedProcess([], 0, "success")
            self.watcher.act(dict(do="accept", unit="abc"))
            self.assertEqual(child.call_args.args[0][3:], [unit.__file__, "finish", "--unit", "abc", "--result", "accepted"])
            self.watcher.act(dict(do="reject", unit="abc", why="needs work"))
            self.assertIn("--reason=needs work", child.call_args.args[0])
            self.watcher.act(dict(do="push"))
            self.watcher.act(dict(do="release", version="1.2.3", notes="notes"))
            publish.push.assert_called_once_with(self.ws, None)
            publish.release.assert_called_once_with(self.ws, "1.2.3", "notes", None)

    def test_crash_after_side_effect_does_not_repeat_action(self):
        self.steps(reply(CHECK, dict(CHECK, command="git diff --check")), DONE)
        self.post("handover", "control")
        # End the relay itself without any Python cleanup, after the first
        # effect but before the return value can be written down.
        script = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import test_relay as test
r = test.relay
r.network = lambda: True
r.git_status = lambda ws: "clean"
r.notify.send = lambda *args: None
r.unit.keep_fresh = r.logins.read_paced = lambda *args, **options: None
r.store.candidates = lambda ws, **kwargs: [dict(pool="codex", client="codex", label="One", model="gpt-6.3-astra", effort="high",
                                      on=True, status="ready", pct=10, fast=False)]
r.runners.command = test.fake_command
def execute(ws, argv, timeout, env):
    with open("effects", "a") as stream:
        print(argv[0], file=stream)
    os._exit(23)
r.receipt.run_check = execute
r.watch(Path.cwd().resolve(), "en")
"""
        child = subprocess.run([sys.executable, "-I", "-B", "-c", script, str(Path(__file__).resolve().parent)],
                               cwd=self.ws, timeout=20,
                               env=dict(os.environ, _QUEBEE_TEST_REAL_HOME=str(_test_env.REAL_HOME)))
        self.assertEqual(child.returncode, 23)
        self.assertEqual((self.ws / "effects").read_text(), "python3\n")
        self.watcher = relay.Watcher(self.ws, "en")
        with patch.object(relay.receipt, "run_check", return_value=dict(exit_code=0, output_tail="ok")) as run:
            self.assertEqual(self.tick()["phase"], "finished")
            self.assertEqual(run.call_args.args, (self.ws, ["git", "diff", "--check"], 300))
            run.assert_called_once()
        self.assertIn("Interrupted", self.calls()[1][2])

    def test_read_errors_back_off_and_only_persistent_errors_stop_the_relay(self):
        errors = [OSError("busy"), []] + [store.RelayError(store.BROKEN)] * 10
        with patch.object(store, "chat", side_effect=errors), patch.object(time, "sleep") as sleep, \
                redirect_stderr(io.StringIO()):
            relay.watch(self.ws, "en")
        pauses = [call.args[0] for call in sleep.call_args_list]
        self.assertEqual(pauses[:2], [5, 5])  # A successful tick resets the retry budget.
        self.assertEqual(pauses[1:], sorted(pauses[1:]))
        self.assertAlmostEqual(sum(pauses[1:]), 300, delta=20)
        state = store.state(self.ws)
        self.assertEqual(state["phase"], "stopped")
        self.notify.assert_called_once_with("Quebee", state["reason"][0])
        self.assertEqual(store.chat(self.ws)[-1]["text"], state["reason"][0])

    def test_second_watch_exits_without_stealing_lock(self):
        argv = [sys.executable, "-I", "-B", relay.__file__, "--lang", "en", "_watch"]
        first = subprocess.Popen(argv, cwd=self.ws)
        try:
            deadline = time.monotonic() + 15
            while not store.state(self.ws)["pid"] and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(store.state(self.ws)["pid"], first.pid)
            self.assertEqual(subprocess.run(argv, cwd=self.ws, timeout=15).returncode, 0)
            self.assertEqual(store.state(self.ws)["pid"], first.pid)
        finally:
            store.set_enabled(self.ws, False)
            self.assertEqual(first.wait(timeout=5), 0)
        self.assertEqual(store.state(self.ws)["phase"], "off")

    def test_commands(self):
        def command(*argv, code=0):
            output = io.StringIO()
            with redirect_stdout(output), redirect_stderr(output):
                self.assertEqual(relay.main(["--workspace", str(self.ws), "--lang", "tr", *argv]), code)
            return output.getvalue()
        with patch.object(relay, "start_watch") as start:
            command("chat")
            self.assertFalse(store.settings(self.ws)["handover"])
            command("on")
            self.assertTrue(store.settings(self.ws)["handover"])
            self.assertEqual(start.call_count, 2)
            self.assertIn("hazır", command("order"))
            command("move", "claude", "up")
            self.assertEqual(store.settings(self.ws)["order"][0]["pool"], "claude")
            command("use", "gemini", "off")
            self.assertFalse(store.settings(self.ws)["order"][-1]["on"])
            command("mode", "auto")
            self.assertTrue(store.autonomous(self.ws))
            command("model", "codex", "gpt-6.2-sol")
            command("effort", "codex", "low")
            command("fast", "codex", "on")
            command("adapt", "on")
            row = next(row for row in store.settings(self.ws)["order"] if row["pool"] == "codex")
            self.assertEqual((row["model"], row["effort"], row["fast"]), ("gpt-6.2-sol", "low", True))
            self.assertTrue(store.settings(self.ws)["adapt"])
            self.assertIn("Hızlı mod", command("fast", "claude", "on", code=1))
            self.assertIn("seviye", command("effort", "gemini", "max", code=1))
            for argv in (["init", "-q"], ["checkout", "-q", "-b", "topic"],
                         ["-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "Start"],
                         ["remote", "add", "origin", "https://example.invalid/team/shop.git"],
                         ["config", "branch.topic.remote", "origin"], ["config", "branch.topic.merge", "refs/heads/topic"]):
                subprocess.run(["git", *argv], cwd=self.ws, check=True)
            command("mode", "full", "--hours", "1")
            self.assertTrue(store.allowed(self.ws, "topic"))
            self.assertIn("Tam yetki", command())
            self.assertIn("saat", command("mode", "full", "--hours", "25", code=1))
            command("mode", "ask")
            self.assertFalse(store.allowed(self.ws))
            command("say", "urgent", "--now")
            self.assertTrue(store.chat(self.ws)[0]["now"])
            with patch.object(sys, "stdin", io.StringIO("STATUS: open")):
                command("note", "--file", "-")
            self.assertEqual(store.note(self.ws), "STATUS: open")
            command("off")
            self.assertIn("Kapalı", command())

    def test_forget_command_requires_off_and_removes_only_project_relay_data(self):
        home = store.folder(self.ws)
        other = self.ws.parent / "other"
        store.save_note(other, "Other project's note")
        self.post("private chat")
        store.save_note(self.ws, "private note")
        self.interactive()
        self.watcher.record()
        files = [home / name for name in ("chat.jsonl", "note.md", "interactive.json", "turn.json", "state.json")]
        store.save_state(self.ws, phase="watching", session="old-session", read=1)
        args = ["--workspace", str(self.ws), "--lang", "en"]
        with redirect_stdout(io.StringIO()) as output, redirect_stderr(output):
            self.assertEqual(relay.main([*args, "forget"]), 1)
            self.assertIn("Turn off", output.getvalue())
            self.assertTrue(all(path.is_file() for path in files))
            self.assertEqual(relay.main([*args, "off"]), 0)
            settings = store.settings(self.ws)
            self.assertEqual(relay.main([*args, "forget"]), 0)
            self.assertEqual(relay.main([*args, "forget"]), 0)
        self.assertFalse(any(path.exists() for path in files))
        self.assertEqual(store.settings(self.ws), settings)
        self.assertEqual(store.note(other), "Other project's note")
        self.assertEqual(self.post("new chat")["id"], 1)


if __name__ == "__main__":
    unittest.main()
