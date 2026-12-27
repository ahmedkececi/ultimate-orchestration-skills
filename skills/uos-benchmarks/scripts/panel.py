#!/usr/bin/env python3
"""Watch local orchestration state in a second terminal. Press q or Ctrl-C to leave."""

import argparse
from collections import Counter
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import unicodedata

# Keep isolated and ordinary launches read-only, including sibling imports.
if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import accounts
from catalogs import _configure_stdio
import manager_lock
from markdown_blocks import strip_fenced_code_blocks
from outcomes import load_outcomes
from pool_limits import LIMITS_FILE, MODES
import receipt
import reject_tracker
import resolve_lanes as lanes
import shared_quota
import unit


SECTIONS = ("Pools   5h / week   used +reserved   reset / age", "Running", "Waiting", "Done today", "Manager")
TR = {
    SECTIONS[0]: "Havuzlar   5sa / hafta   kullanım +ayrılan   sıfırlama / yaş",
    "Running": "Çalışanlar", "Waiting": "Bekleyenler", "Done today": "Bugün bitenler", "Manager": "Yönetici",
    "5h": "5sa", "week": "hafta", "no reading": "ölçüm yok", "old": "eski", "reset since": "sıfırlandı",
    "closed": "kapalı", "protected": "korumalı", "down": "devre dışı", "reserved": "ayrılan",
    "expected": "beklenen", "late": "gecikti", "review due": "inceleme gerekli", "no result": "sonuç yok",
    "operator": "operatör", "PARKED": "BEKLEMEDE", "LOCKED": "KİLİTLİ", "expired": "süresi doldu",
    "accepted": "kabul", "rejected": "ret", "unlocked": "kilit yok", "since": "başlangıç",
    "proven": "kanıtlandı", "needs review": "inceleme gerekli", "stale": "güncel değil",
    "no receipt": "makbuz yok", "failed": "başarısız", "other projects": "diğer projeler",
    "autonomous": "otonom", "Invalid state": "Geçersiz veri", "last good frame": "son geçerli ekran",
    "s": "sn", "m": "dk", "h": "sa", "d": "g",
}


def cell_width(char):
    if unicodedata.category(char) in ("Mn", "Me"):
        return 0
    return 2 if unicodedata.east_asian_width(char) in "WF" else 1


def clip(text, width):
    used = 0
    for i, char in enumerate(text):
        used += cell_width(char)
        if used > width:
            return text[:i]
    return text


def read_text(path):
    if path.is_symlink() or not path.is_file():
        return ""
    return path.read_text(encoding="utf-8-sig")


def read_object(path):
    if not path.is_file() or path.is_symlink():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(path.name)
    return data


def read_shared():
    # _store takes a writer lock and others() can save pruned records.
    path = shared_quota._path()
    if path.parent.is_symlink():
        raise ValueError("Invalid shared quota directory")
    if not shared_quota._exists(path):
        return None
    if os.name != "nt" and stat.S_IMODE(path.parent.stat().st_mode) != 0o700:
        raise ValueError("Invalid shared quota permissions")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, encoding="utf-8") as stream:
        data = json.load(stream, object_pairs_hook=shared_quota._unique)
    shared_quota._validate(data)
    return data


def other_reservations(ws, data, pools, now):
    if data is None:
        return {}
    project = shared_quota._digest(str(ws.resolve()) + data["salt"])[:16]
    records = {key: item for key, item in data["reservations"].items() if item["project"] != project}
    if "link" in data:
        peers = shared_quota.computers(data, now, quiet=True) or []
        records.update(shared_quota.remote_records(peers))
        pools.update(shared_quota.with_readings(ws, pools, now, data, project, peers))
    reserved = shared_quota._status({"reservations": records}, now)["accounts"]
    for account in reserved:
        pool = account.partition(":")[0]
        if shared_quota._account(data, project, pool, ws) == account:
            pools.setdefault(pool, {})
    amounts = {}
    for pool, entry in pools.items():
        if not (accounts.named(pool) or lanes.POOL_ID.fullmatch(pool)) or pool == "unknown":
            continue
        account = shared_quota._account(data, project, pool, ws)
        if account not in reserved:
            continue
        values = []
        for window in lanes.QUOTA_WINDOWS:
            source = lanes._quota_time(lanes._quota_observation(entry, window)["source_time"])
            amount = reserved[account][window + "_pct"]
            if source and source <= now:
                for item in records.values():
                    if item["account"] == account and item["status"] == "finished":
                        expires = datetime.fromisoformat(item["expires"])
                        if expires > now and expires - shared_quota.FINISHED_TTL < source:
                            amount -= item[window + "_pct"]
            values.append(round(amount, 4))
        amounts[pool] = values
    return amounts


def receipt_state(ws, item):
    if item.get("no_receipt"):
        return "no receipt"
    try:
        path = receipt.receipt_path(ws, item["id"])
        if not item.get("result") and not path.exists():
            return ""
        data = receipt.read_receipt(path, item["id"])
        if data["base"] != item["base"] or data["owned"] != item["owned"] or unit.changed(ws, data):
            return "stale"
        return data["verdict"].replace("-", " ")
    except (OSError, ValueError, KeyError, TypeError):
        return "stale"


def read_work(ws):
    folder = ws / ".orchestration"
    if folder.is_symlink():
        raise ValueError("Invalid state directory")
    data = read_object(folder / "provider-state.json")
    pending = data.get("_pending") or {}
    finished = lanes._finished_units(data)
    pools = {lanes.normalize_state_key(key): entry for key, entry in data.items() if not key.startswith("_")}
    profile = lanes.parse_authorized_lanes(read_text(folder / "project-profile.md"))
    for _, _, scope in profile or {}:
        pools.setdefault(scope, {})
    for home in read_object(folder / "codex-pool.json").get("homes", []):
        pools.setdefault("codex-" + home["name"].lower(), {})
    for snap in pending.values():
        for scope in snap.get("reservations", {}):
            pools.setdefault(scope, {})
        if snap.get("pool"):
            pools.setdefault(snap["pool"], {})
    return pools, pending, finished


def identity(ws, pools, scope):
    if accounts.named(scope):
        return ("alias", scope)
    account = pools[scope].get("account")
    if account:
        return ("account", account)
    if lanes._is_codex_account(scope):
        return ("seat", scope)
    return (ws, scope)


def reserved_totals(work, now):
    totals = Counter()
    for ws, (pools, pending, _) in work.items():
        for snap in pending.values():
            if lanes._expired_pending(snap, now):
                continue
            # One attempt can reserve both a seat and a pool for the same account.
            amounts = Counter()
            for scope, windows in snap.get("reservations", {}).items():
                for window in lanes.QUOTA_WINDOWS:
                    key = identity(ws, pools, scope), window
                    left = windows.get(window, {}).get("remaining", 0)
                    amounts[key] = max(amounts[key], left)
            totals.update(amounts)
    return totals


def model_effort(model, effort):
    return lanes.canonical_model_id(model).lower(), effort.lower()


def timings(folder):
    path = folder / "model-measurements.md"
    text = read_text(path if path.is_file() else lanes.BUNDLED_MEASUREMENTS)
    values = {}
    for item in lanes.parse_historical_candidates(text):
        values[model_effort(item["model"], item["effort"])] = item["latency_s"]
    for item in lanes.parse_workspace_observations(text):
        seconds = lanes._workspace_projection(item, None)["latency_s"]
        if seconds:
            values[model_effort(item["model"], item["effort"])] = seconds
    return values


def checkpoint_waits(text):
    queue = False
    for line in text.splitlines():
        line = line.strip().replace("**", "")
        if line.startswith("#"):
            queue = line.lstrip("# ").lower().startswith("morning queue")
        line = re.sub(r"^(?:[-*]|\d+\.)\s+", "", line)
        if re.match(r"\[[xX]\]", line):
            continue
        line = re.sub(r"^\[ \]\s*", "", line)
        review = re.match(r"(?:independent review status:\s*(?:due|pending|required)|review due)\b"
                          r"(?: for)?[: ]*(.*)", line, re.I)
        if review:
            yield "review due", review[1]
        elif queue and line and not line.startswith("#"):
            yield "operator", line
        elif re.match(r"(?:morning queue|operator (?:approval|decision)(?: needed|required)?)\s*:", line, re.I):
            item = line.split(":", 1)[1].strip()
            if item.lower() not in ("", "none", "-", "approved"):
                yield "operator", item
        elif line.startswith("|"):
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            if len(cells) >= 4 and cells[3].lower() in ("review due", "pending review", "awaiting review"):
                yield "review due", cells[0]
            elif len(cells) >= 4 and cells[3].lower() in ("waiting for operator", "awaiting approval", "blocked"):
                yield "operator", cells[0]


def read_units(ws, pending, finished, now):
    """The units of a project, each in one place. Waiting and done rows are (name, words)."""
    folder = ws / ".orchestration"
    running, waiting, done = [], [], []
    for target, entry in sorted(read_object(folder / "target-rejects.json").items()):
        if reject_tracker.is_locked_entry(entry) or reject_tracker.approval_missing(entry):
            waiting.append((target, [entry["status"] if reject_tracker.is_locked_entry(entry) else "operator"]))

    path = ws / unit.LOG
    has_log = path.is_file() and not path.is_symlink()
    units = unit.load_units(path) if has_log else {}
    for uid, item in sorted(units.items()):
        result = item.get("result")
        if result:
            recorded_at = lanes.parse_iso_utc(item["time"])
            if result == "cancelled" or recorded_at.astimezone(now.tzinfo).date() != now.date():
                continue
            done.append((uid, [result, receipt_state(ws, item)] if result == "accepted" else [result]))
        elif item.get("finished_at"):
            waiting.append((uid, [word for word in ("no result", receipt_state(ws, item)) if word]))
        else:
            running.append((uid, {**pending.get(uid, {}), **item["lane"], "started_at": item["time"]}, item["target"]))

    recorded, counts, rows = set(units), Counter(), load_outcomes(ws)
    for row in rows:
        uid = row["unit"]
        if uid in recorded or row["result"] == "environment" or row.get("environment"):
            continue
        recorded.add(uid)
        if row["date"] == now.date().isoformat():
            if has_log:
                done.append((uid, ["accepted" if row["result"] == "pass" else "rejected"]))
                continue
            model, effort = model_effort(row["model"], row["effort"])
            counts[f"{row['role']} {model}:{effort}", row["result"]] += 1
    for lane in sorted({key[0] for key in counts}):
        done.append((lane, [("accepted", counts[lane, "pass"]), ("rejected", counts[lane, "fail"])]))

    for uid in sorted((pending.keys() | finished.keys()) - recorded):
        snap = pending.get(uid, {})
        if finished.get(uid) in ("cancelled", "expired"):
            continue
        if snap.get("finished_at") or uid in finished:
            waiting.append((uid, ["no result"]))
        elif lanes._expired_pending(snap, now):
            waiting.append((uid, ["expired"]))
        elif snap.get("pool") or snap.get("started_at"):
            running.append((uid, snap, ""))
    return {"running": running, "waiting": waiting, "done": done, "units": units, "outcomes": rows}


def percent(value):
    return f"{round(value, 2):g}%" if value is not None else "?"


class Panel:
    def __init__(self, workspaces, *, ascii=False, lang="en"):
        self.workspaces = workspaces
        self.ascii = ascii
        self.words = TR if lang == "tr" else {}
        self.last = ""

    def word(self, text):
        return self.words.get(text, text)

    def phrase(self, word):
        return f"{self.word(word[0])} {word[1]}" if isinstance(word, tuple) else self.word(word)

    def clean(self, text):
        text = "".join(c for c in text if c.isprintable())
        if self.ascii:
            text = unicodedata.normalize("NFKD", text.replace("ı", "i"))
            text = "".join(c for c in text if not unicodedata.combining(c)).encode("ascii", "replace").decode()
        return text

    def labeled(self, name, detail, width):
        return clip(self.clean(name), max(3, width - len(detail) - 2)) + "  " + detail

    def duration(self, seconds):
        for size, name in ((86400, "d"), (3600, "h"), (60, "m"), (1, "s")):
            if seconds >= size or size == 1:
                return f"{int(seconds / size)}{self.word(name)}"

    def window(self, entry, window, reserved, now, size):
        obs = lanes._quota_observation(entry, window)
        stamp = lanes._quota_time(obs["source_time"] or obs.get("read_at"))
        reset = lanes._quota_time(obs["resets_at"])
        pct = obs["pct"]
        extra = "+" + percent(reserved) if reserved else ""
        if pct is None or not stamp or stamp > now or window not in entry.get("supported_windows", lanes.QUOTA_WINDOWS):
            return self.word("no reading") + extra
        age = (now - stamp).total_seconds()
        when = self.duration((reset - now).total_seconds()) if reset and reset > now else "?"
        times = when + "/" + self.duration(age)
        old = age > 900 or entry.get(window + "_source_stale", entry.get("source_stale"))
        if reset and stamp < reset <= now:
            label = (self.word("old") + " " if old else "") + self.word("reset since")
            return label + extra + " " + self.duration(age)
        if old:
            return self.word("old") + extra + " " + times
        used = round(pct * size / 100)
        held = math.ceil(reserved * size / 100)
        if held:
            used = min(used, size - 1)
        full, hold, empty = ("#", "+", ".") if self.ascii else ("█", "▒", "·")
        bar = full * used + hold * min(held, size - used) + empty * max(0, size - used - held)
        return f"[{bar}] {percent(pct)}{extra} {times}"

    def pool_row(self, name, entry, mode, account, totals, now, width, other):
        flags = []
        if mode:
            flags.append(self.word(MODES[mode]))
        if entry.get("status") == "down":
            flags.append(self.word("down"))
        suffix = "".join(" " + flag for flag in flags)
        if other and any(other):
            amounts = "/".join(percent(value) for value in (other if other[1] else other[:1]))
            suffix += f"  +{amounts} {self.word('other projects')}"
        name = self.clean(name)
        for size in (10, 6, 3, 2):
            cells = [self.window(entry, win, totals[account, win], now, size) for win in lanes.QUOTA_WINDOWS]
            if size > 3:
                detail = f"  {self.word('5h')} {cells[0]}  {self.word('week')} {cells[1]}"
            else:
                detail = " " + " ".join(cells)
            space = width - len(suffix + detail)
            if space >= min(16, sum(map(cell_width, name))):
                break
        return clip(name, max(3, space)) + suffix + detail

    def running(self, unit, snap, times, now, width, target=""):
        model, effort = snap.get("model", "?"), snap.get("effort", "?")
        start = lanes._quota_time(snap.get("started_at") or snap.get("created_at"))
        elapsed = (now - start).total_seconds() if start and start <= now else None
        age = self.duration(elapsed) if elapsed is not None else "?"
        windows = snap.get("reservations", {}).get(snap.get("pool"), {})
        amounts = "/".join(percent(windows.get(w, {}).get("remaining")) for w in lanes.QUOTA_WINDOWS)
        detail = f"  {age}"
        compact = f" {age}"
        if windows:
            detail += f"  {self.word('reserved')} {amounts}"
            compact += " +" + amounts
        expected = times.get(model_effort(model, effort))
        if expected and expected > 0:
            detail += f"  {self.word('expected')} {self.duration(expected)}"
            compact += " ~" + self.duration(expected)
            if elapsed is not None and elapsed > 2 * expected:
                detail += "  " + self.word("late")
                compact += " " + self.word("late")
        label = self.clean(f"{unit}  {model}:{effort}" + (f"  {target}" if target else ""))
        if sum(map(cell_width, label)) + len(detail) <= width:
            return label + detail
        if target or width - len(detail) < 16:
            detail = compact
        room = width - len(detail) - 2
        unit = clip(self.clean(unit), room // (3 if target else 2))
        room -= sum(map(cell_width, unit))
        lane = clip(self.clean(f"{model}:{effort}"), room - min(14, room // 2) if target else room)
        if target:
            lane += "  " + clip(self.clean(target), room - sum(map(cell_width, lane)) - 2)
        return unit + "  " + lane + detail

    def project(self, ws, state, totals, now, width, shared):
        pools, pending, finished = state
        folder = ws / ".orchestration"
        limits = {pool: rule["mode"] for pool, rule in read_object(ws / LIMITS_FILE).items()
                  if rule["until"] is None or lanes.parse_iso_utc(rule["until"]) > now}
        for name in limits:
            pools.setdefault(name, {})
        selected = accounts.selections(accounts.load(ws))
        for key in selected.values():
            pools.setdefault(key, {})
        others = other_reservations(ws, shared, pools, now)
        pool_rows = []
        for name, entry in sorted(pools.items()):
            if not lanes.active_scope(name, selected):
                continue
            pool = name.partition(":")[0] if accounts.named(name) else name
            mode = limits.get(pool) or (limits.get("codex") if lanes._is_codex_account(name) else None)
            pool_rows.append(self.pool_row(name, entry, mode, identity(ws, pools, name), totals, now, width,
                                           others.get(name)))

        found = read_units(ws, pending, finished, now)
        times = timings(folder) if pending or found["units"] else {}
        running = [self.running(uid, snap, times, now, width, target) for uid, snap, target in found["running"]]
        waiting, done = ([self.labeled(name, "  ".join(map(self.phrase, words)), width)
                          for name, words in found[key]] for key in ("waiting", "done"))

        checkpoint = strip_fenced_code_blocks(read_text(folder / "orchestration-checkpoint.md"))
        for label, item in checkpoint_waits(checkpoint):
            waiting.append(f"{self.word(label)}  {item}".rstrip())
        lock = manager_lock.get_status(ws, now=now)
        auto = re.search(r"^\s*[-*]\s*\*\*AUTONOMOUS ACTIVE\*\*", checkpoint, re.M)
        mode = "  " + self.word("autonomous") if auto else ""
        manager = self.word("unlocked") + mode
        if lock["lock"]:
            claimed = lanes.parse_iso_utc(lock["lock"]["claimed_at"])
            expired = self.word("expired") + "  " if lock["expired"] else ""
            detail = f"{self.word('since')} {claimed:%Y-%m-%d %H:%M} UTC{mode}"
            if len(expired + detail) + 10 > width:
                detail = f"{claimed:%m-%d %H:%M} UTC{mode}"
            manager = expired + self.labeled(lock["lock"]["holder"], detail, width - len(expired))
        return pool_rows, running, waiting, done, [manager]

    def frame(self, now, width):
        sections = {self.word(title): [] for title in SECTIONS}
        try:
            shared = read_shared()
            work = {ws: read_work(ws) for ws in self.workspaces}
            totals = reserved_totals(work, now) if shared is None else None
            for ws, state in work.items():
                prefix = clip(self.clean(ws.name), width // 5) + "  " if len(work) > 1 else ""
                local = totals if shared is None else reserved_totals({ws: state}, now)
                groups = self.project(ws, state, local, now, width - sum(map(cell_width, prefix)), shared)
                for rows, group in zip(sections.values(), groups):
                    rows.extend(prefix + line for line in group)
            lines = [line for title, group in sections.items() for line in [title, *(group or ["-"])]]
            self.last = "\n".join(clip(self.clean(line), width) for line in lines)
        except (OSError, ValueError, TypeError, LookupError, AttributeError, RecursionError, OverflowError,
                manager_lock.LockError):
            warning = self.word("Invalid state")
            if self.last:
                warning += " - " + self.word("last good frame")
            return "\n".join([clip(self.clean(warning), width), *(clip(s, width) for s in self.last.splitlines())])
        return self.last


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, action="append", required=True)
    parser.add_argument("--interval", type=float, default=5)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--width", type=int)
    parser.add_argument("--ascii", action="store_true")
    parser.add_argument("--no-color", action="store_true")
    parser.add_argument("--lang", choices=("en", "tr"), default="en")
    args = parser.parse_args(argv)
    if not math.isfinite(args.interval) or args.interval <= 0:
        parser.error("--interval must be positive")
    if args.width is not None and not 60 <= args.width <= 200:
        parser.error("--width must be between 60 and 200")
    workspaces = [path.resolve() for path in args.workspace]
    if not args.once and sys.stdout.isatty():
        import dashboard

        dashboard.live(workspaces, args)
    else:
        panel = Panel(workspaces, ascii=args.ascii, lang=args.lang)
        width = args.width or min(shutil.get_terminal_size().columns, 200)
        print(panel.frame(datetime.now().astimezone(), width))


if __name__ == "__main__":
    main()
