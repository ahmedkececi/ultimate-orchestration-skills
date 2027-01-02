"""Take one unit from the brief to a proven result."""

import argparse
from collections import deque
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout, suppress
import io
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time
from urllib.parse import urlsplit

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import brief_lint
import cloud_unit
import codex_pool
import connect_ai
import read_quota
import receipt
import recipe
import resolve_lanes as lanes
import review_brief
import runners
import unit
from unit import REQUEST
import why
import workcopy
from catalogs import _configure_stdio, safe_output, write_atomic
from receipt import redact
from state_lock import file_mutex, state_lock


RUNS = ".orchestration/runs"
MAX_ATTEMPTS = 3
MAX_DIFF = 12 * 1024
MAX_OUTPUT = 3 * 1024
STATUS = ("proven", "failed", "a person has to decide", "could not start")
CLIENTS = {pool: client for client, pool in cloud_unit.POOLS.items()}
# These failures concern the whole account. The others concern one lane.
ACCOUNT_KINDS = {"quota", "rate", "login", "server", "network"}
# Decision codes that allow a lane.
APPROVALS = {"ready", "easy_trial", "easy_floor_off", "good_enough", "expires_soon"}
OWN_KEYS = {"claude": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_API_KEY"),
            "codex": ("OPENAI_API_KEY", "CODEX_API_KEY"),
            "agy": ("GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTIGRAVITY_API_KEY")}
# A report line can use a Markdown list, heading or bold text.
BLOCKED = re.compile(r"^[ \t]*(?:(?:[-+*]|\d+[.)]|#{1,6})[ \t]+)?(?:\*\*|__)?"
                     r"STATUS(?:\*\*|__)?[ \t]*:(?:[ \t]|\*\*|__)*blocked(?:\*\*|__)?(?!\w)", re.I | re.M)
BLOCKED_REPORT = "The worker reported that it was blocked."
# What stands before the value in a text that a receipt hides.
SECRET_NAME = re.compile(rf"""(?:[\w-]+["']?\s*[:=]\s*|(?:bearer|basic|{receipt.SECRET_OPTION})\s+)?""", re.I)
# The start of a brief says what it is for. Later text often says what not to fix.
BUGFIX = re.compile(r"(?<![^\W_])(?:(?:hot|bug)?fix(?:es|ing)?|bugs?|regressions?|"
                    r"hata(?:y[ıi]|s[ıi]|lar[ıi]?)?|düzelt[^\W_]*)(?![^\W_])", re.I)
READ_ERRORS = (read_quota.QuotaError, codex_pool.PoolError, OSError, ValueError)
# The worker replaces this process, so its ID survives a runner that dies.
SHIM = """import json, os, signal, subprocess, sys
with open(sys.argv[1], "w") as stream:
    stream.write(str(os.getpid()))
argv = sys.argv[2:]
try:
    if os.name == "nt":
        sys.exit(subprocess.call(argv))
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    os.execvp(argv[0], argv)
except OSError as error:
    code = "launch_config" if isinstance(error, FileNotFoundError) else "launch_denied"
    print(json.dumps({"type": "error", "error": {"code": code}}))
    sys.exit(127)
"""


class Stop(Exception):
    """End the run with this exit code and reason."""

    def __init__(self, code, reason):
        super().__init__(reason)
        self.code = code


def spec_of(lane):
    return f"{lane['model']}:{lane['effort']}"


def account_of(row):
    return row.get("account") or row["pool"]


def credentials(check):
    """Find check credentials by option or variable name and common token patterns."""
    argv, found, whole = shlex.split(check), set(), set()
    for arg, next_arg in zip(argv, [*argv[1:], ""]):
        name, equals, value = arg.partition("=")
        key = name.removeprefix("--").replace("-", "_")
        if re.fullmatch(r"[\w-]+", name) and (re.fullmatch(receipt.SECRET_OPTION, "--" + key, re.I)
                or connect_ai.secret_name(key) or re.search(r"(?:access_key_id|pwd)$", key, re.I)):
            if equals:
                if not name.startswith("--") and re.match(r"\S+\s", value):
                    whole.add(value)
                    value = value.split(None, 1)[0]
                found.add(value)
            elif name.startswith("--"):
                found.add(next_arg)
        for match in receipt.SECRET.finditer(arg):
            texts = [match[0]]
            # In --api-key=a,b the rest of the word is the value. In "TOKEN=a python3 b" it is not.
            if not arg[:match.start()].strip("-") and not re.match(r"[\w-]+=\S*\s", arg):
                texts.append(arg[match.start():])
            found.update(text[SECRET_NAME.match(text).end():].strip("\"'") for text in texts)
            if match[0].startswith("://"):
                found.update(match[0].strip(":/@").split(":", 1))
    # A receipt can cut a value at these characters, so its parts count too.
    found.update(part for value in list(found) for part in re.split(r"[\s,;\"']+", value) if len(part) > 3)
    return (found | whole) - {""}


def hide(text, checks, *, whole=False):
    """Hide known check values. In commands, leave words that merely contain a value."""
    values = sorted({value for check in checks for value in credentials(check)}, key=len, reverse=True)
    if not values:
        return text
    pattern = "|".join(map(re.escape, values))
    if whole:
        pattern = rf"(?<![\w-])(?:{pattern})(?![\w-])"
    return re.sub(pattern, "[REDACTED]", text)


def shown(check):
    """The check without credentials, as its receipt records it."""
    return shlex.join(redact(hide(arg, [check], whole=True)) for arg in shlex.split(check))


@contextmanager
def check_output(checks):
    """Redact raw check output before the receipt clips or writes it."""
    original = receipt.redact
    receipt.redact = lambda text: original(hide(text, checks))
    try:
        yield
    finally:
        receipt.redact = original


def states(folder, names):
    """The content of each file and whether it can be executed. Git records no other permission."""
    return {name: [receipt.fingerprint(folder, name), os.access(folder / name, os.X_OK)] for name in names}


def refresh(ws, account):
    try:
        return unit.refresh_quota(ws, account)
    except READ_ERRORS:
        return False


def codex_seat(ws):
    """The Codex login that has room, if this project lists several."""
    if not codex_pool.resolve_config_path(ws).is_file():
        return None
    done = subprocess.run([sys.executable, "-I", "-B", codex_pool.__file__, "--workspace", str(ws), "select", "--json"],
                          stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace")
    return json.loads(done.stdout)["account"] if done.returncode == 0 else None


def choose(ws, request, tried=(), *, write=True, copy=False, avoid=(), note=lambda text: None, dry=False,
           terminal=None):
    """Return the first lane that may start with the arguments that select it, and the decision."""
    explicit = request["candidate"]
    strict = request["role"] == "review" and request["high_stakes"]
    login = request["account"] or codex_seat(ws)

    def resolve():
        asked = dict(request, account=login)
        if request["account"]:
            asked["candidate_pool"] = "codex"
        if not dry:
            unit.switch_full_accounts(ws, asked)
        return lanes.resolve_from_paths(workspace=ws, **asked)

    def untried(row):
        return account_of(row) not in tried and [row["model"], row["effort"], row["pool"]] not in tried

    def usable(row, report):
        if explicit:
            ready = report["decision"]["can_start"]
        else:
            ready = (lanes.dispatch_ok(row, authorized=not report["advisory"]) and (row["cross_family"] or not strict)
                     and not runners.resting(ws, account_of(row), time.time()))
        return ready and known(row) and row["family"] not in avoid and untried(row)

    def known(row):
        return write and not copy if "connection" in row else row["pool"] in CLIENTS

    report = resolve()
    rows = report["ranked"] + report["excluded"]
    unread = {account_of(row) for row in rows if (row["stale"] or row["quota_unknown"])
              and lanes.EXCLUSION_CODES.keys().isdisjoint(row.get("reasons", ()))}
    if not dry and any([refresh(ws, account) for account in sorted(unread)]):
        report = resolve()
    waiting = report["decision"].get("wait_lane")
    if waiting and untried(waiting):
        seconds = report["decision"]["wait_seconds"]
        note(f"{spec_of(waiting)} has quota again after a wait of {seconds} seconds.")
        if not dry:
            print(f"{spec_of(waiting)} has quota again in {seconds} seconds. Waiting.",
                  file=terminal or sys.stderr, flush=True)
            time.sleep(seconds + 1)
            refresh(ws, account_of(waiting))
            report = resolve()
    decision, best = report["decision"], report["recommended"]
    for row in [report["candidate"]] if explicit else [best, *report["ranked"]]:
        if row and usable(row, report):
            seat = row["account"] if row["pool"] == "codex" else None
            return row, spec_of(row) if explicit or seat or row is not best else None, seat, decision
    chosen = report["candidate"] or best
    # The codes of an allowed lane say why it was picked. They do not explain a refusal.
    blocking = [] if decision["can_start"] else [code for code in decision["reason_codes"] if code not in APPROVALS]
    reasons = [why.reason(code, "en") for code in blocking]
    if chosen:
        reasons += [text for true, text in (
            (chosen["family"] in avoid, "An author is from the same family."),
            (not untried(chosen), "It already failed here."),
            (not known(chosen), "Quebee cannot start it for this work."),
            (not explicit and runners.resting(ws, account_of(chosen), time.time()),
             "It failed repeatedly and rests for up to 15 minutes.")) if true]
    if dry and unread:
        reasons.append("A real start reads the quota first.")
    reasons = " ".join(reasons)
    raise Stop(3, f"{explicit or 'No lane'} can{'not' if explicit else ''} start now. {reasons}")


def login_keys(client, env):
    """Use the selected login's local evidence. An unknown login never opts into billing."""
    home = Path(env.get("HOME") or env.get("USERPROFILE") or Path.home())
    if client == "claude":
        keep = {"CLAUDE_CODE_OAUTH_TOKEN"}
        # Claude's own apps set the ordinary address too. Only another address is a route the user chose.
        if urlsplit(env.get("ANTHROPIC_BASE_URL", "")).hostname not in (None, "api.anthropic.com"):
            keep.update(("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"))
        if env.get("CLAUDE_CODE_USE_BEDROCK", "").lower() in ("1", "true"):
            keep.update(("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_BEARER_TOKEN_BEDROCK",
                         "AWS_SHARED_CREDENTIALS_FILE", "AWS_WEB_IDENTITY_TOKEN_FILE"))
        if env.get("CLAUDE_CODE_USE_VERTEX", "").lower() in ("1", "true"):
            keep.update(("GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_CLOUD_ACCESS_TOKEN", "CLOUDSDK_AUTH_ACCESS_TOKEN"))
        if env.get("CLAUDE_CODE_USE_FOUNDRY", "").lower() in ("1", "true"):
            keep.update(("ANTHROPIC_FOUNDRY_API_KEY", "ANTHROPIC_FOUNDRY_AUTH_TOKEN"))
        folder = Path(env.get("CLAUDE_CONFIG_DIR") or home / ".claude")
        if env.get("ANTHROPIC_API_KEY") and not env.get("CLAUDE_CODE_OAUTH_TOKEN"):
            with suppress(OSError, ValueError, RecursionError):
                login = connect_ai.read((folder if env.get("CLAUDE_CONFIG_DIR") else home) / ".claude.json")
                # Without a subscription login the key is the only login.
                if not (folder / ".credentials.json").exists() and not login.get("oauthAccount"):
                    keep.add("ANTHROPIC_API_KEY")
        return keep
    if client == "codex" and any(env.get(name) for name in OWN_KEYS[client]):
        with suppress(OSError, ValueError, RecursionError):
            folder = Path(env.get("CODEX_HOME") or home / ".codex")
            login = connect_ai.read(folder / "auth.json")
            if not login:
                config = folder / "config.toml"
                # A login in the system's key store leaves no file behind.
                stored = config.exists() and "cli_auth_credentials_store" in config.read_text(encoding="utf-8-sig")
                return set() if stored else {name for name in OWN_KEYS[client] if env.get(name)}
            if (not login.get("tokens") and not login.get("account_id") and login.get("auth_mode") in (None, "apikey")
                    and login.get("OPENAI_API_KEY")):
                return {name for name in OWN_KEYS[client] if env.get(name) == login["OPENAI_API_KEY"]}
    if client == "agy" and env.get("GEMINI_API_KEY"):
        folder = home / ".gemini"
        with suppress(OSError, ValueError, RecursionError, KeyError, TypeError):
            login = connect_ai.read(folder / "settings.json")
            if (login["security"]["auth"]["selectedType"] == "gemini-api-key"
                    and not (folder / "oauth_creds.json").exists()):
                return {"GEMINI_API_KEY"}
    return set()


def worker_env(ws, client, env):
    """A subscription worker needs no API key unless its login or the user selected it."""
    hidden = {env.get(card["key_env"]) for card in connect_ai.load(ws).values() if card["key_env"]} - {None, ""}
    allowed, permitted = login_keys(client, env), connect_ai.permissions(ws)
    allowed.update(set(OWN_KEYS[client]).intersection(permitted["workers"]))
    # A worker runs the checks too, so it sees what they see. Paid keys need their own permission.
    allowed.update(set(permitted["allow"]).difference(*OWN_KEYS.values()))
    # Claude Code does not start inside another session while CLAUDECODE is set.
    return connect_ai.whole_git_settings({
        name: value for name, value in env.items() if name != "CLAUDECODE" and value not in hidden
        and (name in allowed or not connect_ai.secret_name(name))})


def worker_hint(client, env):
    for name in OWN_KEYS[client]:
        if os.getenv(name) and name not in env:
            return f" To use the paid key {name}, run {connect_ai.allow_command('workers', name)}"
    return ""


@contextmanager
def codex_home(account, env):
    """Hold a listed Codex login like codex_pool.py does."""
    if not lanes._is_codex_account(account):
        yield True
        return
    record = {"pid": os.getpid(), "started_at": receipt.utc_now(), "args": "run.py"}
    held, _ = codex_pool.acquire_lock(env["CODEX_HOME"], record)
    try:
        yield held
    finally:
        if held:
            codex_pool.release_lock(env["CODEX_HOME"], record)


def launch(ws, folder, item, prompt, log, minutes, *, write=True, session=None, again=False):
    """Run one worker turn and return its result, failure class and reason."""
    lane, account, uid = item["lane"], item["account"], item["id"]
    lines = deque(maxlen=200)
    try:
        if "connection" in lane:
            script = [__file__, "_again"] if again else [connect_ai.__file__, "run"]
            env = {}
            # Its reply is plain text at the end, so only the exit code and the time limit count.
            command = runners.Command([sys.executable, "-I", "-B", *script, "--workspace", str(ws), "--unit", uid],
                                      dict(os.environ), prompt.encode("utf-8"), ws, "agy")
        else:
            client = CLIENTS[lane["pool"]]
            env = cloud_unit.login(ws, account)
            command = runners.command(client, lane["model"], lane["effort"], prompt, folder, write=write, env=env,
                                      session=session)
            command.env = worker_env(ws, client, command.env)
    except (cloud_unit.Refused, codex_pool.PoolError) as error:
        return runners.Result(), "login", str(error)
    program = codex_pool._resolve_codex_bin(command.argv[0])
    command.argv = [sys.executable, "-I", "-B", "-c", SHIM, str(log.with_suffix(".pid")), program, *command.argv[1:]]
    with codex_home(account, env) as held:
        if not held:
            return runners.Result(), "rate", "The Codex login is busy."
        result = runners.run(command, timeout=minutes * 60, on_line=lines.append, log=log)
    if "connection" in lane:
        result.completed, result.message = result.exit_code == 0, "\n".join(lines)
    kind, why = runners.classify(result)
    if kind == "login" and "connection" not in lane:
        why += worker_hint(client, command.env)
    if "connection" in lane and kind == "failed":
        kind, why = "config", result.stderr.strip()[-300:] or why
    if BLOCKED.search(result.message or ""):
        kind, why = "blocked", BLOCKED_REPORT
    runners.rest(ws, account, kind)
    return result, kind, why


def running(log):
    try:
        pid = int(log.with_suffix(".pid").read_text())
        if not codex_pool.is_pid_alive(pid) or (os.name != "nt" and os.getpgid(pid) != pid):
            return False
        if sys.platform.startswith("linux"):
            with suppress(OSError, UnicodeError):
                # The process name can contain spaces and closing parentheses.
                return not Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].lstrip().startswith("Z")
        return True
    except (OSError, ValueError):
        return False


def read_log(log, client):
    """Rebuild the result of a worker whose runner died."""
    result = runners.Result()
    events = runners._Events(client, result)
    text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
    for line in [*text.splitlines(), text]:
        events.read(line)
    return result


def capture(folder, owned):
    with workcopy._workspace(folder) as (root, _):
        return workcopy._capture(root, owned)


def difference(folder, old, new, checks):
    files = {name: change for name, change in workcopy._diff(folder, old, new).items()
             if receipt.project_file(name)}
    patch = workcopy._patch(folder, old, new, files).decode("utf-8", "replace") if files else ""
    # Keep the file names and other headers Git adds to each patch.
    return files, re.sub(r"(?ms)^(?:@@ |GIT binary patch\n).*?(?=^diff --git |\Z)",
                         lambda match: hide(match[0], checks), patch)


def show_difference(files, patch):
    if len(patch.encode("utf-8")) <= MAX_DIFF:
        return patch
    names = "\n".join(f"{change} {name}" for name, change in files.items())
    return "Too large to show. Read these files (A added, M changed, D deleted):\n" + names


def clip(text, limit, *, tail=False):
    raw = text.encode("utf-8")
    return (raw[-limit:] if tail else raw[:limit]).decode("utf-8", "ignore")


class Run:
    def __init__(self, ws, uid):
        receipt.receipt_path(ws, uid)
        self.ws, self.uid, self.log = ws, uid, safe_output(ws, unit.LOG)
        self.dir = safe_output(safe_output(ws, RUNS), uid)
        self.found, self.resumed = None, False
        path = self.dir / "job.json"
        self.job = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    @contextmanager
    def lock(self):
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        with ExitStack() as lock:
            try:
                lock.enter_context(file_mutex(self.dir / ".lock", timeout_sec=0))
            except TimeoutError:
                raise Stop(2, f"{self.uid} is running in another process.") from None
            self.__init__(self.ws, self.uid)  # Another process may have moved on before the lock.
            yield self

    @contextmanager
    def quiet(self):
        output = io.StringIO()
        with (self.dir / "steps.log").open("a", encoding="utf-8") as stream:
            try:
                with redirect_stdout(stream), redirect_stderr(output):
                    yield
            finally:
                stream.write(hide(output.getvalue(), self.job["checks"]))

    def save(self):
        write_atomic(self.dir / "job.json", json.dumps(self.job, indent=1) + "\n")

    def note(self, text):
        if text not in self.job["notes"]:
            self.job["notes"].append(text)

    def units(self):
        with state_lock(self.log):
            return unit.load_units(self.log, repair=True)

    def last(self):
        """The newest attempt that has a unit record."""
        units = self.units()
        attempts = [uid for uid in (self.job or {}).get("attempts", [self.uid]) if uid in units]
        if not attempts:
            raise Stop(2, f"{self.uid} has not started. Use qb run start.")
        return units[attempts[-1]]

    @property
    def folder(self):
        return Path(self.job.get("folder") or self.ws)

    def present(self, item):
        """The changes that a proof of this unit covers, and the files of other units."""
        if self.folder == self.ws:
            return unit.unit_changes(self.ws, item)
        return receipt.changed_files(self.folder, self.job["base"]), {}

    def checked(self):
        return json.loads((self.dir / "checks.json").read_text(encoding="utf-8"))

    def stale(self, item):
        return receipt.different_files(self.checked()["states"], states(self.folder, self.present(item)[0]))

    def lost(self, names):
        """Which of these files outside the owned paths are not as they were before the work."""
        return [name for name in names if states(self.ws, [name])[name] != self.job["outside"][name]]

    def changes(self):
        if "tree" not in self.job:
            return {}, ""
        return difference(self.folder, self.job["tree"], capture(self.folder, self.job["owns"]), self.job["checks"])

    def step(self, item, **fields):
        """Record a step under the known event name, so that older readers of the log still work."""
        with state_lock(self.log):
            item = unit.load_units(self.log, repair=True)[item["id"]]
            state = {**item.get("run", {}), **fields, "at": receipt.utc_now()}
            unit.append_event(self.log, item["id"], "launched", time=item["launched_at"], run=state)

    def started(self, item):
        """Mark the reservation as used. A connected pool does this itself."""
        if "connection" not in item["lane"]:
            now = lanes.format_iso_precise(lanes._evaluation_time(None))
            with suppress(codex_pool.PoolError):
                codex_pool._update_unit(self.ws, item["id"], lambda row: row.setdefault("started_at", now))

    def finished(self, item):
        """Record when the worker ended. The manager still decides the result."""
        if "finished_at" in item:
            return
        ended = item.get("run", {}).get("ended") or receipt.utc_now()
        state, now = self.ws / lanes.WORKSPACE_STATE, lanes._evaluation_time(None)
        with state_lock(self.log.with_name("unit-" + item["id"])):
            snapshot, skipped = unit.burn_snapshot(state, item["id"], now)
            if not skipped:
                stamp = None if snapshot.get("finished_at") else ended
                ended = lanes.mark_unit_finished(state, unit=item["id"], now=now, finished_at=stamp)["finished_at"]
            with state_lock(self.log):
                unit.append_event(self.log, item["id"], "finished", time=ended)

    def settle(self, item, result, reason="", *, no_receipt=None):
        self.finished(item)
        with self.quiet():
            unit.finish(self.ws, self.log, argparse.Namespace(
                unit=item["id"], result=result, reject_type="env" if result == "rejected" else None, reason=reason,
                check=[], timeout=300, accept_flag=[], no_receipt=no_receipt, finished_at=None, review_waived=None))

    # Choosing and reserving

    def pick(self, wrote=False):
        job, terminal = self.job, sys.stderr

        def attempt():
            with self.quiet():
                return choose(self.ws, {key: job[key] for key in REQUEST}, job["tried"], copy=job["copy"],
                              note=self.note, terminal=terminal)

        try:
            choice = attempt()
        except Stop as stop:
            if not job["candidate"]:
                raise
            if not job["or_other"]:
                raise Stop(2 if wrote else 3, f"{stop} It was chosen with --candidate, so no other lane was used. "
                           "Add --or-other to allow one.") from None
            self.note(f"{stop} Another lane was allowed.")
            job.update(candidate=None, account=None)
            choice = attempt()
        if "no_review_capacity" in choice[3].get("warning_codes", ()):
            self.note("No independent reviewer lane could start now.")
        return choice

    def reserve(self, choice=None):
        job, units = self.job, self.units()
        attempts = job["attempts"]
        _, candidate, account, _ = choice or self.pick()
        if not attempts or attempts[-1] in units:
            if len(attempts) == MAX_ATTEMPTS:
                raise Stop(2, f"{MAX_ATTEMPTS} attempts were used.")
            number = len(attempts) + 1
            while attempts and f"{self.uid}-{number}" in units:
                number += 1
            attempts.append(f"{self.uid}-{number}" if attempts else self.uid)
            self.save()
        first = units.get(self.uid) if len(attempts) > 1 else None
        if first and "tree" in job:  # Undo of the last attempt goes back to before the first one.
            receipt.git(self.ws, "update-ref", f"refs/quebee/pre-{attempts[-1]}", f"refs/quebee/pre-{self.uid}")
        target = job["target"] or (self.uid if first and first["target"] == self.uid else None)
        options = {key: job[key] for key in REQUEST + ("despite_others", "owns")}
        options.update(unit=attempts[-1], candidate=candidate, account=account, target=target,
                       brief=(self.dir / "brief.md").relative_to(self.ws).as_posix())
        try:
            with self.quiet():
                unit.start(self.ws, self.log, argparse.Namespace(**options))
        except ValueError:
            attempts.pop()
            self.save()
            raise

    def prepare(self, item):
        """Save the undo point and run every check once before the work."""
        job, uid = self.job, item["id"]
        if "tree" in job:
            return
        ignored = workcopy.snapshot(self.ws, uid, job["owns"])["ignored"]
        if ignored:
            self.note("Undo does not cover ignored files: " + ", ".join(ignored[:5]) + ".")
        if job["copy"]:
            copy = workcopy.open_copy(self.ws, uid)
            job.update(folder=copy["path"], base=copy["base"])
            if copy["uncommitted"]:
                self.note("The copy excludes uncommitted changes: " + ", ".join(copy["uncommitted"][:5]) + ".")
        pid = self.dir / "before.pid"
        data = self.run_checks("before", fresh=not pid.exists())
        if data is None:
            self.note("The checks before the work were interrupted, so their result is unknown.")
        elif "error" in data:
            pid.unlink()
            raise Stop(2, data["error"])
        else:
            job["before"] = [row["exit_code"] for row in data["checks"]]
            for check, row in zip(job["checks"], data["checks"]):
                if row["exit_code"] == 0:
                    self.note(f"Passed before the work, so it proves no change: {shown(check)}")
        self.save_outside()
        job["tree"] = capture(self.folder, job["owns"])
        self.save()

    def save_outside(self):
        """Save uncommitted files outside the owned paths. Git has no other copy if the worker damages them."""
        files = states(self.ws, receipt.changed_files(self.ws, "HEAD"))
        outside = {name: state for name, state in files.items()
                   if state[0] and not receipt.owns(name, self.job["owns"])}
        if outside:
            with workcopy._workspace(self.ws) as (root, _):
                workcopy._save(root, workcopy._ref(root, "outside", self.uid), workcopy._capture(root, [*outside]),
                               receipt.commit(root, "HEAD"), state="outside")
        self.job["outside"] = outside

    # Working

    def prompt(self):
        job = self.job
        brief = (self.dir / "brief.md").read_text(encoding="utf-8").rstrip()
        parts = [brief]
        launched = len(job["attempts"]) > 1 or "launched_at" in self.last()
        files, patch = self.changes() if launched else ({}, "")
        if files:
            parts.append("A worker already started this task and stopped before the end. Look first at what is there "
                         "and finish it. Do not start again.")
            if job.get("message"):
                parts.append("Its last message:\n" + job["message"])
            parts.append("Present difference to the base:\n" + show_difference(files, patch))
        if job.get("failure"):
            parts.append(job["failure"])
        parts.append("Change only these paths: " + ", ".join(job["owns"]) + "\nThese checks run after you end: "
                     + " ; ".join(map(shown, job["checks"])) + "\nDo not commit, push, publish or send anything.")
        return "\n\n".join(parts) + "\n"

    def permit(self, item):
        """Ask the resolver again, because the profile can change after the reservation. Quota does not matter here."""
        lane = item["lane"]
        request = {name: self.job[name] for name in REQUEST if name != "account"}
        request.update(candidate=spec_of(lane), candidate_pool=lane["pool"])
        report = lanes.resolve_from_paths(workspace=self.ws, **request)
        key = lanes.lane_key(lane["model"], lane["effort"], lane["pool"])
        row = next((row for row in report["ranked"] + report["excluded"]
                    if lanes.lane_key(row["model"], row["effort"], row["pool"]) == key), None)
        codes = lanes._reason_codes(row, advisory=False, strict_review=False) if row else ["not_authorized"]
        codes = [code for code in codes if code in lanes.EXCLUSION_CODES.values()]
        if codes or report["advisory"]:
            reasons = " ".join(why.reason(code, "en") for code in codes or ["advisory_only"])
            raise Stop(2, f"{spec_of(lane)} is no longer allowed here. {reasons} Its next turn did not start.")

    def turn(self, item, prompt, *, session=None, correction=False, **fields):
        """Start the worker once and record how it ended."""
        self.permit(item)
        if correction:
            self.job.update(fixed=True, fixed_unit=item["id"])
            self.save()
        run = item.get("run", {})
        number = run.get("turn", 0) + 1
        state = dict(state="working", turn=number, **fields)
        if number == 1:
            unit.record_launch(self.ws, item["id"], run=state, author_families=sorted(self.authors()))
            self.started(item)
        else:
            self.step(item, **state)
        folder, owned = self.folder, self.job["owns"]
        before = capture(folder, owned)
        if folder == self.ws:
            # Persist the boundary so recovery can attribute edits to this turn too.
            self.job["turn_start"] = dict(files=states(folder, self.present(item)[1]), at=receipt.utc_now())
            self.save()
        result, kind, why = launch(self.ws, folder, item, prompt,
                                   self.dir / f"{item['id']}-{number}.log", self.job["timeout"],
                                   session=session, again=number > 1)
        if kind == "denied" and result.completed and result.exit_code == 0:
            changes = workcopy._diff(folder, before, capture(folder, owned))
            if any(map(receipt.project_file, changes)):
                kind = "ok"  # It worked around the refusal. The checks decide.
                self.note("The worker asked for a tool or file that is not allowed and went on without it.")
        self.ended(result)
        self.step(item, state="worked", kind=kind, why=self.public(why), session=result.session or session,
                  ended=receipt.utc_now(), seconds=round(result.seconds))

    def ended(self, result):
        """Keep the last message and the names of outside files that changed during the turn."""
        job = self.job
        if result.message:
            job["message"] = clip(self.public(result.message), 2000, tail=True)
        now, units = receipt.utc_now(), self.units()
        turn = job.pop("turn_start", None)
        if turn:
            item = units[job["attempts"][-1]]
            _, owners = unit.unit_changes(self.ws, item, units=units)
            outside = job.setdefault("outside_edits", {})
            concurrent = job.setdefault("concurrent", {})
            for name, state in states(self.ws, owners).items():
                if state == turn["files"].get(name):
                    continue
                other = units[owners[name]]
                run = other.get("run", {})
                ended = other.get("finished_at") or (run.get("ended") if run.get("state") != "working" else None)
                launched = other.get("launched_at") or (not other.get("reservation_only") and other.get("started_at"))
                if (launched and lanes.parse_iso_utc(launched) <= lanes.parse_iso_utc(now)
                        and (not ended or lanes.parse_iso_utc(ended) >= lanes.parse_iso_utc(turn["at"]))):
                    concurrent[name] = other["id"]
                else:
                    outside[name] = other["id"]
            if outside:
                # A handover must not turn an earlier outside edit into a pre-existing draft.
                initial = units[self.uid].get("initial", {})
                self.step(item, outside_edits={name: initial.get(name) for name in outside})
        others = [path for other in units.values() if "result" not in other or other["time"] >= job["started"]
                  for path in other["owned"]]
        job["lost"] = self.lost(name for name in job["outside"]
                                if name in job.get("outside_edits", {}) or not receipt.owns(name, others))
        self.save()

    def recover(self, item):
        """The runner died while the worker was running, so the result of that turn is unknown."""
        run, uid = item["run"], item["id"]
        log = self.dir / f"{uid}-{run['turn']}.log"
        if running(log):
            self.found = "The worker was still running without its runner."
            deadline = time.monotonic() + self.job["timeout"] * 60
            while running(log):
                if time.monotonic() >= deadline:
                    raise Stop(2, f"The worker of {uid} is still running. Its process ID is in {log.stem}.pid.")
                time.sleep(0.1)
        result = read_log(log, CLIENTS.get(item["lane"]["pool"], "agy"))
        self.ended(result)
        found = f"{self.found} It has ended now. " if self.found else ""
        kind, why = runners.classify(result)
        if BLOCKED.search(result.message or ""):
            kind, why = "blocked", BLOCKED_REPORT
        if kind in ("blocked", "denied"):
            self.step(item, state="worked", kind=kind, why=self.public(why),
                      session=result.session, ended=receipt.utc_now())
        elif result.completed:
            self.found = found + "The worker had finished. Its work was not checked yet."
            self.step(item, state="worked", kind="ok", session=result.session, ended=receipt.utc_now())
        elif self.changes()[0]:
            self.found = found + "The worker had written files but not finished. It goes on with them."
            self.turn(item, self.prompt(), session=result.session)
        else:
            self.found = found + "The worker had ended without writing a file. A new attempt starts."
            self.hand_over(item, False)

    @staticmethod
    def failed_lane(item):
        lane = item["lane"]
        return (item["account"] if item["run"]["kind"] in ACCOUNT_KINDS
                else [lane["model"], lane["effort"], lane["pool"]])

    def decide(self, item):
        run = item["run"]
        kind, retries = run["kind"], run.get("retries", 0)
        if kind == "ok":
            self.check(item)
            return
        if kind == "blocked" and not self.resumed:
            raise Stop(2, run["why"])
        wrote = bool(self.changes()[0])
        step = runners.next_step(kind, retries, wrote=wrote)
        pause = runners.next_step(kind, retries, wrote=False)
        if pause.action == "retry":  # The same worker can go on after a short break.
            time.sleep(pause.delay)
            self.turn(item, self.prompt(), session=run.get("session") if wrote else None, retries=retries + 1)
            return
        if step.action in ("ask", "stop") and not self.resumed:
            raise Stop(2 if step.action == "ask" else 1, run["why"])
        if wrote and self.job["no_handover"]:
            raise Stop(2, run["why"] + " Files were written and --no-handover is set.")
        if not self.resumed:
            self.job["tried"].append(self.failed_lane(item))
            if kind == "quota":
                refresh(self.ws, item["account"])
        self.hand_over(item, wrote)

    def hand_over(self, item, wrote):
        """Close this attempt and reserve the next one. Without a next lane, nothing changes."""
        run = item["run"]
        why = run.get("why") or "The worker ended without a result."
        self.resumed = False
        if len(self.job["attempts"]) == MAX_ATTEMPTS:
            raise Stop(2, f"{why} {MAX_ATTEMPTS} attempts were used.")
        try:
            choice = self.pick(wrote)
        except Stop as stop:
            raise Stop(stop.code, f"{why} {stop}") from None
        self.note(f"{item['id']} ({spec_of(item['lane'])}) stopped: {why}")
        self.save()
        self.step(item, state="left")
        self.settle(item, "rejected" if wrote else "cancelled", why)
        self.reserve(choice)

    # Checking

    def run_checks(self, name, *, fresh=True):
        """Run the checks in a process that outlives this one. Return None if they ended without an answer."""
        out, pid = self.dir / f"{name}.json", self.dir / f"{name}.pid"
        if fresh:
            self.save()
            out.unlink(missing_ok=True)
            pid.write_text("")
            command = [sys.executable, "-I", "-B", "-c", SHIM, str(pid), sys.executable, "-I", "-B", __file__, "_check",
                       "--workspace", str(self.ws), "--unit", self.uid, "--name", name]
            with (self.dir / "steps.log").open("ab") as log:
                subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                 start_new_session=os.name != "nt").wait()
        else:
            self.found = f"{self.found or ''} The checks had started, but their runner had ended.".strip()
            rounds = 1 if name == "before" else 2
            deadline = time.monotonic() + rounds * len(self.job["checks"]) * self.job["check_timeout"] + 10
            while running(pid):
                if time.monotonic() >= deadline:
                    raise Stop(2, f"Checks are still running. See {pid.name}. Wait for them to end, then resume.")
                time.sleep(0.1)
        return json.loads(out.read_text(encoding="utf-8")) if out.exists() else None

    def measure(self, name):
        """The work of the process that run_checks starts."""
        job, item = self.job, self.last()
        self.check_env = connect_ai.check_env(self.ws, lane=item["lane"], checks=job["checks"])
        with check_output(job["checks"]):
            if name == "before":
                return {"checks": self.run_all()}
            data = self.prove(item)
            failed = [(check, row) for check, row in zip(job["checks"], data["checks"]) if row["exit_code"]]
            data["failed"] = len(failed)
            data["failure"] = self.failure(failed) if failed and self.may_correct() else None
            return data

    def run_all(self):
        return self.clean([receipt.run_check(self.folder, shlex.split(check), self.job["check_timeout"], self.check_env)
                           for check in self.job["checks"]])

    def clean(self, rows):
        """Take the credentials out of the results before they are saved."""
        for check, row in zip(self.job["checks"], rows):
            tail = row["output_tail"]
            for value in credentials(check):  # The tail can begin in the middle of a value.
                tail = tail[next((size for size in range(len(value) - 1, 3, -1) if tail.startswith(value[-size:])), 0):]
            row.update(argv=shlex.split(shown(check)), output_tail=self.public(tail))
        return rows

    def prove(self, item):
        """Run the checks for the present files. Like a receipt, repeat once if they changed files."""
        job, folder, seen = self.job, self.folder, []

        def look():
            found = self.present(item)
            seen.append(states(folder, found[0]))
            return found

        for _ in range(2):
            if folder == self.ws:
                data = receipt.run(self.ws, argparse.Namespace(
                    unit=item["id"], base=item["base"], owned=item["owned"], timeout=job["check_timeout"],
                    check=job["checks"], accept_flag=[], reason=""), unit_changes=look, env=self.check_env)
            else:  # The receipt belongs to the project, so it is written after landing.
                look()
                data = {"checks": self.run_all()}
                changes, _ = look()
                files = receipt.fingerprints(folder, changes)
                data.update(flags=receipt.scan(folder, job["base"], changes, files),
                            outside_owned=receipt.outside_owned(files, job["owns"]))
            unstable = receipt.different_files(*seen[-2:])
            if not unstable or data.get("unstable_files"):
                break
        if unstable:
            data["unstable_files"] = unstable
        if "before" in job:
            data["before"] = job["before"]
        data["verdict"] = receipt.verdict(data)
        if folder == self.ws:  # A receipt alone does not see the mode and holds the output as it was.
            self.clean(data["checks"])
            path = receipt.receipt_path(self.ws, item["id"])
            with state_lock(path):
                lanes._write_json_atomic(path, data)
        return dict(data, states=seen[-1])

    def check(self, item, *, fresh=True, then="checked"):
        if fresh:
            self.step(item, state="checking")
        data = self.run_checks("checks", fresh=fresh)
        if data is None or "error" in data:
            self.step(item, state="worked", kind="ok")
            raise Stop(2, data["error"] if data else "The checks were interrupted, so their result is unknown. One may "
                       "still be running. Stop it first, because the next resume runs them again.")
        if data["failure"]:
            self.job["failure"] = data["failure"]
            self.save()
        self.step(item, state=then, verdict=data["verdict"], failed=data["failed"])

    def public(self, text, *, whole=False):
        return redact(hide(text, self.job["checks"], whole=whole))

    def may_correct(self):
        return not self.job["fixed"] and not self.job["no_fix"]

    def failure(self, failed):
        """Only what the worker needs to correct its work."""
        parts = ["A check failed after the work. Correct the cause. Do not weaken or skip the check."]
        for check, row in failed:
            limit = MAX_OUTPUT // len(failed)
            errors = clip(row.get("error_lines", ""), limit // 3, tail=True)
            prefix = errors + "\n...\n" if errors else ""
            output = prefix + clip(row["output_tail"], max(1, limit - len(prefix.encode())), tail=True)
            reason = "time limit" if row["timed_out"] else f"exit {row['exit_code']}"
            parts.append(f"Command: {shown(check)}\nResult: {reason}\n{output}")
        return "\n\n".join(parts)

    def correct(self, item):
        """Give the same worker one correction round. Return False if none is left."""
        run = item["run"]
        if not run["failed"] or not self.may_correct():
            return False
        prompt = self.prompt()
        if run.get("session"):
            prompt = self.job["failure"] + "\n\nFiles:\n" + ("\n".join(self.changes()[0]) or "none changed") + "\n"
        self.turn(item, prompt, session=run.get("session"), correction=True)
        return True

    # Moving on

    def go(self):
        """Do the next step until the result is known. Start and resume share this path."""
        job = self.job
        while True:
            units = self.units()
            item = units.get(job["attempts"][-1]) if job["attempts"] else None
            state = (item or {}).get("run", {}).get("state")
            if item is None or ("result" in item and state == "left"):
                self.reserve()
            elif item.get("result") == "accepted":
                return 0, "Accepted."
            elif "result" in item:
                raise Stop(1, f"{item['id']} is already {item['result']}.")
            elif "launched_at" not in item:
                self.prepare(item)
                self.turn(item, self.prompt())
            elif state == "left":
                self.settle(item, "rejected" if self.changes()[0] else "cancelled",
                            item["run"].get("why") or "Stopped.")
            elif state == "working":
                self.recover(item)
            elif state == "worked":
                self.decide(item)
            elif state == "checking":
                self.check(item, fresh=False)
            elif state != "checked" or not self.correct(item):
                return self.close(item)

    def proof(self, item, files=None):
        """Return 0 only if the checks passed for exactly the files that are there now."""
        data = self.checked()
        if self.stale(item):
            return 2, "Files changed after the checks."
        if data["verdict"] == "failed":
            unstable = data.get("unstable_files")
            return 1, "Files changed again during the checks." if unstable else "A check failed after the work."
        if self.lost(self.job["lost"]):
            return 2, "Uncommitted files outside the owned paths changed during the work."
        if data["verdict"] != "proven":
            return 2, "The checks passed. Open flags or files outside the owned paths need a decision."
        if not (files or self.changes()[0]):
            return 2, "The worker changed no files."
        return 0, None

    def close(self, item):
        job = self.job
        self.finished(item)
        if item["run"]["state"] != "done":
            self.step(item, state="done")
        files, patch = self.changes()
        (self.dir / "patch.diff").write_text(patch, encoding="utf-8")
        code, why = self.proof(item, files)
        if code:
            return code, why
        state = self.review_state()
        if job["review"] and state in ("required", "stale", "recommended"):
            if self.folder != self.ws:
                self.note("The review follows after landing.")
            else:
                code, why = self.review(recommended=state == "recommended")
                if state == "recommended" and code == 3:
                    self.note(why)
                elif code:
                    return min(code, 2), why
        if self.review_state() == "failed":
            return 1, "The review failed."
        if job["accept"]:
            if job.get("concurrent"):
                return 2, ("Another worker ran while its files changed. Check who changed them before accepting. "
                           "Start parallel jobs with --copy --accept.")
            if job.get("bugfix") and receipt.proof_kind(self.checked()) != "fixed":
                return 2, "The checks do not show a bug fix. Inspect the change before using unit.py finish."
            self.settle(item, "accepted")
            return 0, "Accepted."
        return 0, None

    def review_state(self):
        item = self.last()
        return unit.review_details(self.folder, item, self.present(item)[0],
                                   mode=unit.unit_review_mode(self.ws, item))["review_state"]

    # Reviewing

    def authors(self):
        units = self.units()
        return {unit.author_family(units[uid]) for uid in self.job["attempts"]
                if uid in units and units[uid].get("result") != "cancelled"}

    def review_command(self, candidate):
        """Review by hand. Files corrected since the checks are checked again first."""
        item = self.last()
        if item.get("run", {}).get("state") == "done" and "result" not in item:
            if self.stale(item):
                self.check(item, then="done")
            code, why = self.proof(item)
            if code == 1:
                return code, why
        code, why = self.review(candidate)
        return (code, why) if code else self.proof(item)

    def review(self, candidate=None, *, recommended=False):
        """Ask an independent model for a review and store its verdicts."""
        job, item = self.job, self.last()
        reviews = job.setdefault("reviews", [])
        if "result" in item:
            raise Stop(2, f"{item['id']} is already {item['result']}.")
        if item.get("run", {}).get("state") != "done":
            raise Stop(2, f"The work is not finished. Use qb run resume --unit {self.uid}.")
        if not unit.unit_changes(self.ws, item)[0]:
            raise Stop(2, "No changed files to review." + (" Land the copy first." if job["copy"] else ""))
        if job.get("reviewing"):
            answer = self.open_answer()
            if answer:
                return self.store_review(item, *answer, job["review_tree"])
            self.end_open_review()
        tree = capture(self.ws, job["owns"])
        earlier = reviews[-1] if reviews else None
        if earlier and earlier["clear"] and earlier["tree"] == tree:
            return (0, None) if self.review_state() == "passed" else (2, "Nothing changed since the last review.")
        if len(reviews) == 2:
            return 2, "Two reviews were done."
        second = bool(earlier and earlier["clear"])
        files, patch = difference(self.ws, earlier["tree"] if second else job["tree"], tree, job["checks"])
        text = review_brief.build(
            self.ws, (self.dir / "brief.md").read_text(encoding="utf-8"), item["base"], list(files),
            round=2 if second else 1, earlier=earlier["blockers"] if second else "", recipe=recipe.text(self.ws))
        text += "\n\nRead only. Do not change files.\n\nDifference to review\n"
        text += show_difference(files, patch) + "\n"
        authors = self.authors()
        author = unit.author_family(item)
        request = dict(role="review", unit_size=job["unit_size"], difficulty="normal", high_stakes=True,
                       restricted_data=job["restricted_data"], author_family=author, candidate=candidate, account=None)
        tried, why, job["review_tree"], terminal = [], "No reviewer answered.", tree, sys.stderr
        for _ in range(MAX_ATTEMPTS):
            try:
                with self.quiet():
                    row, _, account, _ = choose(self.ws, request, tried, write=False, avoid=authors, note=self.note,
                                                terminal=terminal)
            except Stop as stop:
                code = 3 if recommended or not tried else 2
                return code, f"{why} {stop}" if tried else f"No independent review. {stop}"
            result, kind, why, reviewer = self.ask(item, row, account, text)
            if kind == "ok":
                return self.store_review(item, reviewer, result.message, tree)
            if kind == "blocked":
                return 2, why
            tried.append(account_of(row) if kind in ACCOUNT_KINDS else [row["model"], row["effort"], row["pool"]])
        return (3 if recommended else 2), why

    def ask(self, item, row, account, text):
        units, number = self.units(), 1
        uid = item["id"] + "-review"
        while uid in units:
            number += 1
            uid = f"{item['id']}-review-{number}"
        self.job["reviewing"] = uid
        self.save()
        # The lane is already independent. High stakes here would ask for a review of the review.
        options = dict(unit=uid, role="review", unit_size=self.job["unit_size"], difficulty="normal", high_stakes=False,
                       restricted_data=self.job["restricted_data"], author_family=item["lane"].get("family"),
                       candidate=spec_of(row), account=account, target=None, brief=None, owns=[], despite_others=True)
        with self.quiet():
            unit.start(self.ws, self.log, argparse.Namespace(**options))
        reviewer = self.units()[uid]
        unit.record_launch(self.ws, uid)
        self.started(reviewer)
        result, kind, why = launch(self.ws, self.ws, reviewer, text, self.dir / f"{uid}.log",
                                   self.job["timeout"], write=False)
        if kind == "denied" and result.completed and result.exit_code == 0:
            answer = review_brief.parse(result.message)
            if "unclear" not in [answer[name] for name in review_brief.VERDICTS]:
                kind = "ok"  # It could not use one tool but reached a verdict.
        if kind == "ok":  # Only now is it known that the reviewer ended with success.
            write_atomic(self.dir / f"{uid}.md", self.public(result.message, whole=True))
        else:
            self.end_open_review()
        return result, kind, self.public(why), reviewer

    def open_answer(self):
        """The reviewer and answer of a finished review whose runner died before it was stored."""
        uid = self.job["reviewing"]
        path, reviewer = self.dir / f"{uid}.md", self.units().get(uid)
        if not reviewer or not path.exists() or any(row["unit"] == uid for row in self.job["reviews"]):
            return None
        return reviewer, path.read_text(encoding="utf-8")

    def end_open_review(self):
        uid = self.job["reviewing"]
        if running(self.dir / f"{uid}.log"):
            raise Stop(2, f"The review {uid} is still running.")
        reviewer = self.units().get(uid)
        if reviewer and "result" not in reviewer:
            self.settle(reviewer, "cancelled")
        self.job["reviewing"] = None
        self.save()

    def store_review(self, item, reviewer, message, tree):
        if BLOCKED.search(message):
            self.end_open_review()
            return 2, BLOCKED_REPORT
        fields = review_brief.parse(message)
        verdicts = [fields[name] for name in review_brief.VERDICTS]
        clear = "unclear" not in verdicts
        if capture(self.ws, self.job["owns"]) != tree:
            self.end_open_review()
            return 2, "Files changed during the review, so it does not count."
        blockers = self.public(fields["BLOCKERS"], whole=True)
        scope, quality = (verdict if verdict == "pass" else "fail" for verdict in verdicts)
        note = blockers if clear else "Unclear answer. " + self.public(message, whole=True)
        unit.record_review(self.ws, item["id"], by=spec_of(reviewer["lane"]), scope=scope, quality=quality,
                           note=clip(note, 1000))
        self.job["reviews"].append(dict(unit=reviewer["id"], tree=tree, clear=clear, blockers=clip(blockers, 2000)))
        self.save()
        # Unowned changes in the project block the proof of a read-only unit.
        with suppress(ValueError):
            self.settle(reviewer, "accepted" if clear else "cancelled",
                        no_receipt="read-only review" if clear else None)
        self.end_open_review()
        if not clear:
            return 2, "The review answer was unclear, so it is no approval."
        if verdicts != ["pass", "pass"]:
            return 1, "The review failed. " + " ".join(blockers.split())[:300]
        state = self.review_state()
        return (0, None) if state == "passed" else (2, f"The review does not count: {state.replace('-', ' ')}.")

    # Reporting

    def report(self, code, why):
        """At most 20 lines."""
        job = self.job
        lines = ["STATUS: " + ("accepted" if why == "Accepted." else STATUS[code])]
        if why:
            lines.append("REASON: " + why)
        if self.found:
            lines.append("FOUND: " + self.found)
        units = self.units()
        items = [units[uid] for uid in job["attempts"] if uid in units]
        if items:
            lanes_used = (f"{spec_of(item['lane'])} ({item['account']}, {item['id']})" for item in items)
            lines.append("LANE: " + " -> ".join(lanes_used))
            files = self.changes()[0]
            names = ", ".join(f"{change} {name}" for name, change in list(files.items())[:10])
            lines.append(f"FILES: {len(files)} changed" + (f": {names}" if files else "")
                         + (f" and {len(files) - 10} more" if len(files) > 10 else ""))
            lines += self.proof_lines(items[-1])
            if items[-1].get("result") == "accepted" and items[-1].get("receipt"):
                try:
                    changed = unit.changed(self.ws, unit.current_receipt(self.ws, items[-1]))
                    if changed:
                        lines.append("CHANGED SINCE ACCEPTANCE: " + ", ".join(changed))
                except (ValueError, OSError):
                    lines.append("NOTE: Cannot verify the accepted receipt. Check it with unit.py show.")
        lost = self.lost(job["lost"])
        if lost:
            lines.append(f"CHANGED OUTSIDE: {len(lost)} uncommitted files. Get them back with "
                         + shlex.join(["git", "restore", f"--source=refs/quebee/outside-{self.uid}", "--", *lost[:5]]))
        steps = self.next(code, items[-1]) if items else []
        notes, room = job["notes"], 19 - len(lines) - len(steps)
        if len(notes) > room:
            shown = max(room - 1, 0)
            notes = notes[:shown] + [f"{len(notes) - shown} more in job.json."]
        lines += ["NOTE: " + note for note in notes] + ["NEXT: " + command for command in steps]
        lines.append(f"LOG: {self.dir.relative_to(self.ws).as_posix()}/")
        text = "\n".join(" ".join(line.split())[:700] for line in lines)
        (self.dir / "result.txt").write_text(text + "\n", encoding="utf-8")
        print(text)
        return code

    def proof_lines(self, item):
        lines = []
        others = {**self.job.get("concurrent", {}), **self.job.get("outside_edits", {})}
        data = self.checked() if item.get("run", {}).get("state") in ("checked", "done") else {}
        others.update(data.get("other_units", {}))
        if others:
            lines.append("FILES OF OTHER UNITS: " + ", ".join(f"{name} ({uid})" for name, uid in others.items()))
        if not data:
            return lines + ["CHECKS: not run after the work"]
        failed = [row for row in data["checks"] if row["exit_code"]]
        lines.append(f"CHECKS: {len(data['checks']) - len(failed)} of {len(data['checks'])} passed"
                     + (" after one correction" if self.job["fixed"] else ""))
        lines.extend(receipt.proof_lines(data))
        lines += [f"CHECK FAILED: {shlex.join(row['argv'])} (exit {row['exit_code']}) "
                  + (row["output_tail"].strip().splitlines() or [""])[-1][:200] for row in failed[:3]]
        lines += list(dict.fromkeys(receipt.check_hint(row) for row in failed if row.get("hidden")))[:3]
        if data["flags"]:
            flags = (f"{flag['id']} {flag['kind']} {flag['file']}" for flag in data["flags"][:5])
            lines.append("FLAGS: " + ", ".join(flags))
        if data["outside_owned"]:
            lines.append("OUTSIDE OWNED PATHS: " + ", ".join(data["outside_owned"][:5]))
        if self.folder != self.ws:
            lines.append(f"COPY: {self.folder}")
        review = item.get("review") or {}
        by = f" by {spec_of(review)}" if review else ""
        lines.append(f"REVIEW: {self.review_state().replace('-', ' ')}{by}")
        return lines

    def next(self, code, item):
        script = shlex.join(["python3", "-I", "-B", str(Path(__file__).resolve())])
        finish = shlex.join(["python3", "-I", "-B", str(Path(unit.__file__).resolve()), "finish", "--unit", item["id"]])
        if "result" in item:
            return [f"{script} resume --unit {self.uid}"] if item.get("run", {}).get("state") == "left" else []
        if item.get("run", {}).get("state") != "done":
            if len(self.job["attempts"]) == MAX_ATTEMPTS and item.get("run", {}).get("kind") not in (None, "ok"):
                return [finish + ' --result rejected --reject-type env --reason "..."']
            return [f"{script} resume --unit {self.uid}"]
        data = self.checked()
        if data["verdict"] == "failed":
            return [finish + ' --result rejected --reject-type impl --reason "..."']
        steps = []
        if self.folder != self.ws and self.folder.exists():
            steps.append(f"{script} land --unit {self.uid}")
        if self.review_state() in ("required", "stale", "failed"):
            steps.append(f"{script} review --unit {self.uid}")
        checks = "".join(" --check " + shlex.quote(shown(check)) for check in self.job["checks"])
        limit = "" if self.job["check_timeout"] == 300 else f" --timeout {self.job['check_timeout']:g}"
        flags = "".join(" --accept-flag " + flag["id"] for flag in data["flags"])
        return steps + [finish + " --result accepted" + checks + limit + (flags + ' --reason "..."' if flags else "")]


REPORT = """

End with exactly this report:
STATUS: done | partial | blocked
RESULT: what is different now
EVIDENCE: files changed, checks and their results
NOT DONE: skipped, assumed or uncertain points
"""


def new_job(ws, args):
    owns = sorted({receipt.owned_path(name) for name in args.owns})
    if not all(receipt.split_check(check) for check in args.check) or args.timeout <= 0 or args.check_timeout <= 0:
        raise ValueError("Use non-empty checks and positive time limits.")
    workcopy._project(ws)
    result = subprocess.run(["git", "check-ignore", "-q", f"{RUNS}/x"], cwd=ws, stdin=subprocess.DEVNULL)
    if receipt.owns(RUNS, owns) and result.returncode != 0:
        raise ValueError("Own narrower paths or add .orchestration/ to .gitignore.")
    names = REQUEST + ("target", "despite_others", "copy", "timeout", "check_timeout", "no_fix", "no_handover",
                       "or_other", "review", "accept")
    notes = ["A check holds a credential. Commands show it as [REDACTED]. Put it back if the check has to run again."
             ] if any(map(credentials, args.check)) else []
    return dict({name: getattr(args, name) for name in names}, owns=owns, checks=args.check, attempts=[], tried=[],
                notes=notes, fixed=False, started=receipt.utc_now(), outside={}, lost=[])


def dry_run(ws, args, job, brief):
    notes = []
    row, _, _, decision = choose(ws, {key: job[key] for key in REQUEST}, copy=job["copy"], note=notes.append, dry=True)
    client = (row.get("runner") or "codex").split()[0] if "connection" in row else CLIENTS[row["pool"]]
    lint = brief_lint.lint_brief(brief, runner=client, files=job["owns"], workspace=ws, unit_size=job["unit_size"])
    print(f"STATUS: {'could start' if lint['ok'] else 'the brief needs changes'}. Nothing was started.")
    print(f"LANE: {spec_of(row)} ({account_of(row)}, {client})")
    print(f"FOLDER: {'a separate copy' if job['copy'] else ws}")
    print("OWNS: " + ", ".join(job["owns"]))
    for check in job["checks"]:
        print("CHECK: " + shown(check))
    if "no_review_capacity" in decision.get("warning_codes", ()):
        notes.append("No independent reviewer lane could start now.")
    for text in lint["errors"] + lint["warnings"] + notes:
        print("NOTE: " + text)
    return 0 if lint["ok"] else 2


def start(ws, args):
    job = new_job(ws, args)
    automatic = os.environ.pop("QUEBEE_AUTO_LAND", "") == "1" or args.accept
    brief = (ws / args.brief).read_text(encoding="utf-8-sig")
    job["bugfix"] = args.bugfix if args.bugfix is not None else bool(BUGFIX.search(f"{args.unit}\n{brief[:600]}"))
    if any(field not in brief for field in brief_lint.RETURN_FIELDS):
        brief = brief.rstrip() + REPORT
    if args.dry_run:
        return dry_run(ws, args, job, brief)
    run = Run(ws, args.unit)
    with run.lock():
        if run.job and run.job["attempts"]:
            raise Stop(2, f"{args.unit} was already started. Use qb run resume --unit {args.unit}.")
        run.job = job
        (run.dir / "brief.md").write_text(brief, encoding="utf-8")
        if args.copy and automatic:
            # Even after interruption, a copy must never be accepted before it lands.
            job["auto_land"] = {"accept": args.accept}
            job["accept"] = False
        run.save()
        return finish_run(run)


def project_lock(ws):
    # Serialize project checks and landing. A worker can run much longer than a JSON update.
    return file_mutex(ws / ".orchestration/.project-work.lock", timeout_sec=float("inf"))


def worker_slots(ws, locks, alone):
    """Called under project_lock. Take one slot for a copy, all four for a project worker."""
    for number in range(4):
        timeout = float("inf") if alone or number == 3 else 0
        try:
            locks.enter_context(file_mutex(ws / f".orchestration/.worker-{number}.lock", timeout_sec=timeout))
        except TimeoutError:
            continue
        if not alone:
            break


def copy_needs_project(run):
    before = run.dir / "before.json"
    if not before.exists():
        return None
    checks = json.loads(before.read_text(encoding="utf-8"))["checks"]
    if not any(row["exit_code"] for row in checks):
        return None
    folder = run.job["folder"]
    try:
        run.job["folder"] = None
        project = run.measure("before")["checks"]
    finally:
        run.job["folder"] = folder
    if any(copy["exit_code"] and not local["exit_code"] for copy, local in zip(checks, project)):
        return "A check failed only in the copy."
    # A failing project check can hide a different failure in the copy.
    rows = receipt.git(run.ws, "--no-optional-locks", "status", "--porcelain=v1", "-z",
                       "--ignored=matching", "--untracked-files=normal", "--no-renames")
    for row in workcopy._names(rows):
        name = row[3:]
        if (row.startswith("!! ") and name.endswith("/")
                and Path(name).name in ("node_modules", ".venv", "venv", "vendor", "Pods", ".tox")
                and not (run.folder / name).is_dir()):
            return f"A check failed in both folders. The copy lacks the ignored dependency folder {name}."
    return None


def prepare_copy(run):
    """Prepare once under the project lock, including after an interrupted reservation."""
    job, ws = run.job, run.ws
    if not job["copy"]:
        return "The selected client needs the project folder."
    if not job.get("folder"):
        try:
            opened = workcopy.open_copy(ws, run.uid, clean=job["owns"])
        except (OSError, ValueError) as error:
            return run.public(str(error))
        # Git still reports untracked files in the project even when the snapshot contains them.
        base = opened["base"]
        job["auto_land"]["origin"] = opened["origin"]
        job["auto_land"]["initial"] = {name: receipt.dirty_state(ws, base, name, status, {})
                                       for name, status in receipt.changed_files(ws, base).items()}
    run.prepare(run.last())
    reason = copy_needs_project(run)
    if reason:
        close_copy(run, discard=True)  # Only the checks ran in it.
        job.pop("tree")
        (run.dir / "before.pid").unlink(missing_ok=True)
        return reason + " Use .orchestration/copy-setup.json to prepare parallel copies."
    return None


def start_copy(run):
    job, ws = run.job, run.ws
    accept = job["auto_land"]["accept"]
    choice = None
    if not job["attempts"] or run.uid not in run.units():
        # A connected client can work only in the project. Keep it usable on its own.
        job["copy"] = False
        choice = run.pick()
        job["copy"] = "connection" not in choice[0]
    with ExitStack() as worker:
        with project_lock(ws):
            if choice:
                run.reserve(choice)
            if "tree" not in job and (reason := prepare_copy(run)):
                run.note(f"{reason} Running this job alone in the project folder.")
                job.update(copy=False, folder=None, accept=accept)
                run.save()
            worker_slots(ws, worker, alone=not job["copy"])
            if not job["copy"]:
                return run.go()
            if run.folder == ws:
                return finish_landing(run, accept)
            item = run.last()
            if item.get("run", {}).get("state") == "done" and "result" not in item:
                return land_copy(run, accept=accept)
        code, why = run.go()
    if code:
        return code, why
    with project_lock(ws):
        return land_copy(run, accept=accept)


def finish_run(run, action=None):
    try:
        if action is None and "auto_land" in run.job:
            code, why = start_copy(run)
        else:
            code, why = (action or run.go)()
    except Stop as stop:
        code, why = stop.code, str(stop)
    except (*READ_ERRORS, KeyError, TypeError, subprocess.SubprocessError) as error:
        details = run.public(str(error))
        code, why = 2, f"{type(error).__name__}: {details}" if isinstance(error, (KeyError, TypeError)) else details
    run.save()
    return run.report(code, why)


def resume(ws, args):
    run = Run(ws, args.unit)
    if not run.job:
        raise Stop(2, f"qb run did not start {args.unit}. Use unit.py show {args.unit}.")
    with run.lock():
        if not run.job["attempts"] and "auto_land" not in run.job:
            raise Stop(2, f"{args.unit} has not started. Use qb run start.")
        units = run.units()
        # A refreshed quota can release a lane. A login or work failure follows the job.
        run.job["tried"] = [run.failed_lane(units[uid]) for uid in run.job["attempts"]
                            if units.get(uid, {}).get("run", {}).get("kind")
                            not in (None, "ok", "quota", "rate", "network", "server")]
        run.job["or_other"] = run.job["or_other"] or args.or_other
        item = units.get(run.job["attempts"][-1], {}) if run.job["attempts"] else {}
        state = item.get("run", {})
        run.resumed = state.get("state") == "worked" and state["kind"] != "ok"
        if not item or state.get("state") == "left":
            run.found = "The next attempt had not started."
        elif "launched_at" not in item:
            run.found = "The unit was reserved. No worker had started."
        elif state.get("state") == "worked":
            run.found = ("The worker had finished. Its work was not checked yet." if state["kind"] == "ok"
                         else "The worker had stopped. " + state["why"])
        elif state.get("state") in ("checked", "done"):
            run.found = "The worker had finished and its checks were done."
        return finish_run(run)


def review(ws, args):
    run = Run(ws, args.unit)
    if not run.job:
        raise Stop(2, f"qb run did not start {args.unit}. Use unit.py review.")
    with run.lock():
        return finish_run(run, lambda: run.review_command(args.candidate))


def undo(ws, args):
    run = Run(ws, args.unit)
    with run.lock():
        if not args.redo and run.job and run.job["copy"] and ("folder" not in run.job or run.job["folder"]):
            raise Stop(2, f"Land the copy before using undo, or save and close it with "
                       f"workcopy.py close --unit {args.unit}.")
        command, uid = "redo" if args.redo else "undo", run.last()["id"] if run.job else args.unit
        return workcopy.main(["--workspace", str(ws), command, "--unit", uid,
                              *(["--force"] if args.force else [])])


def close_copy(run, discard=False):
    try:
        workcopy.close_copy(run.ws, run.uid)
    except ValueError as error:
        if discard:
            workcopy.close_copy(run.ws, run.uid, discard_ignored=True)
            print(f"Closed the copy without its ignored files. {error}")
        else:
            text = f"The copy stays open. {error}"
            if run.job:
                run.note(text)
            print(text)


def finish_landing(run, accept, discard=False):
    """The files are already in the project. Resume here if its checks were interrupted."""
    item = run.last()
    if "result" in item:
        outcome = run.go()
    else:
        run.check(item, fresh=item["run"]["state"] != "checking", then="done")
        run.job["accept"] = accept
        try:
            outcome = run.close(run.last())
        except ValueError:
            # Acceptance needs something else, such as a review. The copy is no longer needed.
            close_copy(run, discard)
            run.job.pop("auto_land")
            raise
    close_copy(run, discard)
    run.job.pop("auto_land")
    return outcome


def land_copy(run, *, accept=None, discard=False):
    """Manual land leaves the final check to finish. Automatic land needs a project receipt now."""
    item, job = run.last(), run.job
    if job and job.get("copy") and run.folder == run.ws:
        # Landing already succeeded. A later --discard-ignored must only close the copy.
        close_copy(run, discard)
        return 0, "Already landed."
    if job and run.folder != run.ws:
        if item.get("run", {}).get("state") != "done":
            raise Stop(2, f"Finish the work first. Run qb run resume --unit {run.uid}.")
        if not (run.dir / "checks.json").exists() or run.stale(item):
            run.check(item, then="done")
        if run.checked()["verdict"] == "failed":
            return 1, "A check failed. Nothing landed. The copy stays open."
        if accept is not None:
            code, why = run.proof(item)
            if code:
                return code, why
        elif run.stale(item):
            return 2, "Files changed during the checks. Nothing landed. The copy stays open."
    result = workcopy.land(run.ws, run.uid, item["owned"])
    if result["status"] != "landed":
        paths = result.get("conflicts") or result["outside_owned"]
        reason = "Land conflict" if "conflicts" in result else "Files outside the owned paths"
        command = "resume" if accept is not None else "land"
        message = (f"{reason}: {', '.join(paths)}. The copy stays open. "
                   f"Resolve the files and run qb run {command} --unit {run.uid}.")
        return (2 if accept is not None else 1), message
    if job:
        if "auto_land" in job:
            # Bind the final attempt's project receipt to the same base as the copy.
            with state_lock(run.log):
                unit.append_event(run.log, item["id"], "receipt", base=job["base"],
                                  origin=job["auto_land"]["origin"], initial=job["auto_land"]["initial"])
            if accept is None:
                job.pop("auto_land")
        job["folder"] = None
        run.save()
    if accept is not None:
        return finish_landing(run, accept, discard)
    close_copy(run, discard)
    return 0, "Landed."


def land(ws, args):
    run = Run(ws, args.unit)
    with run.lock(), project_lock(ws):
        code, why = land_copy(run, discard=args.discard_ignored)
        print(why)
        if not code and run.job:
            for command in run.next(0, run.last()):
                print("Next: " + command)
        return code


def combine(ws, args):
    checks = [part for check in args.check for part in ("--check", check)]
    units = [part for uid in args.units for part in ("--unit", uid)]
    with check_output(args.check):
        return workcopy.main(["--workspace", str(ws), "combine", *units, *checks, "--timeout", str(args.timeout)])


def again(ws, args):
    """Another turn for a connected pool, whose own run command takes a reservation only once."""
    item = unit.load_units(ws / unit.LOG)[args.unit]
    lane = item["lane"]
    card = connect_ai.load(ws).get(lane["pool"])
    if not card or connect_ai.digest(card) != lane["connection"] or not connect_ai.approved(card, lane["model"]):
        raise ValueError("Connection changed. Repeat the trial and reserve a new unit.")
    connect_ai.launch(ws, lane["pool"], card, lane["model"], sys.stdin.read(), lane["effort"], args.unit, item["size"])
    return 0


def check_now(ws, args):
    """The process that run_checks starts. Its answer is a file, so a runner that dies loses nothing."""
    run = Run(ws, args.unit)
    try:
        data = run.measure(args.name)
    except (*READ_ERRORS, subprocess.SubprocessError) as error:
        data = {"error": run.public(str(error))}
    write_atomic(run.dir / f"{args.name}.json", json.dumps(data, indent=1) + "\n")
    return 0


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__, epilog="Exit codes: 0 proven, 1 failed, 2 a person has to "
                                     "decide, 3 could not start (no quota or lane).")
    parser.add_argument("--workspace", type=Path, default=Path("."))
    commands = parser.add_subparsers(dest="command", required=True, metavar="start|resume|review|undo|land|combine")
    actions = dict(start=start, resume=resume, review=review, undo=undo, land=land, combine=combine, _again=again,
                   _check=check_now)
    subs = {name: commands.add_parser(name) for name in actions}
    for name, sub in subs.items():
        sub.add_argument("--workspace", type=Path, default=argparse.SUPPRESS)
        if name != "combine":
            sub.add_argument("--unit", required=True)
    subs["_check"].add_argument("--name", choices=("before", "checks"), required=True)
    sub = subs["start"]
    unit.start_arguments(sub, automatic=True)
    sub.add_argument("--check", action="append", required=True, help="Command to run without a shell")
    sub.add_argument("--bugfix", action=argparse.BooleanOptionalAction,
                     help="Require a failing check before a bug fix for --accept. By default use the brief.")
    sub.add_argument("--check-timeout", metavar="SECONDS", **receipt.CHECK_TIMEOUT)
    sub.add_argument("--timeout", type=float, default=60, metavar="MIN", help="Minutes per worker turn (default 60)")
    for flag, help_text in (
        ("--copy", "Work in a separate folder."),
        ("--no-fix", "No correction round."),
        ("--no-handover", "No second lane after files were written."),
        ("--review", "Ask for independent review when required or recommended."),
        ("--accept", "Accept if proven, without open flags and without a due review."),
        ("--dry-run", "Show the lane and start nothing."),
    ):
        sub.add_argument(flag, action="store_true", help=help_text)
    subs["resume"].add_argument("--or-other", action="store_true")
    subs["review"].add_argument("--candidate", metavar="MODEL:EFFORT")
    subs["undo"].add_argument("--force", action="store_true")
    subs["undo"].add_argument("--redo", action="store_true")
    subs["land"].add_argument("--discard-ignored", action="store_true")
    subs["combine"].add_argument("--units", nargs="+", required=True)
    subs["combine"].add_argument("--check", action="append", default=[])
    subs["combine"].add_argument("--timeout", type=float, default=300, metavar="SECONDS")
    args = parser.parse_args(argv)
    code = 2
    try:
        if args.command == "start" and args.account and not args.candidate:
            raise ValueError("--account requires --candidate.")
        return actions[args.command](args.workspace.resolve(), args)
    except Stop as stop:
        code, reason = stop.code, str(stop)
    except (*READ_ERRORS, KeyError, TypeError, subprocess.SubprocessError) as error:
        reason = " ".join(str(error).splitlines())
    print(f"STATUS: {STATUS[code]}\nREASON: {reason}")
    return code


if __name__ == "__main__":
    sys.exit(main())
