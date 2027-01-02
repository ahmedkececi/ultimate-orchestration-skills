"""Launch local workers, read their results and decide what to do next."""

from collections import deque
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
import errno
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import signal
import stat
import subprocess
import sys
from threading import Thread, current_thread, main_thread
import time
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).absolute().parent))
from catalogs import safe_output, write_atomic
from state_lock import state_lock
import usage_credits


REST_FILE = ".orchestration/runner-rest.json"
REST_KINDS = {"quota", "rate", "server"}
STOP_GRACE = 10


@dataclass
class Command:
    argv: list
    env: dict
    stdin: bytes
    cwd: Path
    client: str
    session: str = None

    def __iter__(self):
        return iter((self.argv, self.env, self.stdin))


# No git diff, log or show: their --output writes files. An allowed command may also run outside the sandbox.
AGY_WINDOW = 1_048_576  # Gemini 4. The CLI does not report it.
AGY_READS = ("ls", "pwd", "cat", "head", "tail", "wc", "grep", "git status")


def _agy_input(prompt):
    # Version 1.6 reads "event". Earlier drafts of the format used "type".
    return (json.dumps({"event": "user", "type": "user", "message": {"role": "user",
                       "content": [{"type": "text", "text": prompt}]}}, ensure_ascii=False) + "\n").encode()


def claude_home(home):
    """Naming even the default folder makes macOS look for another login."""
    return {} if Path(home).resolve() == (Path.home() / ".claude").resolve() else {"CLAUDE_CONFIG_DIR": str(home)}


def resume_chat(turn, prompt, cwd, env):
    """Resume an interactive chat with its project hooks and login. Never use worker defaults."""
    client, session, home = turn["client"], turn["session"], turn["home"]
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", session) or not Path(home).is_absolute():
        raise ValueError("Invalid chat identity.")
    env = dict(env)
    for name in list(env):  # What an open app tells its own programs about itself does not hold here.
        if name in ("CLAUDECODE", "CLAUDE_PROJECT_DIR", "CLAUDE_EFFORT", "CLAUDE_PID", "CODEX_THREAD_ID", "CI",
                    "ANTIGRAVITY_CONVERSATION_ID") or re.match(
                        r"CLAUDE_(?:AGENT_SDK|CODE_(?:\w+_)?(?:ENTRYPOINT|SESSION|HOST|CHILD|DESKTOP|SDK|MESSAGING))", name):
            del env[name]
    data = prompt.encode()
    mode = turn.get("permission")
    # The same model and thinking level as in the app. Another model would also lose the prompt cache.
    model, effort = (value if isinstance(value, str) and re.fullmatch(r"[a-z0-9][\w.\[\]-]*", value) else None
                     for value in (turn.get("model"), turn.get("effort")))
    if client == "claude":
        env.pop("CLAUDE_CONFIG_DIR", None)
        env.update(claude_home(home))
        mode = mode if mode in ("default", "plan", "acceptEdits", "dontAsk", "auto", "bypassPermissions") else "dontAsk"
        argv = ["claude", "-p", "--resume", session, "--permission-mode", mode, "--output-format", "stream-json", "--verbose",
                *(["--model", model] if model else []), *(["--effort", effort] if effort else [])]
    elif client == "codex":
        env["CODEX_HOME"] = home
        sandbox = turn.get("sandbox") or mode
        if sandbox not in ("workspace-write", "read-only", "danger-full-access"):
            sandbox = "read-only"
        # exec resume inherits the thread's policy and reviewer. Forcing on-request
        # would replace even a granular policy. Keep the old fallback for unknown modes.
        policy = [] if mode == "default" else ["-c", 'approval_policy="never"']
        argv = ["codex", "exec", "--json", *policy, "-c", f'sandbox_mode="{sandbox}"',
                "-c", "sandbox_workspace_write.network_access=false", "-c", "sandbox_workspace_write.writable_roots=[]",
                "-c", "sandbox_workspace_write.exclude_tmpdir_env_var=true", "-c", "sandbox_workspace_write.exclude_slash_tmp=true",
                *(["-m", model] if model else []), *(["-c", f'model_reasoning_effort="{effort}"'] if effort else []),
                *(["-c", 'service_tier="fast"'] if turn.get("fast") else []), "resume", session, "-"]
    elif client == "antigravity":
        env.update(HOME=home, USERPROFILE=home)
        env.pop("GEMINI_DAEMON_DIR", None)
        client = "agy"
        argv = ["agy"]
        if turn["desktop"]:
            argv.append("--app_data_dir=antigravity")
        mode = mode if mode in ("plan", "accept-edits", "default") else "plan"
        if model:  # The name ends with the thinking level.
            argv.extend(["--model", model])
        argv.extend(["--no-server", "--conversation", session, "--sandbox", "--mode", mode,
                     "--input-format", "stream-json", "--output-format", "stream-json", "-p", ""])
        data = _agy_input(prompt)
    else:
        raise ValueError("Unknown chat client.")
    return Command(argv, env, data, Path(cwd), client, session)


def command(client, model, effort, prompt, cwd, *, write=True, look=False, env=None, session=None, fast=False):
    """Build a worker command. Pass a session ID from the same client and account."""
    if not model or model.startswith("-") or not effort or effort.startswith("-"):
        raise ValueError("Set the worker model and effort.")
    if session and not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", session):
        raise ValueError("Invalid worker session ID.")
    data = prompt.encode("utf-8")
    if client == "claude":
        # A file tool allowlist excludes Agent and Task.
        tools = "Read,Glob,Grep,Edit,Write" if write else "Read,Glob,Grep"
        argv = ["claude", "-p", "--model", model, "--restricted",
                "--permission-mode", "acceptEdits" if write else "dontAsk",
                "--tools", tools, "--disable-slash-commands", "--strict-mcp-config",
                "--mcp-config", '{"mcpServers":{}}', "--output-format", "stream-json", "--verbose"]
        if effort != "default":
            argv.extend(["--effort", effort])
        if session:
            argv.extend(["--resume", session])
    elif client == "codex":
        argv = ["codex", "exec"]
        if session:
            argv.append("resume")
        argv.extend(["--ignore-user-config", "--json", "-m", model, "--disable", "multi_agent"])
        settings = {"approval_policy": "never",
                    "sandbox_mode": "workspace-write" if write else "read-only",
                    "sandbox_workspace_write.writable_roots": [],
                    "sandbox_workspace_write.exclude_tmpdir_env_var": True,
                    "sandbox_workspace_write.exclude_slash_tmp": True,
                    "sandbox_workspace_write.network_access": False}
        if effort != "default":
            settings["model_reasoning_effort"] = effort
        if fast:
            settings["service_tier"] = "fast"
        argv.extend(["-c", "mcp_servers={}"])
        for key, value in settings.items():
            argv.extend(["-c", f"{key}={json.dumps(value)}"])
        argv.extend([session, "-"] if session else ["-"])
    elif client == "agy":
        # The CLI has no switch to turn off subagents. Treat output as a batch.
        # One refused command, even ls, ends the whole turn. Inside the sandbox commands run freely: no network,
        # nothing in the home folder or .git (tried on macOS). A manager only looks. An unknown key stops the CLI.
        settings = {"permissions": {"deny": ["mcp(*)"]}}
        if not look:
            settings["toolPermission"] = "proceed-in-sandbox"
        if look or sys.platform != "darwin":
            settings["permissions"]["allow"] = [f"command({name})" for name in AGY_READS]
            if not look:
                prompt += ("\n\nIf you use the terminal, prefer these commands, because a refused one ends your work: "
                           + ", ".join(AGY_READS) + ". Your file tools remain available.")
        argv = ["agy", "--no-server", "--sandbox", "--disable-slash-commands",
                "--model", model, "--effort", effort, "--mode", "accept-edits" if write else "plan",
                "--settings", json.dumps(settings), "--input-format", "stream-json",
                "--output-format", "stream-json"]
        if session:
            argv.extend(["--conversation", session])
        argv.extend(["-p", ""])
        data = _agy_input(prompt)
    else:
        raise ValueError("Unknown worker client.")
    return Command(argv, {**os.environ, **(env or {}), "CI": "true"}, data, Path(cwd), client, session or None)


@dataclass
class Result:
    exit_code: int = None
    seconds: float = 0
    message: str = ""
    session: str = None
    usage: tuple = None
    context: tuple = None  # Tokens in the last call and the window, None if unknown.
    reason: str = "exited"
    completed: bool = False
    denied: bool = False
    errors: list = field(default_factory=list)
    stderr: str = ""
    cached: tuple = (0, 0)  # Reads and writes, both included in usage.

    def count(self, client, usage):
        tokens = token_counts(client, usage)
        if tokens:
            inputs, outputs, read, write = tokens
            self.usage, self.cached = (inputs + read + write, outputs), (read, write)

    def billable(self):
        if self.usage and sum(self.usage):
            return (self.usage[0] - sum(self.cached), self.usage[1], *self.cached)


def token_counts(client, usage):
    """Fresh input, output, cache reads and cache writes. Codex includes both caches in input."""
    if not isinstance(usage, dict):
        return None
    fields = ("cached_input_tokens", "cache_write_input_tokens") if client == "codex" else (
        "cache_read_input_tokens", "cache_creation_input_tokens")
    inputs, outputs = usage.get("input_tokens"), usage.get("output_tokens")
    read, write = (usage.get(field, 0) for field in fields)
    if all(type(n) is int and n >= 0 for n in (inputs, outputs, read, write)):
        if client == "codex":
            inputs -= read + write
        if inputs >= 0:
            return inputs, outputs, read, write


def _key(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


class _Events:
    def __init__(self, client, result, heard=None):
        self.client = client
        self.result = result
        self.heard = heard  # Takes the quota that Claude names. Old logs are read without it.
        self.calls = deque(maxlen=6)
        self.pending = {}
        self.last_error = None
        self.error_count = 0
        self.rule = None

    def error(self, error, *, diagnostic=True):
        if not error:
            return
        if diagnostic:
            self.result.errors.append(error)
        if isinstance(error, dict):
            fields = ("code", "type", "message", "error", "exit_code")
            error = {key: error[key] for key in fields if key in error} or error
        key = _key(error)
        self.error_count = self.error_count + 1 if key == self.last_error else 1
        self.last_error = key
        if self.error_count >= 3:
            self.rule = self.rule or "repeated_error"

    def tool(self, name, args, output, error=None):
        if error:
            self.error(error, diagnostic=False)
        else:
            self.error_count = 0
        call = _key((name, args))
        self.calls.append((call, _key(output)))
        recent = list(self.calls)
        if len(recent) >= 4 and recent[-4:] == [recent[-1]] * 4:
            self.rule = self.rule or "repeated_tool"
        calls = [key for key, _ in recent]
        if len(calls) == 6 and calls[0] != calls[1] and calls == calls[:2] * 3:
            self.rule = self.rule or "alternating_tools"

    def codex(self, event, kind):
        result = self.result
        if kind == "thread.started":
            result.session = event.get("thread_id")
        elif kind in ("turn.completed", "turn.failed"):
            result.completed = kind == "turn.completed"
            result.count(self.client, event.get("usage"))
            if not result.completed:
                self.error(event.get("error"))
        elif kind == "item.completed" and isinstance(event.get("item"), dict):
            item = event["item"]
            name = item.get("type")
            if name == "agent_message" and isinstance(item.get("text"), str):
                result.message = item["text"]
            elif name == "command_execution":
                output = item.get("aggregated_output")
                code = item.get("exit_code")
                self.tool(name, item.get("command"), (code, output),
                          {"exit_code": code, "message": output} if code else None)
            elif name == "mcp_tool_call":
                self.tool((item.get("server"), item.get("tool")), item.get("arguments"),
                          (item.get("result"), item.get("error")), item.get("error"))
            elif name == "file_change":
                self.tool(name, item.get("changes"), item.get("status"), item.get("error"))
            elif name == "web_search":
                self.tool(name, item.get("query"), item.get("action"))
            elif name == "error":
                self.error(item.get("message"))

    def claude(self, event, kind):
        result = self.result
        if kind == "result":
            result.completed = event.get("subtype") == "success" and not event.get("is_error")
            result.denied = bool(event.get("permission_denials"))
            result.count(self.client, event.get("usage"))
            models = event.get("modelUsage")
            windows = [row.get("contextWindow") for row in models.values() if isinstance(row, dict)
                       ] if isinstance(models, dict) else []
            if result.context:
                result.context = result.context[0], max((n for n in windows if type(n) is int and n > 0), default=None)
            if isinstance(event.get("result"), str):
                result.message = event["result"]
            if event.get("is_error") or not result.completed:
                self.error(event.get("errors") or event.get("error") or event.get("result"))
        elif kind == "rate_limit_event" and self.heard:
            info = event.get("rate_limit_info")
            self.heard(info)
            if isinstance(info, dict) and info.get("isUsingOverage") is True and not usage_credits.allowed():
                self.rule = self.rule or "credits"
        elif kind in ("assistant", "user") and isinstance(event.get("message"), dict):
            message = event["message"]
            if event.get("error"):
                self.error({"code": event["error"]})
            usage = token_counts(self.client, message.get("usage")) if kind == "assistant" else None
            if usage and (inputs := usage[0] + usage[2] + usage[3]):
                result.context = inputs, None
            texts = []
            for block in message.get("content") or []:
                if not isinstance(block, dict):
                    continue
                if kind == "assistant" and block.get("type") == "text" and isinstance(block.get("text"), str):
                    texts.append(block["text"])
                elif block.get("type") == "tool_use" and isinstance(block.get("id"), str):
                    self.pending[block["id"]] = (block.get("name"), block.get("input"))
                elif block.get("type") == "tool_result" and isinstance(block.get("tool_use_id"), str):
                    call = self.pending.pop(block["tool_use_id"], None)
                    if call:
                        output = block.get("content")
                        self.tool(*call, output, output if block.get("is_error") else None)
            if texts:
                result.message = "\n".join(texts)

    def agy(self, event, kind):
        result = self.result
        if event.get("event") == "result" and isinstance(event.get("result"), dict):
            event, kind = event["result"], "result"
        elif event.get("event"):
            # Progress of a tool or a piece of text. The result repeats what counts, but adds up the tokens of all calls.
            step = event.get("step_update")
            usage = step.get("usage") if isinstance(step, dict) else None
            counts = [usage.get(key, 0) for key in ("input_tokens", "cache_read_tokens")] if isinstance(usage, dict) else []
            if counts and all(type(n) is int and n >= 0 for n in counts) and sum(counts):
                result.context = sum(counts), AGY_WINDOW
            return
        if event.get("status") not in (None, "SUCCESS") and not event.get("error"):
            event = dict(event, error=event["status"])
        result.denied = result.denied or bool(event.get("denied_actions"))
        if kind == "result" or event.keys() & {"response", "result", "denied_actions"}:
            message = event.get("response", event.get("result", event.get("message")))
            error = event.get("error") or event.get("errors")
            if isinstance(message, str):
                result.message = message
            result.completed = not (error or event.get("is_error")) and isinstance(message, str)
            result.count(self.client, event.get("usage"))
            self.error(error or (message if event.get("is_error") else None))
        elif event.get("error") and not kind:
            self.error(event)

    def read(self, line):
        try:
            event = json.loads(line)
        except ValueError:
            return
        if not isinstance(event, dict):
            return
        nested = event.get("result") if isinstance(event.get("result"), dict) else {}
        session = (event.get("session_id") or event.get("conversation_id") or event.get("conversationId")
                   or nested.get("conversation_id"))
        if isinstance(session, str) and session:
            self.result.session = session
        kind = event.get("type")
        if kind == "error":
            self.error(event.get("error") or event)
        if self.client == "codex":
            self.codex(event, kind)
        elif self.client == "claude":
            self.claude(event, kind)
        else:
            self.agy(event, kind)


def _reader(name, pipe, output):
    with pipe:
        try:
            for data in iter(lambda: pipe.read1(65536), b""):
                output.put((name, data))
        finally:
            output.put((name, b""))


def _send_input(pipe, data):
    # The worker may have ended without reading its input.
    with suppress(OSError), pipe:
        pipe.write(data)


class _WindowsJob:
    """Keep the Windows process tree reachable if its leader exits first."""

    def __init__(self, proc):
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        handle, number, boolean = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
        for name, result, args in (
            ("CreateJobObjectW", handle, (ctypes.c_void_p, wintypes.LPCWSTR)),
            ("AssignProcessToJobObject", boolean, (handle, handle)),
            ("QueryInformationJobObject", boolean,
             (handle, ctypes.c_int, ctypes.c_void_p, number, ctypes.c_void_p)),
            ("TerminateJobObject", boolean, (handle, wintypes.UINT)),
            ("CloseHandle", boolean, (handle,)),
        ):
            api = getattr(kernel, name)
            api.restype, api.argtypes = result, args
        self.kernel = kernel
        self.handle = kernel.CreateJobObjectW(None, None)
        if self.handle and not kernel.AssignProcessToJobObject(self.handle, int(proc._handle)):
            self.close()

    def alive(self):
        import ctypes

        # Basic accounting has four 64-bit times followed by four 32-bit counts.
        info = (ctypes.c_uint32 * 12)()
        if self.handle and self.kernel.QueryInformationJobObject(self.handle, 1, info, ctypes.sizeof(info), None):
            return info[10] > 0
        return None

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


def _signal_group(proc, job, hard=False):
    if os.name != "nt":
        # macOS denies a group that has only ended processes.
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL if hard else signal.SIGTERM)
    else:  # Ctrl+Break never reaches a program without a window, so on Windows there is no soft way.
        if not (job and job.handle and job.kernel.TerminateJobObject(job.handle, 1)):
            with suppress(OSError, subprocess.TimeoutExpired):
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], check=False, timeout=2,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        if proc.poll() is None:
            proc.kill()


def _group_alive(proc, job):
    proc.poll()
    if os.name == "nt":
        alive = job.alive() if job else None
        return proc.returncode is None if alive is None else alive
    try:
        os.killpg(proc.pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def _log_file(path):
    if path is None:
        return None
    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    if Path(path).is_symlink():
        raise ValueError("Use a regular worker log file.")
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Use a regular worker log file.")
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        os.ftruncate(fd, 0)
        return os.fdopen(fd, "wb", buffering=0)
    except BaseException:
        os.close(fd)
        raise


def run(spec, *, timeout, quiet_limit=600, on_line=None, log=None, should_stop=None, on_start=None, waiting=None):
    """Stop on a False line callback or poll should_stop each second, even in silence."""
    start = time.monotonic()
    result = Result()
    import live_quota

    def login():
        return live_quota.login_name("claude", (spec.env or os.environ).get("CLAUDE_CONFIG_DIR"))

    account = login() if spec.client == "claude" else None
    events = _Events(spec.client, result, lambda info: live_quota.hear_claude(info, account, login))
    quiet_limit = timeout if spec.client == "agy" else quiet_limit
    output = Queue()
    buffers = {"stdout": b"", "stderr": b""}
    batch = bytearray() if spec.client == "agy" else None
    stderr = []
    proc = job = None
    grace = drain = None
    stopped = False

    def stop(signum, frame):
        nonlocal stopped
        stopped = True

    handlers = {}
    log_file = _log_file(log)
    try:
        if current_thread() is main_thread():
            for signum in (signal.SIGINT, signal.SIGTERM):
                handlers[signum] = signal.signal(signum, stop)
        options = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW} if os.name == "nt"
                   else {"start_new_session": True})
        try:
            proc = subprocess.Popen(spec.argv, cwd=spec.cwd, env=spec.env, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options)
        except OSError as error:
            codes = {errno.ENOENT: "launch_config", errno.ENOEXEC: "launch_config",
                     errno.EACCES: "launch_denied", errno.EPERM: "launch_denied"}
            result.errors.append({"code": codes.get(error.errno, "launch_failed")})
            return result
        if os.name == "nt":
            job = _WindowsJob(proc)
        if on_start and not on_start(proc.pid):
            result.reason = "killed"
            proc.stdin.close()
            proc.stdout.close()
            proc.stderr.close()
            return result
        for name in buffers:
            Thread(target=_reader, args=(name, getattr(proc, name), output), daemon=True).start()
        Thread(target=_send_input, args=(proc.stdin, spec.stdin), daemon=True).start()
        last_output = start
        next_poll = start + 1
        while True:
            now = time.monotonic()
            if grace is None:
                if should_stop and not stopped and now >= next_poll:
                    next_poll = now + 1
                    if should_stop():
                        stopped = True
                    elif waiting and waiting():  # Time spent answering the panel is not client silence.
                        last_output = now
                        timeout += 1
                if stopped:
                    result.reason = "killed"
                elif now >= start + timeout:
                    result.reason = "timeout"
                elif now >= last_output + quiet_limit:
                    result.reason = "quiet"
                elif events.rule and spec.client != "agy":
                    result.reason = events.rule
                elif not buffers:
                    # Both readers have finished. Only the process can wake us now.
                    try:
                        proc.wait(timeout=0.05)
                    except subprocess.TimeoutExpired:
                        continue
                    break
                if result.reason != "exited":
                    _signal_group(proc, job)
                    grace = now + STOP_GRACE
            elif not _group_alive(proc, job) and not buffers:
                proc.wait()
                break
            elif drain is None and now >= grace:
                _signal_group(proc, job, hard=True)
                proc.wait()
                drain = now + 0.25
            try:
                name, data = output.get(timeout=0.05)
            except Empty:
                # Detached processes can keep a pipe open after the group exits.
                if drain is not None and time.monotonic() >= drain:
                    break
                continue
            if data:
                last_output = time.monotonic()
                if log_file:
                    log_file.write(data)
                if batch is not None and name == "stdout":
                    batch.extend(data)
                lines = (buffers[name] + data).split(b"\n")
                buffers[name] = lines.pop()
            else:
                tail = buffers.pop(name)
                lines = [tail] if tail else []
            for raw in lines:
                line = raw.decode("utf-8", errors="replace").rstrip("\r")
                if name == "stderr":
                    stderr.append(line)
                    if re.match(r"\s*(?:error\b|fatal\b|HTTP [45]\d\d\b)", line, re.I):
                        events.error(line, diagnostic=False)
                elif batch is None:
                    events.read(line)
                if grace is None and not stopped and on_line is not None and on_line(line) is False:
                    stopped = True
        result.exit_code = proc.returncode
        if result.reason == "exited" and (result.exit_code < 0 or result.exit_code == 0xC000013A):
            result.reason = "killed"
        if batch:
            text = batch.decode("utf-8", errors="replace")
            try:
                json.loads(text)
            except ValueError:
                for line in text.splitlines():
                    events.read(line)
            else:
                events.read(text)
        result.stderr = "\n".join(stderr)
        return result
    finally:
        if proc is not None and proc.returncode is None:
            _signal_group(proc, job)
            deadline = time.monotonic() + STOP_GRACE
            while _group_alive(proc, job) and time.monotonic() < deadline:
                time.sleep(0.05)
            if _group_alive(proc, job):
                _signal_group(proc, job, hard=True)
            proc.wait()
        if job:
            job.close()
        for signum, handler in handlers.items():
            signal.signal(signum, handler)
        if log_file:
            log_file.close()
        result.seconds = time.monotonic() - start


_KINDS = {
    "ok": "Worker finished.",
    "quota": "Usage quota is exhausted.",
    "rate": "Requests are temporarily limited.",
    "login": "Worker sign-in failed.",
    "network": "Worker network request failed.",
    "server": "Worker server is unavailable.",
    "context": "The input is too long.",
    "config": "Check the worker installation, model and options.",
    "denied": "Worker permission was denied.",
    "stuck": "Worker stopped making progress.",
    "timeout": "Worker reached its time limit.",
    "killed": "Worker was stopped.",
    "failed": "Worker failed.",
}
_HTTP_STATUS = {"401": "login", "402": "quota", "403": "denied", "429": "rate"}
_CODES = {
    "usage_limit_reached": "quota", "quota_exceeded": "quota", "insufficient_quota": "quota",
    "rate_limit_error": "rate", "rate_limit_exceeded": "rate", "resource_exhausted": "rate",
    "authentication_error": "login", "unauthenticated": "login", "invalid_api_key": "login",
    "overloaded_error": "server", "server_error": "server", "internal_error": "server",
    "context_length_exceeded": "context", "model_not_found": "config", "launch_config": "config",
    "permission_denied": "denied", "permission_error": "denied", "launch_denied": "denied",
}
_MESSAGES = {
    "quota": r"\b(?:usage|weekly|daily|five.hour|5.hour|model.specific) (?:usage )?limit (?:has been )?"
             r"(?:reached|exceeded)"
             r"|\b(?:hit|reached) (?:your|the) (?:\w+[ -])?(?:usage )?limit\b"
             r"|\b(?:(?:daily|weekly|usage) quota (?:is )?(?:exceeded|exhausted)|insufficient (?:quota|credits)"
             r"|balance depleted|credit balance is too low|exceeded your current quota"
             r"|out of (?:AI |extra )?(?:credits|usage))\b",
    "rate": r"\brate.limit(?:ed| exceeded| reached| error)?\b|too many requests|temporarily limiting requests"
            r"|slow down and try again",
    "login": r"\b(?:not logged in|please (?:log|sign) in|unauthori[sz]ed|invalid api key|authentication failed)\b",
    "network": r"\b(?:connection (?:reset|refused|failed|timed out)|econnreset|econnrefused|"
               r"dns (?:error|failed|lookup failed)|network (?:error|unreachable)"
               r"|failed to (?:connect|resolve host))\b",
    "server": r"\b(?:server (?:error|overloaded|unavailable)|bad gateway|service unavailable|overloaded_error)\b",
    "context": r"\b(?:context[_ ]length|context window|maximum context|prompt is too long|input is too long)\b",
    "config": r"\b(?:unknown|unrecogni[sz]ed|invalid|unsupported) (?:model|option|flag|argument)\b"
              r"|\bmodel\b[^\n]*\bnot found\b"
              r"|\bunexpected argument\b|\bmodel_not_found\b|\brequires? usage credits\b|\b(?:credits_required|model_requires_usage_credits)\b",
    "denied": r"\b(?:permission denied|access denied|operation not permitted|forbidden)\b",
}
_RESET = re.compile(r"\b(?:resets?(?: at| in)?|try again (?:at|after|in))\s*[:=]?\s*([^\n;]+)", re.I)


def _status(value):
    code = str(value)
    return _HTTP_STATUS.get(code) or ("server" if re.fullmatch(r"5\d\d", code) else None)


def _diagnostics(error):
    if isinstance(error, list):
        for item in error:
            yield from _diagnostics(item)
    elif isinstance(error, dict):
        yield error
        for key in ("error", "errors", "details"):
            yield from _diagnostics(error.get(key))
    elif isinstance(error, str):
        yield {"message": error}


def _error_kind(row):
    for key in ("code", "type", "status", "status_code", "http_status"):
        value = row.get(key)
        kind = _CODES.get(str(value).lower()) or _status(value)
        if kind:
            return kind
    return None


def classify(result):
    """Return a failure class and a short sentence based on error output."""
    kind = {"quiet": "stuck", "repeated_tool": "stuck", "repeated_error": "stuck",
            "alternating_tools": "stuck", "timeout": "timeout", "killed": "killed"}.get(result.reason)
    if result.reason == "credits":
        return "quota", "Claude went on with usage credits, and Quebee may not spend them."
    if not kind and result.denied:
        kind = "denied"
    if not kind and result.exit_code == 0 and result.completed:
        kind = "ok"
    if kind:
        return kind, _KINDS[kind]
    fields = list(_diagnostics(result.errors))
    message = "\n".join([*(str(row.get("message", "")) for row in fields), result.stderr])
    reset = next((str(row[key]) for row in fields for key in ("resets_at", "reset_at", "reset_time")
                  if row.get(key) is not None), None)
    kind = next((value for value in map(_error_kind, reversed(fields)) if value), None)
    # A provider can report an exhausted window as a 429 with a long reset hint.
    reset_match = _RESET.search(message)
    limit_reset = reset or (reset_match and "reset" in reset_match[0].lower())
    if kind in (None, "rate") and (re.search(_MESSAGES["quota"], message, re.I) or limit_reset and (
            kind == "rate" or re.search(r"\b(?:limit|quota|429|resource_exhausted)\b", message, re.I))):
        kind = "quota"
    if not kind:
        status = re.search(r"\b(?:HTTP(?:/\d(?:\.\d)?)?|status(?: code)?|API error)\s*[:=]?\s*([45]\d\d)\b",
                           message, re.I)
        if status:
            kind = _status(status[1])
    if not kind:
        kind = next((key for key, pattern in _MESSAGES.items() if re.search(pattern, message, re.I)), "failed")
    if kind == "quota":
        reset = reset or (reset_match[1].strip().rstrip(".") if reset_match else None)
        if reset:
            reset = "".join(c for c in reset[:100] if c.isprintable())
            return kind, f"Usage quota is exhausted. Reset time is {reset}."
    return kind, _KINDS[kind]


class Step(NamedTuple):
    action: str
    delay: int = None


def next_step(kind, attempt, *, wrote):
    """Choose a step. Attempt is the number of retries already made."""
    if kind == "denied":
        return Step("ask")
    if kind in ("network", "server", "rate", "quota", "login", "config", "context", "stuck", "timeout"):
        if wrote:
            return Step("continue")
        if kind in ("network", "server", "rate") and 0 <= attempt < 3:
            return Step("retry", (10, 20, 40)[attempt])
        return Step("other_lane")
    return Step("stop")


def _rest_rows(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def rest(ws, pool, kind):
    path = safe_output(Path(ws), REST_FILE)
    if kind not in REST_KINDS and not path.exists():
        return
    with state_lock(path):
        rows = _rest_rows(path)
        previous = rows.get(pool, {})
        row = dict(previous)
        if kind == "ok":
            row = {}
        elif kind in REST_KINDS:
            row["count"] = min(2, row.get("count", 0) + 1)
            if row["count"] == 2:
                row["until"] = time.time() + 900
        else:
            row.pop("count", None)
            if row.get("until", 0) <= time.time():
                row = {}
        if row != previous:
            if row:
                rows[pool] = row
            else:
                rows.pop(pool)
            write_atomic(path, json.dumps(rows, sort_keys=True) + "\n")


def resting(ws, pool, now):
    path = safe_output(Path(ws), REST_FILE)
    now = now.timestamp() if isinstance(now, datetime) else now
    return _rest_rows(path).get(pool, {}).get("until", 0) > now
