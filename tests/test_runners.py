"""Offline tests for local worker runners."""

import json
import os
from pathlib import Path
import signal
import stat
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import Mock, patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/qb-benchmarks/scripts"))
import runners


class RunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name)

    def fake(self, script, client="codex"):
        path = self.ws / "worker.py"
        path.write_text(textwrap.dedent(script), encoding="utf-8")
        spec = runners.command(client, "test-model", "high", "private prompt", self.ws)
        spec.argv[:] = [sys.executable, "-B", "-u", str(path)]
        return spec

    def events(self, events, client="codex", exit_code=0):
        return runners.run(self.fake(
            "\n".join(f"print({json.dumps(event)!r})" for event in events)
            + f"\nraise SystemExit({exit_code})", client), timeout=5)

    def test_resume_keeps_the_login_model_and_level_but_not_the_open_apps_variables(self):
        turn = dict(client="claude", session="chat", model="claude-opus-5-6", effort="low", permission="default")
        env = dict(CLAUDE_CONFIG_DIR="/old", CLAUDE_CODE_ENTRYPOINT="claude-desktop", CLAUDE_CODE_SDK_HAS_HOST_AUTH_REFRESH="1",
                   CLAUDE_CODE_MESSAGING_SOCKET="x", CLAUDE_CODE_MAX_OUTPUT_TOKENS="9", PATH="p")
        for home, extra in ((Path.home() / ".claude", {}), (self.ws, {"CLAUDE_CONFIG_DIR": str(self.ws)})):
            spec = runners.resume_chat({**turn, "home": str(home)}, "hello", self.ws, env)
            self.assertEqual(spec.env, dict(extra, CLAUDE_CODE_MAX_OUTPUT_TOKENS="9", PATH="p"))
            self.assertEqual(spec.argv[-4:], ["--model", "claude-opus-5-6", "--effort", "low"])

    def test_codex_resume_inherits_approval_only_for_prompting_sessions_and_keeps_the_sandbox(self):
        turn = dict(client="codex", session="thread", home=str(self.ws))
        for sandbox in ("workspace-write", "read-only"):
            old = runners.resume_chat(dict(turn, sandbox=sandbox), "hello", self.ws, {}).argv
            self.assertIn('approval_policy="never"', old)
            self.assertIn(f'sandbox_mode="{sandbox}"', old)
            for mode in ("dontAsk", "bypassPermissions", "unknown"):
                self.assertEqual(runners.resume_chat(dict(turn, permission=mode, sandbox=sandbox), "hello", self.ws, {}).argv, old)
            saved = runners.resume_chat(dict(turn, permission="default", sandbox=sandbox), "hello", self.ws, {}).argv
            self.assertEqual(saved, old[:3] + old[5:])
            self.assertNotIn("approval_policy", " ".join(saved))
            self.assertIn("sandbox_workspace_write.network_access=false", saved)
            self.assertIn("sandbox_workspace_write.writable_roots=[]", saved)
        self.assertIn('approval_policy="never"', runners.command("codex", "test", "high", "hi", self.ws).argv)

    def test_windows_resume_without_a_console(self):
        turn = dict(client="codex", session="thread", home=str(self.ws), sandbox="workspace-write")
        spec = runners.resume_chat(turn, "hello", self.ws, {})
        self.assertIn('sandbox_mode="workspace-write"', spec.argv)
        with patch.object(runners.subprocess, "Popen", side_effect=FileNotFoundError()) as start, \
                patch.object(runners.subprocess, "CREATE_NEW_PROCESS_GROUP", 512, create=True), \
                patch.object(runners.subprocess, "CREATE_NO_WINDOW", 0x8000000, create=True), patch.object(os, "name", "nt"):
            runners.run(spec, timeout=1)
            self.assertEqual(start.call_args.kwargs["creationflags"], 0x8000200)

    def test_command_pins_model_effort_and_keeps_prompt_off_argv(self):
        for client, resume in (("codex", "resume"), ("claude", "--resume"), ("agy", "--conversation")):
            with self.subTest(client=client):
                spec = runners.command(client, "test-model", "high", "private prompt\nü", self.ws,
                                       write=False, env={"ACCOUNT": "other"}, session="test-session")
                argv, env, stdin = spec
                self.assertEqual(argv[0], client)
                self.assertEqual(spec.cwd, self.ws)
                self.assertIn(resume, argv)
                self.assertIn("test-session", argv)
                self.assertIn("test-model", argv)
                self.assertIn("high", " ".join(argv))
                self.assertNotIn("private prompt", " ".join(argv))
                self.assertIn(b"private prompt", stdin)
                self.assertEqual(env["CI"], "true")
                self.assertEqual(env["ACCOUNT"], "other")
                self.assertIn("PATH", env)
                self.assertNotRegex(" ".join(argv), "bypass|full-access|skip-permissions")
                if client == "codex":
                    self.assertIn('sandbox_mode="read-only"', argv)
                    self.assertIn("multi_agent", argv)
                    self.assertIn("mcp_servers={}", argv)
                elif client == "claude":
                    self.assertIn("--restricted", argv)
                    self.assertIn("--strict-mcp-config", argv)
                    self.assertEqual(argv[argv.index("--tools") + 1], "Read,Glob,Grep")
                else:
                    self.assertIn("--sandbox", argv)
                    self.assertIn("plan", argv)
                    self.assertIn("--no-server", argv)
        self.assertIsNone(runners.command("codex", "test-model", "high", "", self.ws).session)

    def test_codex_result_and_private_log(self):
        lines = []
        log = self.ws / "worker.log"
        log.touch(mode=0o644)
        result = runners.run(self.fake("""
            import json, sys
            assert sys.stdin.read() == "private prompt"
            sys.stderr.write("notice" + chr(10))
            print(json.dumps({"type": "thread.started", "thread_id": "codex-id"}))
            print(json.dumps({"type": "item.completed", "item": {
                "type": "agent_message", "text": "The project mentions rate limit and 429."}}))
            print(json.dumps({"type": "turn.completed", "usage": {
                "input_tokens": 10, "cached_input_tokens": 5, "output_tokens": 3}}))
            sys.stdout.write("trailing bytes")
        """), timeout=5, on_line=lines.append, log=log)
        self.assertEqual((result.exit_code, result.session, result.usage, result.reason),
                         (0, "codex-id", (10, 3), "exited"))
        self.assertGreater(result.seconds, 0)
        self.assertIn("rate limit and 429", result.message)
        self.assertEqual(runners.classify(result)[0], "ok")
        self.assertIn("notice", lines)
        self.assertIn("trailing bytes", lines)
        self.assertIn(b"notice\n", log.read_bytes().replace(b"\r\n", b"\n"))
        self.assertIn(b"trailing bytes", log.read_bytes())
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)

    @unittest.skipIf(os.name == "nt", "POSIX process groups")
    def test_a_group_of_ended_processes_counts_as_gone(self):
        proc = Mock(pid=1, returncode=0)
        with patch.object(runners.os, "killpg", side_effect=PermissionError):
            runners._signal_group(proc, None)
            self.assertFalse(runners._group_alive(proc, None))

    def test_claude_and_agy_results(self):
        usage = {"input_tokens": 3, "output_tokens": 2, "cache_read_input_tokens": 7}
        for client, event, session, tokens in (
            ("claude", {"type": "result", "subtype": "success", "session_id": "claude-id",
                        "result": "done", "usage": usage}, "claude-id", (10, 2)),
            ("agy", {"response": "done", "conversation_id": "agy-id",
                     "usage": {"input_tokens": 10, "output_tokens": 2}}, "agy-id", (10, 2)),
            ("agy", {"response": "done"}, None, None),
            ("agy", {"event": "result", "result": {"conversation_id": "agy-id", "status": "SUCCESS", "response": "done",
                     "usage": {"input_tokens": 10, "output_tokens": 2}}}, "agy-id", (10, 2)),
        ):
            with self.subTest(client=client, session=session):
                result = self.events([event], client)
                self.assertEqual((result.message, result.session, result.usage), ("done", session, tokens))
                self.assertEqual(runners.classify(result)[0], "ok")

    def test_context_of_the_last_call(self):
        def call(**usage):
            return {"type": "assistant", "message": {"content": [], "usage": dict(usage, output_tokens=5)}}
        events = [call(input_tokens=1, cache_read_input_tokens=80), call(input_tokens=2, cache_read_input_tokens=90),
                  {"type": "result", "subtype": "success", "result": "ok",
                   "modelUsage": {"claude-opus-5-6": {"contextWindow": 1_000_000}}}]
        self.assertEqual(self.events(events, "claude").context, (92, 1_000_000))
        steps = [{"event": "step_update", "step_update": {"usage": {"input_tokens": 7, "cache_read_tokens": n}}}
                 for n in (0, 30)] + [{"event": "step_update", "step_update": {"state": "DONE"}}]
        self.assertEqual(self.events(steps, "agy").context, (37, runners.AGY_WINDOW))

    def test_fast_is_a_codex_setting(self):
        for client in ("codex", "claude", "agy"):
            slow, fast = (runners.command(client, "model", "high", "Go", ".", fast=on).argv for on in (False, True))
            self.assertEqual('service_tier="fast"' in fast, client == "codex")
            self.assertNotIn('service_tier="fast"', slow)

    def test_agy_event_stream(self):
        """Version 1.6 wraps every line in an event. Only the result counts."""
        step = {"event": "step_update", "step_update": {"state": "ERROR", "tool_info": {"error": {"message": "no"}}}}
        ending = {"conversation_id": "agy-id", "status": "ERROR", "response": "", "error": "RESOURCE_EXHAUSTED (code 429): Your quota will reset after 6h16m42s."}
        result = self.events([step, {"event": "result", "result": ending}], "agy")
        self.assertEqual((result.completed, result.session, runners.classify(result)[0]), (False, "agy-id", "quota"))
        refused = {"status": "SUCCESS", "response": "", "denied_actions": [{"action": "command"}]}
        self.assertEqual(runners.classify(self.events([{"event": "result", "result": refused}], "agy"))[0], "denied")
        command = runners.command("agy", "gemini-4-neon-high", "high", "Go", ".", write=False)
        settings = json.loads(command.argv[command.argv.index("--settings") + 1])
        self.assertEqual(settings.keys(), {"permissions", "toolPermission"})  # agy refuses an unknown key.
        self.assertEqual(settings["toolPermission"], "proceed-in-sandbox")
        self.assertEqual(json.loads(command.stdin)["event"], "user")
        looking = runners.command("agy", "gemini-4-neon-high", "high", "Go", ".", write=False, look=True)
        settings = json.loads(looking.argv[looking.argv.index("--settings") + 1])
        self.assertEqual(settings.keys(), {"permissions"})
        self.assertNotIn("git diff", " ".join(settings["permissions"]["allow"]))
        for argv in (command.argv, looking.argv):
            self.assertNotIn("command(*)", " ".join(argv))  # That would let commands leave the sandbox.
        canceled = self.events([{"status": "CANCELED", "response": ""}], "agy")
        self.assertNotEqual(runners.classify(canceled)[0], "ok")

    def test_completed_calls_repeat_or_alternate(self):
        def call(i, cmd, output="same"):
            return {"type": "item.completed", "item": {"id": str(i), "type": "command_execution",
                    "command": cmd, "aggregated_output": output, "exit_code": 0, "status": "completed"}}
        for commands, rule in ((["a"] * 4, "repeated_tool"), ("ababab", "alternating_tools")):
            with self.subTest(rule=rule):
                result = self.events([call(i, cmd, str(i) if cmd == "b" else "same")
                                      for i, cmd in enumerate(commands)])
                self.assertEqual(result.reason, rule)
                self.assertEqual(runners.classify(result)[0], "stuck")
        events = [call(i, "a", str(i)) for i in range(6)]
        self.assertEqual(self.events(events + [{"type": "turn.completed"}]).reason, "exited")

    def test_claude_pairs_tool_calls_and_results_by_id(self):
        events = []
        for i in range(4):
            events.extend([
                {"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "name": "Read", "id": str(i), "input": {"file_path": "unit.py"}}]}},
                {"type": "user", "message": {"content": [
                    {"type": "tool_result", "tool_use_id": str(i), "content": "same content"}]}},
            ])
        self.assertEqual(self.events(events, "claude").reason, "repeated_tool")

    def test_same_error_and_agy_quiet_limit(self):
        errors = [{"type": "error", "message": "Connection reset"}] * 3
        self.assertEqual(self.events(errors).reason, "repeated_error")
        self.assertEqual(self.events(errors + [{"response": "done"}], "agy").reason, "exited")
        spec = self.fake("""
            import time
            time.sleep(0.25)
            print('{"response":"done"}')
        """, "agy")
        self.assertEqual(runners.run(spec, timeout=3, quiet_limit=0.1).message, "done")

    def test_closed_pipes_still_wait_for_exit_and_respect_timeout(self):
        spec = self.fake("""
            import os, time
            os.close(1)
            os.close(2)
            time.sleep(4)
        """)
        self.assertEqual(runners.run(spec, timeout=0.25).reason, "timeout")

    def test_quiet_timeout_stop_and_progress_without_newlines(self):
        spec = self.fake("import time; time.sleep(4)")
        quiet = runners.run(spec, timeout=3, quiet_limit=0.15)
        self.assertEqual((quiet.reason, runners.classify(quiet)[0]), ("quiet", "stuck"))
        timeout = runners.run(spec, timeout=0.15)
        self.assertEqual(runners.classify(timeout)[0], "timeout")
        spec = self.fake("""
            import time
            print("stop now")
            time.sleep(4)
        """)
        stopped = runners.run(spec, timeout=3, on_line=lambda line: False)
        self.assertEqual(runners.classify(stopped)[0], "killed")
        spec = self.fake("""
            import time
            for _ in range(15):
                print(".", end="", flush=True)
                time.sleep(0.04)
            print()
            print('{"type":"turn.completed"}')
        """)
        self.assertEqual(runners.classify(runners.run(spec, timeout=3, quiet_limit=0.25))[0], "ok")

    @unittest.skipIf(os.name == "nt", "POSIX process groups")
    def test_group_receives_polite_then_hard_stop(self):
        spec = self.fake("""
            import signal, subprocess, sys
            def stop(*args):
                print("parent term")
                raise SystemExit(0)
            signal.signal(signal.SIGTERM, stop)
            child = subprocess.Popen([sys.executable, "-B", "-u", "-c",
                "import signal, time; signal.signal(signal.SIGTERM, lambda *a: print('child term')); "
                "print('child ready'); time.sleep(4)"])
            child.wait()
        """)
        log = self.ws / "group.log"
        with patch.object(runners, "STOP_GRACE", 0.15):
            result = runners.run(spec, timeout=3, on_line=lambda line: line != "child ready", log=log)
        self.assertEqual(result.reason, "killed")
        self.assertLess(result.seconds, 2)
        self.assertIn("parent term", log.read_text())
        self.assertIn("child term", log.read_text())

    def test_failure_codes_and_messages(self):
        for error, kind in (
            ({"code": "usage_limit_reached", "resets_at": "2026-12-27T12:00Z", "status": 429}, "quota"),
            ({"message": "You've hit your limit · resets 4pm (Europe/London)"}, "quota"),
            ({"message": "Your workspace is out of credits. Ask your workspace owner to refill in order to continue."},
             "quota"),
            ({"message": "Your credit balance is too low to access the Anthropic API."}, "quota"),
            ({"message": "You're out of extra usage. Resets in 2h"}, "quota"),
            ({"status": 429, "message": "You exceeded your current quota"}, "quota"),
            ({"status": "RESOURCE_EXHAUSTED", "message": "Daily quota exceeded"}, "quota"),
            ({"status": 429}, "rate"), ({"status": 529}, "server"),
            ({"status": 401}, "login"), ({"status": 403}, "denied"),
            ({"code": "context_length_exceeded"}, "context"), ({"message": "Unknown model test"}, "config"),
            ({"message": "Connection reset by peer"}, "network"), ({"message": "Unexpected failure"}, "failed"),
        ):
            with self.subTest(error=error):
                result = self.events([{"type": "turn.failed", "error": error}], exit_code=1)
                actual, sentence = runners.classify(result)
                self.assertEqual(actual, kind)
                if "resets_at" in error:
                    self.assertIn(error["resets_at"], sentence)
                if "4pm" in error.get("message", ""):
                    self.assertIn("4pm", sentence)
        self.assertEqual(runners.classify(self.events([
            {"type": "item.completed", "item": {"type": "agent_message",
             "text": "rate limit 429 and weekly limit reached"}}], exit_code=1))[0], "failed")
        spec = self.fake('import sys; print("HTTP 429: Too many requests", file=sys.stderr); sys.exit(1)')
        self.assertEqual(runners.classify(runners.run(spec, timeout=3))[0], "rate")
        self.assertEqual(runners.classify(self.events([], exit_code=0))[0], "failed")
        self.assertEqual(runners.classify(self.events([
            {"response": "partial", "denied_actions": [{"tool": "write"}]}], "agy"))[0], "denied")

    def test_tool_output_and_generic_text_do_not_override_provider_error(self):
        tool = {"type": "item.completed", "item": {"type": "command_execution", "command": "test",
                "exit_code": 1, "aggregated_output": "A test says: weekly limit reached."}}
        self.assertEqual(runners.classify(self.events([tool], exit_code=1))[0], "failed")
        failure = {"type": "turn.failed", "error": {"status": 401, "message": "Daily quota exceeded"}}
        self.assertEqual(runners.classify(self.events([failure], exit_code=1))[0], "login")

    def test_agy_prompt_and_batch_result(self):
        spec = self.fake("""
            import json, sys
            prompt = json.load(sys.stdin)["message"]["content"][0]["text"]
            assert prompt.startswith("private prompt")  # Outside macOS a hint follows.
            print(json.dumps({"result": "done", "conversationId": "agy-id"}, indent=2))
        """, "agy")
        result = runners.run(spec, timeout=3)
        self.assertEqual((result.message, result.session), ("done", "agy-id"))
        self.assertEqual(runners.classify(result)[0], "ok")

    @unittest.skipIf(os.name == "nt", "POSIX signal exit status")
    def test_external_signal_exit(self):
        spec = self.fake("import os, signal; os.kill(os.getpid(), signal.SIGTERM)")
        result = runners.run(spec, timeout=3)
        self.assertEqual(result.exit_code, -signal.SIGTERM)
        self.assertEqual(runners.classify(result)[0], "killed")

    def test_retry_and_continue(self):
        for kind in ("network", "server", "rate"):
            self.assertEqual([runners.next_step(kind, i, wrote=False) for i in range(4)],
                             [("retry", 10), ("retry", 20), ("retry", 40), ("other_lane", None)])
            self.assertEqual(runners.next_step(kind, 0, wrote=True), ("continue", None))
        for kind in ("quota", "login", "config", "context"):
            self.assertEqual(runners.next_step(kind, 0, wrote=False), ("other_lane", None))
        for kind in ("quota", "timeout"):
            self.assertEqual(runners.next_step(kind, 0, wrote=True), ("continue", None))
        self.assertEqual(runners.next_step("denied", 0, wrote=True), ("ask", None))

    def test_lane_rests_after_two_consecutive_failures(self):
        self.assertFalse(runners.resting(self.ws, "codex:work", 100))
        self.assertFalse((self.ws / ".orchestration").exists())
        with patch.object(runners.time, "time", return_value=100):
            runners.rest(self.ws, "codex:work", "quota")
            runners.rest(self.ws, "claude", "rate")
            self.assertFalse(runners.resting(self.ws, "codex:work", 100))
            runners.rest(self.ws, "codex:work", "config")
            runners.rest(self.ws, "codex:work", "server")
            self.assertFalse(runners.resting(self.ws, "codex:work", 100))
            runners.rest(self.ws, "codex:work", "rate")
            self.assertTrue(runners.resting(self.ws, "codex:work", 999))
            self.assertFalse(runners.resting(self.ws, "codex:work", 1000))
            self.assertFalse(runners.resting(self.ws, "claude", 100))
            runners.rest(self.ws, "codex:work", "ok")
            self.assertFalse(runners.resting(self.ws, "codex:work", 100))
