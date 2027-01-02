"""The computer's private, long-lived panel behind Tailscale Serve."""

import argparse
from contextlib import ExitStack, suppress
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from auto_update import DETACHED, version_of
import phone_link as link
from phone_link import PhoneError
import qr
from state_lock import file_mutex, holders
import web_panel
import web_push


FAILED = "The phone server could not start. Try again."
HERE = Path(__file__).resolve().parent
COOKIE = "__Host-quebee"
SETTLED = 5  # Seconds without a change, so that an update is complete.
ICONS = [{"src": f"/quebee-{n}.png", "sizes": f"{n}x{n}", "type": "image/png"} for n in (180, 192, 512)]
MANIFEST = {"name": "Quebee", "short_name": "Quebee", "display": "standalone", "id": "/", "scope": "/", "start_url": "/",
            "theme_color": "#0d0f13", "background_color": "#f2f4f8", "icons": ICONS}
HEAD = web_panel.FAVICON + b"""
<link rel="manifest" href="/manifest.webmanifest">
<link rel="apple-touch-icon" href="/quebee-180.png">"""


def error(exc):
    approval = re.search(r"https://\S+", exc.text())  # A page that solves the problem.
    return {"error": {lang: exc.text(lang) for lang in ("en", "tr")},
            "approval": approval[0] if approval else None}


def pending(data):
    return 0 < data.get("pair", {}).get("until", 0) - time.time() <= 305


def active(data):
    return bool(data["devices"]) or pending(data)


def control():
    # Serialize changes to the proxy with startup and the last phone leaving.
    return file_mutex(link._path().with_name("phone-control.lock"), timeout_sec=25)


def lifetime(seconds=0):
    return file_mutex(link._path().with_name("phone-server.lock"), timeout_sec=seconds)


def running():
    try:
        with lifetime():
            return False
    except TimeoutError:
        return True


def files():
    """Changes with every update of this Quebee folder. None while it is being replaced."""
    with suppress(OSError):
        rows = [(path.name, path.stat()) for path in HERE.iterdir() if path.suffix in (".py", ".html", ".js", ".png", ".svg")]
        return version_of(), sorted((name, info.st_mtime_ns, info.st_size) for name, info in rows)


def server_process():
    """The process that holds the lifetime lock. Another program can have the file open for a moment."""
    found = []
    for pid in holders(link._path().with_name("phone-server.lock")):
        if sys.platform == "darwin":
            command = subprocess.run(["/bin/ps", "-ww", "-o", "command=", "-p", str(pid)], stdin=subprocess.DEVNULL,
                                     capture_output=True, timeout=5).stdout
        elif sys.platform.startswith("linux"):
            command = Path(f"/proc/{pid}/cmdline").read_bytes()
        else:
            command = b"phone_server.py"
        if b"phone_server.py" in command:
            found.append(pid)
    return found[0] if len(found) == 1 else None


def stop_older():
    """End the server of an older Quebee, which would show its old page until the computer restarts.

    The phones stay paired and the address stays the same. Return whether its place is free."""
    with suppress(OSError, ValueError, subprocess.SubprocessError), ExitStack() as held:
        with link.store() as data:
            if not link.outdated(data):
                return False
        link.status()  # The new server could not start without Tailscale.
        for ws in projects().values():
            if web_panel.relay_state and (web_panel.relay_state.folder(ws) / "state.json").is_file():
                held.enter_context(web_panel.relay_state._locked(ws, quick=True))  # It cannot be in the middle of a write now.
        pid = server_process()
        if pid:
            os.kill(pid, signal.SIGTERM)
            return True
    return False


def renew():
    """Called by the first chat after an update. A server that does not run stays off."""
    if running():
        launch()


def launch(wait=False):
    child = subprocess.Popen([sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--run"],
                             cwd=Path.home(),
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE if wait else subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, **DETACHED)
    if wait:
        with child.stdout:
            line = child.stdout.readline()
        return json.loads(line) if line else error(PhoneError(FAILED))


def start(ws, listed=True):
    """Called when opening the computer panel or a chat, or starting a relay. Never require Tailscale for this.

    This also puts the project on the list, so that nobody has to add it by hand."""
    with suppress(OSError, ValueError, subprocess.SubprocessError):
        ws = Path(ws).resolve()
        enabled = False
        with suppress(OSError, ValueError):
            enabled = web_panel.relay_state and web_panel.relay_state.settings(ws)["enabled"]
        with link.store() as data:
            if listed and (enabled or (ws / ".orchestration").is_dir()):
                link.remember(data, ws, data.get("auto", True))
            needed, old = bool(data["devices"] or data.get("serve")), link.outdated(data)
        if needed and (old or not running()):
            launch()


def disconnect():
    with link.store() as data:
        target = data.get("serve", {}).get("target")
    if target:
        link.serve(int(target.rsplit(":", 1)[1]), False)


def manage(ws, fields):
    """Desktop only. Never return hashes, push endpoints or file names."""
    action = fields.get("action")
    if action not in ("status", "pair", "code", "share", "auto", "start", "remove", "off"):
        return None
    device, switch = action in ("remove", "code"), action in ("auto", "start")
    if fields.keys() != ({"action", "id"} if device else {"action", "on"} if switch else {"action"}):
        return None
    if switch and type(fields["on"]) is not bool:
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
                        for row in data.get("projects", {}).values():  # The panel on the computer still lists them.
                            row["connected"] = False
                if not data["devices"]:
                    disconnect()
            elif action in ("pair", "code"):
                secret = link.pair_start(ws, transfer=fields.get("id"))
            elif action == "share":
                with link.store() as data:
                    if not data["devices"]:
                        return None
                    link.remember(data, ws, True)
            elif action == "auto":
                with link.store() as data:
                    # What the phone shows now stays. This project joins at once.
                    for shown in [*web_push.available(data).values(), *([ws] if fields["on"] else [])]:
                        link.remember(data, shown, True)
                    data["auto"] = fields["on"]
            elif action == "start":
                with link.store() as data:
                    data["start"] = fields["on"]
        with link.store() as data:
            result.update(devices=[dict(id=d["id"], name=d["name"], installed=d.get("installed", False),
                                        notices=bool(d.get("endpoint"))) for d in data["devices"]],
                          pending=pending(data), serving=bool(data.get("serve")), auto=data.get("auto", True), start=data.get("start", False))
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


def projects(phone=True):
    with link.store() as data:
        return (web_push.available if phone else web_push.known)(data)


class Handler(web_panel.Handler):
    extra_policy = "; worker-src 'self'; manifest-src 'self'; img-src 'self'"
    key = None
    timeout = 5

    def end_headers(self):
        self.send_header("X-Quebee-Page", self.server.page_id)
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
                return self.json(web_push.names(projects()))
            if path == "/push":
                return self.json({"key": web_push.public_key()})
            if path == "/notice":
                spoken = re.search(r"(?:^|; )quebee_lang=(en|tr)(?:;|$)", self.headers.get("Cookie", ""))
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
        route = re.fullmatch(r"/p/([0-9a-f]{16})/(relay|todo|quota|data|" + web_panel.HISTORY + ")", path)
        if not route or post != (route[2] in ("relay", "todo", "quota")):
            return self.reply(404)
        if route[2] == "data" and self.headers.get("X-Quebee-Page") is None:
            return self.reply(404)  # A page from before v4.9.1 is still open. It answers this by loading the new page.
        self.project(projects(), *route.groups())


class Server(web_panel.Projects):
    allow_reuse_address = False

    def __init__(self, port=0):
        self.changed = threading.Event()
        page = (HERE / "web_panel.html").read_bytes().replace(b"<!-- app -->", HEAD)
        self.page_id = hashlib.sha256(page).hexdigest()[:12]
        self.page = page.replace(b'<html lang="en">', f'<html lang="en" data-phone="{self.page_id}">'.encode())
        self.pairing = self.page.split(b"// Panel only")[0] + b"showPairing();\n</script></html>"
        self.assets = {"/logo.svg": ((HERE / "logo.svg").read_bytes(), "image/svg+xml"),
                       "/manifest.webmanifest": (json.dumps(MANIFEST).encode(), "application/manifest+json"),
                       "/worker.js": ((HERE / "phone_worker.js").read_bytes(), "text/javascript")}
        for icon in ICONS:
            self.assets[icon["src"]] = ((HERE / icon["src"][1:]).read_bytes(), "image/png")
        super().__init__(("127.0.0.1", port), Handler)


def publish(server, version):
    origin = link.serve(server.server_port)
    with link.store() as data:
        data["listener"] = server.server_port
        data["server"] = {"port": server.server_port, "version": version}
    return origin


def hand_over(place, server, version):
    """Let the updated files take over. Without a working new server this one goes on."""
    place.close()
    with suppress(OSError, ValueError):
        if "origin" in launch(wait=True):
            return True
    try:
        with control():
            place.enter_context(lifetime())
            publish(server, version)
    except TimeoutError:
        return True  # Another server has started.
    except PhoneError:
        pass  # Without Tailscale. Opening the panel tries again.
    return False


def run():
    # The short control lock protects handoff. The lifetime lock also works after a crash.
    with ExitStack() as owner:
        place = owner.enter_context(ExitStack())
        with control():
            with link.store() as data:
                needed = active(data)
            if not needed:
                disconnect()
                return
            try:
                place.enter_context(lifetime())
            except TimeoutError:
                if stop_older():
                    place.enter_context(lifetime(10))
                else:
                    # Recheck ownership before showing another QR. Off and a new pairing
                    # can both happen before the old listener's next check.
                    with link.store() as data:
                        port = data["listener"]
                    print(json.dumps({"origin": link.serve(port)}), flush=True)
                    return
            loaded = seen = files()
            version = version_of()
            server = owner.enter_context(Server())
            origin = publish(server, version)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            owner.callback(server.shutdown)
            print(json.dumps({"origin": origin}), flush=True)
        since = time.monotonic()
        while True:
            server.changed.wait(2)
            server.changed.clear()
            server.expire_readers()
            found = files()
            if found != seen:
                seen, since = found, time.monotonic()
            with link.store() as data:
                stays = active(data)
            if stays and found and found != loaded and time.monotonic() - since > SETTLED:
                loaded = found
                if hand_over(place, server, version):
                    break
            if stays:
                continue
            with control():
                with link.store() as data:
                    if active(data):
                        continue
                disconnect()
                owner.close()
                break
        server.stop_readers()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    if parser.parse_args().run:
        try:
            run()
        except PhoneError as exc:
            print(json.dumps(error(exc)), flush=True)
