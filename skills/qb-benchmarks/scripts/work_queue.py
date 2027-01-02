"""Line up work and run it from the project terminal."""

import argparse
from collections import Counter
from contextlib import ExitStack, suppress
from datetime import datetime, timedelta, timezone
from graphlib import CycleError, TopologicalSorter
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import notify
import read_quota
import receipt
from receipt import owned_paths
import resolve_lanes as lanes
from catalogs import _configure_stdio, safe_output, write_atomic
from state_lock import file_mutex, state_lock
from qb import HERE, command_language
import workcopy


RUN = HERE / "run.py"
QUEUE = ".orchestration/work-queue.json"
OPEN = {"running", "reserved", "finished"}
WORDS = {
    "queued": "sırada", "running": "çalışıyor", "finished": "bitti", "failed": "başarısız",
    "waiting for you": "seni bekliyor", "accepted": "kabul edildi",
}
GROUP = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
         else {"start_new_session": True})


def load(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"paused": False, "units": []}


def save(path, data):
    write_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def unit_rows(ws):
    result = subprocess.run([sys.executable, "-I", "-B", str(HERE / "unit.py"), "list", "--format", "json"],
                            cwd=ws, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, check=True, **GROUP)
    rows = {row["id"]: row for row in json.loads(result.stdout)}
    runs = safe_output(ws, ".orchestration/runs")
    jobs = rows.copy()
    for uid in rows:
        receipt.receipt_path(ws, uid)
        path = safe_output(safe_output(runs, uid), "job.json")
        if path.is_file():
            attempts = json.loads(path.read_text(encoding="utf-8")).get("attempts", [])
            jobs[uid] = next((rows[key] for key in reversed(attempts) if key in rows), rows[uid])
    # A later accepted job can go on from the files of an earlier one. That keeps the earlier acceptance.
    for row in rows.values():
        if row["status"] == "stale" and row["changed"]:
            with suppress(OSError, ValueError, KeyError):
                if workcopy.accepted(ws, row["changed"]):
                    row["status"] = "accepted"
    return jobs


def failures(data, rows):
    """An open unit may still be accepted. A missing, rejected or cyclic prerequisite cannot."""
    states = {item["id"]: item["state"] for item in data["units"]}
    failed = {uid for uid, state in states.items()
              if state == "failed" and rows.get(uid, {}).get("status") != "accepted"}
    graph = TopologicalSorter()
    pending = set()
    for item in data["units"]:
        uid = item["id"]
        if item["state"] == "queued" and rows.get(uid, {}).get("status") != "accepted":
            graph.add(uid, *item["after"])
            pending.add(uid)
    # Old queues can contain cycles. The rest of the graph can still go ahead.
    with suppress(CycleError):
        graph.prepare()
    while ready := graph.get_ready():
        for uid in ready:
            status = rows.get(uid, {}).get("status")
            if (uid in failed or status in ("rejected", "cancelled")
                    or (uid not in states and status is None)):
                continue
            graph.done(uid)
            pending.discard(uid)
    return len(failed), len(pending)


def candidates(ws, data, rows, say):
    owners = {uid: owned_paths(ws, row["owned"]) for uid, row in rows.items() if row["status"] in OPEN}
    for item in data["units"]:
        if item["state"] == "running":
            owners[item["id"]] = owned_paths(ws, item["owns"])
    accepted = {uid for uid, row in rows.items() if row["status"] == "accepted"}
    for item in data["units"]:
        uid = item["id"]
        if item["state"] != "queued" or uid in accepted:
            continue
        paths = owned_paths(ws, item["owns"])
        deps = ", ".join(dep for dep in item["after"] if dep not in accepted)
        conflicts = ", ".join(prior for prior, held in owners.items() if prior != uid and any(
            receipt.overlaps(left, right) for left in paths for right in held))
        why = []
        if data["paused"]:
            why.append(say("queue is paused", "kuyruk duraklatıldı"))
        if deps:
            why.append(say(f"needs acceptance of {deps}", f"{deps} kabul edilmeli"))
        if uid in rows and rows[uid]["status"] != "reserved":
            why.append(say("unit already opened", "iş zaten açıldı"))
        if conflicts:
            why.append(say(f"files overlap with {conflicts}", f"dosyalar {conflicts} ile çakışıyor"))
        owners[uid] = paths
        yield item, ", ".join(why)


def show_next(entries, say):
    for item, why in entries:
        if not why:
            print(item["id"])
            return
    for item, why in entries:
        print(f"{item['id']} {why}")
    if not entries:
        print(say("Queue is empty.", "Kuyruk boş."))


def edit(ws, path, args, say):
    with state_lock(path):
        data = load(path)
        units = data["units"]
        by_id = {item["id"]: item for item in units}
        if args.command in ("pause", "go"):
            data["paused"] = args.command == "pause"
            message = (say("Queue is paused.", "Kuyruk duraklatıldı.") if data["paused"]
                       else say("Queue is ready.", "Kuyruk hazır."))
        elif args.command == "add":
            uid = args.unit
            receipt.receipt_path(ws, uid)
            after = list(dict.fromkeys(args.after))
            for dep in after:
                receipt.receipt_path(ws, dep)
            if uid in by_id:
                raise ValueError(say(f"Check the unit ID {uid}.", f"{uid} iş kimliğini kontrol et."))
            seen, pending = set(), after[:]
            while pending:
                dep = pending.pop()
                if dep == uid:
                    raise ValueError(say(f"Dependency cycle for {uid}. Check --after.",
                                         f"{uid} için bağımlılık döngüsü var. --after değerini kontrol et."))
                if dep in by_id and dep not in seen:
                    seen.add(dep)
                    pending.extend(by_id[dep]["after"])
            unknown = set(after) - by_id.keys()
            if unknown:
                unknown.difference_update(unit_rows(ws))
            if unknown:
                names = ", ".join(sorted(unknown))
                raise ValueError(say(f"Unknown --after unit: {names}. Add it first.",
                                     f"Bilinmeyen --after işi: {names}. Önce bu işi ekle."))
            owns = list(dict.fromkeys(receipt.owned_path(name) for name in args.owns))
            owned_paths(ws, owns)
            brief = ws / args.brief
            if not brief.is_file():
                raise ValueError(say("Brief file is missing.", "İş tanımı dosyası yok."))
            item = dict(id=uid, state="queued", role=args.role, size=args.unit_size, brief=args.brief,
                        owns=owns, check=args.check, after=after, restricted_data=args.restricted_data,
                        high_stakes=args.high_stakes, review=args.review)
            if args.copy:
                item["copy"] = True
                item["brief_text"] = brief.read_text(encoding="utf-8-sig")
            units.append(item)
            message = say(f"Added {uid}.", f"{uid} eklendi.")
        else:
            uid = args.unit
            item = by_id.get(uid)
            if not item or item["state"] == "running":
                raise ValueError(say(f"Cannot change {uid}.", f"{uid} değiştirilemiyor."))
            units.remove(item)
            if args.command == "drop":
                message = say(f"Dropped {uid}.", f"{uid} çıkarıldı.")
            else:
                if args.place == "first" and args.before is None:
                    index = 0
                elif args.place == "before" and args.before in by_id and args.before != uid:
                    index = units.index(by_id[args.before])
                else:
                    raise ValueError(say("Use first or before another unit.",
                                         "first veya before ile başka bir iş kullan."))
                units.insert(index, item)
                message = say(f"Moved {uid}.", f"{uid} taşındı.")
        save(path, data)
    print(message)


def start(ws, item, accept, files, parallel=False):
    brief = item["brief"]
    # In older queues "copy" was the saved brief, and "check" was a string.
    saved = item.get("brief_text", item.get("copy"))
    if isinstance(saved, str):
        folder = Path(files.enter_context(TemporaryDirectory(dir=ws / ".orchestration")))
        brief = folder / Path(brief).name
        brief.write_text(saved, encoding="utf-8")
    argv = [sys.executable, "-I", "-B", str(RUN), "start", "--unit", item["id"], "--role", item["role"],
            "--unit-size", item["size"], "--brief", str(brief), "--owns", *item["owns"]]
    checks = item["check"]
    for check in [checks] if isinstance(checks, str) else checks:
        argv.extend(["--check", check])
    argv.extend("--" + key.replace("_", "-") for key in ("high_stakes", "restricted_data", "review") if item.get(key))
    if accept:
        argv.append("--accept")
    env = None
    if parallel or item.get("copy") is True:
        argv.append("--copy")
        env = dict(os.environ, QUEBEE_AUTO_LAND="1")
    return subprocess.Popen(argv, cwd=ws, env=env, stdin=subprocess.DEVNULL, **GROUP)


def stop(process, *, force=False):
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
        if process.poll() is None:
            process.kill()
    else:
        with suppress(ProcessLookupError, PermissionError):
            # run.py handles TERM and stops the client in its own process group.
            os.killpg(process.pid, signal.SIGKILL if force else signal.SIGTERM)


def next_reset(ws):
    try:
        raw = read_quota.load_state(ws / lanes.WORKSPACE_STATE)
        now = datetime.now(timezone.utc)
        resets = (lanes._quota_time(lanes._quota_observation(entry, window)["resets_at"])
                  for key, entry in raw.items() if key not in lanes.RESERVED_STATE_KEYS
                  for window in entry.get("supported_windows", lanes.QUOTA_WINDOWS))
        return min((reset for reset in resets if reset and reset > now), default=None)
    except (OSError, ValueError, TypeError, AttributeError, read_quota.QuotaError):
        return None


def work(ws, path, args, say):
    with ExitStack() as lock:
        try:
            lock.enter_context(file_mutex(path.with_name(".work-queue.worker.lock"), timeout_sec=0))
        except TimeoutError:
            print(say("Work is already running.", "İşler zaten çalışıyor."), file=sys.stderr)
            return 1
        return run(ws, path, args, say)


def deadline(text):
    """The next HH:MM. A time that passed less than six hours ago is over, not tomorrow."""
    now = datetime.now().astimezone()
    hour, minute = map(int, text.split(":"))
    end = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return end + timedelta(days=1) if now - end > timedelta(hours=6) else end


def release_lost(path):
    """Only one work process runs, so a unit still marked as running lost its process."""
    with state_lock(path):
        data = load(path)
        lost = [item for item in data["units"] if item["state"] == "running"]
        for item in lost:
            item["state"] = "waiting for you"
        if lost:
            save(path, data)
    return [item["id"] for item in lost]


def run(ws, path, args, say):
    end = deadline(args.until) if args.until else None
    if end:
        print(say(f"No new work after {end:%Y-%m-%d %H:%M}.",
                  f"{end:%d.%m.%Y %H:%M} sonrasında yeni iş başlamaz."), flush=True)
    for uid in release_lost(path):
        print(say(f"{uid} was interrupted. Check it with qb run resume --unit {uid}.",
                  f"{uid} yarıda kaldı. qb run resume --unit {uid} ile kontrol et."), flush=True)
    active = {}
    counts = Counter()
    quota = notified = False
    interrupts = 0
    stopping = None
    look = 0.0  # Listing units is slow: look again when a worker ends, else every two seconds.

    def interrupt(signum, frame):
        nonlocal interrupts
        interrupts = interrupts + 1 if signum == signal.SIGINT else 2

    def wait():
        nonlocal stopping
        if interrupts >= 2 and (stopping is None or time.monotonic() >= stopping):
            for process, _ in active.values():
                if process.poll() is None:
                    stop(process, force=stopping is not None)
            stopping = time.monotonic() + 15
        time.sleep(0.1)

    def reap():
        nonlocal quota, look
        done = {uid: code for uid, (process, _) in active.items() if (code := process.poll()) is not None}
        if not done:
            return
        look = 0.0
        with state_lock(path):
            data = load(path)
            for item in data["units"]:
                uid = item["id"]
                if uid in done:
                    code = done[uid]
                    state = {0: "finished", 1: "failed", 3: "queued"}.get(code, "waiting for you")
                    if interrupts >= 2 and code:
                        state = "waiting for you"
                    item["state"] = state
                    counts[state] += 1
                    quota |= code == 3
            save(path, data)
        for uid in done:
            _, files = active.pop(uid)
            files.close()

    def summary(failed, blocked):
        finished, waiting = counts["finished"], counts["waiting for you"]
        return say(f"{finished} done, {waiting} waiting for you, {failed} failed, {blocked} blocked",
                   f"{finished} iş bitti, {waiting} iş seni bekliyor, {failed} başarısız, {blocked} engellendi")

    def draining():
        return interrupts or quota or (end and datetime.now().astimezone() >= end)

    previous = {sig: signal.signal(sig, interrupt) for sig in
                (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGBREAK", None)) if sig is not None}
    entries = []
    failed = blocked = 0
    try:
        while True:
            reap()
            if len(active) < args.max and time.monotonic() >= look and not draining():
                with state_lock(path):
                    data = load(path)
                    rows = unit_rows(ws) if any(i["state"] in ("queued", "failed") for i in data["units"]) else {}
                    entries = list(candidates(ws, data, rows, say))
                    failed, blocked = failures(data, rows)
                    if counts["waiting for you"] and not notified:
                        notify.send("Quebee", summary(failed, blocked))
                        notified = (failed, blocked)
                    item = next((item for item, why in entries if not why), None)
                    if item and not draining():
                        if any(process.poll() is not None for process, _ in active.values()):
                            continue
                        if not RUN.is_file():
                            raise ValueError(say("Could not find run.py.", "run.py bulunamadı."))
                        item["state"] = "running"
                        save(path, data)
                        with ExitStack() as files:
                            try:
                                process = start(ws, item, args.accept, files, args.max > 1)
                            except (OSError, ValueError):
                                item["state"] = "queued"
                                save(path, data)
                                raise
                            active[item["id"]] = process, files.pop_all()
                        continue
                look = time.monotonic() + 2
            if not active:
                break
            wait()
    finally:
        try:
            while any(process.poll() is None for process, _ in active.values()):
                wait()
            reap()
        finally:
            for _, files in active.values():
                files.close()
            for sig, handler in previous.items():
                signal.signal(sig, handler)

    failed = max(failed, counts["failed"])
    if counts or failed or blocked:
        message = summary(failed, blocked)
        print(message)
        if notified != (failed, blocked):
            notify.send("Quebee", message)
    if quota:
        reset = next_reset(ws)
        when = reset.astimezone().strftime("%Y-%m-%d %H:%M %Z") if reset else None
        print(say(f"Next quota reset is {when}.", f"Sonraki kota yenilemesi {when}.") if when else
              say("Next quota reset is unknown.", "Sonraki kota yenilemesi bilinmiyor."))
    if interrupts:
        return 130
    if quota:
        return 3
    if draining():
        print(say("Work time is up.", "Çalışma süresi doldu."))
    elif entries or not failed:
        show_next(entries, say)
    return int(bool(failed or blocked))


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(prog="qb queue", description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path("."))
    parser.add_argument("--lang", choices=("en", "tr"))
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add")
    add.add_argument("--unit", required=True)
    add.add_argument("--role", choices=lanes.ROLES, required=True)
    add.add_argument("--unit-size", choices=lanes.UNIT_SIZES, required=True)
    add.add_argument("--brief", required=True)
    add.add_argument("--owns", nargs="+", action="extend", required=True)
    add.add_argument("--check", required=True, action="append")
    for flag in ("--restricted-data", "--high-stakes", "--review"):
        add.add_argument(flag, action="store_true")
    add.add_argument("--after", nargs="+", action="extend", default=[])
    add.add_argument("--copy", action="store_true")
    for name in ("list", "next", "pause", "go"):
        commands.add_parser(name)
    move = commands.add_parser("move")
    move.add_argument("unit")
    move.add_argument("place", choices=("first", "before"))
    move.add_argument("before", nargs="?")
    commands.add_parser("drop").add_argument("unit")
    worker = commands.add_parser("work")
    worker.add_argument("--max", type=int, choices=range(1, 5), default=1)
    worker.add_argument("--until", metavar="HH:MM")
    worker.add_argument("--accept", action="store_true")
    for command in commands.choices.values():
        command.add_argument("--workspace", type=Path, default=argparse.SUPPRESS)
        command.add_argument("--lang", choices=("en", "tr"), default=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    tr = command_language(args.lang) == "tr"

    def say(en, tr_text):
        return tr_text if tr else en

    if (args.command == "work" and args.until is not None
            and not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", args.until)):
        parser.error(say("Use HH:MM for --until.", "--until için SS:DD kullan."))
    try:
        ws = args.workspace.resolve()
        if not ws.is_dir():
            raise ValueError(say("Project folder is missing.", "Proje klasörü yok."))
        path = safe_output(ws, QUEUE)
        if args.command == "work":
            return work(ws, path, args, say)
        if args.command in ("list", "next"):
            data = load(path)
            rows = unit_rows(ws) if data["units"] else {}
            if args.command == "next":
                show_next(list(candidates(ws, data, rows, say)), say)
            for item in data["units"] if args.command == "list" else ():
                uid = item["id"]
                state = "accepted" if rows.get(uid, {}).get("status") == "accepted" else item["state"]
                print(f"{uid} {say(state, WORDS[state])}")
        else:
            edit(ws, path, args, say)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        detail = " ".join(str(error).splitlines())
        print(say("Queue error.", "Kuyruk hatası."), detail, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
