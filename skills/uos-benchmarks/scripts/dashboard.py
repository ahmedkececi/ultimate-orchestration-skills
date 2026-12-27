#!/usr/bin/env python3
"""The live screen of panel.py: tabs for quota, accounts, units and spend. It asks no model."""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import accounts
from catalogs import _configure_stdio
from codex_pool import PoolError, ends_soon, load_config
import logins
from markdown_blocks import strip_fenced_code_blocks
import manager_lock
import notify
import panel
from pool_limits import LIMITS_FILE
import receipt
import resolve_lanes as lanes
import shared_quota
import spend
import unit


WINDOWS = lanes.QUOTA_WINDOWS
OLD = 900  # Seconds. The text panel uses the same limit.
FULL = 90
SPEND_EVERY = 300
QUOTA_EVERY = 600  # Before a reading counts as old.
AWAY = 600
MIN_WIDTH, MAX_WIDTH = 60, 110
BROKEN = (OSError, ValueError, TypeError, LookupError, AttributeError, RecursionError, OverflowError,
          manager_lock.LockError, PoolError)

BACK, TRACK, PICKED = (18, 21, 27), (35, 41, 54), (33, 40, 54)
COLORS = {"white": (244, 246, 249), "text": (196, 202, 213), "dim": (133, 142, 157), "line": (58, 66, 80),
          "yellow": (244, 201, 93), "red": (255, 138, 128), "green": (127, 220, 164)}
SHADES = {"claude": ((222, 120, 80), (250, 190, 150)), "codex": ((24, 170, 135), (130, 235, 205)),
          "gemini": ((92, 120, 255), (190, 155, 255)), "other": ((110, 125, 150), (180, 192, 212))}
# One color per account. Red and yellow are kept for warnings.
ACCOUNTS = {"claude": ("ff9a6b", "ffd0b0", "d9a0ff", "8fd3e8", "c9d6e8"),
            "codex": ("2fd6a3", "5b9dff", "b78bfa", "f58ad0", "b6e35a", "5ce1f2", "c9d6e8", "d7a98c"),
            "gemini": ("7d8cff", "62c3ff", "c79bff", "8fe0d0", "e3a8d8"),
            "other": ("9fb0c8", "c3a6d8", "8fd0c0", "d8b48f")}
NAMES = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini", "other": "Other"}
ASCII = str.maketrans({"╭": "+", "╮": "+", "╰": "+", "╯": "+", "─": "-", "│": "|", "█": "#", "░": "+", "▄": "#",
                       "▌": ">", "●": "*", "○": "o", "◆": "*", "✓": "v", "✗": "x", "·": "-", "–": "-", "−": "-",
                       "↑": "^", "↓": "v", "←": "<", "→": ">", "…": "~", "’": "'", **dict.fromkeys("▏▎▍▌▋▊▉", "#")})
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

EN = {
    "general": "General", "jobs": "Units", "spend": "Spend", "other": "Other", "main": "main", "live": "live",
    "refreshing": "reading quota", "quota": "Quota", "5h": "5 hours", "week": "week", "running": "Running",
    "review": "In review", "waiting": "Waiting for you", "done": "Done today", "nothing": "Nothing here now.",
    "together": "{n} accounts together", "now": "now", "full": "{n} full", "resets": "resets in {t}",
    "read": "read {t} ago", "no reading": "no reading", "in use": "in use", "next": "next", "is full": "full",
    "all": "{p} · all together", "accounts": "Accounts", "count": "{n} accounts", "on these": "Running on these accounts",
    "fine": "All good.", "careful": "Careful.", "none": "No room.", "room": "{a} of {n} accounts have room.",
    "old": "The readings are old. Press r to read the quota.", "lasts": "At this pace {p} lasts {t}.",
    "opens": "{a} opens in {t}.", "fills": "At this pace {a} is full in {t}.", "then": "Next: {a}.",
    "ends": "{a}: {p} of the weekly quota is lost in {t}.", "ends auto": "The manager uses it first.",
    "ends self": "Use it first.", "away": "While you were away:", "finished": "{n} done", "need you": "{n} waiting for you",
    "invalid": "Invalid state. This is the last good screen.", "last": "Last {n} days", "today": "Today",
    "as api": "as API calls", "by day": "Day by day", "ago": "{n} days ago", "models": "Models", "counting": "Counting…",
    "counting long": "Adding up the logs. The first time can take half a minute.",
    "first": "1st try", "per unit": "per unit", "time": "time", "units": "units",
    "no cards": "Averages per unit appear here when units are finished.",
    "unpriced": "Without a price, left out: {m}", "unread": "{n} compressed Codex logs need the zstd tool.",
    "so far": "Used so far", "used": "Used", "tokens": "{n} tokens", "about": "about", "files": "Files",
    "evidence": "Proof", "new": "new", "no files": "No changed files in this folder.", "no proof": "No receipt yet.",
    "more": "{n} more", "expected": "expected {t}", "took": "took {t}", "manager": "Manager", "accepted": "accepted",
    "rejected": "rejected", "proven": "proven", "needs review": "needs review", "stale": "stale", "failed": "failed",
    "no receipt": "no receipt", "no result": "waiting for the result", "expired": "expired", "operator": "needs your approval",
    "review due": "review due", "PARKED": "parked, needs your decision", "LOCKED": "locked, needs your decision",
    "unlocked": "no manager", "autonomous": "autonomous", "closed": "closed", "protected": "protected", "down": "down",
    "k tab": "tab", "k pick": "pick", "k open": "open", "k back": "back", "k read": "read quota", "k quit": "quit",
    "k notes": "notifications", "on": "on", "off": "off", "k period": "day week month", "periods": "d w m",
    "notes on": "Notifications are on.", "no notes": "This system has no notifier.", "failed read": "Not read: {a}",
    "note done": "{u} is done: {r}", "note wait": "{u} is waiting for you", "d": "d", "h": "h", "m": "m", "s": "s",
    "days": "{n}d", "reading": "Reading your quota…",
    "no logins": "No Claude, Codex or Gemini login found on this computer. Sign in to one of them. The panel looks again.",
    "not set up": "This project is not set up yet. Start the manager, for example with /uos-opus. It asks which accounts to use.",
    "no units": "No units yet. They appear here when the manager gives work to other models.",
}
TR = {
    "general": "Genel", "jobs": "İşler", "spend": "Harcama", "other": "Diğer", "main": "ana", "live": "canlı",
    "refreshing": "kota okunuyor", "quota": "Kota", "5h": "5 saat", "week": "hafta", "running": "Çalışıyor",
    "review": "İncelemede", "waiting": "Seni bekliyor", "done": "Bugün bitti", "nothing": "Şu an bir şey yok.",
    "together": "{n} hesap birlikte", "now": "şu an", "full": "{n} hesap dolu", "resets": "{t} sonra sıfırlanır",
    "read": "{t} önce okundu", "no reading": "ölçüm yok", "in use": "kullanılıyor", "next": "sırada", "is full": "dolu",
    "all": "{p} · hepsi birlikte", "accounts": "Hesaplar", "count": "{n} hesap", "on these": "Bu hesaplarda çalışan",
    "fine": "Rahatsın.", "careful": "Dikkat.", "none": "Yer yok.", "room": "{n} hesaptan {a} tanesinde yer var.",
    "old": "Ölçümler eski. Kotayı okumak için r’ye bas.", "lasts": "{p} bu hızla {t} yeter.",
    "opens": "{a} {t} sonra açılıyor.", "fills": "Bu hızla {a} {t} içinde dolar.", "then": "Sırada {a} var.",
    "ends": "{a}: haftalık kotanın {p} kadarı {t} sonra yanacak.", "ends auto": "Yönetici önce onu kullanır.",
    "ends self": "Önce onu kullan.", "away": "Sen yokken:", "finished": "{n} iş bitti", "need you": "{n} iş seni bekliyor",
    "invalid": "Veri okunamadı. Bu, son geçerli ekran.", "last": "Son {n} gün", "today": "Bugün",
    "as api": "API’den alsaydın", "by day": "Gün gün", "ago": "{n} gün önce", "models": "Modeller",
    "counting": "Hesaplanıyor…", "counting long": "Kayıtlar toplanıyor. İlk seferde yarım dakika sürebilir.",
    "first": "ilk sefer", "per unit": "iş başı", "time": "süre", "units": "iş",
    "no cards": "İşler bittikçe iş başına ortalamalar burada görünür.",
    "unpriced": "Fiyatı olmadığı için sayılmadı: {m}", "unread": "{n} sıkıştırılmış Codex kaydı için zstd gerekiyor.",
    "so far": "Şu ana kadar", "used": "Kullandı", "tokens": "{n} token", "about": "yaklaşık", "files": "Dosyalar",
    "evidence": "Kanıt", "new": "yeni", "no files": "Bu klasörde değişen dosya yok.", "no proof": "Henüz makbuz yok.",
    "more": "{n} tane daha", "expected": "beklenen {t}", "took": "{t} sürdü", "manager": "Yönetici", "accepted": "kabul",
    "rejected": "ret", "proven": "kanıtlandı", "needs review": "inceleme gerekli", "stale": "güncel değil",
    "failed": "başarısız", "no receipt": "makbuz yok", "no result": "sonuç bekleniyor", "expired": "süresi doldu",
    "operator": "onayını bekliyor", "review due": "inceleme gerekli", "PARKED": "beklemede, kararın gerekiyor",
    "LOCKED": "kilitli, kararın gerekiyor", "unlocked": "yönetici yok", "autonomous": "otonom", "closed": "kapalı",
    "protected": "korumalı", "down": "devre dışı", "k tab": "sekme", "k pick": "seç", "k open": "aç", "k back": "geri",
    "k read": "kotayı oku", "k quit": "çık", "k notes": "bildirim", "on": "açık", "off": "kapalı",
    "k period": "gün hafta ay", "periods": "g h a", "notes on": "Bildirimler açık.",
    "no notes": "Bu sistemde bildirim aracı yok.", "failed read": "Okunamadı: {a}", "note done": "{u} bitti: {r}",
    "note wait": "{u} seni bekliyor", "d": "g", "h": "sa", "m": "dk", "s": "sn", "days": "{n} gün",
    "reading": "Kotan okunuyor…",
    "no logins": "Bu bilgisayarda Claude, Codex veya Gemini girişi bulunamadı. Birinde oturum aç, panel yeniden bakar.",
    "not set up": "Bu proje henüz kurulmadı. Yöneticiyi başlat, örneğin /uos-opus ile. Hangi hesapları kullanacağını sorar.",
    "no units": "Henüz iş yok. Yönetici başka modellere iş verdikçe burada görünür.",
}


def mix(a, b, k):
    return tuple(round(x + (y - x) * k) for x, y in zip(a, b))


def rgb(text):
    return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))


def width_of(text):
    return sum(map(panel.cell_width, text))


class Row(list):
    """One line of (text, color, background, bold) cells."""

    def add(self, text, color="text", back=None, bold=False):
        text = "".join(char for char in str(text) if char.isprintable())
        if text:
            self.append((text, COLORS.get(color, color), back, bold))
        return self

    @property
    def width(self):
        return sum(width_of(cell[0]) for cell in self)

    def to(self, width):
        """Fill or cut the line to this width."""
        over = self.width - width
        while over > 0 and self:
            text, *style = self.pop()
            size = width_of(text)
            if size > over:
                text = panel.clip(text, size - over)
                if text.strip():  # A mark shows that the text goes on.
                    text = panel.clip(text, size - over - 1).rstrip() + "…"
                self.append((text, *style))
            over = self.width - width
        return self.add(" " * (width - self.width))

    def put(self, other):
        self.extend(other)
        return self


def bar(value, width, shades, held=0):
    """A bar with a color gradient. Reserved quota follows the used part."""
    first, last = shades
    row, used = Row(), max(0, min(100, value)) * width / 100
    whole = int(used)
    part = " ▏▎▍▌▋▊▉"[int((used - whole) * 8)]
    reserved = whole + (part != " ") + round(held * width / 100 + (0.49 if held else 0))
    for i in range(width):
        color = mix(first, last, i / max(1, width - 1))
        if i < whole:
            row.add("█", color)
        elif i == whole and part != " ":
            row.add(part, color, TRACK)
        elif i < reserved:
            row.add("░", mix(first, TRACK, 0.35), TRACK)
        else:
            row.add(" ", color, TRACK)
    return row


def wrap(row, width, indent=1):
    """Break a long line between words."""
    lines = [Row()]
    for text, *style in row:
        for word in re.findall(r"\s*\S+|\s+", text):
            if lines[-1].width + width_of(word) > width and lines[-1].width > indent:
                lines.append(Row().add(" " * indent))
                word = word.lstrip()
            if word:
                lines[-1].append((word, *style))
    return lines


def shades_of(color):
    return mix(color, BACK, 0.22), color


def pretty_model(model):
    """claude-opus-5-6 -> Opus 5.6"""
    name = lanes.canonical_model_id(model).lower()
    found = (re.fullmatch(r"claude-([a-z]+)-(\d+(?:-\d+)?)", name)
             or re.fullmatch(r"(?:gpt|gemini)-(?P<v>\d+(?:\.\d+)?)-(?P<n>[a-z]+)", name))
    if not found:
        return model
    values = found.groupdict()
    word, version = (values["n"], values["v"]) if values else found.groups()
    return f"{word.capitalize()} {version.replace('-', '.')}"


# --- State -----------------------------------------------------------------------------------------------------------

def settings_path():
    return shared_quota._path().with_name("panel.json")


def load_settings():
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
        found = {"notify": data.get("notify") is True, "seen": dict(data.get("seen") or {})}
        return dict(found, lang=data["lang"]) if data.get("lang") in ("en", "tr") else found
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return {"notify": False, "seen": {}}


def save_settings(data):
    path = settings_path()
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=path.parent, prefix=".panel-")
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream)
        os.replace(name, path)
    except OSError:
        pass  # The panel also works without a place for its settings.


def read_window(entry, window, now):
    seen = lanes._quota_observation(entry, window)
    stamp = lanes._quota_time(seen["source_time"] or seen.get("read_at"))
    reset = lanes._quota_time(seen["resets_at"])
    pct = seen["pct"]
    if pct is None or not stamp or stamp > now or window not in entry.get("supported_windows", WINDOWS):
        return {"pct": None, "reset": None, "age": None, "stamp": None}
    if reset and reset <= now:
        pct, reset = 0.0 if stamp < reset else pct, None  # A new window began after the reading.
    age = (now - stamp).total_seconds()
    if entry.get(window + "_source_stale", entry.get("source_stale")):
        age = max(age, OLD + 1)
    return {"pct": pct, "reset": reset, "age": age, "stamp": stamp}


def account_keys(ws, pools):
    """(provider, state key, name, chosen) of every account this project lists."""
    everyone = accounts.load_all(ws)
    selected = accounts.selections(accounts.load(ws))
    seats = sorted(key for key in pools if lanes._is_codex_account(key))
    for pool in accounts.POOLS:
        if pool in everyone:
            for i, entry in enumerate(everyone[pool]):
                yield pool, f"{pool}:{entry['name']}", entry["name"], i == 0
        elif pool in pools:
            yield pool, pool, "", True
    for key in seats:
        yield "codex", key, key[len("codex-"):], False
    if "codex" in pools and not seats:
        yield "codex", "codex", "", True
    for key in sorted(pools):
        if (key not in (*accounts.POOLS, "codex") and key not in seats and not accounts.named(key.split("/", 1)[0])
                and "/" not in key and lanes.active_scope(key, selected)):
            yield "other", key, key, True


def collect(workspaces, now, unlisted=()):
    """Everything the screen shows, read from local files."""
    shared = panel.read_shared()
    work = {ws: panel.read_work(ws) for ws in workspaces}
    found, jobs, managers = {}, [], []
    everything = panel.reserved_totals(work, now) if shared is None else None
    for ws, (pools, pending, finished) in work.items():
        folder = ws / ".orchestration"
        limits = {pool: rule["mode"] for pool, rule in panel.read_object(ws / LIMITS_FILE).items()
                  if rule["until"] is None or lanes.parse_iso_utc(rule["until"]) > now}
        keys = list(account_keys(ws, pools))
        path = folder / "codex-pool.json"
        seats = {"codex-" + home["name"].lower(): home["tier"] for home in load_config(path)["homes"]} if path.is_file() else {}
        for _, key, _, _ in keys:
            pools.setdefault(key, {})
        others = panel.other_reservations(ws, shared, pools, now)
        totals = everything if shared is None else panel.reserved_totals({ws: work[ws]}, now)
        units = panel.read_units(ws, pending, finished, now)
        times = panel.timings(folder) if units["running"] or units["units"] else {}
        busy = set()
        for uid, snap, target in units["running"]:
            item = units["units"].get(uid)
            account = (item or {}).get("account") or snap.get("account") or snap.get("pool") or ""
            busy.add(account)
            jobs.append(job(ws, "running", uid, [], item, snap, target, account, times))
        for kind in ("waiting", "done"):
            for name, words in units[kind]:
                item = units["units"].get(name)
                place = kind if kind == "done" else "waiting" if item is None and words[0] in (
                    "operator", "PARKED", "LOCKED") else "review"
                jobs.append(job(ws, place, name, words, item, (item or {}).get("lane") or pending.get(name, {}),
                                (item or {}).get("target", ""), (item or {}).get("account", ""), times))
        checkpoint = strip_fenced_code_blocks(panel.read_text(folder / "orchestration-checkpoint.md"))
        for label, text in panel.checkpoint_waits(checkpoint):
            jobs.append(job(ws, "waiting" if label == "operator" else "review", text or label, [label], None, {}, "", "", {}))
        lock = manager_lock.get_status(ws, now=now)
        managers.append((ws.name, lock["lock"] and lock["lock"]["holder"], bool(lock["expired"]),
                         bool(re.search(r"^\s*[-*]\s*\*\*AUTONOMOUS ACTIVE\*\*", checkpoint, re.M))))
        for place, (provider, key, name, chosen) in enumerate(keys):
            entry, held = pools[key], {}
            for i, window in enumerate(WINDOWS):
                held[window] = totals[panel.identity(ws, pools, key), window] + others.get(key, (0, 0))[i]
            mode = limits.get(key.partition(":")[0]) or (limits.get("codex") if provider == "codex" else None)
            account = {"provider": provider, "key": key, "name": name, "seat": key in seats,
                       "rank": place if provider != "codex" else seats.get(key) == "personal",
                       "windows": {window: {**read_window(entry, window, now), "held": held[window]} for window in WINDOWS},
                       "used": key in busy or (chosen and provider != "codex"),
                       "flag": "down" if entry.get("status") == "down" else "closed" if mode == "close"
                       else "protected" if mode else ""}
            old = found.get((provider, key))
            if old is None or newest(account) > newest(old):
                account["used"] |= bool(old and old["used"])
                found[provider, key] = account
            else:
                old["used"] |= account["used"]
    listed = {provider for provider, _ in found}
    for place, (provider, key, name, entry) in enumerate(unlisted):
        if provider not in listed:
            windows = {window: {**read_window(entry, window, now), "held": 0} for window in WINDOWS}
            found[provider, key] = {"provider": provider, "key": key, "name": name, "seat": False, "rank": place,
                                    "windows": windows, "used": False, "flag": "", "unlisted": True}
    jobs.sort(key=lambda item: ("running", "review", "waiting", "done").index(item["kind"]))
    return {"groups": group_accounts(found, now), "jobs": jobs, "managers": managers,
            "projects": {ws: {"units": unit.load_units(ws / unit.LOG), "outcomes": panel.load_outcomes(ws)}
                         for ws in workspaces}}


def group_accounts(found, now):
    groups = defaultdict(list)
    for (provider, _), account in sorted(found.items()):
        colors = ACCOUNTS[provider]
        account["color"] = rgb(colors[len(groups[provider]) % len(colors)])
        blocks = [w for w in account["windows"].values() if w["pct"] is not None and w["pct"] + w["held"] >= FULL]
        account["full"] = bool(blocks) or account["flag"] in ("down", "closed")
        opens = [w["reset"] for w in blocks]
        account["opens"] = max(opens) if opens and all(opens) and account["flag"] not in ("down", "closed") else None
        account["known"] = any(w["pct"] is not None for w in account["windows"].values())
        if provider != "other" or account["known"]:
            groups[provider].append(account)
    for group in groups.values():  # The first one with room and without work is next in line.
        free = [a for a in group if not a["used"] and not a["full"] and a["known"] and not a.get("unlisted")]
        if free and len(group) > 1:
            min(free, key=lambda a: order(a, now))["next"] = True
    return {p: groups[p] for p in NAMES if groups.get(p)}


def newest(account):
    return max((w["stamp"].timestamp() for w in account["windows"].values() if w["stamp"]), default=0)


def order(account, now):
    """The same order as codex_pool.py. A spare Claude or Gemini account is used in the order of its list."""
    week = account["windows"]["weekly"]
    if account["provider"] != "codex":
        return (account["rank"],)
    return account["rank"], not ends_soon(week["reset"] and week["reset"].isoformat(), now), max((w["pct"] or 0) + w["held"] for w in account["windows"].values()), account["name"]


def job(ws, kind, uid, words, item, lane, target, account, times):
    model, effort = lane.get("model"), lane.get("effort")
    pool = lane.get("pool") or ""
    provider = next((p for p in ("claude", "codex", "gemini") if pool.startswith(p)), "other")
    start = lanes._quota_time((item or {}).get("started_at") or lane.get("started_at") or lane.get("created_at"))
    return {"ws": ws, "kind": kind, "id": uid, "words": words, "item": item, "target": target if target != uid else "",
            "model": model, "provider": provider, "account": account, "start": start,
            "end": lanes._quota_time((item or {}).get("finished_at")),
            "expected": times.get(panel.model_effort(model, effort)) if model and effort else None}


def job_details(item, *, git_env=None):
    """Changed files with line counts, and the receipt. Git runs without taking a lock."""
    ws, data = item["ws"], item["item"]
    files, proof = [], None
    if not data:
        return files, proof
    env = {**os.environ, **(git_env or {}), "GIT_OPTIONAL_LOCKS": "0"}
    for command in (["diff", "--no-ext-diff", "--no-renames", "--numstat", data["base"], "--", *data["owned"]],
                    ["ls-files", "--others", "--exclude-standard", "--", *data["owned"]]):
        if not data["owned"]:
            break
        try:
            result = subprocess.run(["git", *command], cwd=ws, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                    timeout=10)
        except (OSError, subprocess.SubprocessError):
            continue
        for line in result.stdout.decode("utf-8", "replace").splitlines() if not result.returncode else ():
            added, removed, name = line.split("\t", 2) if command[0] == "diff" else ("", "", line)
            files.append((name, added, removed))
    try:
        proof = receipt.read_receipt(receipt.receipt_path(ws, item["id"]), item["id"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return files, proof


def refresh(workspaces):
    """Read the quota of each listed account now. The providers do not count this as model use."""
    failed = []
    for ws in workspaces:
        pools, _, _ = panel.read_work(ws)
        for provider, key, _, _ in account_keys(ws, pools):
            if provider == "other":
                continue
            try:
                if not unit.refresh_quota(ws, key):
                    failed.append(key)
            except (*BROKEN, unit.read_quota.QuotaError):
                failed.append(key)
    return failed


def find_unlisted(workspaces):
    """Logins for a project that no manager has set up yet. They are shown and never written to the project."""
    listed = set()
    for ws in workspaces:
        if (ws / ".orchestration" / "project-profile.md").exists():
            return []  # The operator chose the accounts.
        listed |= {row[0] for row in account_keys(ws, panel.read_work(ws)[0])}
    now = datetime.now().astimezone()

    def read(login):
        try:
            return logins.read(login, now)
        except (*BROKEN, unit.read_quota.QuotaError):
            return {}

    found = [login for login in logins.find() if login["pool"] not in listed]
    with ThreadPoolExecutor(4) as pool:
        entries = list(pool.map(read, found))
    # The `agy` client can be installed without a login, so an unread Gemini is left out.
    return [(login["pool"], logins.key_of(login), login["name"] if login["own"] else "", entry)
            for login, entry in zip(found, entries) if entry or not login["own"] and login["pool"] != "gemini"]


# --- Screen ----------------------------------------------------------------------------------------------------------

class Dashboard:
    def __init__(self, workspaces, lang="en", color="true", ascii=False, settings=None):
        self.workspaces = workspaces
        self.lang, self.color, self.ascii = lang, color, ascii
        self.words = TR if lang == "tr" else EN
        self.data = self.report = None
        self.broken = False
        self.tab, self.detail, self.days = "general", None, spend.DAYS
        self.pick, self.offset = 0, 0
        self.targets = []
        self.history = defaultdict(list)
        self.known = None
        self.away = self.message = ""
        self.settings = load_settings() if settings is None else settings
        self.costs = {}
        self.opened = None
        self.processes = {}
        self.next_spend = self.next_quota = 0.0
        self.unlisted = []

    # Words and numbers

    def t(self, key, **values):
        return self.words.get(key, key).format(**values)

    def pct(self, value):
        text = f"{value:.0f}"
        return "%" + text if self.lang == "tr" else text + "%"

    def number(self, value, digits=0):
        text = f"{value:,.{digits}f}"
        return text.translate(str.maketrans(",.", ".,")) if self.lang == "tr" else text

    def usd(self, value):
        return "$" + self.number(value, 0 if value >= 10 else 2)

    def time(self, seconds):
        seconds = max(0, int(seconds))
        if seconds >= 2 * 86400:
            return self.t("days", n=round(seconds / 86400))
        hours, minutes = seconds // 3600, seconds // 60 % 60
        if hours:
            return f"{hours}{self.t('h')} {minutes:02d}{self.t('m')}"
        return f"{minutes}{self.t('m')}" if minutes else f"{seconds}{self.t('s')}"

    def name(self, account):
        return account["name"] or self.t("main")

    def label(self, provider):
        return self.t("other") if provider == "other" else NAMES[provider]

    # Data

    def update(self, now):
        try:
            self.data = collect(self.workspaces, now, self.unlisted)
            self.broken = False
        except BROKEN:
            self.broken = True
            return
        for group in self.data["groups"].values():
            for account in group:
                window = account["windows"]["five_hour"]
                seen = self.history[account["key"]]
                if window["pct"] is not None and (not seen or seen[-1][0] != window["stamp"]):
                    if seen and window["pct"] < seen[-1][1]:
                        seen.clear()  # A new window.
                    seen.append((window["stamp"], window["pct"]))
        self.news(now)
        if self.detail:
            self.open(self.detail)

    def news(self, now):
        jobs = {(str(item["ws"]), item["kind"], item["id"]): item for item in self.data["jobs"]
                if item["kind"] in ("waiting", "done")}
        if self.known is None:
            self.away = self.while_away(now)
        elif self.settings["notify"]:
            fresh = [item for key, item in jobs.items() if key not in self.known]
            if len(fresh) == 1:
                item = fresh[0]
                key = "note done" if item["kind"] == "done" else "note wait"
                notify.send(f"UOS · {item['ws'].name}", self.t(key, u=item["id"], r=self.phrase(item)))
            elif fresh:
                notify.send("UOS", self.counts(sum(i["kind"] == "done" for i in fresh),
                                               sum(i["kind"] == "waiting" for i in fresh)))
        self.known = set(jobs)

    def counts(self, done, waiting):
        parts = [self.t("finished", n=done)] if done else []
        return ", ".join(parts + ([self.t("need you", n=waiting)] if waiting else []))

    def while_away(self, now):
        done = 0
        for ws, project in self.data["projects"].items():
            seen = lanes._quota_time(self.settings["seen"].get(shared_quota._digest(str(ws))))
            if seen is None or (now - seen).total_seconds() < AWAY:
                continue
            done += sum(item.get("result") in ("accepted", "rejected") and lanes.parse_iso_utc(item["time"]) > seen
                        for item in project["units"].values())
        waiting = sum(item["kind"] == "waiting" for item in self.data["jobs"])
        return f"{self.t('away')} {self.counts(done, waiting)}." if done else ""

    def remember(self, now):
        saved = load_settings()["seen"]
        for ws in self.workspaces:
            saved[shared_quota._digest(str(ws))] = lanes.format_iso_utc(now)
        self.settings["seen"] = saved
        save_settings(self.settings)

    def start(self, name, script, *extra):
        """Slow reads run beside the screen."""
        if name in self.processes:
            return
        command = [sys.executable, "-I", "-B", str(Path(__file__).with_name(script)), *extra]
        for ws in self.workspaces:
            command += ["--workspace", str(ws)]
        output = tempfile.TemporaryFile()
        try:
            self.processes[name] = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=output,
                                                    stderr=subprocess.DEVNULL), output
        except OSError:
            output.close()

    def poll(self, now):
        if time.monotonic() >= self.next_spend:
            self.next_spend = time.monotonic() + SPEND_EVERY
            self.start("spend", "spend.py", "--format", "report")
        if time.monotonic() >= self.next_quota:
            self.next_quota = time.monotonic() + QUOTA_EVERY
            self.start("quota", "dashboard.py", "--refresh")
        for name, (process, output) in list(self.processes.items()):
            if process.poll() is None:
                continue
            del self.processes[name]
            output.seek(0)
            try:
                data = json.loads(output.read())
            except ValueError:
                continue
            finally:
                output.close()
            if name == "spend":
                self.report = data
                self.price(now)
            else:
                failed = [key.partition(":")[2] or key for key in data["failed"]]
                self.message = self.t("failed read", a=", ".join(failed)) if failed else ""
                self.unlisted = data["found"]
                self.update(now)
                if self.data and not self.data["groups"]:
                    self.next_quota = time.monotonic() + 60  # Someone may be signing in.

    def price(self, now):
        self.costs = {}
        for ws, project in (self.data or {"projects": {}})["projects"].items():
            try:
                self.costs[ws] = spend.unit_costs(self.report, ws, project["units"], now)
            except (ValueError, KeyError, TypeError):
                self.costs[ws] = {}

    def stop(self):
        for process, output in self.processes.values():
            if process.poll() is None:
                process.terminate()
            process.wait()
            output.close()
        self.processes = {}

    # Keys

    def tabs(self):
        return ["general", *(self.data["groups"] if self.data else ()), "jobs", "spend"]

    def go(self, tab):
        if tab != self.tab or self.detail:
            self.tab, self.detail, self.opened = tab, None, None
            self.pick = self.offset = 0

    def open(self, key):
        item = next((item for item in self.data["jobs"] if job_key(item) == key), None)
        if item is None:
            self.detail = self.opened = None
        else:
            self.detail, self.opened = key, (item, *job_details(item))

    def press(self, key, now):
        self.message = ""
        self.away = ""
        tabs = self.tabs()
        periods = dict(zip(self.t("periods").split(), (1, 7, spend.DAYS)))
        if key.isdigit() and 1 <= int(key) <= len(tabs):
            self.go(tabs[int(key) - 1])
        elif key in ("left", "right", "\t"):
            at = tabs.index(self.tab) if self.tab in tabs else 0
            self.go(tabs[(at + (-1 if key == "left" else 1)) % len(tabs)])
        elif key in ("up", "k"):
            self.pick = max(0, self.pick - 1)
            self.offset -= not self.targets
        elif key in ("down", "j"):
            self.pick = min(max(0, len(self.targets) - 1), self.pick + 1)
            self.offset += not self.targets
        elif key == "enter" and self.targets:
            kind, value = self.targets[min(self.pick, len(self.targets) - 1)]
            if kind == "tab":
                self.go(value)
            else:
                self.pick = self.offset = 0
                self.open(value)
        elif key == "esc":
            if self.detail:
                self.detail = self.opened = None
                self.pick = self.offset = 0
            else:
                self.go("general")
        elif key == "r":
            self.start("quota", "dashboard.py", "--refresh")
        elif key == "n":
            self.settings["notify"] = not self.settings["notify"]
            if self.settings["notify"] and not notify.send("UOS", self.t("notes on")):
                self.settings["notify"] = False
                self.message = self.t("no notes")
            self.remember(now)
        elif self.tab == "spend" and key in periods:
            self.days = periods[key]

    # Drawing. A body line is (row, target). Lines with a target can be picked.

    def box(self, title, lines, right="", color="white"):
        width = self.width
        top = Row().add("╭─ ", "line").add(title, color, bold=True).add(" ", "line")
        room = width - top.width - 2 - (width_of(right) + 2 if right else 0)
        top.add("─" * room, "line")
        if right:
            top.add(f" {right} ", color if color in ("yellow",) else "dim")
        body = [(top.add("─╮", "line"), None)]
        for line in lines:
            row, target = line if isinstance(line, tuple) else (line, None)
            body.append((Row().add("│", "line").add(" ").put(row.to(width - 4)).add(" ").add("│", "line"), target))
        return [*body, (Row().add("╰" + "─" * (width - 2) + "╯", "line"), None)]

    def head(self, now):
        names = ", ".join(ws.name for ws in self.workspaces)
        busy = "quota" in self.processes
        right = Row().add("● ", "yellow" if busy or self.broken else "green")
        right.add(self.t("refreshing" if busy else "live") + " ", "dim").add(f"{now:%H:%M}", "white")
        first = Row().add(" UOS", "white", bold=True).add("  " + names, "dim").to(self.width - right.width - 1).put(right)
        groups = self.data["groups"] if self.data else {}
        for counted, gap in ((True, "  "), (True, ""), (False, "")):
            row = Row().add(" ")
            for i, tab in enumerate(self.tabs(), 1):
                name = self.label(tab) if tab in NAMES else self.t(tab)
                count = f"{len(groups[tab])} " if tab in groups and counted else ""
                if tab == self.tab:
                    back = mix(*SHADES[tab], 0.5) if tab in SHADES else (232, 236, 242)
                    row.add(f" {i} {name} {count}", BACK, back, True)
                else:
                    row.add(f" {i} ", "dim").add(name + " ").add(count, "dim")
                row.add(gap)
            if row.width <= self.width:
                break
        return [first, Row(), row, Row()]

    def keys(self, room):
        """The keys that work here. The least needed ones go first on a narrow screen."""
        if self.detail:
            words = [("esc", self.t("k back"), 0)]
        else:
            words = [(f"1–{len(self.tabs())}", self.t("k tab"), 0)]
            if self.targets:
                words += [("↑↓", self.t("k pick"), 3), ("enter", self.t("k open"), 1)]
            if self.tab == "spend":
                words.append((self.t("periods"), self.t("k period"), 1))
            else:
                state = self.t("on" if self.settings["notify"] else "off")
                words += [("r", self.t("k read"), 2), ("n", f"{self.t('k notes')}: {state}", 4)]
        words.append(("q", self.t("k quit"), 0))
        while True:
            row = Row()
            for key, word, _ in words:
                row.add(" " + key, "text").add(f" {word}  ", "dim")
            last = max(words, key=lambda item: item[2])
            if row.width <= room + 2 or not last[2]:
                return row
            words.remove(last)

    def average(self, group, window):
        values = [a["windows"][window]["pct"] for a in group if a["windows"][window]["pct"] is not None]
        held = sum(a["windows"][window]["held"] for a in group) / len(group)
        return (sum(values) / len(values) if values else None), held

    def value(self, value, held=0, old=False, bold=True):
        if value is None:
            return "–".rjust(4), "dim", None, False
        level = value + held
        return (self.pct(value).rjust(4),
                "red" if level >= FULL else "yellow" if level >= 75 else "dim" if old else "white", None, bold)

    def pace(self, account):
        """Seconds until the five-hour quota is full, measured while the panel is open."""
        seen = [point for point in self.history[account["key"]]
                if (self.history[account["key"]][-1][0] - point[0]).total_seconds() <= 3600]
        window = account["windows"]["five_hour"]
        if len(seen) < 2 or window["pct"] is None or window["age"] > OLD:
            return None
        span, grown = (seen[-1][0] - seen[0][0]).total_seconds(), seen[-1][1] - seen[0][1]
        if span < 600 or grown <= 0:
            return None
        return max(0, 100 - window["pct"] - window["held"]) * span / grown, grown / span

    def advice(self, now):
        """One sentence about the state, and at most one about quota that ends soon."""
        everyone = [a for p, group in self.data["groups"].items() if p != "other" for a in group]
        known = [a for a in everyone if a["known"]]
        row = Row().add(" ")
        if not known or min(age_of(a) for a in known) > OLD:
            if everyone:
                row.add(self.t("old"))
            return [row]
        free = [a for a in known if not a["full"]]
        word, color = (("none", "red") if not free else ("fine", "green") if len(free) * 2 >= len(known)
                       else ("careful", "yellow"))
        row.add(self.t(word), color, bold=True).add(" " + self.t("room", a=len(free), n=len(everyone)))
        ends = []
        for provider, group in self.data["groups"].items():
            rates = [(a, self.pace(a)) for a in group]
            speed = sum(found[1] for _, found in rates if found)
            if speed:
                left = sum(max(0, 100 - a["windows"]["five_hour"]["pct"] - a["windows"]["five_hour"]["held"])
                           for a in group if a["windows"]["five_hour"]["pct"] is not None and not a["full"]) / speed
                if left < 5 * 3600:
                    ends.append((left, provider))
        if ends:
            left, provider = min(ends)
            row.add(" " + self.t("lasts", p=self.label(provider), t=self.time(left)))
        elif not free:
            opens = [a for a in known if a["opens"]]
            if opens:
                first = min(opens, key=lambda a: a["opens"])
                row.add(" " + self.t("opens", a=f"{self.label(first['provider'])} {self.name(first)}",
                                     t=self.time((first["opens"] - now).total_seconds())))
        return [row, *self.ending(everyone, now)]

    def ending(self, group, now):
        found = []
        for account in group:
            week = account["windows"]["weekly"]
            if week["pct"] is not None and not account["full"] and ends_soon(
                    week["reset"] and week["reset"].isoformat(), now) and week["pct"] + week["held"] <= 80:
                found.append((week["reset"], week["pct"] + week["held"], account["name"], account))
        if not found:
            return []
        reset, used, _, account = min(found, key=lambda item: item[:3])
        name = self.name(account) if account["name"] else self.label(account["provider"])
        row = Row().add(" ").add("● ", account["color"]).add(self.t(
            "ends", a=name, p=self.pct(100 - used), t=self.time((reset - now).total_seconds())))
        if account["seat"]:
            row.add(" " + self.t("ends auto") if account.get("next") or account["used"] else "")
        elif len(self.data["groups"][account["provider"]]) > 1:
            row.add(" " + self.t("ends self"))
        return [row]

    def hint(self):
        """What is missing before the manager can work here."""
        groups = self.data["groups"]
        if not groups:
            return self.t("reading" if "quota" in self.processes else "no logins")
        return self.t("not set up") if any(a.get("unlisted") for g in groups.values() for a in g) else ""

    def general(self, now):
        inner = self.width - 4
        size = (inner - 29) // 2
        lines = [Row().add(" " * 13).add(self.t("5h"), "dim").to(13 + size + 10).add(self.t("week"), "dim")]
        for provider, group in self.data["groups"].items():
            if provider == "other":
                continue
            shades, old = SHADES[provider], max((age_of(a) for a in group if a["known"]), default=0) > OLD
            row = Row().add("◆ ", mix(*shades, 0.4)).add(self.label(provider), "white", bold=True).to(13)
            for i, window in enumerate(WINDOWS):
                value, held = self.average(group, window)
                row.put(bar(value or 0, size, shades, held)).add("  ").add(*self.value(value, held, old))
                row.add("    " if i == 0 else "")
            if len(lines) > 1:
                lines.append(Row())
            lines += [(row, ("tab", provider)), Row().add(" " * 13).put(self.about(group, now))]
        body = [(line, None) for row in self.advice(now) for line in wrap(row, self.width)]
        if self.away:
            body.append((Row().add(" " + self.away, "white", bold=True), None))
        if self.hint():
            body += [(line, None) for line in wrap(Row().add(" " + self.hint(), "dim"), self.width)]
        body.append((Row(), None))
        if len(lines) > 1:
            body += self.box(self.t("quota"), lines)
        return body + self.job_boxes(now, short=True)

    def about(self, group, now):
        """The line below a bar. Parts that do not fit are left out whole, the least needed first."""
        parts, used = {}, [a for a in group if a["used"]]
        full, reset = sum(a["full"] for a in group), group[0]["windows"]["five_hour"]["reset"]
        if len(group) > 1:
            parts["count"] = Row().add(self.t("together", n=len(group)), "dim")
            if used:
                names = parts["names"] = Row().add(self.t("now") + " ", "dim")
                for i, account in enumerate(used[:3]):
                    names.add(" " if i else "").add("● ", account["color"]).add(self.name(account))
                names.add(f" +{len(used) - 3}" if len(used) > 3 else "", "dim")
            if full:
                parts["full"] = Row().add(self.t("full", n=full), "red")
        else:
            if group[0]["flag"]:
                parts["full"] = Row().add(self.t(group[0]["flag"]), "yellow")
            if reset:
                parts["count"] = Row().add(self.t("resets", t=self.time((reset - now).total_seconds())), "dim")
            elif not group[0]["known"]:
                parts["count"] = Row().add(self.t("no reading"), "dim")
        ages = [age_of(a) for a in group if a["known"]]
        if ages and max(ages) > OLD:
            parts["age"] = Row().add(self.t("read", t=self.time(max(ages))), "yellow")
        for name in ("names", "count"):
            if sum(part.width + 3 for part in parts.values()) - 3 > self.width - 17:
                parts.pop(name, None)
        row = Row()
        for part in parts.values():
            row.add(" · " if row else "", "dim").put(part)
        return row

    def provider_advice(self, group, now):
        soon = [a for a in group if a["opens"]]
        row = Row().add(" ")
        if soon:
            first = min(soon, key=lambda a: a["opens"])
            row.add(self.t("opens", a=self.name(first), t=self.time((first["opens"] - now).total_seconds())) + " ")
        paces = [(found[0], a) for a in group for found in [self.pace(a)] if found]
        if paces and min(paces, key=lambda p: p[0])[0] < 5 * 3600:
            left, account = min(paces, key=lambda p: p[0])
            row.add(self.t("fills", a=self.name(account), t=self.time(left)) + " ")
        following = next((a for a in group if a.get("next")), None)
        if following:
            row.add(self.t("then", a=self.name(following)))
        return ([row] if row.width > 1 else []) + self.ending(group, now)

    def provider(self, now):
        group = self.data["groups"][self.tab]
        inner = self.width - 4
        body = [(line, None) for text in self.provider_advice(group, now) for line in wrap(text, self.width)]
        body.append((Row(), None))

        if len(group) > 1 and self.tab != "other":
            size = inner - 9 - 8
            lines = []
            for key, window in (("5h", "five_hour"), ("week", "weekly")):
                value, held = self.average(group, window)
                row, drawn, exact = Row().add(self.t(key), "dim").to(9), 0, 0.0
                for account in group:  # Each account adds its own color.
                    exact += (account["windows"][window]["pct"] or 0) / len(group) * size / 100
                    cells = round(exact) - drawn
                    row.add("█" * cells, account["color"])
                    drawn += cells
                lines.append(row.add(" " * (size - drawn), "text", TRACK).add("  ").add(*self.value(value, held)))
            body += self.box(self.t("all", p=self.label(self.tab)), lines, self.t("count", n=len(group)),
                             SHADES[self.tab][1])

        long = max(width_of(self.name(a)) for a in group)
        first = min(16, max(9, long)) + 3
        wide = inner >= 68
        size = max(4, (inner - first - 13 - 2 * (16 if wide else 6)) // 2)
        step = size + (16 if wide else 6)
        lines = [Row().add(" " * first).add(self.t("5h"), "dim").to(first + step).add(self.t("week"), "dim")]
        for account in group:
            color, old = account["color"], account["known"] and age_of(account) > OLD
            row = Row().add("○ " if account["full"] else "● ", color)
            row.add(self.name(account), "white" if account["used"] else "text", None, account["used"]).to(first)
            for i, window in enumerate(WINDOWS):
                found = account["windows"][window]
                row.put(bar(found["pct"] or 0, size, shades_of(color), found["held"]))
                row.add(" ").add(*self.value(found["pct"], found["held"], old, False))
                if wide and found["reset"]:
                    row.add(" " + self.time((found["reset"] - now).total_seconds()), "dim")
                row.to(first + step * (i + 1))
            if account["flag"]:
                row.add(self.t(account["flag"]), "yellow")
            elif not account["known"]:
                row.add(self.t("no reading"), "dim")
            elif account["full"]:
                row.add(self.t("is full"), "red")
            elif account["used"]:
                row.add(self.t("in use"), color)
            elif account.get("next"):
                row.add(self.t("next"))
            lines.append(row)
        ages = [age_of(a) for a in group if a["known"]]
        right = self.t("read", t=self.time(max(ages))) if ages and max(ages) > OLD else ""
        body += self.box(self.t("accounts"), lines, right)
        mine = {account["key"]: account for account in group}
        running = [item for item in self.data["jobs"] if item["kind"] == "running"
                   and (item["account"] in mine or item["provider"] == self.tab)]
        if running:
            body += self.box(self.t("on these"), [self.running(item, now) for item in running], str(len(running)))
        return body

    def account_of(self, item):
        for group in self.data["groups"].values():
            for account in group:
                if account["key"] == item["account"]:
                    return account

    def phrase(self, item):
        return "  ".join(f"{self.t(word[0])} {word[1]}" if isinstance(word, tuple) else self.t(word)
                         for word in item["words"] if word)

    def spinner(self, now):
        return "*" if self.ascii else SPINNER[int(now.timestamp() * 5) % len(SPINNER)]

    def place(self, item, short=False):
        """Model and account of a running unit, or only the account."""
        account = self.account_of(item)
        words = [pretty_model(item["model"])] if item["model"] else []
        if account and account["name"]:
            words = [account["name"]] if short else [*words, account["name"]]
        return " · ".join(words) or "?"

    def columns(self):
        """Widths of the name and the place, equal for all running units. The bar gets the rest."""
        jobs = [item for item in self.data["jobs"] if item["kind"] == "running"]
        room = self.width - 4 - 20 - 8
        names = max((width_of(item["id"]) for item in jobs), default=0) + 4
        for short in (False, True):
            places = max((width_of(self.place(item, short)) for item in jobs), default=0) + 2
            if names + places <= room:
                break
        else:
            places = min(places, room // 2)
        spare = room - places
        first = min(max(names, 20 if self.width >= 80 else 0), spare)
        return first, places + min(4, max(0, spare - first - 12)), short

    def running(self, item, now):
        inner = self.width - 4
        account = self.account_of(item)
        color = account["color"] if account else SHADES[item["provider"]][1]
        first, second, short = self.columns()
        place = self.place(item, short)
        row = Row().add(self.spinner(now) + " ", color).put(Row().add(item["id"], "white").to(first - 3)).to(first)
        row.put(Row().add(place, "dim").to(second - 1)).to(first + second)
        spent = (now - item["start"]).total_seconds() if item["start"] and item["start"] <= now else None
        size = inner - first - second - 20
        expected = item["expected"]
        if spent is not None and expected:
            row.put(bar(100 * spent / expected, size, shades_of(color)))
        else:
            row.add(" " * size, "text", TRACK)
        row.add("  ").add(self.time(spent) if spent is not None else "?",
                          "yellow" if expected and spent and spent > 2 * expected else "text")
        if expected:
            row.add(" / " + self.time(expected), "dim")
        return row, ("job", job_key(item))

    def job_boxes(self, now, short=False):
        body = []
        for kind in ("running", "review", "waiting", "done"):
            jobs = [item for item in self.data["jobs"] if item["kind"] == kind]
            if not jobs:
                if kind == "running":
                    text = self.t("nothing" if self.data["jobs"] else "no units")
                    body += self.box(self.t(kind), wrap(Row().add(text, "dim"), self.width - 4, 0))
                continue
            lines = []
            for item in jobs[:4] if short and kind != "waiting" else jobs:
                if kind == "running":
                    lines.append(self.running(item, now))
                    continue
                bad = "rejected" in item["words"]
                mark, color = {"done": ("✗ ", "red") if bad else ("✓ ", "green"), "waiting": ("! ", "yellow"),
                               "review": ("○ ", "dim")}[kind]
                detail = self.phrase(item)
                row = Row().add(mark, color, None, True)
                row.put(Row().add(item["id"], "white" if kind == "waiting" else "text")
                        .to(min(max(24, width_of(item["id"])), self.width - 8 - width_of(detail))))
                row.add("  " + detail, "yellow" if kind == "waiting" else "dim")
                if not short:
                    cost = self.costs.get(item["ws"], {}).get(item["id"])
                    extra = [("  " + self.usd(cost["usd"]), "text")] if cost else []
                    if item["model"]:
                        extra.insert(0, ("  " + pretty_model(item["model"]), "dim"))
                    for text, shade in extra:
                        if row.width + width_of(text) <= self.width - 4:
                            row.add(text, shade)
                lines.append((row, ("job", job_key(item))))
            if len(lines) < len(jobs):
                lines.append(Row().add("  " + self.t("more", n=len(jobs) - len(lines)), "dim"))
            body += self.box(self.t(kind), lines, str(len(jobs)), "yellow" if kind == "waiting" else "white")
        return body

    def jobs(self, now):
        body = self.job_boxes(now)
        lines = []
        for name, holder, expired, auto in self.data["managers"]:
            row = Row().add(name + "  " if len(self.workspaces) > 1 else "", "dim")
            row.add(holder or self.t("unlocked"), "text" if holder else "dim")
            for word in (["expired"] if expired else []) + (["autonomous"] if auto else []):
                row.add("  " + self.t(word), "yellow" if word == "expired" else "green")
            lines.append(row)
        return body + self.box(self.t("manager"), lines)

    def job_page(self, now):
        item, files, proof = self.opened
        body = [(Row().add(" ").add(item["id"], "white", bold=True).add("  " + item["target"]), None), (Row(), None)]
        lines = [self.running(item, now)[0]] if item["kind"] == "running" else []
        if not lines:
            row = Row()
            if item["model"]:
                row.add(pretty_model(item["model"]) + "  ", "white")
            row.add(self.phrase(item), "red" if "rejected" in item["words"] else "text")
            if item["start"] and item["end"]:
                row.add("  " + self.t("took", t=self.time((item["end"] - item["start"]).total_seconds())), "dim")
            lines = [row]
        cost = self.costs.get(item["ws"], {}).get(item["id"])
        if cost:
            tokens = cost["tokens"]
            count = f"{self.number(tokens / 1e6, 1)}M" if tokens >= 1e6 else self.number(tokens)
            row = Row().add(self.t("so far" if item["kind"] == "running" else "used"), "dim").add("  ")
            row.add(self.t("tokens", n=count)).add(f"  {self.t('as api')} ", "dim")
            row.add(f"{self.t('about')} " if cost["shared"] else "", "dim").add(self.usd(cost["usd"]), "white", bold=True)
            lines.append(row)
        kinds = {"waiting": "yellow"}
        body += self.box(self.t(item["kind"]), lines, color=kinds.get(item["kind"], "white"))
        if not item["item"]:
            return body
        lines = []
        for name, added, removed in files[:15]:
            row = Row().add(name).to(max(20, self.width - 22)).add("  ")
            lines.append(row.add(f"+{added} " if added else self.t("new"), "green").add(f"−{removed}" if removed not in ("", "0") else "", "red"))
        if len(files) > 15:
            lines.append(Row().add(self.t("more", n=len(files) - 15), "dim"))
        body += self.box(self.t("files"), lines or [Row().add(self.t("no files"), "dim")], str(len(files) or ""))
        lines = []
        for check in (proof or {}).get("checks", []):
            good = check["exit_code"] == 0 and not check["timed_out"]
            row = Row().add("✓ " if good else "✗ ", "green" if good else "red")
            row.put(Row().add(shlex.join(check["argv"])).to(self.width - 18))
            lines.append(row.add("  " + self.time(check["duration"]), "dim"))
        for flag in (proof or {}).get("flags", []):
            lines.append(Row().add("✓ " if "reason" in flag else "! ", "green" if "reason" in flag else "yellow")
                         .add(f"{flag['kind']} {flag['file']}:{flag['line']}"))
        return body + self.box(self.t("evidence"), lines or [Row().add(self.t("no proof"), "dim")],
                               self.t(proof["verdict"].replace("-", " ")) if proof else "")

    def spending(self, now):
        report, inner = self.report, self.width - 4
        if report is None:
            return [(Row().add(" " + self.t("counting long")), None)]
        sums = {days: sum(entry[4] for entry in spend.since(report, days)) for days in (1, 7, spend.DAYS)}
        row = Row()
        for days, usd in sums.items():
            title = self.t("today") if days == 1 else self.t("last", n=days)
            picked = days == self.days
            row.add(f" {title} ", "white" if picked else "dim", None, picked)
            row.add(self.usd(usd), "green" if picked else "white", None, True).add("     ")
        body = [(row, None), (Row(), None)]
        title = self.t("today") if self.days == 1 else self.t("last", n=self.days)
        entries, total = spend.since(report, self.days), sums[self.days]
        found = spend.totals(entries, 1)
        size, lines = inner - 13 - 18, []
        for provider, usd in found:
            row = Row().add("◆ ", mix(*SHADES[provider], 0.4)).add(self.label(provider), "white", bold=True).to(13)
            row.put(bar(100 * usd / found[0][1], size, SHADES[provider])).add("  " + self.usd(usd).rjust(8), "white", None, True)
            lines.append(row.add("  " + self.pct(100 * usd / total), "dim"))
        body += self.box(title, lines or [Row().add(self.t("nothing"), "dim")], self.t("as api"))
        body += self.box(self.t("by day"), self.chart(spend.by_day(report), inner))
        body += self.box(self.t("models"), self.models(spend.totals(entries, 3), inner))
        if report["unpriced"]:
            body.append((Row().add(" " + self.t("unpriced", m=", ".join(sorted(report["unpriced"]))), "dim"), None))
        if report["unread"]:
            body.append((Row().add(" " + self.t("unread", n=report["unread"]), "yellow"), None))
        return body

    def chart(self, days, inner, height=6):
        """Two dots per character. Providers are stacked."""
        most = max((sum(day.values()) for day in days.values()), default=0)
        if not most:
            return [Row().add(self.t("nothing"), "dim")]
        gap = 1 if inner >= 2 * len(days) + 8 else 0
        columns = []
        for day in days.values():
            dots, value = [], 0
            for provider in spend.PROVIDERS:
                value += day.get(provider, 0)
                dots += [mix(*SHADES[provider], 0.35)] * (round(value / most * height * 2) - len(dots))
            if not dots and value:
                dots = [mix(*SHADES[max(day, key=day.get)], 0.35)]
            columns.append(dots + [None] * (height * 2 - len(dots)))
        rows = []
        for level in range(height * 2 - 1, 0, -2):
            row = Row().add(self.usd(most).rjust(6) if level == height * 2 - 1 else " " * 6, "dim").add("  ")
            for dots in columns:
                upper, lower = dots[level], dots[level - 1]
                if upper:
                    row.add("█", lower) if upper == lower else row.add("▄", lower, upper)
                else:
                    row.add("▄" if lower else " ", lower or "text")
                row.add(" " * gap)
            rows.append(row)
        last = self.t("today").lower()
        end = 8 + len(columns) * (1 + gap) - gap
        rows.append(Row().add(" " * 8).add(self.t("ago", n=len(columns) - 1), "dim").to(end - width_of(last)).add(last, "dim"))
        return rows

    def model_rows(self, found):
        cards = {}
        for ws, project in self.data["projects"].items() if self.data else ():
            try:
                fresh = spend.scorecard(project["outcomes"], project["units"], self.costs.get(ws, {}))
            except (ValueError, KeyError, TypeError):
                continue
            for model, card in fresh.items():
                if model not in cards or card["total"] > cards[model]["total"]:
                    cards[model] = card  # The project with the most units speaks for the model.
        merged = {}
        for (provider, model), usd in found:
            key = lanes.canonical_model_id(model).lower()
            merged.setdefault(key, [provider, model, 0.0])[2] += usd
        return sorted(merged.items(), key=lambda item: -item[1][2])[:7], cards

    def models(self, found, inner):
        rows, cards = self.model_rows(found)
        if not rows:
            return [Row().add(self.t("nothing"), "dim")]
        shown = any(cards.get(key, {}).get("total") for key, _ in rows) and inner >= 72
        columns = ("first", "per unit", "time", "units") if shown else ()
        size = inner - 16 - 10 - 10 * len(columns)
        lines = []
        if columns:
            lines.append(Row().add(" " * (16 + size + 10)).add("".join(self.t(name).rjust(10) for name in columns), "dim"))
        for key, (provider, model, usd) in rows:
            row = Row().add("● ", mix(*SHADES[provider], 0.35)).add(pretty_model(model)).to(16)
            row.put(bar(100 * usd / rows[0][1][2], size, SHADES[provider])).add(self.usd(usd).rjust(10), "white", None, True)
            card = cards.get(key)
            if columns and card and card["total"]:
                row.add(self.pct(100 * card["passed"] / card["total"]).rjust(10))
                row.add((self.usd(card["usd"]) if card["usd"] is not None else "–").rjust(10))
                row.add((self.time(card["seconds"]) if card["seconds"] is not None else "–").rjust(10))
                row.add(str(card["total"]).rjust(10), "dim")
            lines.append(row)
        if not columns and inner >= 72:
            lines.append(Row().add(self.t("no cards"), "dim"))
        return lines

    def lines(self, now, columns, height):
        """The visible rows, all with the same width."""
        self.width = max(MIN_WIDTH, min(MAX_WIDTH, columns))
        if self.data and self.tab not in self.tabs():
            self.go("general")
        if self.data is None:
            body = [(Row().add(" " + self.t("invalid" if self.broken else "counting"), "yellow"), None)]
        elif self.opened:
            body = self.job_page(now)
        else:
            page = {"general": self.general, "jobs": self.jobs, "spend": self.spending}.get(self.tab, self.provider)
            body = page(now)
        note = self.message or (self.t("invalid") if self.broken and self.data else "")
        head = self.head(now)
        if note:
            head[-1] = Row().add(" " + note, "yellow")
        picks = [i for i, (_, target) in enumerate(body) if target]
        self.targets = [body[i][1] for i in picks]
        self.pick = max(0, min(self.pick, len(picks) - 1))
        room = max(1, height - len(head) - 2)
        if len(body) > room:  # Empty rows go first on a small screen.
            keep = [i for i, (row, target) in enumerate(body) if target or "".join(c[0] for c in row).strip(" │")]
            body, picks = [body[i] for i in keep], [keep.index(i) for i in picks]
        if picks:
            at = picks[self.pick]
            row = body[at][0]
            body[at] = Row([("▌", COLORS["white"], None, True), *row[1:]]), "picked"
            self.offset = min(max(self.offset, at - room + 2), max(0, at - 1))
            if self.pick == 0:
                self.offset = 0
        self.offset = max(0, min(self.offset, len(body) - room))
        visible = body[self.offset:self.offset + room]
        place = f"{self.offset + 1}–{self.offset + len(visible)}/{len(body)}" if len(body) > room else ""
        foot = self.keys(self.width - len(place) - 1).to(self.width - len(place) - 1).add(place, "dim")
        rows = [(row, False) for row in head] + [(row, target == "picked") for row, target in visible]
        rows += [(Row(), False), (foot, False)]
        return [(row.to(min(columns, self.width)).to(columns), picked) for row, picked in rows]

    def paint(self, now, columns, height):
        """The screen as text with terminal colors."""
        rows = []
        for row, picked in self.lines(now, columns, height):
            text, last = "", None
            for part, color, back, bold in row:
                if self.ascii:
                    part = part.translate(ASCII)
                    part = part if part.isascii() else panel.Panel.clean(self, part)
                if self.color:
                    style = "\033[0;" + ("1;" if bold else "") + self.code(38, color) + ";" + self.code(
                        48, back or (PICKED if picked else BACK)) + "m"
                    text += (style if style != last else "") + part
                    last = style
                else:
                    text += part
            rows.append(text + "\033[0m" if self.color else text.rstrip())
        return rows

    def code(self, layer, color):
        if self.color == "true":
            return f"{layer};2;{color[0]};{color[1]};{color[2]}"
        return f"{layer};5;{nearest(color)}"


def nearest(color):
    """The closest of the 256 terminal colors, for terminals without 24-bit color."""
    steps = (0, 95, 135, 175, 215, 255)
    cube = [min(range(6), key=lambda i: abs(steps[i] - part)) for part in color]
    gray = max(0, min(23, round((sum(color) / 3 - 8) / 10)))
    options = [(16 + 36 * cube[0] + 6 * cube[1] + cube[2], [steps[i] for i in cube]), (232 + gray, [8 + 10 * gray] * 3)]
    return min(options, key=lambda item: sum((a - b) ** 2 for a, b in zip(item[1], color)))[0]


def age_of(account):
    return max((w["age"] for w in account["windows"].values() if w["age"] is not None), default=0)


def job_key(item):
    return str(item["ws"]), item["id"], item["words"][0] if item["item"] is None and item["words"] else ""


def color_mode(no_color, env=os.environ, windows=os.name == "nt"):
    if no_color or env.get("NO_COLOR"):
        return ""
    modern = env.get("TERM_PROGRAM") in ("iTerm.app", "vscode", "WezTerm", "ghostty", "Hyper", "Tabby")
    if windows or modern or env.get("COLORTERM") in ("truecolor", "24bit") or env.get("WT_SESSION") \
            or env.get("TERM", "").endswith("-direct"):
        return "true"
    return "256"  # Terminal.app before macOS 26 shows wrong colors for 24-bit codes.


ESCAPES = {b"A": "up", b"B": "down", b"C": "right", b"D": "left"}
WINDOWS_KEYS = {"H": "up", "P": "down", "M": "right", "K": "left"}


def read_key(timeout):
    """A character, or up, down, left, right, enter and esc. None if nothing was pressed."""
    if not sys.stdin.isatty():
        time.sleep(timeout)
        return None
    if os.name == "nt":
        import msvcrt
        end = time.monotonic() + timeout
        while not msvcrt.kbhit():
            if time.monotonic() >= end:
                return None
            time.sleep(0.02)
        key = msvcrt.getwch()
        if key in ("\x00", "\xe0"):
            return WINDOWS_KEYS.get(msvcrt.getwch())
    else:
        import select
        fd = sys.stdin.fileno()
        if not select.select([sys.stdin], [], [], timeout)[0]:
            return None
        key = (os.read(fd, 1) or b"q").decode("ascii", "ignore")
        if key == "\x1b" and select.select([sys.stdin], [], [], 0.03)[0]:
            rest = os.read(fd, 8)
            return ESCAPES.get(rest[1:2]) if rest[:1] in (b"[", b"O") else None
    return {"\r": "enter", "\n": "enter", "\x1b": "esc"}.get(key, key) or None


def terminate(signum, frame):
    raise KeyboardInterrupt


def live(workspaces, args):
    screen = Dashboard(workspaces, args.lang, color_mode(args.no_color), args.ascii)
    previous = signal.signal(signal.SIGTERM, terminate)
    settings = None
    try:
        if os.name == "nt":
            os.system("")  # Turns on terminal codes in the old Windows console.
        elif sys.stdin.isatty():
            import termios
            import tty
            fd = sys.stdin.fileno()
            settings = termios.tcgetattr(fd)
            tty.setcbreak(fd, termios.TCSANOW)
        print("\033[?1049h\033[?25l", end="", flush=True)
        last, deadline, saved = None, 0, time.monotonic()
        while True:
            now = datetime.now().astimezone()
            if time.monotonic() >= deadline:
                screen.update(now)
                deadline = time.monotonic() + args.interval
            screen.poll(now)
            size = shutil.get_terminal_size()
            columns = min(size.columns, args.width or size.columns)
            frame = "\r\n".join(screen.paint(now, columns, size.lines))
            if frame != last:
                # The terminal shows the new screen at once, so nothing flickers.
                clear = "\033[2J" if last is None or len(frame.splitlines()) != len(last.splitlines()) else ""
                print("\033[?2026h\033[H" + clear + frame.replace("\r\n", "\033[K\r\n") + "\033[K\033[J\033[?2026l",
                      end="", flush=True)
                last = frame
            key = read_key(0.2)
            if key in ("q", "Q", "\x03"):
                break
            if key and screen.data:
                screen.press(key, now)
            if time.monotonic() - saved > 60:
                saved = time.monotonic()
                screen.remember(now)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            if settings is not None:
                termios.tcsetattr(fd, termios.TCSANOW, settings)
        finally:
            signal.signal(signal.SIGTERM, previous)
            print("\033[0m\033[?25h\033[?1049l" if screen.color else "\033[?25h\033[?1049l", end="", flush=True)
            screen.stop()
            if screen.data:
                screen.remember(datetime.now().astimezone())


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Used by panel.py. Start the live screen with panel.py.")
    parser.add_argument("--workspace", type=Path, action="append", required=True)
    parser.add_argument("--refresh", action="store_true", required=True, help="Read the quota of all listed accounts.")
    args = parser.parse_args(argv)
    workspaces = [path.resolve() for path in args.workspace]
    failed = refresh(workspaces)
    try:
        found = find_unlisted(workspaces)
    except BROKEN:
        found = []
    print(json.dumps({"failed": failed, "found": found}))


if __name__ == "__main__":
    main()
