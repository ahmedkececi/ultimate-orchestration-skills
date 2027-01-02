"""Fresh quota readings: live questions to Codex and Gemini, and how often each account may be asked.

No reading asks a model. The notes are per computer, so that several panels and projects do not ask twice.
"""

import hashlib
import json
import os
import queue
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack, suppress
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import codex_pool
import read_quota
import resolve_lanes as lanes
import runners
import shared_quota
from state_lock import file_mutex
import usage_credits

# Seconds between two questions: after the account was used on this computer, and without use.
GAP = {"codex": 15, "gemini": 8, "claude": 5}
IDLE = {"codex": 60, "gemini": 60, "claude": 120}
OFFLINE = 15
PRESSED = 5  # Seconds. When the user asks for a reading, a younger one is new enough.
AGAIN = 30  # One more look when the last question came right after the use: the provider may count late.
REFUSED = {"codex": 30, "gemini": 40, "claude": 120}  # The first pause after a refusal. It doubles up to four times this.
# Claude answers about eight quick questions and then one in two minutes. So questions are saved up without use:
# up to BURST, one every REFILL seconds. The last SPARE ones are only for a nearly used up quota.
BURST, REFILL, SPARE = 6, 120, 2
TIMEOUT = 12
NO_ANSWER = (OSError, ValueError, LookupError, TypeError, AttributeError, RecursionError, queue.Empty,
             subprocess.SubprocessError)


def _path(login):
    digest = hashlib.sha256(login.encode("utf-8")).hexdigest()[:16]
    return shared_quota._path().with_name("live-quota") / (digest + ".json")


def _read(login):
    try:
        data = json.loads(_path(login).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _write(login, data):
    with suppress(OSError, ValueError):  # Without notes the reading still counts.
        path = _path(login)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        lanes._write_json_atomic(path, data)


# --- How often ---------------------------------------------------------------------------------------------------------

def _number(data, key, default):
    value = data.get(key)
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 1e12 else default


def _changed(key, value):
    before = _read(key).get("name")
    name = shared_quota._digest(value)
    if before != name:
        _write(key, {"name": name})
    return before not in (None, name)


def switched(project, login):
    """Projects can change folders. A sign-in in the same folder is shared by all projects."""
    folder = login.rpartition("|")[0]
    moved = _changed("folder|" + project, folder)
    return _changed("login|" + folder, login) or moved


@lru_cache(maxsize=32)
def _prune(folder, day, current):
    """Check at most daily for old, unclaimed cache entries. Leave mutex sidecars in place."""
    cutoff = (day - 30) * 86400
    with suppress(OSError):
        if folder.is_symlink():
            return
        old = [p for p in folder.glob("*.json") if re.fullmatch(r"[0-9a-f]{16}", p.stem)
               and not p.is_symlink() and p.stat().st_mtime < cutoff]
        if not old:
            return
        import logins

        active = {current, *(logins.name_of(row) for row in logins.find())}
        keep = {_path(prefix + login) for login in active for prefix in ("", "reading|", "limits|")}
        keep.update(_path("login|" + login.rpartition("|")[0]) for login in active)
        for path in old:
            if path in keep:
                continue
            with suppress(OSError), file_mutex(path.with_suffix(".lock"), timeout_sec=0):
                if path.stat().st_mtime < cutoff:
                    path.unlink()


def due(login, project=None, now=False):
    """Whether this account may be asked now. If so, the question counts from now on. `now` means that the user asks for it."""
    try:
        path = _path(login)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _prune(path.parent, int(time.time() // 86400), login)
        with file_mutex(path.with_suffix(".lock"), timeout_sec=0 if login.startswith("gemini|") else 2):
            return _due(login, project is not None and switched(project, login), now)
    except TimeoutError:
        return not login.startswith("gemini|")  # Another panel is asking Gemini.
    except OSError:
        return True  # Without a place for notes there is no pace.


def _due(login, force=False, now=False):
    provider, data, clock = login.partition("|")[0], _read(login), time.time()
    asked, used = _number(data, "tried", 0), activity(login)
    new = used > asked
    soon = new or used > asked - 3
    gap = _number(data, "wait", 0) or (GAP[provider] if new else AGAIN if soon else IDLE[provider])
    elapsed = clock - asked
    if now and not force:  # After a refusal the provider still gets a short rest.
        if 0 <= elapsed < (min(60, _number(data, "wait", 0)) or PRESSED):
            return False
        force = True
    if provider == "gemini" and data.get("acp") == asked and 0 <= elapsed < GAP[provider]:
        return False  # Even a project that just switched to this login has its new answer.
    if not force and 0 <= elapsed < gap:
        return False
    if provider == "claude":
        saved = min(BURST, _number(data, "saved", BURST) + max(0, clock - _number(data, "counted", clock)) / REFILL)
        # After a long pause without a question one is always allowed.
        needed = BURST - 1 if not soon else 1 if _number(data, "top", 0) >= 80 else 1 + SPARE
        expired = "expired" in data  # Then Claude was not asked, only the sign-in was looked up.
        if not force and not expired and 0 <= elapsed < 2 * REFILL and saved < needed:
            return False
        data.update(saved=saved if expired else max(0, saved - 1), counted=clock)
    _write(login, {**data, "tried": clock})
    return True


def expired(login):
    """When Quebee last saw that the sign-in of this account has expired, or 0. A newer reading makes it history."""
    return _number(_read(login), "expired", 0)


def failed(login):
    """When the last question about this account got no answer, or 0."""
    return _number(_read(login), "failed", 0)


def note(login, value, *, tried=None, sign_in=None):
    """Remember how the question went without waiting for another panel."""
    with suppress(OSError):
        _path(login).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with suppress(OSError), file_mutex(_path(login).with_suffix(".lock"), timeout_sec=0):
        provider, data = login.partition("|")[0], _read(login)
        for key in ("expired", "failed"):
            data.pop(key, None)
        if value is None:
            data["failed"] = time.time()
        if sign_in:
            data["expired"] = time.time()
        if sign_in == "expired":  # Nobody refused anything. A look at the sign-in costs no question, so look again soon.
            data["wait"] = AGAIN
        elif value is None:
            first = REFUSED[provider]
            data.update(wait=min(4 * first, max(first, 2 * _number(data, "wait", 0))), saved=0)
        else:
            data.update(wait=0, top=max((pct for pct in value if pct is not None), default=0))
        if tried is not None:
            data["tried"] = tried
        _write(login, data)


# --- Use on this computer ----------------------------------------------------------------------------------------------

def _files(login, listing=Path.glob):
    """Files that grow while a client works with this login: terminal, desktop app or a worker of Quebee."""
    provider, folder, _ = login.split("|", 2)
    home = Path(folder) if folder else Path.home()
    if provider == "codex":
        days = (datetime.now() - timedelta(days=n) for n in (0, 1))
        for day in days:
            yield from listing(home / f"sessions/{day:%Y/%m/%d}", "*.jsonl")
    elif provider == "claude":
        for project in listing((home if folder else home / ".claude") / "projects", "*/"):
            yield from listing(project, "*.jsonl")
    else:
        for name in ("antigravity-cli", "antigravity"):
            for path in listing(home / ".gemini" / name / "conversations", "*.db*"):
                if path.name.endswith((".db", ".db-wal")):  # Readers change the shared memory file too.
                    yield path


def activity(login):
    """When a client last worked with this login on this computer, in seconds since 1970."""
    latest = 0
    with suppress(OSError, ValueError):
        for path in _files(login):
            with suppress(OSError):
                latest = max(latest, path.stat().st_mtime)
    return latest


class Watch:
    """Notice quota use without listing every session folder on each pass."""

    MARKS = {"codex": b'"rate_limits"', "claude": b'"usage"'}
    WINDOWS = os.name == "nt"

    def __init__(self):
        self.known, self.folders, self.connections = {}, {}, {}
        self.used, self.readings = set(), set()

    def _list(self, folder, pattern):
        stamp = self._stamp(folder)
        old, paths = self.folders.get(folder, (None, ()))
        if old != stamp:
            paths = tuple(folder.glob(pattern)) if stamp != (0, 0) else ()
            self.folders[folder] = stamp, paths
        return paths

    def news(self, logins):
        """The providers used since the last call, and "" when another program has a new reading."""
        self.used, self.readings = set(), set()
        known = {}
        for login in logins:
            provider = login.partition("|")[0]
            mark = self.MARKS.get(provider)
            reading = _path("reading|" + login)
            with suppress(OSError, ValueError):
                for path in (reading, *_files(login, self._list)):
                    new = self._stamp(path)
                    if self.WINDOWS and path.name.endswith(".db-wal"):
                        new = self._version(path, new)
                    known[path] = new
                    old = self.known.get(path, (0, 0) if self.known else new)
                    if new == old or new == (0, 0):
                        continue
                    if path == reading:
                        self.readings.add(login)
                    elif not mark or self._has(path, mark, old[0], new[0]):
                        self.used.add(login)
        self.known = known
        for path in self.connections.keys() - known.keys():
            self.connections.pop(path).close()
        return {login.partition("|")[0] for login in self.used} | ({""} if self.readings else set())

    def close(self):
        for db in self.connections.values():
            db.close()
        self.connections.clear()

    def _version(self, wal, stamp):
        # A checkpoint can reuse the WAL without changing its size. Compare on the same connection.
        db = self.connections.get(wal)
        try:
            if db is None:
                path = wal.with_name(wal.name[:-4])
                db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0, check_same_thread=False)
            version = db.execute("PRAGMA data_version").fetchone()[0]
            self.connections[wal] = db
            return stamp[0], version
        except sqlite3.Error:
            if db:
                db.close()
            self.connections.pop(wal, None)
            return stamp

    def _stamp(self, path):
        try:
            if self.WINDOWS and path.suffix == ".jsonl":
                with path.open("rb", buffering=0) as stream:
                    return stream.seek(0, os.SEEK_END), 0
            row = path.stat()
            return row.st_size, row.st_mtime_ns
        except OSError:
            return 0, 0

    @staticmethod
    def _has(path, mark, start, end):
        with suppress(OSError), path.open("rb") as stream:
            limit = 4_000_000
            if start >= end:
                start = 0  # A shorter file is new.
            elif start:
                # The previous append may have left a mark anywhere in its unfinished line.
                stream.seek(start - 1)
                if stream.read(1) != b"\n":
                    stream.seek(max(0, start - limit))
                    start -= len(stream.read(min(start, limit)).rpartition(b"\n")[2])
                start = max(start, end - limit)
            else:
                start = max(0, end - limit)
            stream.seek(start)
            return mark in stream.read(min(limit, end - start)).rpartition(b"\n")[0]
        return False


# --- Readings ----------------------------------------------------------------------------------------------------------

def publish(login, reading):
    """Keep a reading for the other projects and panels, and return the newest one that is known."""
    at = lanes._quota_time(reading.get("source_time"))
    with suppress(OSError):
        path = _path("reading|" + login)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        stream = reading.get("origin") == "stream"
        with file_mutex(path.with_suffix(".lock"), timeout_sec=0 if stream else 2):
            known = _read("reading|" + login)
            if stream:
                reading = {**reading, "plan": known.get("plan"), "extra_windows": known.get("extra_windows") or {},
                           **usage_credits.heard(known, reading.get("extra_windows"), reading.get("source_time"))}
            elif not reading.get("models_at") and reading.get("plan") == known.get("plan"):
                reading = {**reading, **usage_credits.heard(known, None, None)}
            old = lanes._quota_time(known.get("source_time"))
            if at and old and at < old <= datetime.now(timezone.utc):
                if str(reading.get("models_at", "")) > str(known.get("models_at", "")):
                    # Claude named newer percentages while the full answer was on its way. What the plan includes still counts.
                    known = {**known, **{key: reading[key] for key in usage_credits.KEPT if key in reading}}
                    _write("reading|" + login, known)
                return known
            if at:
                _write("reading|" + login, reading)
    return reading


def heard(login):
    """The last reading of this computer, without a question."""
    return _read("reading|" + login) or None


def nearby(login, local=None):
    """The newest reading that needs no question: from local files, or the last one of this computer."""
    try:
        return local() if local else heard(login)
    except read_quota.QuotaError as error:
        if error.kind in ("quota", "sentinel"):  # A refusal is news. A missing log is not: the answer may be on its way.
            raise
        return None


def paced(login, read, local=None, current=None, project=None, now=False):
    """Read an account when its turn has come. Else take what is nearby.

    `current` names the login again after the question. Someone may have signed in with another account meanwhile.
    """
    if not due(login, project, now):
        return nearby(login, local)
    started = time.monotonic()
    value = sign_in = None
    try:
        reading = read()
        sign_in = reading.get("sign_in")
        at = lanes._quota_time(reading.get("source_time"))
        if at and abs(datetime.now(timezone.utc) - at) < timedelta(seconds=60):
            value = [reading.get("five_hour_pct"), reading.get("weekly_pct")]
        return publish(login, reading) if not current or current() == login else None
    except read_quota.QuotaError as error:
        sign_in = {"auth_expired": "expired", "auth_not_renewed": "not_renewed"}.get(error.kind)
        if error.kind == "network_error":
            with suppress(OSError), file_mutex(_path(login).with_suffix(".lock"), timeout_sec=0):
                data = _read(login)
                # A timeout can still cost a question. Only a quick failure gives it back.
                if login.startswith("claude|") and time.monotonic() - started < 2:
                    data["saved"] = min(BURST, _number(data, "saved", 0) + 1)
                _write(login, {**data, "tried": time.time(), "wait": OFFLINE})
            login = None
        raise
    finally:
        if login:
            note(login, value, sign_in=sign_in)


def hear_claude(info, login, current):
    """Claude Code names both percentages with its answers. That is the freshest reading and costs no question.

    `login` is the account that Claude started with, `current` names the account of now.
    """
    with suppress(LookupError, TypeError, AttributeError, ValueError):
        _claude_said({name: {"utilization": round(row["utilization"] * 100, 1), "resets_at": row.get("resetsAt")}
                      for name, row in info["unifiedWindows"].items() if name in ("five_hour", "seven_day", usage_credits.STREAM)}, login, current)


def hear_session(limits):
    """The same from an open chat, through hooks/panel.ts.

    The Claude app can be signed in with another account than this folder. Its week then ends at another time.
    """
    login = login_name("claude")
    with suppress(LookupError, TypeError, AttributeError, ValueError):
        windows = {row["kind"]: {"utilization": row["percentUsed"], "resets_at": row.get("resetsAt")} for row in limits}
        ends = lanes._quota_time(windows["seven_day"]["resets_at"])
        known = lanes._quota_time(_read("reading|" + login).get("weekly_resets_at"))
        if not ends or not known or known > datetime.now(timezone.utc) and abs(ends - known) > timedelta(minutes=10):
            return
        _claude_said({name: windows[name] for name in ("five_hour", "seven_day")}, login, lambda: login_name("claude"))


def _claude_said(windows, login, current):
    now = datetime.now(timezone.utc)
    found = read_quota._parse_claude_utilization(windows, now)
    if not found or found["five_hour_pct"] is None or found["weekly_pct"] is None or current() != login:
        return
    stamp = lanes.format_iso_precise(now)
    publish(login, {**found, "source": "claude", "origin": "stream", "provider": "claude",
                    "source_time": stamp, "observed_at": stamp, "age_minutes": 0.0, "stale": False})
    # Whether the plan includes a model is only on the usage page, so ask there from time to time.
    due_now = usage_credits.ask(_read("reading|" + login), now)
    note(login, [found["five_hour_pct"], found["weekly_pct"]], tried=None if due_now else time.time())


def login_name(provider, home=None):
    """One name for a login in all projects. Another account in the same folder gets another name."""
    if provider == "codex":
        return codex_login(home)
    if provider == "gemini":
        daemon = os.environ.get("GEMINI_DAEMON_DIR", "")
        prefix = f"gemini|{home or ''}|{daemon}"
        login = prefix + _google_sign_in(home)
        previous = prefix + _legacy_google_sign_in(home)
        if previous != login:
            for key in ("", "reading|"):
                path = _path(key + login)
                if not path.exists() and _path(key + previous).is_file():
                    with suppress(OSError), file_mutex(path.with_suffix(".lock"), timeout_sec=0):
                        if not path.exists() and (saved := _read(key + previous)):
                            _write(key + login, saved)
        return login
    folder = home or os.environ.get("CLAUDE_CONFIG_DIR")
    try:
        data = json.loads((Path(folder or Path.home()) / ".claude.json").read_text(encoding="utf-8-sig"))
        account = data["oauthAccount"]["accountUuid"]
    except (OSError, ValueError, LookupError, TypeError, RecursionError):
        account = ""
    return f"claude|{folder or ''}|{account}"


# --- Gemini ----------------------------------------------------------------------------------------------------------

def _google_sign_in(home):
    """Use the active account when available, otherwise the login folder is the identity."""
    root = Path(home or Path.home()) / ".gemini"
    for folder in (root, root / "antigravity-cli", root / "antigravity"):
        with suppress(OSError, ValueError, LookupError, TypeError, RecursionError):
            account = json.loads((folder / "google_accounts.json").read_text(encoding="utf-8-sig"))["active"]
            if isinstance(account, str) and account.strip():
                return shared_quota._digest(account.strip().casefold())
    return ""


def _legacy_google_sign_in(home):
    """Recognize v4.8.0 notes while the old file metadata is still available."""
    root = Path(home or Path.home()) / ".gemini"
    marks = []
    for folder in (root, root / "antigravity-cli", root / "antigravity"):
        with suppress(OSError):
            for path in folder.iterdir():
                if any(word in path.name.lower() for word in ("auth", "account", "credential", "token", "login")):
                    row = path.stat()
                    marks.append((str(path), row.st_ino, row.st_mtime_ns, row.st_size))
    return shared_quota._digest(str(sorted(marks))) if marks else ""


def _guard():
    """The panel's pipe closes even on a crash. Kill the whole client group, including a hung client."""
    options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    with subprocess.Popen(sys.argv[1:], stdin=subprocess.PIPE, **options) as process:
        job = runners._WindowsJob(process) if os.name == "nt" else None

        def forward():
            with suppress(OSError):
                while data := os.read(0, 65536):
                    process.stdin.write(data)
                    process.stdin.flush()
            runners._signal_group(process, job, hard=True)

        threading.Thread(target=forward, daemon=True).start()
        process.wait()
        if runners._group_alive(process, job):
            runners._signal_group(process, job, hard=True)
        if job:
            job.close()


class _Session:
    """One ACP session, with only its advertised quota command available."""

    def __init__(self, home, cwd, lines):
        client = read_quota.find_agy()
        if not client:
            raise FileNotFoundError
        self.lines, self.offered, self.session, self.number = lines, set(), None, 0
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-B", __file__, client, "acp"], env=dict(os.environ, HOME=str(home), CI="true"),
            cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            **({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}))
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self):
        with suppress(OSError), self.process.stdout as stream:
            for line in stream:
                self.lines.put(line)
        self.lines.put(None)

    def close(self):
        with suppress(OSError):
            self.process.stdin.close()
        self.process.wait()

    def _receive(self, deadline, chunks):
        line = self.lines.get(timeout=max(0, deadline - time.monotonic()))
        if not line or time.monotonic() > deadline:
            raise ValueError
        row = json.loads(line)
        if "method" in row and "id" in row:
            raise ValueError  # No requests for tools or permissions.
        if row.get("method") == "session/update":
            params = row["params"]
            sid, update = params["sessionId"], params["update"]
            if update["sessionUpdate"] == "available_commands_update":
                self.offered.discard(sid)
                if any(c["name"] in ("usage", "/usage") for c in update["availableCommands"]):
                    self.offered.add(sid)
            elif sid == self.session and update["sessionUpdate"] == "agent_message_chunk":
                chunks.append(update["content"]["text"])
        return row

    def _ask(self, method, deadline, **params):
        self.number += 1
        message = dict(jsonrpc="2.0", id=self.number, method=method, params=params)
        self.process.stdin.write((json.dumps(message) + "\n").encode())
        self.process.stdin.flush()
        chunks = []
        while True:
            row = self._receive(deadline, chunks)
            if row.get("id") == self.number:
                if "error" in row:
                    raise ValueError
                return row["result"], "".join(chunks)

    def start(self, cwd):
        deadline = time.monotonic() + TIMEOUT
        self._ask("initialize", deadline, protocolVersion=1, clientCapabilities={})
        answer, _ = self._ask("session/new", deadline, cwd=str(Path(cwd).resolve()), mcpServers=[])
        self.session = answer["sessionId"]
        if not isinstance(self.session, str) or not self.session:
            raise ValueError
        while self.session not in self.offered:
            self._receive(deadline, [])

    def usage(self):
        deadline = time.monotonic() + TIMEOUT
        while not self.lines.empty():  # Commands can change between questions.
            self._receive(deadline, [])
        if self.session not in self.offered:
            raise ValueError
        answer, text = self._ask("session/prompt", deadline, sessionId=self.session, prompt=[dict(type="text", text="/usage")])
        if answer.get("stopReason", "end_turn") != "end_turn":
            raise ValueError
        return read_quota.parse_agy_usage(text, datetime.now(timezone.utc))


class Gemini(threading.Thread):
    """One panel's questions for one login. Only the worker waits for the client."""

    def __init__(self, login, update):
        super().__init__(daemon=True)
        self.login, self.update = login, update
        self.home = login.split("|", 2)[1] or None
        self.lines, self.wake = queue.Queue(), threading.Event()
        self.stopped, self.failed = False, False
        self.session, self.asked = None, float("-inf")
        self.used()

    @staticmethod
    def paused(login):
        return _number(_read(login), "retry_acp", 0) > time.time()

    def used(self):
        self.last = time.monotonic()
        self.wake.set()

    def stop(self):
        self.stopped = True
        self.lines.put(None)
        self.wake.set()

    def current(self):
        return not self.stopped and login_name("gemini", self.home) == self.login

    def _question(self, stack):
        # The ordinary reader uses the same lock and time. A failed ACP attempt leaves its turn free.
        try:
            with file_mutex(_path(self.login).with_suffix(".lock"), timeout_sec=0):
                data = _read(self.login)
                if _number(data, "retry_acp", 0) > time.time():
                    self.failed = True
                    return
                if 0 <= time.time() - _number(data, "tried", 0) < 1:
                    self.asked = time.monotonic()
                    return
                if self.session is None:
                    cwd = stack.enter_context(tempfile.TemporaryDirectory())
                    self.session = _Session(self.home or Path.home(), cwd, self.lines)
                    stack.callback(self.session.close)
                    self.session.start(cwd)
                if not self.current():
                    return
                self.asked, tried = time.monotonic(), time.time()
                reading = self.session.usage()
                if not self.current():
                    return
                publish(self.login, reading)
                _write(self.login, {**data, "tried": tried, "acp": tried, "wait": 0})
        except TimeoutError:
            self.asked = time.monotonic()  # Another panel took this turn.
            return
        self.update(self.login)

    def run(self):
        with ExitStack() as stack:
            while not self.failed:
                self.wake.clear()
                if not self.current():
                    return
                last = self.last
                due_at = next((last + gap for gap in (0, 1, 3) if last + gap > self.asked), last + 120)
                if self.wake.wait(max(due_at, self.asked + 1) - time.monotonic()):
                    continue
                if time.monotonic() >= last + 120 or not self.current():
                    return
                try:
                    self._question(stack)
                except (OSError, ValueError, LookupError, TypeError, AttributeError, RecursionError, OverflowError,
                        queue.Empty, subprocess.SubprocessError):
                    if self.current():
                        with suppress(OSError), file_mutex(_path(self.login).with_suffix(".lock"), timeout_sec=0):
                            _write(self.login, {**_read(self.login), "retry_acp": time.time() + 600})
                        self.failed = True
                    return


# --- Codex -----------------------------------------------------------------------------------------------------------

def codex_login(home):
    return f"codex|{Path(home).resolve()}|{read_quota._auth_json_account_id(home) or ''}"


def saved_codex(home, now):
    """The last live answer as a row of a session log: (time, limits, account)."""
    row = _read("limits|" + codex_login(home))
    account = read_quota._auth_json_account_id(home)
    at = lanes._quota_time(row.get("at"))
    if account and row.get("account") == account and at and at <= now and isinstance(row.get("limits"), dict):
        return at, row["limits"], account
    return None


def _signed_in(home):
    """An API key has no such quota."""
    try:
        return bool(json.loads((Path(home) / "auth.json").read_text(encoding="utf-8-sig"))["tokens"]["access_token"])
    except (OSError, ValueError, LookupError, TypeError, RecursionError):
        return False


class Unanswered(ValueError):
    """Codex got the request, but nobody can tell what it did with it."""


def _frames(stream):
    """Read the messages of a WebSocket (RFC 6455) after its greeting."""
    while stream.readline() not in (b"\r\n", b""):
        pass
    yield b"{}"  # The server drops what comes before its greeting.
    message = b""
    while len(head := stream.read(2)) == 2:
        size = head[1] & 127
        if size > 125:
            size = int.from_bytes(stream.read(2 if size == 126 else 8), "big")
        data = stream.read(size)
        if head[0] & 15 > 2:  # Not a part of a message.
            continue
        message += data
        if head[0] & 128:
            yield message
            message = b""


def _frame(data):
    size = len(data)
    long = b"" if size < 126 else size.to_bytes(2 if size < 65536 else 8, "big")
    return bytes([129, 128 | (size if not long else 126 if len(long) == 2 else 127)]) + long + bytes(4) + data  # The mask is zero.


def codex_request(home, method, params, *, experimental=False, env=None, shared=False, first=None, until=None):
    """Ask Codex over a pipe, so other programs cannot read the request in the list of processes.

    "shared" asks the server that Codex in a terminal shares with other programs, which holds the open chats.
    "first" is a method with its parameters that opens the chat of the request. "until" waits for that event after the answer.
    """
    process = subprocess.Popen(
        [codex_pool._resolve_codex_bin("codex"), "app-server", *(["proxy"] if shared else [])], cwd=Path.home(),
        env={**(os.environ if env is None else env), "CODEX_HOME": str(home)},
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        **({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}))
    lines = queue.Queue()

    def listen():
        with suppress(OSError, ValueError), process.stdout as stream:
            for line in _frames(stream) if shared else stream:
                lines.put(line.decode("utf-8", "replace"))
        lines.put(None)

    def send(message):
        data = json.dumps(message).encode()
        process.stdin.write(_frame(data) if shared else data + b"\n")
        process.stdin.flush()

    listener = threading.Thread(target=listen, daemon=True)
    listener.start()
    deadline, asked, given, opened = time.monotonic() + TIMEOUT, False, None, None
    try:
        if shared:
            process.stdin.write(b"GET /rpc HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                                b"Sec-WebSocket-Key: dW9zLXVvcy11b3MtdW9zLQ==\r\nSec-WebSocket-Version: 13\r\n\r\n")
            process.stdin.flush()
            lines.get(timeout=TIMEOUT)
        send({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "quebee", "version": "1"},
                                                          "capabilities": {"experimentalApi": experimental}}})
        while True:
            line = lines.get(timeout=max(0, deadline - time.monotonic()))
            if line is None:
                raise ValueError("Codex closed the connection.")
            answer = json.loads(line)
            if answer.get("id") == 1:
                send({"method": "initialized"})
                if first:
                    send({"id": 3, "method": first[0], "params": first[1]})
            elif answer.get("id") == 3:
                opened = answer["result"]["thread"]
                params = {**params, "threadId": opened["id"]}
            if answer.get("id") == (3 if first else 1):
                send({"id": 2, "method": method, "params": params})
                asked = True
            elif answer.get("id") == 2:
                given = answer["result"]  # A refusal has none.
                if not until:
                    return opened if first else given
                deadline = time.monotonic() + 300
            elif given is not None and answer.get("method") == until:
                return given
    except (OSError, ValueError, queue.Empty) as exc:
        if asked:
            raise Unanswered("Codex gave no answer.") from exc
        raise
    finally:
        with suppress(OSError):
            process.stdin.close()  # The server ends by itself.
        try:
            process.wait(2)
        except subprocess.TimeoutExpired:
            runners._signal_group(process, None, hard=True)
            process.wait()
        listener.join(1)


def ask_codex(home):
    """Read one Codex account now. False when this Codex cannot answer: the session logs still count then."""
    account = read_quota._auth_json_account_id(home)
    if not account or not _signed_in(home):
        return False
    try:
        answer = codex_request(home, "account/rateLimits/read", {"excludeResetCreditDetails": True})  # Opens no session.
        found = answer["rateLimits"]
        if found.get("limitId") not in (None, "codex"):
            return False
        limits = {"limit_id": "codex"}
        for name in ("primary", "secondary"):
            row = found.get(name)
            if row:
                limits[name] = {"used_percent": row["usedPercent"], "window_minutes": row.get("windowDurationMins"),
                                "resets_at": row.get("resetsAt")}
        rows = [row for row in limits.values() if isinstance(row, dict)]
        if not any(rows):
            return False
        if answer.get("ordinaryUsageAllowed") is False:
            max(rows, key=lambda row: row["used_percent"])["used_percent"] = 100
    except NO_ANSWER:
        return False
    if account != read_quota._auth_json_account_id(home):
        return False  # Someone signed in with another account meanwhile.
    _write("limits|" + codex_login(home), {"at": lanes.format_iso_precise(datetime.now(timezone.utc)),
                                            "account": account, "limits": limits})
    return True


if __name__ == "__main__" and sys.argv[1:] == ["heard"]:
    with suppress(ValueError, RecursionError):
        hear_session(json.loads(sys.stdin.read(65536)))
elif __name__ == "__main__" and sys.argv[2:]:
    _guard()
