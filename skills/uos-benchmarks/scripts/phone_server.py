"""The computer's private, long-lived panel behind Tailscale Serve."""

import argparse
from contextlib import ExitStack, suppress
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from auto_update import DETACHED
import phone_link as link
from phone_link import PhoneError
import qr
from state_lock import file_mutex
import web_panel
import web_push


FAILED = "The phone server could not start. Try again."
HERE = Path(__file__).resolve().parent
COOKIE = "__Host-uos"
ICONS = [{"src": f"/uos-{n}.png", "sizes": f"{n}x{n}", "type": "image/png"} for n in (180, 192, 512)]
MANIFEST = {"name": "UOS", "short_name": "UOS", "display": "standalone", "id": "/", "scope": "/", "start_url": "/",
            "theme_color": "#0d0f13", "background_color": "#f2f4f8", "icons": ICONS}
HEAD = b"""<link rel="manifest" href="/manifest.webmanifest">
<link rel="apple-touch-icon" href="/uos-180.png">"""


def error(exc):
    approval = link.APPROVAL.search(exc.text())
    return {"error": {lang: exc.text(lang) for lang in ("en", "tr")},
            "approval": approval[0] if approval else None}


def pending(data):
    return 0 < data.get("pair", {}).get("until", 0) - time.time() <= 305


def active(data):
    return bool(data["devices"]) or pending(data)


def control():
    # Serialize changes to the proxy with startup and the last phone leaving.
    return file_mutex(link._path().with_name("phone-control.lock"), timeout_sec=25)


def lifetime():
    return file_mutex(link._path().with_name("phone-server.lock"), timeout_sec=0)


def running():
    try:
        with lifetime():
            return False
    except TimeoutError:
        return True


def launch(wait=False):
    child = subprocess.Popen([sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--run"],
                             cwd=Path.home(),
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE if wait else subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, **DETACHED)
    if wait:
        with child.stdout:
            line = child.stdout.readline()
        return json.loads(line) if line else error(PhoneError(FAILED))


def start(ws):
    """Called when opening the computer panel or starting a relay. Never require Tailscale for either."""
    with suppress(OSError, ValueError, subprocess.SubprocessError):
        ws = Path(ws).resolve()
        enabled = False
        with suppress(OSError, ValueError):
            enabled = web_panel.relay_state and web_panel.relay_state.settings(ws)["enabled"]
        if not enabled and not (link.config_dir() / "phone.json").is_file():
            return
        with link.store() as data:
            if enabled:
                link.remember(data, ws, False)
            needed = bool(data["devices"] or data.get("serve"))
        if needed and not running():
            launch()


def disconnect():
    with link.store() as data:
        target = data.get("serve", {}).get("target")
    if target:
        link.serve(int(target.rsplit(":", 1)[1]), False)


def manage(ws, fields):
    """Desktop only. Never return hashes, push endpoints or file names."""
    action = fields.get("action")
    if action not in ("status", "pair", "code", "share", "remove", "off"):
        return None
    device = action in ("remove", "code")
    if fields.keys() != ({"action", "id"} if device else {"action"}):
        return None
    if device and not re.fullmatch("[0-9a-f]{32}", str(fields["id"])):
        return None
    result = {}
    try:
        with control():
            if action in ("remove", "off"):
                with link.store() as data:
                    data["devices"] = [d for d in data["devices"] if action == "remove" and d["id"] != fields["id"]]
                    if not data["devices"]:
                        data.pop("pair", None)
                        data["projects"] = {k: v for k, v in data.get("projects", {}).items() if not v["connected"]}
                if not data["devices"]:
                    disconnect()
            elif action in ("pair", "code"):
                secret = link.pair_start(ws, transfer=fields.get("id"))
            elif action == "share":
                with link.store() as data:
                    if not data["devices"]:
                        return None
                    link.remember(data, ws, True)
        with link.store() as data:
            result.update(devices=[dict(id=d["id"], name=d["name"], installed=d.get("installed", False),
                                        notices=bool(d.get("endpoint"))) for d in data["devices"]],
                          pending=pending(data), serving=bool(data.get("serve")))
        result["shared"] = ws in projects().values()
        # Pairing must let Serve ask for HTTPS consent. On other visits also
        # recover if the computer started up before Tailscale was ready.
        if action in ("pair", "code", "share") or (action == "status" and data["devices"] and not running()):
            ready = launch(wait=True)
            if "error" in ready:
                return dict(result, **ready)
            result["serving"] = True
            if action == "pair":
                result["svg"] = qr.svg(ready["origin"] + "/#pair=" + secret)
            if action == "code":
                result["code"] = secret
        else:
            link.status()
        result["ready"] = True
    except PhoneError as exc:
        result.update(error(exc))
    except (OSError, ValueError, subprocess.SubprocessError):
        result.update(error(PhoneError(FAILED)))
    return result


def projects():
    return web_push.available(web_push.project_rows())


class Handler(web_panel.Handler):
    extra_policy = "; worker-src 'self'; manifest-src 'self'; img-src 'self'"
    key = None
    timeout = 5

    def end_headers(self):
        if self.key:
            self.send_header("Set-Cookie", f"{COOKIE}={self.key}; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=31536000")
        super().end_headers()

    def json(self, value, code=200):
        self.reply(code, json.dumps(value, allow_nan=False).encode(), "application/json")

    def do_GET(self):
        self.handle_request(False)

    def do_POST(self):
        self.handle_request(True)

    def read_json(self, most):
        fields = super().read_json(most)
        # A slow upload may outlast revocation.
        if fields is not None and self.key and not link.device_of(self.key, login=self.login):
            self.key = None
            return self.reply(401)
        return fields

    def handle_request(self, post):
        path = self.requestline.split()[1]
        try:
            with link.store() as data:
                proxy = data.get("serve", {})
            host = proxy.get("address")
            if (not host or self.headers.get_all("Host") != [host]
                    or proxy.get("target") != f"http://127.0.0.1:{self.server.server_port}"):
                return self.reply(403)
            if post and self.headers.get_all("Origin") != ["https://" + host]:
                return self.reply(403)
            logins = self.headers.get_all("Tailscale-User-Login", [])
            if len(logins) > 1:
                return self.reply(403)
            self.login = logins[0].strip() if logins else ""
            keys = [v.strip() for line in self.headers.get_all("Cookie", []) for item in line.split(";")
                    for k, _, v in [item.strip().partition("=")] if k == COOKIE]
            device = link.device_of(keys[0], login=self.login) if len(keys) == 1 else None
            if device:
                self.key = keys[0]
            if not post and path in self.server.assets:
                body, media = self.server.assets[path]
                return self.reply(200, body, media)
            if not post and re.fullmatch(r"/(?:\?chat=(?:[0-9a-f]{16}|last))?", path):
                nonce = secrets.token_urlsafe(24)
                page = self.server.page if device else self.server.pairing
                return self.reply(200, page.replace(b"NONCE", nonce.encode()), "text/html", nonce)
            if post and path == "/pair" and not device:
                return self.pair()
            if not device:
                return self.reply(401)
            self.private(path, post, device["id"])
        except PhoneError as exc:
            self.json(error(exc), 400)
        except web_panel.dashboard.BROKEN:
            self.reply(503)

    def pair(self):
        fields = self.read_json(2)
        if fields is None:
            return
        if fields.keys() != {"secret", "name"}:
            return self.reply(400)
        # The last hop added by Serve identifies the phone even on a shared login.
        sender = self.headers.get_all("X-Forwarded-For", [""])[-1].rsplit(",", 1)[-1].strip()
        self.key = link.pair_finish(fields["secret"], fields["name"], login=self.login,
                                    sender=sender or self.login or self.client_address[0])
        if not self.key:
            return self.json(error(PhoneError("Get a new QR or code on the computer.")), 403)
        self.json({})

    def private(self, path, post, device):
        if not post:
            if path == "/projects":
                return self.json({k: ws.name for k, ws in projects().items()})
            if path == "/push":
                return self.json({"key": web_push.public_key()})
            if path == "/notice":
                spoken = re.search(r"(?:^|; )uos_lang=(en|tr)(?:;|$)", self.headers.get("Cookie", ""))
                return self.json(dict(web_push.take(device), lang=spoken and spoken[1]))
        elif path in ("/push", "/installed"):
            fields = self.read_json(8)
            if fields is None:
                return
            if path == "/installed" and not fields:
                with link.store() as data:
                    for row in data["devices"]:
                        if row["id"] == device:
                            row["installed"] = True
            elif path == "/push" and fields.keys() == {"endpoint"}:
                if fields["endpoint"] is None:
                    web_push.unsubscribe(device)
                else:
                    web_push.subscribe(device, fields["endpoint"])
            else:
                return self.reply(400)
            return self.json({})
        route = re.fullmatch(r"/p/([0-9a-f]{16})/(relay|todo|data|" + web_panel.HISTORY + ")", path)
        if not route or post != (route[2] in ("relay", "todo")):
            return self.reply(404)
        choices = projects()
        ws = choices.get(route[1])
        if ws is None:
            return self.reply(404)
        with self.server.lock:
            if ws not in self.server.readers:
                self.server.readers[ws] = web_panel.Reader(ws, False)
            reader = self.server.readers[ws]
            reader.users += 1
        try:
            if post:
                return self.panel_action(reader, route[2] == "relay")
            if route[3]:
                return self.send_history(reader, route[3])
            if "X-UOS-Chat" in self.headers:
                return self.wait_chat(reader)
            state = reader.read()
            if not state:
                return self.json(state, 503)
            state = dict(state, projects={k: path.name for k, path in choices.items()})
            self.send_state(state, web_panel.parts(state))
        finally:
            with self.server.lock:
                reader.users -= 1
                reader.last_used = time.monotonic()


class Server(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, port=0):
        self.lock = threading.Lock()
        self.readers = {}
        self.changed = threading.Event()
        page = (HERE / "web_panel.html").read_bytes().replace(b"<!-- app -->", HEAD)
        self.page = page.replace(b'<html lang="en">', b'<html lang="en" data-phone>')
        self.pairing = self.page.split(b"// Panel only")[0] + b"showPairing();\n</script></html>"
        self.assets = {"/manifest.webmanifest": (json.dumps(MANIFEST).encode(), "application/manifest+json"),
                       "/worker.js": ((HERE / "phone_worker.js").read_bytes(), "text/javascript")}
        for icon in ICONS:
            self.assets[icon["src"]] = ((HERE / icon["src"][1:]).read_bytes(), "image/png")
        super().__init__(("127.0.0.1", port), Handler)

    def expire_readers(self):
        cutoff = time.monotonic() - 300
        with self.lock:
            idle = [ws for ws, reader in self.readers.items() if not reader.users and reader.last_used < cutoff]
            retired = [self.readers.pop(ws) for ws in idle]
        for reader in retired:
            reader.screen.stop()


def run():
    # The short control lock protects handoff. The lifetime lock also works after a crash.
    with ExitStack() as owner:
        with control():
            with link.store() as data:
                needed = active(data)
            if not needed:
                disconnect()
                return
            try:
                owner.enter_context(lifetime())
            except TimeoutError:
                # Recheck ownership before showing another QR. Off and a new pairing
                # can both happen before the old listener's next check.
                origin = link.serve(data["listener"])
                print(json.dumps({"origin": origin}), flush=True)
                return
            server = owner.enter_context(Server())
            origin = link.serve(server.server_port)
            with link.store() as data:
                data["listener"] = server.server_port
            threading.Thread(target=server.serve_forever, daemon=True).start()
            owner.callback(server.shutdown)
            print(json.dumps({"origin": origin}), flush=True)
        while True:
            server.changed.wait(2)
            server.changed.clear()
            server.expire_readers()
            with link.store() as data:
                if active(data):
                    continue
            with control():
                with link.store() as data:
                    if active(data):
                        continue
                disconnect()
                owner.close()
                break
        for reader in list(server.readers.values()):
            with reader.read_lock:
                reader.screen.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    if parser.parse_args().run:
        try:
            run()
        except PhoneError as exc:
            print(json.dumps(error(exc)), flush=True)
