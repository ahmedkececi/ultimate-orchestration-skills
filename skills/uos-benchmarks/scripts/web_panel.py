#!/usr/bin/env python3
"""UOS panel in a local browser. Stop with Ctrl-C."""

import argparse
from copy import copy
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import sys
import threading
import time
import webbrowser

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from catalogs import _configure_stdio
import dashboard
import manager_lock
import spend
import todo


RECHECK = 60  # Seconds. The facts of an ended unit change only when its files do.
IDLE = 600  # Seconds without an open page. Browsers slow down hidden tabs, so this is not short.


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
                                "rank": name == "solo"}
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
            if demo:
                card = {"passed": 17, "total": 20, "usd": 1.32, "seconds": 720}
            models.append([provider, dashboard.pretty_model(model), usd, card])
        periods[days] = {"total": sum(entry[4] for entry in entries), "providers": spend.totals(entries, 1),
                         "models": models}
    return {"periods": periods, "daily": spend.by_day(report), "unpriced": sorted(report["unpriced"]),
            "unread": report["unread"]}


def advice(screen, now, lang, words, old):
    view = copy(screen)
    view.lang, view.words = lang, dict(words, old=old)

    def lines(rows):
        """The headline, then the line about quota that ends soon and the color of its dot."""
        texts = ["".join(cell[0] for cell in row).strip() for row in rows]
        dot = next((cell[1] for row in rows[1:] for cell in row if cell[0].startswith("●")), None)
        return [texts[0], *(text.lstrip("● ") for text in texts[1:2]), *([dot] if dot else [])] if texts else []

    return {"general": lines(view.advice(now)),
            **{p: lines(view.provider_advice(group, now)) for p, group in view.data["groups"].items()}}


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
    data["elapsed"] = ((job["end"] or now) - job["start"]).total_seconds() if job["start"] else None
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
        if job["kind"] != "done" or key not in seen or time.monotonic() - seen[key][0] > RECHECK:
            seen[key] = time.monotonic(), dashboard.job_facts(job, screen.data["projects"][job["ws"]])
        facts = seen[key][1]
        if item and re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", item.get("base", "")):
            files, saved = dashboard.job_details(job, git_env={"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""})
            proof = saved or {}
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
    return dict(words, **labels)


class Reader:
    def __init__(self, workspace, demo):
        self.demo = demo
        self.workspace = workspace
        self.screen = dashboard.Dashboard([] if demo else [workspace], settings={"notify": False, "seen": {}} if demo else None)
        self.screen.settings["notify"] = False
        self.away = {}
        self.seen = {}
        self.words = {"en": page_words("en", dashboard.EN), "tr": page_words("tr", dashboard.TR)}
        if demo:
            self.todo_lock = threading.Lock()
            self.tasks = [dict(number=n, text=text, state=state, date="2026-12-20", by="user", when=None, asked=False)
                          for n, (text, state) in enumerate((("Check the sample invoice", "ready"),
                                                            ("Write a welcome note", "ready"),
                                                            ("List the shop hours", "done")), 1)]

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
                return "Asked for, waiting for the manager.",
            row.update(state="done" if action == "done" else "parked", asked=False, closed=datetime.now().isoformat())
            return "Updated item {0}.", number

    def todo_action(self, action, number=None, text=None, client=None):
        if self.demo:
            return self.demo_action(action, number, text)
        ws = self.workspace
        if action == "add":
            row = todo.add(ws, text)
            return ("Added item {0}." if row["added"] else "Item {0} is already open."), row["number"]
        if action in ("start", "open"):
            if action == "open" and manager_lock.get_status(ws)["active"]:
                client = None
            todo.request_start(ws, number, window=client)
            return ("Opened a manager for item {0}.", number) if client else ("Asked for, waiting for the manager.",)
        todo.set_state(ws, number, "done" if action == "done" else "parked", open_only=True)
        return "Updated item {0}.", number

    def hints(self):
        view, hints = copy(self.screen), {}
        for lang, words in (("en", dashboard.EN), ("tr", dashboard.TR)):
            view.lang, view.words = lang, words
            hints[lang] = view.hint()
        return hints

    def snapshot(self, now):
        screen = self.screen
        if self.demo:
            demo_data(screen, now)
        else:
            screen.update(now)
            if screen.broken:
                return None
            if screen.away and not self.away:
                view = copy(screen)
                view.lang, view.words = "tr", dashboard.TR
                self.away = {"en": screen.away, "tr": view.while_away(now)}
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
                row["daily"] = dashboard.daily([account], now)
                groups[provider].append(row)
        return {"demo": self.demo, "project": "Sample shop" if self.demo else screen.workspaces[0].name,
                "time": now.isoformat(), "groups": groups, "hints": self.hints(), "managers": screen.data["managers"],
                "colors": {p: dashboard.mix(*v, .4) for p, v in dashboard.SHADES.items()},
                "old": dashboard.OLD, "full": dashboard.FULL,
                "advice": {"en": advice(screen, now, "en", dashboard.EN, "No recent quota readings."),
                           "tr": advice(screen, now, "tr", dashboard.TR, "Güncel kota ölçümü yok.")},
                "words": self.words,
                "jobs": [unit_details(screen, job, now, self.demo, self.seen) for job in screen.data["jobs"]],
                "daily": {provider: dashboard.daily(group, now) for provider, group in screen.data["groups"].items()},
                "budgets": [{"name": row["label"], **{key: row[key] for key in ("spent", "limit", "unit", "pct", "period")}}
                            for row in screen.data["budgets"]],
                "queue": screen.data["queue"], "unread": screen.data["unread"],
                "away": self.away, "spend": spending(screen, self.demo), "todo": self.todo_snapshot()}


TODO_FIELDS = {"add": {"text"}, "done": {"number"}, "drop": {"number"}, "start": {"number"},
               "open": {"number", "client"}}


def json_object(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    return fields


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Keep the token out of request logs.

    def send_error(self, code, message=None, explain=None):
        self.reply(405 if code == 501 else code)

    def reply(self, code, body=b"", content_type="text/plain", nonce=""):
        self.send_response(code)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        policy = "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; connect-src 'self'"
        if nonce:
            policy += f"; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'"
        self.send_header("Content-Security-Policy", policy)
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
        if path == server.path:
            nonce = secrets.token_urlsafe(24)
            self.reply(200, server.page.replace(b"NONCE", nonce.encode()), "text/html", nonce)
        elif path == server.path + "data":
            body = server.body
            self.reply(200 if body else 503, body, "application/json")
        else:
            self.reply(404)

    def local_host(self):
        hosts = self.headers.get_all("Host")
        return hosts == [f"127.0.0.1:{self.server.server_port}"] or hosts == [f"localhost:{self.server.server_port}"]

    def todo_reply(self, code, en, tr=None, *values):
        turkish = self.headers.get("Accept-Language", "").lower().startswith("tr")
        message = (tr or todo.WORDS.get(en, en)) if turkish else en
        self.reply(code, json.dumps({"message": message.format(*values)}).encode(), "application/json")

    def do_POST(self):
        if self.requestline.split()[1] != self.server.path + "todo" or self.server.reader is None:
            return self.todo_reply(405, "This request is not allowed.", "Bu isteğe izin verilmiyor.")
        if not self.local_host() or self.headers.get_all("Origin") != ["http://" + self.headers["Host"]]:
            return self.todo_reply(403, "This page cannot make that change.", "Bu sayfa o değişikliği yapamaz.")
        if self.headers.get_all("Content-Type") != ["application/json"]:
            return self.todo_reply(415, "Send the request as JSON.", "İsteği JSON olarak gönder.")
        lengths = self.headers.get_all("Content-Length", [])
        if (self.headers.get_all("Transfer-Encoding") or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,4}", lengths[0])
                or not 0 < int(lengths[0]) <= 2048):
            return self.todo_reply(400, "Send a request of up to 2 KB.", "En çok 2 KB boyutunda bir istek gönder.")
        self.connection.settimeout(3)
        try:
            raw = self.rfile.read(int(lengths[0]))
            if len(raw) != int(lengths[0]):
                raise ValueError
            fields = json.loads(raw.decode("utf-8"), object_pairs_hook=json_object)
            action = fields.pop("action")
            if fields.keys() != TODO_FIELDS[action]:
                raise ValueError
            if "number" in fields and (type(fields["number"]) is not int or not 0 < fields["number"] < 2**31):
                raise ValueError
            if "client" in fields and fields["client"] not in todo.CLIENTS:
                raise ValueError
            if "text" in fields and not isinstance(fields["text"], str):
                raise ValueError
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            return self.todo_reply(400, "The request could not be read.", "İstek okunamadı.")
        self.server.used = time.monotonic()
        try:
            word, *values = self.server.reader.todo_action(action, **fields)
        except todo.TodoError as exc:
            word, *values = exc.args
            return self.todo_reply(400, word, None, *values)
        except dashboard.BROKEN:
            return self.todo_reply(400, "The backlog could not be updated.")
        self.server.changed.set()  # Show it at once, not at the next regular reading.
        self.todo_reply(200, word, None, *values)


class Server(ThreadingHTTPServer):
    def __init__(self, port, reader=None):
        self.page = Path(__file__).with_suffix(".html").read_bytes()
        self.path = "/" + secrets.token_urlsafe(32) + "/"
        self.body = b""
        self.used = time.monotonic()
        self.reader = reader
        self.changed = threading.Event()
        super().__init__(("127.0.0.1", port), Handler)

    def pause(self):
        self.changed.wait(5)
        self.changed.clear()

    def publish(self, data):
        self.body = json.dumps(data, allow_nan=False, separators=(",", ":")).encode() if data else b""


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
    with Server(args.port, reader) as server:
        url = f"http://127.0.0.1:{server.server_port}{server.path}"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            first = True
            while not args.until_closed or time.monotonic() - server.used < IDLE:
                now = datetime.now().astimezone()
                try:
                    if not args.demo:
                        reader.screen.poll(now)
                    server.publish(reader.snapshot(now))
                except dashboard.BROKEN:
                    server.publish(None)
                if first:
                    first = False
                    print(url, flush=True)
                    if not args.no_open:
                        webbrowser.open(url)
                server.pause()
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
            reader.screen.stop()


if __name__ == "__main__":
    main()
