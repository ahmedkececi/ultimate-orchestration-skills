#!/usr/bin/env python3
"""Read-only UOS panel in a local browser. Stop with Ctrl-C."""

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
import spend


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
            ("review", "avatar", "Neon 4", "gemini:main", 8, ["no result"]),
            ("waiting", "db-migration", "", "", 0, ["PARKED"]),
            ("done", "notifications", "Sol 6.2", "codex:desk-1", 12, ["rejected"]),
            ("done", "login", "Opus 5.6", "claude:studio", 9, ["accepted", "proven"]),
            ("done", "reports", "Astra 6.3", "codex:solo", 7, ["accepted", "proven"])):
        jobs.append({"kind": kind, "id": uid, "model": model, "account": account, "provider": account.partition(":")[0],
                     "words": words, "start": now - timedelta(minutes=minutes) if minutes else None,
                     "end": now if kind in ("review", "done") else None, "expected": 360, "target": ""})
    screen.data = {"groups": dashboard.group_accounts(found, now), "jobs": jobs, "projects": {},
                   "managers": [("Sample shop", "day", False, True)]}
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


def unit_details(screen, job, now, demo):
    data = {key: job[key] for key in ("id", "kind", "account", "provider", "target", "expected", "words")}
    data["model"] = dashboard.pretty_model(job["model"]) if job["model"] else ""
    data["elapsed"] = ((job["end"] or now) - job["start"]).total_seconds() if job["start"] else None
    files, proof, cost = [], {}, None
    if demo:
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
        item = job["item"]
        if item and re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", item.get("base", "")):
            files, saved = dashboard.job_details(job, git_env={"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""})
            proof = saved or {}
    checks = [{"command": shlex.join(c["argv"]), "seconds": c["duration"],
               "ok": c["exit_code"] == 0 and not c["timed_out"]} for c in proof.get("checks", [])]
    flags = [[f["kind"], f["file"], f["line"], "reason" in f] for f in proof.get("flags", [])]
    return dict(data, files=files, checks=checks, flags=flags, verdict=proof.get("verdict", "").replace("-", " "),
                cost=cost)


class Reader:
    def __init__(self, workspace, demo):
        self.demo = demo
        self.screen = dashboard.Dashboard([] if demo else [workspace], settings={"notify": False, "seen": {}} if demo else None)
        self.screen.settings["notify"] = False
        self.away = {}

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
                groups[provider].append(row)
        return {"demo": self.demo, "project": "Sample shop" if self.demo else screen.workspaces[0].name,
                "time": now.isoformat(), "groups": groups, "hints": self.hints(), "managers": screen.data["managers"],
                "colors": {p: dashboard.mix(*v, .4) for p, v in dashboard.SHADES.items()},
                "old": dashboard.OLD, "full": dashboard.FULL,
                "advice": {"en": advice(screen, now, "en", dashboard.EN, "No recent quota readings."),
                           "tr": advice(screen, now, "tr", dashboard.TR, "Güncel kota ölçümü yok.")},
                "words": {"en": dashboard.EN, "tr": dashboard.TR},
                "jobs": [unit_details(screen, job, now, self.demo) for job in screen.data["jobs"]],
                "away": self.away, "spend": spending(screen, self.demo)}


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
        hosts = self.headers.get_all("Host")
        if hosts != [f"127.0.0.1:{server.server_port}"] and hosts != [f"localhost:{server.server_port}"]:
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


class Server(ThreadingHTTPServer):
    def __init__(self, port):
        self.page = Path(__file__).with_suffix(".html").read_bytes()
        self.path = "/" + secrets.token_urlsafe(32) + "/"
        self.body = b""
        self.used = time.monotonic()
        super().__init__(("127.0.0.1", port), Handler)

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
    with Server(args.port) as server:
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
                time.sleep(5)
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
            reader.screen.stop()


if __name__ == "__main__":
    main()
