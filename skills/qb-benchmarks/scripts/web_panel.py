#!/usr/bin/env python3
"""Quebee panel in a local browser. Stop with Ctrl-C."""

import argparse
from contextlib import suppress
from copy import copy, deepcopy
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
from socketserver import TCPServer
import subprocess
import sys
import threading
import time
import webbrowser

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import api_accounts
from catalogs import _configure_stdio
import dashboard
import manager_lock
from orchestration_hook import context_limits
import spend
import todo

try:
    import relay_state
    from relay_state import change_limit, check_quote, order_snapshot, quotes, redacted_quotes, sort_order, successor
    from relay_publish import WORDS as PUBLISH_WORDS
except ModuleNotFoundError:  # The panel also works without the relay. Then it has no Managers and no Chat.
    relay_state, check_quote, quotes, order_snapshot, PUBLISH_WORDS = None, None, None, None, {}


LIVE = 1  # Seconds between two readings while the page is visible.
REST = 5  # The same when nobody looks. Also the longest pause on a computer that needs long for a reading.
RECHECK = 60  # Seconds. The facts of an ended unit change only when its files do.
EMPTY = {"README", "LICENSE", "CLAUDE", "AGENTS", "GEMINI"}  # A project with nothing else has not begun yet.
IDLE = 600  # Seconds without an open page. Browsers slow down hidden tabs, so this is not short.
RELAY = Path(__file__).with_name("relay.py")
BEAT = 180  # Seconds. An older sign of life means that the watcher does not run.
SOON = 45  # The same when the user has just written something. The watcher writes every 15 seconds, except in a long step.
PRESSED = 5  # Seconds between two readings of the quota that the user asks for.
HISTORY = r"history\?before=([1-9][0-9]{0,15})"
FAVICON = b'<link rel="icon" type="image/svg+xml" sizes="any" href="/logo.svg">'

QUOTA_WORDS = {"The quota is being read.": "Kotalar okunuyor.", "The quota was read just now.": "Kotalar az önce okundu."}
WAITING = "Asked for, waiting for the manager."
RELAY_WORDS = {
    WAITING: todo.WORDS[WAITING],
    "Turned on. Another AI goes on when your quota ends.": "Açıldı. Kotan bitince başka bir yapay zekâ devam edecek.",
    "Turned on. You can write to your chat here.": "Açıldı. Sohbetine buradan yazabilirsin.",
    "Turned off.": "Kapatıldı.",
    "Turned off. No other AI takes over now.": "Kapatıldı. Artık başka bir yapay zekâ devralmaz.",
    "Saved.": "Kaydedildi.",
    "Sent.": "Gönderildi.",
    "Sent. The manager goes on.": "Gönderildi. Yönetici işe devam ediyor.",
    "Sent. The manager reads it after the current step.": "Gönderildi. Yönetici bunu şu anki adımdan sonra okuyacak.",
    "Sent. The manager stops and reads it first.": "Gönderildi. Yönetici durup önce bunu okuyacak.",
    "Answer sent.": "Yanıt gönderildi.",
    "Asked. This takes a moment.": "İstendi. Birazdan olacak.",
    "You asked for this a moment ago.": "Bunu az önce istedin.",
    "This question is already answered.": "Bu soru zaten yanıtlandı.",
    "Write a message first.": "Önce bir mesaj yaz.",
    "Turn this on under Managers first.": "Önce Yöneticiler ekranında bunu aç.",
    "The branch has changed. Look again.": "Dal değişti. Yeniden bak.",
    "This did not work. Try again.": "Olmadı. Yeniden dene.",
    "The settings cannot be read.": "Ayarlar okunamadı.",
}


def utc(moment):
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class DemoRelay:
    """Invented managers and messages in memory, with the functions of relay_state that the panel uses."""

    RelayError = relay_state.RelayError if relay_state else ValueError

    WORDS = {
        **(relay_state.WORDS if relay_state else {}),
        "Your own chat ran out of quota. Work goes on with Astra 6.3.":
            "Kendi sohbetinin kotası bitti. İşe Work hesabı Astra 6.3 ile devam ediyor.",
        "Hello, I read the handover note. The checkout page is being built now.":
            "Merhaba, devir notunu okudum. Ödeme sayfası şu an yapılıyor.",
        "I will. Only the fields that are needed.": "Tamam. Yalnızca gereken alanlar olacak.",
        "The page is ready:\n- **Only four fields**\n- Tests in `tests/test_checkout.py`":
            "Sayfa hazır:\n- **Yalnızca dört alan**\n- Testleri `tests/test_checkout.py` içinde",
        "How should customers get their invoice?": "Müşteriler faturalarını nasıl alsın?",
        "May I upload to GitHub?": "GitHub'a yükleyeyim mi?",
        "Allow": "İzin ver", "No": "Hayır", "By e-mail": "E-postayla", "As a download": "İndirerek", "Both": "İkisi de",
        "This is only an example. A real manager would answer here.":
            "Bu yalnızca bir örnek. Gerçek bir yönetici burada yanıt verirdi.",
        "Quote up to 10 passages in one message.": "Bir mesajda en çok 10 alıntı yap.",
        "Choose a message to quote.": "Alıntılamak için bir mesaj seç.",
        "Choose one of your own messages to edit.": "Düzenlemek için kendi mesajlarından birini seç.",
        "Context refreshed. The manager goes on from its handover note.":
            "Bağlam tazelendi. Yönetici devir notundan devam ediyor.",
    }

    def __init__(self):
        now = datetime.now(timezone.utc)
        self.limits = {}
        astra, opus = ["gpt-6.3-astra", "gpt-6.2-sol"], ["claude-opus-5-6", "claude-fable-5-2"]
        levels = ["low", "medium", "high", "xhigh", "max"]
        self.rows = [dict(pool=pool, label=label, client=client, model=models[0], effort="high", models=models,
                          recommended="high", efforts=levels[:4] if client == "agy" else levels, fast=False,
                          status=status, pct=max(used, default=None), reset=utc(now + timedelta(hours=2)), on=on,
                          windows=[dict(window=window, own=False, pct=pct, reset=utc(now + wait)) for window, pct, wait in
                                   zip(("five_hour", "weekly"), used, (timedelta(hours=2), timedelta(days=3)))])
                     for pool, label, client, models, status, used, on in (
                         ("codex:work", "Work", "codex", astra, "ready", (18, 34), True),
                         ("claude:second", "Second account", "claude", opus, "ready", (12, 9), True),
                         ("claude:main", "Main account", "claude", opus, "full", (97, 61), True),
                         ("gemini:main", "Google account", "agy", ["gemini-4-neon"], "login", (), False))]
        self.row("claude:second").update(models=opus[:1], paid=opus[1:])
        self.data = {"enabled": True, "handover": True, "mode": "ask", "refresh": False, "automatic": False, "compacting": False, "credits": False, "adapt": False, "phase": "running", "until": None,
                     "reason": None, "context": [61_000, 258_400], "until_full": None,
                     "manager": self.rows[0], "first": self.rows[2]}
        self.chat = []
        for minutes, sender, kind, text, fields in (
                (42, "system", "notice", "Your own chat ran out of quota. Work goes on with Astra 6.3.", {}),
                (40, "manager", "message", "Hello, I read the handover note. The checkout page is being built now.",
                 {"who": "Work"}),
                (25, "user", "message", "Please keep the page simple.",
                 {"place": "panel", "tr": "Ödeme formunu sade tut.",
                  "quote": {"id": 2, "text": "The checkout page is being built now."}}),
                (24, "manager", "message", "I will. Only the fields that are needed.", {"who": "Work"}),
                (24, "system", "step", "checkout-page", {"do": "start", "ok": True,
                                                         "detail": "Build the checkout page with the needed fields only."}),
                (9, "system", "step", "checkout-page", {"do": "report", "ok": True, "detail": "Done. 28 tests passed."}),
                (8, "system", "step", "checkout-page", {"do": "accept", "ok": True, "detail": ""}),
                (8, "system", "step", "Add the checkout page", {"do": "commit", "ok": True, "lines": [148, 12],
                                                                "detail": "148\t12\tsrc/checkout.py"}),
                (7, "manager", "message", "The page is ready:\n- **Only four fields**\n- Tests in `tests/test_checkout.py`",
                 {"who": "Work"}),
                (3, "manager", "question", "How should customers get their invoice?",
                 {"who": "Work", "options": ["By e-mail", "As a download", "Both"]}),
                (1, "system", "question", "May I upload to GitHub?",
                 {"options": ["Allow", "No"],
                  "approve": {"do": "push", "target": "sample/shop", "branch": "main", "commits": 1, "count": 3,
                              "lines": [148, 12], "checked": True}})):
            self.add(sender, kind, text, at=utc(now - timedelta(minutes=minutes)), **fields)
        self.question, self.approval = self.chat[-2:]

    def add(self, sender, kind, text, **fields):
        self.chat.append({"id": len(self.chat) + 1, "at": utc(datetime.now(timezone.utc)), "from": sender, "kind": kind,
                          "text": text, **fields})

    def row(self, pool):
        return next(row for row in self.rows if row["pool"] == pool)

    def settings(self, ws):
        return {key: self.data[key] for key in ("enabled", "handover")}

    def state(self, ws):
        return {"read": len(self.chat), "beat": utc(datetime.now(timezone.utc)), "phase": self.data["phase"]}

    def snapshot(self, ws):
        rows, limits = list(self.rows), self.limits
        if self.data["automatic"]:
            limits = {pool: dict(rule, target="") for pool, rule in limits.items()}
            sort_order(rows, limits)
        order = order_snapshot(rows, limits, self.data["manager"], self.data["handover"])
        return deepcopy(dict(self.data, **order, question=self.question, approval=self.approval, chat=self.chat[-200:]))

    def originals(self, ws, ids):
        return {row["id"]: row for row in self.chat if row["id"] in ids}

    def earlier(self, ws, before):
        return [row for row in self.chat if row["id"] < before][-201:]

    def set_enabled(self, ws, on, *, handover=True):
        self.data.update(enabled=on, handover=on and handover, phase="watching" if on else "off")

    def set_lang(self, ws, lang):
        pass

    def tune(self, ws, name, value):
        pass

    def set_credits(self, ws, on):
        self.data["credits"] = on
        row = self.row("claude:second")  # In the sample, this account's plan needs credits for Fable.
        row["models"] = ["claude-opus-5-6", *(row["paid"] if on else ())]
        if row["model"] not in row["models"]:
            self.choose_model(ws, row["pool"], row["models"][0])

    def set_refresh(self, ws, on):
        pass

    def compact(self, ws):
        self.data["context"] = None

    def manage(self, ws, pool):
        self.data.update(phase="running", manager=self.row(pool))
        self.add("system", "notice", self.data["manager"]["label"] + " is managing the project now.")

    def set_mode(self, ws, mode, *, branch=None):
        full = mode == "full"
        self.data.update(mode=mode, until_full=utc(datetime.now(timezone.utc) + timedelta(hours=8)) if full else None)
        if full:
            self.approval = None

    def move(self, ws, pool, step):
        row = self.row(pool)
        index = self.rows.index(row)
        place = max(0, min(len(self.rows) - 1, index + step))
        self.rows[index], self.rows[place] = self.rows[place], row

    def set_automatic(self, ws, on):
        self.data["automatic"] = on

    def set_limit(self, ws, pool, limit, target):
        change_limit(self.rows, self.limits, pool, limit, target)

    def switch(self, ws, pool, on):
        self.row(pool)["on"] = on

    def choose_model(self, ws, pool, model):
        row = self.row(pool)
        row.update(model=model, effort="xhigh" if model == "gpt-6.2-sol" else "medium" if "fable" in model else "high")
        row["recommended"] = row["effort"]

    def choose_effort(self, ws, pool, effort):
        self.row(pool)["effort"] = effort

    def set_fast(self, ws, pool, on):
        self.row(pool)["fast"] = on

    def set_adapt(self, ws, on):
        self.data["adapt"] = on

    def post(self, ws, sender, kind, text, **fields):
        if "quote" in fields:
            cited = redacted_quotes(fields)
            sources = self.originals(ws, {quote["id"] for quote in cited})
            if any(sources.get(quote["id"], {}).get("kind") not in ("message", "question", "answer") for quote in cited):
                raise self.RelayError("Choose a message to quote.")
            fields["quote"] = cited if len(cited) > 1 else cited[0]
        if "edit" in fields:
            source = self.originals(ws, {fields["edit"]}).get(fields["edit"], {})
            if (source.get("from"), source.get("kind")) != ("user", "message"):
                raise self.RelayError("Choose one of your own messages to edit.")
        self.add(sender, kind, text, **fields)
        if kind != "control":
            if kind == "answer" and self.approval and fields["to"] == self.approval["id"]:
                if text == "Allow":
                    self.add("system", "step", "main", do="push", ok=True, detail="")
                self.approval = None
                return
            if kind == "answer":
                self.question = None
            self.data["phase"] = "running"
            self.add("manager", "message", "This is only an example. A real manager would answer here.",
                     who=self.data["manager"]["label"])
        elif text == "fresh":
            self.data["context"] = None
            self.add("system", "notice", "Context refreshed. The manager goes on from its handover note.")
        elif text == "handover":
            row, _ = successor(ws, avoid=[self.data["manager"]["pool"]], rows=self.rows, limits=self.limits)
            if not row:
                self.data.update(phase="waiting")
                return
            self.data.update(phase="running", manager=row)
            self.add("system", "notice", self.data["manager"]["label"] + " is managing the project now.")
        else:
            self.data["phase"] = {"back": "watching", "stop": "stopped", "resume": "running"}.get(text, self.data["phase"])


def demo_data(screen, now):
    found = {}
    for provider, name, five, week, minutes, days in (
            ("claude", "studio", 42, 24, 131, 3), ("claude", "lab", 8, 8, 219, 4),
            ("codex", "desk-1", 64, 48, 71, 5), ("codex", "desk-2", 35, 40, 124, .75),
            ("codex", "desk-3", 20, 22, 219, 4), ("codex", "desk-4", 97, 61, 17, 3),
            ("codex", "desk-5", 6, 14, 229, 6), ("codex", "solo", 78, 55, 40, 5),
            ("gemini", "main", 12, 27, 241, 3)):
        key = provider + ":" + name
        windows = {}
        for window, pct, reset in (("five_hour", five, timedelta(minutes=minutes)),
                                   ("weekly", week, timedelta(days=days))):
            windows[window] = {"pct": pct, "held": 6 if name == "studio" else 0, "reset": now + reset, "age": 60}
        found[provider, key] = {"provider": provider, "key": key, "name": name, "windows": windows,
                                "used": name in ("studio", "solo", "main"), "flag": "", "seat": provider == "codex",
                                "rank": name == "solo", "models": {"fable": {
                                    "pct": 35, "reset": now + timedelta(days=3)}} if name == "studio" else {}}
    jobs = []
    for kind, uid, model, account, minutes, words in (
            ("running", "search-index", "Opus 5.6", "claude:studio", 11, []),
            ("running", "checkout", "Astra 6.3", "codex:solo", 31, []),
            ("running", "translations", "DeepSeek V4.1", "other:DeepSeek-1", 4, []),
            ("reserved", "search-filter", "Opus 5.6", "claude:lab", 2, ["not started"]),
            ("check", "avatar", "Neon 4", "gemini:main", 8, ["no result"]),
            ("review", "payments", "Astra 6.3", "codex:desk-1", 18, ["no result", "proven", "review due"]),
            ("waiting", "db-migration", "", "", 0, ["PARKED"]),
            ("done", "notifications", "Sol 6.2", "codex:desk-1", 12, ["rejected"]),
            ("done", "login", "Opus 5.6", "claude:studio", 9, ["accepted", "proven"]),
            ("done", "reports", "Astra 6.3", "codex:solo", 7, ["accepted", "proven"]),
            ("done", "help-texts", "Opus 5.6", "other:Night shift", 5, ["accepted", "proven"])):
        provider, _, name = account.partition(":")
        jobs.append({"kind": kind, "id": uid, "model": model, "account": account, "provider": provider,
                     "connection": name if provider == "other" else "",
                     "words": words, "start": now - timedelta(minutes=minutes) if minutes else None,
                     "end": now if kind in ("check", "review", "done") else None, "expected": 360, "target": ""})
    screen.data = {"groups": dashboard.group_accounts(found, now), "jobs": jobs, "projects": {},
                   "managers": [("Sample shop", "day", False, True)], "unread": [],
                   "queue": [{"id": "invoice-pdf", "after": []}, {"id": "emails", "after": ["checkout"]}],
                   "budgets": [{"label": "Claude-1", "spent": 27, "limit": 50, "unit": "USD", "pct": 54, "period": "total"},
                               {"label": "DeepSeek-1", "spent": 1640000, "limit": 2000000, "unit": "tokens", "pct": 82,
                                "period": f"{now:%Y-%m}"},
                               {"label": "Night shift", "spent": 4310.5, "limit": 12500, "unit": "USD", "pct": 34.484,
                                "period": "total"}]}
    entries = []
    for back in range(30):
        day = (now.date() - timedelta(days=back)).isoformat()
        for i, (provider, model) in enumerate(zip(spend.PROVIDERS, ("Opus 5.6", "Astra 6.3", "Neon 4"))):
            usd = ((back + 4) * (back + 13 + i * 7) % 47) * (2, .8, .5)[i]
            entries.append([day, provider, "", model, usd, 0])
    screen.report = {"today": now.date().isoformat(), "days": 30, "entries": entries, "unpriced": {}, "unread": 0}


def spending(screen, demo):
    report = screen.report
    if report is None:
        return None
    periods = {}
    for days in (1, 7, spend.DAYS):
        entries = spend.since(report, days)
        rows, cards = screen.model_rows(spend.totals(entries, 3))
        models = []
        for key, (provider, model, usd) in rows:
            card = cards.get(key)
            if demo and days > 1:  # Today shows how the list looks before any job is finished.
                card = {"passed": 17, "total": 20, "usd": 1.32, "seconds": 720}
            models.append([provider, dashboard.pretty_model(model), usd, card])
        periods[days] = {"total": sum(entry[4] for entry in entries), "providers": spend.totals(entries, 1),
                         "models": models}
    return {"periods": periods, "daily": spend.by_day(report), "unpriced": sorted(report["unpriced"]),
            "unread": report["unread"]}


def localized(screen, lang, words):
    view = copy(screen)
    view.lang, view.words = lang, words
    return view


def advice(screen, now, lang, words, old):
    view = localized(screen, lang, dict(words, old=old, fine="", careful="", none=""))

    view.ending = lambda group, now: []  # The page puts each warning beside its account.

    def headline(rows):
        return "".join(cell[0] for cell in rows[0]).strip() if rows else ""

    return {"general": headline(view.advice(now)),
            **{p: headline(view.provider_advice(group, now)) for p, group in view.data["groups"].items()}}


def demo_facts(job):
    if not job["model"]:
        return {"goal": "", "choice": None, "review": None, "next": "", "notes": ["The old and the new table differ. Keep both?"]}
    chosen = {"score": 88, "headroom": 61, "reason_codes": ["expires_soon"]}
    others = [{"model": "Neon 4", "effort": "high", "pool": "gemini", "reason_codes": ["deprioritized"]}]
    review = {"state": "required", "by": "", "scope": None, "quality": None, "note": ""}
    if job["id"] == "login":
        review = {"state": "passed", "by": "Astra 6.3:high", "scope": "pass", "quality": "pass", "note": "Both edge cases are tested."}
    return {"goal": f"Example goal of {job['id']}", "choice": {"chosen": chosen, "others": others},
            "review": review if job["id"] in ("payments", "login") else None,
            "notes": ["One check also passed before the work."] if job["id"] == "avatar" else [],
            "next": f"python3 unit.py show {job['id']}"}


def unit_details(screen, job, now, demo, seen):
    data = {key: job[key] for key in ("id", "kind", "account", "connection", "provider", "target", "expected", "words")}
    data["model"] = dashboard.pretty_model(job["model"]) if job["model"] else ""
    data["elapsed"] = (job["end"] - job["start"]).total_seconds() if job["start"] and job["end"] else None
    data["since"] = utc(job["start"]) if job["start"] and not job["end"] else None  # The page counts the seconds itself.
    files, proof, cost, names = [], {}, None, {}
    if demo:
        facts = demo_facts(job)
        if job["model"]:
            files = [("src/" + job["id"] + ".py", "48", "12"), ("tests/test_view.py", "", "")]
            cost = {"usd": 1.42, "tokens": 84230, "shared": False}
            if job["end"]:
                failed = "rejected" in job["words"]
                proof = {"checks": [{"argv": ["python3", "-m", "unittest"], "duration": 3,
                                     "exit_code": int(failed), "timed_out": False}],
                         "verdict": "failed" if failed else "proven"}
    else:
        cost = screen.costs.get(job["ws"], {}).get(job["id"])
        item, names = job["item"], screen.data["projects"][job["ws"]]["names"]
        key = job["kind"], job["id"], item and item["time"]
        age = {"running": 0, "done": RECHECK}.get(job["kind"], REST)
        if key not in seen or time.monotonic() - seen[key][0] >= age:
            if item and re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", item.get("base", "")):
                files, saved = dashboard.job_details(job, git_env={"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""})
                proof = saved or {}
            seen[key] = time.monotonic(), dashboard.job_facts(job, screen.data["projects"][job["ws"]]), files, proof
        _, facts, files, proof = seen[key]
    checks = [{"command": shlex.join(c["argv"]), "seconds": c["duration"],
               "ok": c["exit_code"] == 0 and not c["timed_out"]} for c in proof.get("checks", [])]
    flags = [[f["kind"], f["file"], f["line"], "reason" in f] for f in proof.get("flags", [])]
    lists = {"files": files, "checks": checks, "flags": flags, "notes": facts["notes"]}
    return dict(data, **{name: rows[:dashboard.LONG] for name, rows in lists.items()},
                count={name: len(rows) for name, rows in lists.items()},
                verdict=proof.get("verdict", "").replace("-", " "), cost=cost, goal=facts["goal"], review=facts["review"],
                next=facts["next"],
                choice={lang: dashboard.choice_lines(facts["choice"], lang, names) for lang in ("en", "tr")})


def page_words(lang, words):
    labels = {f"todo state {key}": dashboard.panel.todo_word(key, lang) for key in (*todo.OPEN, "done", "parked", "asked")}
    labels.update({f"todo by {key}": dashboard.panel.todo_word(key, lang) for key in ("user", "manager")})
    labels["todo empty"] = dashboard.panel.todo_word("No items.", lang)
    labels["todo unreadable"] = dashboard.panel.todo_word("The to-do list cannot be read.", lang)
    labels["todo failed"] = dashboard.panel.todo_word("The backlog could not be updated.", lang)
    labels.update(jobs="Jobs" if lang == "en" else "İşler", quota="Quota left" if lang == "en" else "Kalan kota")
    return {k: v for k, v in words.items() if k not in ("per day", "per rest", "per group")} | labels


def model_name(model):
    """gemini-4-neon-high -> Neon 4 (high). The page never shows the bare ID of a model."""
    base, _, effort = model.rpartition("-")
    if effort not in ("low", "medium", "high", "xhigh", "max"):
        base, effort = model, ""
    name = dashboard.pretty_model(base)
    if name == base:
        name = base.replace("-", " ").capitalize()
    return f"{name} ({effort})" if effort else name


def moment(value):
    return utc(value) if isinstance(value, datetime) else value


def open_question(found, key="question"):
    """The question or approval of a relay snapshot, unless an answer to it is already in the chat."""
    question = found[key]
    answered = question and any(row["kind"] == "answer" and row.get("to") == question["id"] for row in found["chat"])
    return None if answered else question


class Reader:
    def __init__(self, workspace, demo):
        self.demo = demo
        self.workspace = workspace
        self.screen = dashboard.Dashboard([] if demo else [workspace], settings={"notify": False, "seen": {}} if demo else None)
        self.screen.settings["notify"] = False
        self.away = {}
        self.seen = {}
        self.words = {"en": page_words("en", dashboard.EN), "tr": page_words("tr", dashboard.TR)}
        self.relay = DemoRelay() if demo and order_snapshot else relay_state
        self.relay_lock = threading.Lock()
        self.read_lock = threading.Lock()
        self.users, self.last_used = 0, time.monotonic()
        self.last, self.due, self.pause, self.took = None, 0.0, LIVE, 0.0
        self.branch_read = float("-inf"), ""
        self.starter, self.started, self.starts = None, 0.0, 0
        self.new, self.quota_read = not demo, False
        self.pressed = float("-inf")
        if demo:
            self.samples = {
                "The checkout page is being built now.": "Ödeme sayfası şu an yapılıyor.",
                "Build the checkout page with the needed fields only.": "Ödeme sayfasına yalnızca gerekli alanları koy.",
                "Done. 28 tests passed.": "Bitti. 28 test geçti.",
                "Add the checkout page": "Ödeme sayfasını ekle",
                "The old and the new table differ. Keep both?": "Eski tabloyla yeni tablo farklı. İkisi de kalsın mı?",
                "Both edge cases are tested.": "İki sınır durumu da test edildi.",
                "One check also passed before the work.": "Bir kontrol işe başlamadan önce de geçiyordu.",
            }
            self.todo_lock = threading.Lock()
            examples = (("Check the sample invoice", "Örnek faturayı kontrol et", "ready"),
                        ("Write a welcome note", "Karşılama metnini yaz", "ready"),
                        ("List the shop hours", "Çalışma saatlerini yaz", "done"))
            self.tasks = [dict(number=n, text=text, tr=tr, state=state, date="2026-12-20", by="user", when=None, asked=False)
                          for n, (text, tr, state) in enumerate(examples, 1)]

    def read(self, looking=True):
        """The newest state for the page. Reading never takes more than about a tenth of the time."""
        with self.read_lock:
            start = time.monotonic()
            if start >= self.due:
                now = datetime.now().astimezone()
                if not self.demo:
                    self.screen.poll(now, looking)
                self.last = self.snapshot(now)
                took, before = time.monotonic() - start, self.took
                self.took = took
                self.pause = min(REST, max(LIVE, 10 * min(took, before)))  # One slow reading alone does not count.
                self.due = start + self.pause * .9
            return self.last

    def todo_snapshot(self):
        if self.demo:
            with self.todo_lock:
                tasks = dict(todo.list_rows([dict(row) for row in self.tasks]), unreadable=False)
            manager, clients = "busy", []
        else:
            tasks = self.screen.data["todo"][self.workspace]
            manager = "busy" if tasks["active"] else "idle" if tasks["last"] else "none"
            clients = todo.installed_clients(tasks["last"]) if tasks["open"] and manager != "busy" else []
        return {**{key: tasks[key] for key in ("open", "closed", "unreadable")},
                "manager": manager, "clients": clients, "limit": todo.PREVIEW}

    def demo_action(self, action, number, text):
        with self.todo_lock:
            if action == "add":
                text = todo._value(text)
                for row in self.tasks:
                    if row["state"] in todo.OPEN and row["text"] == text:
                        return "Item {0} is already open.", row["number"]
                number = len(self.tasks) + 1
                self.tasks.append(dict(number=number, text=text, state="ready",
                                       date=datetime.now().date().isoformat(), by="user", when=None, asked=False))
                return "Added item {0}.", number
            row = next((row for row in self.tasks if row["number"] == number), None)
            if row is None:
                raise todo.TodoError("Item {0} was not found.", number)
            if row["state"] not in todo.OPEN:
                raise todo.TodoError("Item {0} is closed.", number)
            if action in ("start", "open"):
                row.update(state="in_progress", asked=True)
                return WAITING,
            row.update(state="done" if action == "done" else "parked", asked=False, closed=datetime.now().isoformat())
            return "Updated item {0}.", number

    def todo_action(self, action, number=None, text=None, client=None):
        if self.demo:
            return self.demo_action(action, number, text)
        if action == "open":
            action = "start"
            if manager_lock.get_status(self.workspace)["active"]:
                client = None
        return todo.panel_action(self.workspace, action, text if action == "add" else number, client)

    def reading(self):
        """Whether the quota is being read because the user asked for it."""
        return time.monotonic() - self.pressed < 2 if self.demo else "asked" in self.screen.processes

    def read_quota(self):
        """Ask for the quota of every account now. This does not count as model use."""
        with self.read_lock:
            if self.reading():
                return "The quota is being read."
            if time.monotonic() - self.pressed < PRESSED:
                return "The quota was read just now."
            self.pressed = time.monotonic()
            if not self.demo:
                self.screen.start("asked", "dashboard.py", "--refresh", "--unlisted")
            return "The quota is being read."

    def guide(self):
        """What a new user has done already. The page shows the next step from this.

        A person is new once per computer. An update or another project does not start the steps again."""
        if self.demo:
            return None
        folder, phone = self.workspace / ".orchestration", False
        self.quota_read |= "quota" not in self.screen.processes  # Later readings of the quota change nothing here.
        records = [folder / name for name in ("units.jsonl", "orchestration-checkpoint.md", "orchestration-ledger.md")]
        with suppress(OSError, ValueError, AttributeError):  # An older Python has no relay.
            records.append(relay_state.folder(self.workspace) / "chat.jsonl")
        job = any(path.is_file() and path.stat().st_size for path in records)
        if self.new:
            saved = dashboard.load_settings()
            known = saved.get("guide")
            state = "done" if job or known == "done" or (known is None and saved["seen"]) else "new"
            if state == "done" != known and "new" in (known, self.screen.settings.get("guide")):
                dashboard.save_settings(dict(saved, guide=state))  # The first job. Otherwise closing the panel saves it.
            self.screen.settings["guide"] = state
            self.new = state == "new"
        with suppress(*dashboard.BROKEN):
            import phone_link

            phone = bool(phone_link.devices())
        empty = False
        with suppress(OSError):  # Quebee and the clients only add hidden folders and instruction files.
            empty = not any(path.name[0] != "." and path.stem.upper() not in EMPTY for path in self.workspace.iterdir())
        return {"new": self.new, "empty": empty, "reading": not self.quota_read, "profile": (folder / "project-profile.md").is_file(),
                "job": job, "phone": phone}

    def relay_word(self, text):
        return RELAY_WORDS.get(text) or self.relay.WORDS.get(text) or PUBLISH_WORDS.get(text, text)

    def branch(self):
        """The branch that a permission to upload would be for."""
        if self.demo:
            return "main"
        with suppress(OSError, subprocess.SubprocessError):
            return subprocess.run(["git", "-C", str(self.workspace), "symbolic-ref", "--short", "-q", "HEAD"], timeout=5,
                                  stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                                  errors="replace").stdout.strip()
        return ""

    def start_relay(self):
        """Start the watcher on its own. A second start is harmless."""
        from auto_update import DETACHED

        self.starts += 1
        self.started = time.monotonic()
        command = "on" if self.relay.settings(self.workspace)["handover"] else "chat"
        self.starter = subprocess.Popen([sys.executable, "-I", "-B", str(RELAY), command], cwd=self.workspace,
                                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        **DETACHED)

    def relay_health(self, beat, limit=BEAT):
        """Start a missing watcher, at most three times. Return "" (all is well), "starting" or "failed"."""
        with self.relay_lock:
            alive = beat and time.time() - manager_lock.parse_iso_utc(beat, "beat").timestamp() < limit
            if alive or not self.relay.settings(self.workspace)["enabled"]:  # Read now: it may just have been turned off.
                self.starts = 0
                return ""
            if self.starts < 3 and (not self.starter or time.monotonic() - self.started > 60):
                self.start_relay()
            return "starting" if self.starts < 3 and self.starter.poll() in (None, 0) else "failed"

    def relay_snapshot(self):
        if self.relay is None:
            return None
        at = time.time()  # The page keeps the newer one of two answers.
        try:
            if time.monotonic() - self.branch_read[0] >= REST:
                self.branch_read = time.monotonic(), self.branch()
            found, state = self.relay.snapshot(self.workspace), self.relay.state(self.workspace)
            question, approval = open_question(found), open_question(found, "approval")
            reason, delivery = found["reason"], found.get("delivery") or {}
            if delivery.get("model") and found["manager"]:  # The user picked these in the app.
                found["manager"] = {**found["manager"], "model": delivery["model"], "effort": delivery["effort"]}
            found["context"] = found["context"] or delivery.get("context")
            unpaid = () if found["credits"] else {model for row in found["candidates"] for model in (*row.get("paid", ()), *row.get("unsure", ()))
                                                  if found["manager"] and row["pool"] == found["manager"]["pool"]}
            return {"at": at, "health": self.relay_health(state["beat"]), "read": state["read"], "branch": self.branch_read[1],
                    "delivery": delivery and dict(delivery, models=[[model, model_name(model)] for model in dict.fromkeys(
                        [*(model for model in self.relay.MODELS.get(found["manager"]["pool"].partition(":")[0], ())
                           if model not in unpaid), delivery["model"]])]
                        if found["manager"] and delivery.get("model") else []) or None,
                    **{key: found[key] for key in ("enabled", "handover", "refresh", "automatic", "compacting", "credits", "mode", "adapt", "phase", "following")}, "until": moment(found["until"]),
                    "reason": dict(zip(("en", "tr"), reason)) if reason else None,
                    "until_full": moment(found["until_full"]),
                    "context": dict(used=found["context"][0], window=found["context"][1],
                                    limit=context_limits(found["context"][1])[1]) if found["context"] else None,
                    **{key: {"pool": found[key]["pool"], "label": found[key]["label"], "model": model_name(found[key]["model"]),
                             "effort": found[key]["effort"]}
                       if found[key] else None for key in ("manager", "first")},
                    "candidates": [dict({key: row[key] for key in RELAY_ROW}, api=row.get("api", False),
                                        paid=[model_name(model) for model in row.get("paid", ())],
                                        unsure=[model_name(model) for model in row.get("unsure", ())],
                                        charges=row.get("charges", False),
                                        windows=[dict(w, reset=moment(w["reset"])) for w in row.get("windows", ())],
                                        unlimited=row.get("unlimited", False),
                                        reset=moment(row["reset"]), models=[[model, model_name(model)] for model in
                                                                            dict.fromkeys([*row["models"], row["model"]])])
                                   for row in found["candidates"]],
                    "question": self.message(question) if question else None,
                    "approval": self.message(approval) if approval else None,
                    "chat": self.messages(found["chat"])}
        except (*dashboard.BROKEN, subprocess.SubprocessError) as exc:
            text, *values = exc.args if isinstance(exc, self.relay.RelayError) else ("The settings cannot be read.",)
            return {"at": at, "error": {"en": text.format(*values), "tr": self.relay_word(text).format(*values)}}

    def messages(self, rows):
        messages = [self.message(row) for row in rows]
        sources = {row["id"]: row for row in rows}
        missing = {quote["id"] for row in rows if "quote" in row for quote in quotes(row)} - sources.keys()
        if missing:
            sources.update(self.relay.originals(self.workspace, missing))
        for row, message in zip(rows, messages):
            if "quote" in row:
                cited = [{key: quote[key] for key in ("id", "text", "reply") if key in quote} for quote in quotes(row)]
                about = [{key: sources[quote["id"]][key] for key in ("from", "at")} if quote["id"] in sources else {}
                         for quote in cited]
                if len(cited) > 1:
                    message["quote"] = [dict(quote, **source) for quote, source in zip(cited, about)]
                else:  # A page that was open during an update knows only this form.
                    message["quote"] = cited[0]
                    if about[0]:
                        message["source"] = about[0]
        return messages

    def message(self, row):
        fields = {key: row[key] for key in ("id", "at", "from", "who", "kind", "text", "options", "to", "place", "edit", "after",
                                        "do", "ok", "detail", "lines", "approve") if key in row}
        if row["from"] != "user" or row["kind"] == "answer" or self.demo and row.get("tr"):
            fields["tr"] = {text: self.relay_word(text) for text in (row["text"], *(row.get("options") or ()))}
            if row.get("tr"):
                fields["tr"][row["text"]] = row["tr"]
        return fields

    def relay_action(self, action, **fields):
        """Do what the user chose. Return an English sentence and its values."""
        relay, ws = self.relay, self.workspace
        with self.relay_lock:
            if action in ("on", "chat", "off"):
                if self.starter:  # Else its late start could undo this.
                    with suppress(subprocess.TimeoutExpired):
                        self.starter.wait(4)
                before = relay.settings(ws)["enabled"]
                relay.set_enabled(ws, action != "off", handover=action != "chat")
                if action == "off":
                    return "Turned off.",
                self.starts = 0
                if not self.demo:
                    self.start_relay()
                return ("Turned on. Another AI goes on when your quota ends." if action == "on" else
                        "Turned off. No other AI takes over now." if before else "Turned on. You can write to your chat here."),
            if action == "mode":
                branch = self.branch() if fields["mode"] == "full" else None
                if branch and branch != fields["branch"]:
                    raise relay.RelayError("The branch has changed. Look again.")
                relay.set_mode(ws, fields["mode"], branch=branch or None)
                return "Saved.",
            if action in ("credits", "adapt", "refresh", "tune", "move", "automatic", "limit", "use", "model", "effort", "fast", "manage", "compact"):
                change = {"move": relay.move, "automatic": relay.set_automatic, "limit": relay.set_limit, "use": relay.switch,
                          "model": relay.choose_model, "effort": relay.choose_effort, "fast": relay.set_fast, "tune": relay.tune, "manage": relay.manage,
                          "adapt": relay.set_adapt, "credits": relay.set_credits, "refresh": relay.set_refresh, "compact": relay.compact}[action]
                change(ws, *fields.values())
                return "Saved.",
            return self.relay_message(action, **fields),

    def relay_message(self, action, text, to=None, now=False, quote=None, request=None, edit=None):
        relay, ws, text = self.relay, self.workspace, text.strip()
        if not relay.settings(ws)["enabled"]:
            raise relay.RelayError("Turn this on under Managers first.")
        if not text:
            raise relay.RelayError("Write a message first.")
        if action != "say":
            found = relay.snapshot(ws)
        if action == "control":
            last = found["chat"][-1] if found["chat"] else {}
            if (last.get("kind"), last.get("text")) == ("control", text) and last["id"] > relay.state(ws)["read"]:
                raise relay.RelayError("You asked for this a moment ago.")
            relay.post(ws, "user", "control", text, place="panel")
            return "Asked. This takes a moment."
        fields = {key: value for key, value in (("quote", quote), ("edit", edit)) if value is not None}
        if action == "answer":
            if to not in [row["id"] for row in (open_question(found), open_question(found, "approval")) if row]:
                raise relay.RelayError("This question is already answered.")
            if request is not None:
                if quote or not open_question(found, "approval") or found["approval"]["id"] != to:
                    raise relay.RelayError("Check the message and try again.")
                relay.panel_permission(ws, to, text, request)
            else:
                relay.post(ws, "user", "answer", text, to=to, place="panel", **fields)
            return "Answer sent."
        if now:
            fields["now"] = True
        phase = relay.state(ws)["phase"]
        row = relay.post(ws, "user", "message", text, place="panel", **fields)
        if row and row["place"] == "waiting":
            return WAITING
        if phase == "stopped":
            return "Sent. The manager goes on."
        if phase != "running":
            return "Sent."
        return "Sent. The manager stops and reads it first." if now else "Sent. The manager reads it after the current step."

    def hints(self):
        return {lang: localized(self.screen, lang, words).hint()
                for lang, words in (("en", dashboard.EN), ("tr", dashboard.TR))}

    def reasons(self):
        views = [localized(self.screen, lang, words) for lang, words in (("en", dashboard.EN), ("tr", dashboard.TR))]
        return {view.lang: {provider: view.reasons(provider) for provider in self.screen.data["groups"]} for view in views}

    def snapshot(self, now):
        screen = self.screen
        if self.demo:
            demo_data(screen, now)
        else:
            screen.update(now)
            if screen.broken:
                return None
            if screen.away and not self.away:
                self.away = {"en": screen.away, "tr": localized(screen, "tr", dashboard.TR).while_away(now)}
            if screen.report is not None:
                screen.price(now)
        groups = {}
        for provider, group in screen.data["groups"].items():
            groups[provider] = []
            for account in group:
                row = {k: account.get(k) for k in ("key", "name", "color", "used", "next", "full", "flag", "known")}
                row["windows"] = {}
                for key, w in account["windows"].items():
                    row["windows"][key] = {"pct": w["pct"], "held": w["held"], "age": w["age"],
                                           "reset": (w["reset"] - now).total_seconds() if w["reset"] else None}
                row["models"] = [{"name": name.capitalize(), "pct": w["pct"],
                                  "reset": (w["reset"] - now).total_seconds() if w["reset"] else None}
                                 for name, w in account.get("models", {}).items()]
                week = account["windows"]["weekly"]
                row["ending"] = bool(week["pct"] is not None and week["pct"] + week["held"] <= 80
                                     and week["reset"] and dashboard.ends_soon(week["reset"].isoformat(), now))
                groups[provider].append(row)
        api = None
        if not self.demo:
            with suppress(*dashboard.BROKEN):
                api = api_accounts.snapshot(self.workspace)
        return {"demo": self.demo, "samples": self.samples if self.demo else None, "api": api,
                "project": "Sample shop" if self.demo else screen.workspaces[0].name,
                "time": now.isoformat(), "groups": groups, "reading": self.reading(), "hints": self.hints(), "reasons": self.reasons(), "managers": screen.data["managers"],
                "old": dashboard.OLD, "full": dashboard.FULL,
                "advice": {"en": advice(screen, now, "en", dashboard.EN, "No recent quota readings."),
                           "tr": advice(screen, now, "tr", dashboard.TR, "Güncel kota ölçümü yok.")},
                "words": self.words,
                "jobs": [unit_details(screen, job, now, self.demo, self.seen) for job in screen.data["jobs"]],
                "budgets": [{"name": row["label"], **{key: row[key] for key in ("spent", "limit", "unit", "pct", "period")}}
                            for row in screen.data["budgets"]],
                "queue": screen.data["queue"], "unread": screen.data["unread"],
                "guide": self.guide(), "away": self.away, "spend": spending(screen, self.demo), "todo": self.todo_snapshot(),
                "relay": self.relay_snapshot()}


RELAY_ROW = ("pool", "label", "client", "model", "effort", "efforts", "recommended", "fast", "status", "pct", "on", "limit", "target")
TODO_FIELDS = {"add": {"text"}, "done": {"number"}, "drop": {"number"}, "start": {"number"},
               "open": {"number", "client"}}
CONTROLS = ("handover", "pause", "resume", "stop", "back", "stay", "fresh")
RELAY_FIELDS = {"on": {}, "chat": {}, "off": {}, "mode": {"mode": str, "branch": str}, "move": {"pool": str, "step": int},
                "automatic": {"on": bool}, "credits": {"on": bool}, "limit": {"pool": str, "limit": int, "target": str},
                "use": {"pool": str, "on": bool}, "model": {"pool": str, "model": str},
                "effort": {"pool": str, "effort": str}, "fast": {"pool": str, "on": bool}, "adapt": {"on": bool},
                "tune": {"name": str, "value": str}, "refresh": {"on": bool}, "manage": {"pool": str}, "compact": {},
                "say": {"text": str, "now": bool}, "answer": {"to": int, "text": str}, "control": {"text": str}}


def parts(state):
    """A short mark for each part of the state, so that only changed parts are sent."""
    marks = {}
    for key, value in state.items():
        if key == "relay" and value:
            value = dict(value, at=None)
        marks[key] = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:8]
    return marks


def check_todo(action, fields):
    if fields.keys() != TODO_FIELDS[action]:
        raise ValueError
    if "number" in fields and (type(fields["number"]) is not int or not 0 < fields["number"] < 2**31):
        raise ValueError
    if "client" in fields and fields["client"] not in todo.CLIENTS:
        raise ValueError
    if "text" in fields and not isinstance(fields["text"], str):
        raise ValueError
    return fields


def check_relay(action, fields):
    """Return the fields in the order of RELAY_FIELDS."""
    kinds = RELAY_FIELDS[action]
    if action == "answer" and "request" in fields:
        kinds = dict(kinds, request=str)
    if action == "say" and "edit" in fields:
        kinds = dict(kinds, edit=int)
    if action in ("say", "answer") and "quote" in fields:
        if not check_quote:
            raise ValueError
        check_quote(fields["quote"])
        kinds = dict(kinds, quote=type(fields["quote"]))
    if fields.keys() != kinds.keys() or any(type(fields[key]) is not kind for key, kind in kinds.items()):
        raise ValueError
    if (fields.get("mode", "ask") not in ("ask", "auto", "full") or fields.get("step", 1) not in (-2, -1, 1, 2)
            or action == "control" and fields["text"] not in CONTROLS):
        raise ValueError
    return {key: fields[key] for key in kinds}


def json_object(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    return fields


class Handler(BaseHTTPRequestHandler):
    extra_policy = "; img-src 'self'"

    def log_message(self, *args):
        pass  # Keep the token out of request logs.

    def send_error(self, code, message=None, explain=None):
        self.reply(405 if code == 501 else code)

    def send_state(self, state, marks):
        """Only the parts that this page does not have yet."""
        have = dict(part.partition("=")[::2] for part in self.headers.get("X-Quebee-Have", "").split(","))
        state = {key: value for key, value in state.items() if marks[key] != have.get(key)}
        self.reply(200, json.dumps(dict(state, marks=marks), allow_nan=False, separators=(",", ":")).encode(), "application/json")

    def wait_chat(self, reader):
        """Wait for a new message independently of the cached dashboard."""
        after = self.headers["X-Quebee-Chat"]
        if not reader or reader.demo or not reader.relay or not re.fullmatch(r"[1-9][0-9]{0,15}", after):
            return self.reply(400)
        try:
            relay, ws = reader.relay, reader.workspace
            path = relay._path(ws, "chat.jsonl")
            before = relay.stamp(path)
            at, rows = time.time(), relay.chat(ws)
            if not rows or rows[-1]["id"] <= int(after):
                if not relay.wait_for_change(path, before, interval=0.01):
                    return self.reply(200, b"{}", "application/json")
                at, rows = time.time(), relay.chat(ws)
            # A plain answer needs no branch lookup or account discovery. Questions still need the full state.
            if (self.headers.get("X-Quebee-Chat-Only") == "1" and rows and rows[-1]["id"] == int(after) + 1
                    and rows[-1]["from"] == "manager" and rows[-1]["kind"] == "message"):
                body = dict(at=at, chat=reader.messages(rows))
                return self.reply(200, json.dumps(body, allow_nan=False).encode(), "application/json")
            self.reply(200, json.dumps({"relay": reader.relay_snapshot()}, allow_nan=False).encode(), "application/json")
        except dashboard.BROKEN:
            self.reply(503)

    def send_history(self, reader, before):
        if reader is None or reader.relay is None:
            return self.reply(404)
        try:
            rows = reader.relay.earlier(reader.workspace, int(before))
            page = dict(chat=reader.messages(rows[-200:]), more=len(rows) > 200)
            self.reply(200, json.dumps(page, allow_nan=False, separators=(",", ":")).encode(), "application/json")
        except dashboard.BROKEN:
            self.reply(503)

    def reply(self, code, body=b"", content_type="text/plain", nonce=""):
        self.send_response(code)
        if content_type == "application/json" and len(body) > 1400 and "gzip" in str(self.headers.get_all("Accept-Encoding")):
            body = gzip.compress(body, 5)
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Type", content_type if content_type == "image/png" else content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        policy = "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; connect-src 'self'"
        if nonce:
            policy += f"; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'"
        self.send_header("Content-Security-Policy", policy + self.extra_policy)
        if code == 405:
            self.send_header("Allow", "GET")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        server = self.server
        if not self.local_host():
            return self.reply(403)
        server.used = time.monotonic()
        path = self.requestline.split()[1]  # BaseHTTPRequestHandler collapses leading slashes.
        if path.startswith(server.path):
            if server.used - server.looked > REST - 1:
                server.changed.set()  # Someone looks again.
            server.looked = server.used
        if path == "/logo.svg":
            self.reply(200, server.logo, "image/svg+xml")
        elif path in (server.path, "/panel/"):
            nonce = secrets.token_urlsafe(24)
            self.reply(200, server.page.replace(b"NONCE", nonce.encode()), "text/html", nonce)
        elif path == server.path + "data":
            if "X-Quebee-Chat" in self.headers:
                return self.wait_chat(server.reader)
            if server.state is None:
                return self.reply(503, content_type="application/json")
            self.send_state(*server.state)
        elif match := re.fullmatch(re.escape(server.path) + HISTORY, path):
            self.send_history(server.reader, match[1])
        elif match := self.other("(|data|" + HISTORY + ")", path):
            if match[2]:
                self.project(server.projects(), *match.groups())
            else:
                nonce = secrets.token_urlsafe(24)
                self.reply(200, server.page.replace(b"NONCE", nonce.encode()), "text/html", nonce)
        else:
            self.reply(404)

    def other(self, routes, path):
        """Match an address of a project that this panel was not opened for."""
        server = self.server
        return not path.startswith(server.path) and re.fullmatch(re.escape(server.root) + "p/([0-9a-f]{16})/" + routes, path)

    def local_host(self):
        hosts = self.headers.get_all("Host")
        return hosts == [f"127.0.0.1:{self.server.server_port}"] or hosts == [f"localhost:{self.server.server_port}"]

    def answer(self, code, en, tr=None, *values, **data):
        turkish = self.headers.get("Accept-Language", "").lower().startswith("tr")
        message = (tr or todo.WORDS.get(en, en)) if turkish else en
        self.reply(code, json.dumps(dict(data, message=message.format(*values))).encode(), "application/json")

    def do_POST(self):
        server, path = self.server, self.requestline.split()[1]
        reader = server.reader
        relay = path == server.path + "relay" and reader is not None and reader.relay is not None
        phone = path == server.path + "phone" and reader is not None and not reader.demo
        api = path == server.path + "api" and reader is not None and not reader.demo
        other = self.other("(relay|todo|quota|phone|api)", path) if reader and not reader.demo else None
        quota = path == server.path + "quota" and reader is not None
        if not relay and not phone and not api and not quota and not other and (path != server.path + "todo" or reader is None):
            return self.answer(405, "This request is not allowed.", "Bu isteğe izin verilmiyor.")
        if not self.local_host() or self.headers.get_all("Origin") != ["http://" + self.headers["Host"]]:
            return self.answer(403, "This page cannot make that change.", "Bu sayfa o değişikliği yapamaz.")
        choices = server.projects() if other else {}
        if api or other and other[2] == "api" and other[1] in choices:
            return self.api_action(choices[other[1]] if other else reader.workspace)
        if other and (other[2] != "phone" or other[1] not in choices):
            return self.project(choices, *other.groups())
        if phone or other:
            from phone_server import manage

            fields = self.read_json(2)
            if fields is not None:
                result = manage(choices[other[1]] if other else reader.workspace, fields)
                self.reply(200 if result is not None else 400, json.dumps(result).encode(), "application/json")
            return
        self.quota_action(reader) if quota else self.panel_action(reader, relay)

    def quota_action(self, reader):
        fields = self.read_json(1)
        if fields is None:
            return
        if fields:
            return self.answer(400, "The request could not be read.", "İstek okunamadı.")
        self.server.used = time.monotonic()
        word = reader.read_quota()
        reader.due = 0.0
        self.server.changed.set()
        self.answer(200, word, QUOTA_WORDS[word])

    def api_action(self, workspace):
        fields = self.read_json(16)
        if fields is None:
            return
        self.server.used = time.monotonic()
        try:
            result = api_accounts.action(workspace, fields, self.server.api_drafts)
            if fields["action"] == "remove" and relay_state:
                relay_state.remove_api(workspace, fields["pool"])
        except api_accounts.Problem as error:  # Only Quebee's own words.
            return self.answer(400, *error.texts)
        except Exception:
            # Provider, key store and client diagnostics must never reach the page or a traceback.
            if fields.get("action") == "try":
                return self.answer(400, "Could not add the account. Check the client, key, models, limit and key storage. Trials may have cost money.",
                                   "Hesap eklenemedi. Uygulamayı, anahtarı, modelleri, sınırı ve anahtar deposunu kontrol et. Denemeler ücretli olabilir.")
            return self.answer(400, "Check the details and key storage. Start again after 10 minutes.",
                               "Bilgileri ve anahtar deposunu kontrol et. 10 dakika geçtiyse baştan başla.")
        self.server.changed.set()
        self.reply(200, json.dumps(result, allow_nan=False).encode(), "application/json")

    def read_json(self, most):
        if self.headers.get_all("Content-Type") != ["application/json"]:
            return self.answer(415, "Send the request as JSON.", "İsteği JSON olarak gönder.")
        lengths = self.headers.get_all("Content-Length", [])
        if (self.headers.get_all("Transfer-Encoding") or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,6}", lengths[0])
                or not 0 < int(lengths[0]) <= most * 1024):
            return self.answer(400, "Send a request of up to {0} KB.", "En çok {0} KB boyutunda bir istek gönder.", most)
        self.connection.settimeout(3)
        try:
            raw = self.rfile.read(int(lengths[0]))
            if len(raw) != int(lengths[0]):
                raise ValueError
            fields = json.loads(raw.decode("utf-8"), object_pairs_hook=json_object)
            if not isinstance(fields, dict):
                raise ValueError
            return fields
        except (OSError, ValueError, TypeError, RecursionError):
            self.answer(400, "The request could not be read.", "İstek okunamadı.")

    def project(self, choices, key, route, before=None):
        """Answer for one of several projects."""
        ws = choices.get(key)
        if ws is None:
            return self.reply(404)
        with self.server.lock:
            if ws not in self.server.readers:
                self.server.readers[ws] = Reader(ws, False)
            reader = self.server.readers[ws]
            reader.users += 1
        try:
            if route == "quota":
                return self.quota_action(reader)
            if route in ("relay", "todo"):
                return self.panel_action(reader, route == "relay")
            if before:
                return self.send_history(reader, before)
            if "X-Quebee-Chat" in self.headers:
                return self.wait_chat(reader)
            state = reader.read()
            if not state:
                return self.reply(503, content_type="application/json")
            state = with_projects(state, choices)
            self.send_state(state, parts(state))
        finally:
            with self.server.lock:
                reader.users -= 1
                reader.last_used = time.monotonic()

    def panel_action(self, reader, relay):
        # Ten passages with replies can take 12 bytes per character in escaped JSON, plus the 16 KB message.
        fields = self.read_json(512 if relay else 2)
        if fields is None:
            return
        try:
            action = fields.pop("action")
            fields = (check_relay if relay else check_todo)(action, fields)
        except (ValueError, KeyError, TypeError):
            return self.answer(400, "The request could not be read.", "İstek okunamadı.")
        self.server.used = time.monotonic()
        (self.change_relay if relay else self.change_todo)(reader, action, fields)

    def change_todo(self, reader, action, fields):
        try:
            word, *values = reader.todo_action(action, **fields)
        except todo.TodoError as exc:
            word, *values = exc.args
            return self.answer(400, word, None, *values)
        except dashboard.BROKEN:
            return self.answer(400, "The backlog could not be updated.")
        reader.due = 0.0  # Show it at once, not at the next regular reading.
        self.server.changed.set()
        self.answer(200, word, None, *values)

    def change_relay(self, reader, action, fields):
        code = 200
        try:
            word, *values = reader.relay_action(action, **fields)
        except (*dashboard.BROKEN, StopIteration) as exc:
            code = 400
            word, *values = exc.args if isinstance(exc, reader.relay.RelayError) else ("This did not work. Try again.",)
        if not reader.demo:
            with suppress(*dashboard.BROKEN):  # Notices then come in the language of this page.
                reader.relay.set_lang(reader.workspace, self.headers.get("Accept-Language", "").lower()[:2])
                if code == 200 and action in ("say", "answer", "control", "manage", "compact"):  # Do not let the user wait for a stopped watcher.
                    reader.relay_health(reader.relay.state(reader.workspace)["beat"], SOON)
        reader.due = 0.0
        self.server.changed.set()
        self.answer(code, word, reader.relay_word(word), *values, relay=reader.relay_snapshot())


class Projects(ThreadingHTTPServer):
    """A server that reads several projects, each only while someone looks at it."""

    def __init__(self, *args):
        self.lock = threading.Lock()
        self.readers = {}
        super().__init__(*args)

    def server_bind(self):
        """Without HTTPServer's question for the name of this computer. In some networks the answer takes half a minute."""
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def expire_readers(self):
        cutoff = time.monotonic() - 300
        with self.lock:
            idle = [ws for ws, reader in self.readers.items() if not reader.users and reader.last_used < cutoff]
            retired = [self.readers.pop(ws) for ws in idle]
        for reader in retired:
            reader.screen.stop()

    def stop_readers(self):
        for reader in list(self.readers.values()):
            with reader.read_lock:
                reader.screen.stop()


def with_projects(state, choices):
    from web_push import names

    return dict(state, projects=names(choices))


class Server(Projects):
    def __init__(self, port, reader=None):
        self.api_drafts = {}
        self.logo = Path(__file__).with_name("logo.svg").read_bytes()
        self.page = Path(__file__).with_suffix(".html").read_bytes().replace(b"<!-- app -->", FAVICON)
        self.path = self.root = "/" + secrets.token_urlsafe(32) + "/"
        if reader and not reader.demo:
            from phone_link import project_id

            self.path += f"p/{project_id(reader.workspace)}/"
        self.state = None
        self.used = self.looked = time.monotonic()  # Of any project, and of the one this panel was opened for.
        self.reader = reader
        self.changed = threading.Event()
        super().__init__(("127.0.0.1", port), Handler)

    def service_actions(self):
        for token, draft in self.api_drafts.copy().items():
            if draft["expires"] <= time.monotonic():
                self.api_drafts.pop(token, None)

    def pause(self, seconds):
        seconds = seconds if time.monotonic() - self.looked < REST - 1 else REST
        self.changed.wait(seconds - time.time() % 1)  # On the full second. The page asks a moment later.
        self.changed.clear()

    def projects(self):
        """The projects of this computer. The own one is always among them."""
        from phone_server import projects

        ws, choices = self.reader.workspace, {}
        with suppress(*dashboard.BROKEN):
            choices = projects(phone=False)
        return {self.path.split("/")[-2]: ws, **choices}

    def publish(self, data):
        self.state = (data, parts(data)) if data else None


def background(args):
    """Start the server on its own, so that the terminal can be closed."""
    from auto_update import DETACHED

    command = [sys.executable, "-I", "-B", os.path.abspath(__file__), "--workspace", str(args.workspace.resolve()),
               "--port", str(args.port), "--no-open", "--until-closed", *(["--demo"] if args.demo else [])]
    child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             **DETACHED)
    with child.stdout:
        url = child.stdout.readline().decode("utf-8", "replace").strip()  # Empty if it could not start.
    if not url:
        print("The panel could not start. Try web_panel.py without --background.", file=sys.stderr)
        return 1
    url += "#" + args.lang if args.lang else ""
    print(url, flush=True)
    if not args.no_open:
        webbrowser.open(url)
    return 0


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path("."))
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--background", action="store_true", help="Keep running without this terminal until the page is closed.")
    parser.add_argument("--lang", choices=("en", "tr"), help="With --background. Default: the language of the browser.")
    parser.add_argument("--until-closed", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    if not args.demo and not args.workspace.is_dir():
        parser.error("--workspace must be a directory")
    if args.background:
        return background(args)
    reader = Reader(None if args.demo else args.workspace.resolve(), args.demo)
    if not args.demo:
        import phone_server

        phone_server.start(reader.workspace)
        with suppress(OSError, ValueError):
            from relay import start_watch

            start_watch(reader.workspace)  # After an update, it replaces the older one as soon as that is free.
    with Server(args.port, reader) as server:
        url = f"http://127.0.0.1:{server.server_port}{server.path}"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            first = True
            while not args.until_closed or time.monotonic() - server.used < IDLE:
                try:
                    state = reader.read(time.monotonic() - server.looked < REST - 1)
                    server.publish(state and not args.demo and with_projects(state, server.projects()) or state)
                except dashboard.BROKEN:
                    server.publish(None)
                if first:
                    first = False
                    print(url, flush=True)
                    if not args.no_open:
                        webbrowser.open(url)
                server.expire_readers()
                server.pause(reader.pause)
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
            server.stop_readers()
            reader.screen.stop()


if __name__ == "__main__":
    main()
