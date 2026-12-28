"""Take one unit from the brief to a proven result."""

import argparse
from collections import deque
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time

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
REQUEST = ("role", "unit_size", "difficulty", "high_stakes", "restricted_data", "author_family", "candidate", "account")
# These failures concern the whole account. The others concern one lane.
ACCOUNT_KINDS = {"quota", "rate", "login", "server", "network"}
# Decision codes that allow a lane.
APPROVALS = {"ready", "easy_trial", "easy_floor_off", "good_enough", "expires_soon"}
OWN_KEYS = {"claude": ("ANTHROPIC_", "CLAUDE_"), "codex": ("OPENAI_", "CODEX_"),
            "agy": ("GEMINI_", "GOOGLE_", "ANTIGRAVITY_")}
KEY_NAME = re.compile(r"(?:^|_)(?:API_?KEY|KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIALS?)(?:_|$)", re.I)
# A report line can use a Markdown list, heading or bold text.
BLOCKED = re.compile(r"^[ \t]*(?:(?:[-+*]|\d+[.)]|#{1,6})[ \t]+)?(?:\*\*|__)?"
                     r"STATUS(?:\*\*|__)?[ \t]*:(?:[ \t]|\*\*|__)*blocked(?:\*\*|__)?(?!\w)", re.I | re.M)
BLOCKED_REPORT = "The worker reported that it was blocked."
# What stands before the value in a text that a receipt hides.
SECRET_NAME = re.compile(rf"""(?:[\w-]+["']?\s*[:=]\s*|(?:bearer|basic|{receipt.SECRET_OPTION})\s+)?""", re.I)
ERROR_LINE = re.compile(r"error|fail|exception|traceback|assert|expected|fatal|panic", re.I)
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
TEE = ("import subprocess, sys; sys.exit(subprocess.call(sys.argv[2:], stdout=open(sys.argv[1], 'wb'), "
       "stderr=subprocess.STDOUT))")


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
                or KEY_NAME.search(key) or re.search(r"(?:access_key_id|pwd)$", key, re.I)):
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


def choose(ws, request, tried=(), *, write=True, copy=False, avoid=(), note=lambda text: None, dry=False, terminal=None):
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

    def usable(row, report):
        if explicit:
            ready = report["decision"]["can_start"]
        else:
            ready = (lanes.dispatch_ok(row, authorized=not report["advisory"]) and (row["cross_family"] or not strict)
                     and not runners.resting(ws, account_of(row), time.time()))
        return ready and known(row) and row["family"] not in avoid and not failed(row)

    def known(row):
        return write and not copy if "connection" in row else row["pool"] in CLIENTS

    def failed(row):
        return account_of(row) in tried or [row["model"], row["effort"], row["pool"]] in tried

    report = resolve()
    rows = report["ranked"] + report["excluded"]
    unread = {account_of(row) for row in rows if (row["stale"] or row["quota_unknown"])
              and lanes.EXCLUSION_CODES.keys().isdisjoint(row.get("reasons", ()))}
    if not dry and any([refresh(ws, account) for account in sorted(unread)]):
        report = resolve()
    waiting = report["decision"].get("wait_lane")
    if waiting and account_of(waiting) not in tried and [waiting[k] for k in ("model", "effort", "pool")] not in tried:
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
            (failed(chosen), "It already failed here."),
            (not known(chosen), "UOS cannot start it for this work."),
            (not explicit and runners.resting(ws, account_of(chosen), time.time()),
             "It failed repeatedly and rests for up to 15 minutes.")) if true]
    if dry and unread:
        reasons.append("A real start reads the quota first.")
    reasons = " ".join(reasons)
    raise Stop(3, f"{explicit or 'No lane'} can{'not' if explicit else ''} start now. {reasons}")


def worker_env(ws, client, env):
    """Keep only the keys of the worker's own provider."""
    hidden = {env.get(card["key_env"]) for card in connect_ai.load(ws).values() if card["key_env"]} - {None, ""}
    # Claude Code does not start inside another session while CLAUDECODE is set.
    return {name: value for name, value in env.items() if name != "CLAUDECODE" and value not in hidden
            and (name.startswith(OWN_KEYS[client]) or not KEY_NAME.search(name))}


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
    if "connection" in lane and kind == "failed":
        kind, why = "config", result.stderr.strip()[-300:] or why
    if BLOCKED.search(result.message or ""):
        kind, why = "blocked", BLOCKED_REPORT
    runners.rest(ws, account, kind)
    return result, kind, why


def running(log):
    try:
        pid = int(log.with_suffix(".pid").read_text())
        return codex_pool.is_pid_alive(pid) and (os.name == "nt" or os.getpgid(pid) == pid)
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
             if not name.startswith(".orchestration/")}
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


def relevant(text, limit):
    """The end of the output and the error lines before it."""
    if len(text.encode("utf-8")) <= limit:
        return text
    end = clip(text, limit * 2 // 3, tail=True)
    errors = "\n".join(line[:300] for line in text[:-len(end)].splitlines() if ERROR_LINE.search(line))
    return clip(errors, limit // 3 - 5, tail=True) + "\n...\n" + end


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
        mutex = file_mutex(self.dir / ".lock", timeout_sec=0)
        try:
            mutex.__enter__()
        except TimeoutError:
            raise Stop(2, f"{self.uid} is running in another process.") from None
        try:
            self.__init__(self.ws, self.uid)  # Another process may have moved on before the lock.
            yield self
        finally:
            mutex.__exit__(None, None, None)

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
            raise Stop(2, f"{self.uid} has not started. Use uos run start.")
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
            try:
                codex_pool._update_unit(self.ws, item["id"], lambda row: row.setdefault("started_at", now))
            except codex_pool.PoolError:
                pass

    def finished(self, item):
        """Record when the worker ended. The manager still decides the result."""
        if "finished_at" in item:
            return
        ended = item.get("run", {}).get("ended") or receipt.utc_now()
        state, now = self.ws / lanes.WORKSPACE_STATE, lanes._evaluation_time(None)
        with state_lock(self.log.with_name("unit-" + item["id"])):
            snapshot, skipped = unit.burn_snapshot(state, item["id"], now)
            if not skipped:
                ended = lanes.mark_unit_finished(state, unit=item["id"], now=now,
                                                 finished_at=None if snapshot.get("finished_at") else ended)["finished_at"]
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
            receipt.git(self.ws, "update-ref", f"refs/uos/pre-{attempts[-1]}", f"refs/uos/pre-{self.uid}")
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
            for check, row in zip(job["checks"], data["checks"]):
                if row["exit_code"] == 0:
                    self.note(f"Passed before the work, so it proves no change: {shown(check)}")
        self.save_outside()
        job["tree"] = capture(self.folder, job["owns"])
        self.save()

    def save_outside(self):
        """Save uncommitted files outside the owned paths. Git has no other copy if the worker damages them."""
        files = states(self.ws, receipt.changed_files(self.ws, "HEAD"))
        outside = {name: state for name, state in files.items() if state[0] and not receipt.owns(name, self.job["owns"])}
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
            raise Stop(2, f"{spec_of(lane)} is no longer allowed here. "
                       f"{' '.join(why.reason(code, 'en') for code in codes or ['advisory_only'])} Its next turn did not start.")

    def turn(self, item, prompt, *, session=None, correction=False, **fields):
        """Start the worker once and record how it ended."""
        self.permit(item)
        if correction:
            self.job["fixed"] = True
            self.save()
        run = item.get("run", {})
        number = run.get("turn", 0) + 1
        state = dict(state="working", turn=number, **fields)
        if number == 1:
            unit.record_launch(self.ws, item["id"], run=state)
            self.started(item)
        else:
            self.step(item, **state)
        folder, owned = self.folder, self.job["owns"]
        before = capture(folder, owned)
        result, kind, why = launch(self.ws, folder, item, prompt,
                                   self.dir / f"{item['id']}-{number}.log", self.job["timeout"],
                                   session=session, again=number > 1)
        if kind == "denied" and result.completed and result.exit_code == 0:
            if any(not name.startswith(".orchestration/") for name in workcopy._diff(folder, before, capture(folder, owned))):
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
        # Units that were open at the same time may change their own files.
        others = [path for other in self.units().values() if "result" not in other or other["time"] >= job["started"]
                  for path in other["owned"]]
        job["lost"] = self.lost(name for name in job["outside"] if not receipt.owns(name, others))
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
            self.step(item, state="worked", kind=kind, why=self.public(why), session=result.session, ended=receipt.utc_now())
        elif result.completed:
            self.found = found + "The worker had finished. Its work was not checked yet."
            self.step(item, state="worked", kind="ok", session=result.session, ended=receipt.utc_now())
        elif self.changes()[0]:
            self.found = found + "The worker had written files but not finished. It goes on with them."
            self.turn(item, self.prompt(), session=result.session)
        else:
            self.found = found + "The worker had ended without writing a file. A new attempt starts."
            self.hand_over(item, False)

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
            lane = item["lane"]
            self.job["tried"].append(item["account"] if kind in ACCOUNT_KINDS
                                     else [lane["model"], lane["effort"], lane["pool"]])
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
            while running(pid):
                time.sleep(0.1)
        return json.loads(out.read_text(encoding="utf-8")) if out.exists() else None

    def measure(self, name):
        """The work of the process that run_checks starts."""
        job, item = self.job, self.last()
        with connect_ai.without_keys(self.ws, item["lane"], job["checks"]), check_output(job["checks"]):
            if name == "before":
                return {"checks": self.run_all()}
            data = self.prove(item)
            failed = [(check, row) for check, row in zip(job["checks"], data["checks"]) if row["exit_code"]]
            data["failed"] = len(failed)
            data["failure"] = self.failure(failed) if failed and self.may_correct() else None
            return data

    def run_all(self):
        return self.clean([receipt.run_check(self.folder, shlex.split(check), self.job["check_timeout"])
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
                    check=job["checks"], accept_flag=[], reason=""), unit_changes=look)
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
            output = row["output_tail"]
            if len(output.encode("utf-8")) > 2000 and not row["timed_out"]:  # A receipt keeps only the last 2 KB.
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory, "output")
                    receipt.run_check(self.folder, [sys.executable, "-I", "-B", "-c", TEE, str(path), *shlex.split(check)],
                                      self.job["check_timeout"])
                    if path.exists():
                        output = self.public(path.read_text(encoding="utf-8", errors="replace")) or output
            reason = "time limit" if row["timed_out"] else f"exit {row['exit_code']}"
            parts.append(f"Command: {shown(check)}\nResult: {reason}\n{relevant(output, MAX_OUTPUT // len(failed))}")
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
                self.settle(item, "rejected" if self.changes()[0] else "cancelled", item["run"].get("why") or "Stopped.")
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
        if job["review"] and self.review_state() in ("required", "stale"):
            if self.folder != self.ws:
                self.note("The review follows after landing.")
            else:
                code, why = self.review()
                if code:
                    return min(code, 2), why
        if self.review_state() == "failed":
            return 1, "The review failed."
        if job["accept"]:
            self.settle(item, "accepted")
            return 0, "Accepted."
        return 0, None

    def review_state(self):
        item = self.last()
        return unit.review_details(self.ws, item, unit.unit_changes(self.ws, item)[0])["review_state"]

    # Reviewing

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

    def review(self, candidate=None):
        """Ask an independent model for a review and store its verdicts."""
        job, item = self.job, self.last()
        reviews = job.setdefault("reviews", [])
        if "result" in item:
            raise Stop(2, f"{item['id']} is already {item['result']}.")
        if item.get("run", {}).get("state") != "done":
            raise Stop(2, f"The work is not finished. Use uos run resume --unit {self.uid}.")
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
        units = self.units()
        # Everyone who wrote files is an author.
        authors = {row["lane"].get("family") or lanes._infer_model_family(row["lane"]["model"])
                   for row in (units[uid] for uid in job["attempts"] if uid in units) if row.get("result") != "cancelled"}
        author = item["lane"].get("family") or lanes._infer_model_family(item["lane"]["model"])
        request = dict(role="review", unit_size=job["unit_size"], difficulty="normal", high_stakes=True,
                       restricted_data=job["restricted_data"], author_family=author, candidate=candidate, account=None)
        tried, why, job["review_tree"], terminal = [], "No reviewer answered.", tree, sys.stderr
        for _ in range(MAX_ATTEMPTS):
            try:
                with self.quiet():
                    row, _, account, _ = choose(self.ws, request, tried, write=False, avoid=authors, note=self.note,
                                                terminal=terminal)
            except Stop as stop:
                return (2 if tried else 3), f"{why} {stop}" if tried else f"No independent review. {stop}"
            result, kind, why, reviewer = self.ask(item, row, account, text)
            if kind == "ok":
                return self.store_review(item, reviewer, result.message, tree)
            if kind == "blocked":
                return 2, why
            tried.append(account_of(row) if kind in ACCOUNT_KINDS else [row["model"], row["effort"], row["pool"]])
        return 2, why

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
        unit.record_review(self.ws, item["id"], by=spec_of(reviewer["lane"]), scope=scope, quality=quality,
                           note=clip(blockers if clear else "Unclear answer. " + self.public(message, whole=True), 1000))
        self.job["reviews"].append({"unit": reviewer["id"], "tree": tree, "clear": clear, "blockers": clip(blockers, 2000)})
        self.save()
        try:
            self.settle(reviewer, "accepted" if clear else "cancelled", no_receipt="read-only review" if clear else None)
        except ValueError:  # Unowned changes in the project block the proof of a read-only unit.
            pass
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
            lines.append("LANE: " + " -> ".join(f"{spec_of(item['lane'])} ({item['account']}, {item['id']})" for item in items))
            files = self.changes()[0]
            names = ", ".join(f"{change} {name}" for name, change in list(files.items())[:10])
            lines.append(f"FILES: {len(files)} changed" + (f": {names}" if files else "")
                         + (f" and {len(files) - 10} more" if len(files) > 10 else ""))
            lines += self.proof_lines(items[-1])
        lost = self.lost(job["lost"])
        if lost:
            lines.append(f"CHANGED OUTSIDE: {len(lost)} uncommitted files. Get them back with "
                         + shlex.join(["git", "restore", f"--source=refs/uos/outside-{self.uid}", "--", *lost[:5]]))
        steps = self.next(code, items[-1]) if items else []
        notes, room = job["notes"], 19 - len(lines) - len(steps)
        if len(notes) > room:
            notes = notes[:room - 1] + [f"{len(notes) - room + 1} more in job.json."]
        lines += ["NOTE: " + note for note in notes] + ["NEXT: " + command for command in steps]
        lines.append(f"LOG: {self.dir.relative_to(self.ws).as_posix()}/")
        text = "\n".join(" ".join(line.split())[:700] for line in lines)
        (self.dir / "result.txt").write_text(text + "\n", encoding="utf-8")
        print(text)
        return code

    def proof_lines(self, item):
        if item.get("run", {}).get("state") not in ("checked", "done"):
            return ["CHECKS: not run after the work"]
        data = self.checked()
        failed = [row for row in data["checks"] if row["exit_code"]]
        lines = [f"CHECKS: {len(data['checks']) - len(failed)} of {len(data['checks'])} passed"
                 + (" after one correction" if self.job["fixed"] else "")]
        lines += [f"CHECK FAILED: {shlex.join(row['argv'])} (exit {row['exit_code']}) "
                  + (row["output_tail"].strip().splitlines() or [""])[-1][:200] for row in failed[:3]]
        if data["flags"]:
            lines.append("FLAGS: " + ", ".join(f"{flag['id']} {flag['kind']} {flag['file']}" for flag in data["flags"][:5]))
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
    if args.accept and args.copy:
        raise ValueError("--accept cannot accept a copy. Land it first.")
    ignored = subprocess.run(["git", "check-ignore", "-q", f"{RUNS}/x"], cwd=ws, stdin=subprocess.DEVNULL).returncode == 0
    if receipt.owns(".orchestration/runs", owns) and not ignored:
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
    brief = (ws / args.brief).read_text(encoding="utf-8-sig")
    if any(field not in brief for field in brief_lint.RETURN_FIELDS):
        brief = brief.rstrip() + REPORT
    if args.dry_run:
        return dry_run(ws, args, job, brief)
    run = Run(ws, args.unit)
    with run.lock():
        if run.job and run.job["attempts"]:
            raise Stop(2, f"{args.unit} was already started. Use uos run resume --unit {args.unit}.")
        run.job = job
        (run.dir / "brief.md").write_text(brief, encoding="utf-8")
        run.save()
        return finish_run(run)


def finish_run(run, action=None):
    try:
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
        raise Stop(2, f"uos run did not start {args.unit}. Use unit.py show {args.unit}.")
    with run.lock():
        if not run.job["attempts"]:
            raise Stop(2, f"{args.unit} has not started. Use uos run start.")
        run.job["tried"] = []
        run.job["or_other"] = run.job["or_other"] or args.or_other
        item = run.units().get(run.job["attempts"][-1], {})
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
        raise Stop(2, f"uos run did not start {args.unit}. Use unit.py review.")
    with run.lock():
        return finish_run(run, lambda: run.review_command(args.candidate))


def undo(ws, args):
    run = Run(ws, args.unit)
    with run.lock():
        if not args.redo and run.job and run.job["copy"] and ("folder" not in run.job or run.job["folder"]):
            raise Stop(2, f"Land the copy before using undo, or save and close it with workcopy.py close --unit {args.unit}.")
        command, uid = "redo" if args.redo else "undo", run.last()["id"] if run.job else args.unit
        return workcopy.main(["--workspace", str(ws), command, "--unit", uid,
                              *(["--force"] if args.force else [])])


def land(ws, args):
    run = Run(ws, args.unit)
    with run.lock():
        item = run.last()
        code = workcopy.main(["--workspace", str(ws), "land", "--unit", args.unit, "--owned", *item["owned"]])
        if code:
            return code
        try:
            workcopy.close_copy(ws, args.unit)
        except ValueError as error:
            if not args.discard_ignored:
                print(f"The copy stays open. {error}")
            else:
                workcopy.close_copy(ws, args.unit, discard_ignored=True)
                print(f"Closed the copy without its ignored files. {error}")
        if run.job:
            run.job["folder"] = None
            run.save()
            for command in run.next(0, item):
                print("Next: " + command)
        return 0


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
    sub.add_argument("--role", choices=lanes.ROLES, required=True)
    sub.add_argument("--unit-size", choices=lanes.UNIT_SIZES, required=True)
    sub.add_argument("--difficulty", choices=lanes.DIFFICULTIES, default="normal")
    sub.add_argument("--high-stakes", action="store_true")
    sub.add_argument("--restricted-data", action="store_true")
    sub.add_argument("--author-family")
    sub.add_argument("--candidate", metavar="MODEL:EFFORT")
    sub.add_argument("--account")
    sub.add_argument("--or-other", action="store_true", help="Allow another lane if --candidate cannot work.")
    sub.add_argument("--brief", required=True)
    sub.add_argument("--owns", nargs="+", action="extend", required=True)
    sub.add_argument("--target")
    sub.add_argument("--despite-others", action="store_true")
    sub.add_argument("--check", action="append", required=True, help="Command to run without a shell")
    sub.add_argument("--check-timeout", type=float, default=300, metavar="SECONDS", help="Seconds per check (default 300)")
    sub.add_argument("--timeout", type=float, default=60, metavar="MIN", help="Minutes per worker turn (default 60)")
    sub.add_argument("--copy", action="store_true", help="Work in a separate folder.")
    sub.add_argument("--no-fix", action="store_true", help="No correction round.")
    sub.add_argument("--no-handover", action="store_true", help="No second lane after files were written.")
    sub.add_argument("--review", action="store_true", help="Get the independent review if one is required.")
    sub.add_argument("--accept", action="store_true", help="Accept if proven, without open flags and without a due review.")
    sub.add_argument("--dry-run", action="store_true", help="Show the lane and start nothing.")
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
