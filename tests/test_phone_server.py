"""Real loopback requests, fake Tailscale and push, and the panel and worker in Node."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, suppress
from http.client import HTTPConnection
import json
import os
from pathlib import Path
from queue import Queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_phone_link
import test_relay_panel as panel
import api_bridge
import notify
import phone_link as link
import phone_server as app
import web_push


class PhoneTests(unittest.TestCase):
    run_client = test_phone_link.ServeTests.run_client

    def setUp(self):
        test_phone_link.ServeTests.setUp(self)
        self.root = Path(os.environ["HOME"]).resolve()
        self.ws, self.second = self.root / "shop", self.root / "other"
        self.ws.mkdir()
        self.second.mkdir()
        for ws in (self.ws, self.second):
            (ws / ".orchestration").mkdir()
            (ws / ".orchestration/project-profile.md").touch()
        self.origin = "https://" + self.address
        self.mock(patch.dict(os.environ, USERPROFILE=str(self.root), QUEBEE_RELAY_HOME=str(self.root / "relay"),
                             ORCHESTRATION_SHARED_QUOTA=str(self.root / "quota.json")))
        self.mock(patch.object(app.web_panel.dashboard.Dashboard, "poll"))
        self.mock(patch.object(app.web_panel.Reader, "branch", return_value="main"))
        self.mock(patch.object(app.web_panel.Reader, "start_relay", side_effect=AssertionError))
        self.mock(patch.object(app, "launch", side_effect=AssertionError))
        self.push = self.mock(patch.object(web_push, "HTTPSConnection"))
        self.push.return_value.getresponse.return_value.__enter__.return_value.status = 201

    def mock(self, change):
        self.addCleanup(change.stop)
        return change.start()

    def serve(self, server=None):
        server = server or app.Server()
        self.assertEqual(server.server_address[0], "127.0.0.1")
        self.addCleanup(server.server_close)
        if isinstance(server, app.Server):
            link.serve(server.server_port)
            self.mock(patch.object(app, "running", return_value=True))
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.port_number = server.server_port
        return server

    def http(self, path, cookie="", fields=None, *, host=None, origin=None, headers=()):
        with closing(HTTPConnection("127.0.0.1", self.port_number, timeout=5)) as conn:
            conn.putrequest("GET" if fields is None else "POST", path, skip_host=True)
            conn.putheader("Host", host or self.address)
            if cookie:
                conn.putheader("Cookie", cookie)
            body = b""
            if fields is not None:
                if origin != "":
                    conn.putheader("Origin", self.origin if origin is None else origin)
                body = json.dumps(fields).encode()
                conn.putheader("Content-Type", "application/json")
                conn.putheader("Content-Length", str(len(body)))
            for name, value in headers if any(name == "X-Quebee-Page" for name, _ in headers) else [("X-Quebee-Page", "open"), *headers]:
                if value is not None:
                    conn.putheader(name, value)
            conn.endheaders(body)
            response = conn.getresponse()
            return response.status, response.headers, response.read()

    def pair(self, ws=None, name="iPhone"):
        secret = link.pair_start(ws or self.ws)
        fields = dict(secret=secret, name=name)
        status, headers, body = self.http("/pair", fields=fields)
        self.assertEqual((status, body), (200, b"{}"))
        cookie = headers["Set-Cookie"]
        self.assertRegex(cookie, r"^__Host-quebee=[\w-]{43};")
        for part in ("Path=/", "Secure", "HttpOnly", "SameSite=Strict", "Max-Age=31536000"):
            self.assertIn(part, cookie)
        self.assertNotIn("Domain", cookie)
        self.assertEqual(self.http("/pair", fields=fields)[0], 403)
        return cookie.split(";")[0]

    def test_paired_phone_cannot_manage_api_keys(self):
        self.serve()
        cookie = self.pair()
        path = f"/p/{link.project_id(self.ws)}/api"
        with patch.object(app.web_panel.api_accounts, "action") as action:
            for kind in ("models", "replace", "try", "remove"):
                self.assertEqual(self.http(path, cookie, {"action": kind, "key": "invented"})[0], 404)
            action.assert_not_called()

    def test_no_server_asks_the_network_for_a_name(self):
        """On GitHub's Macs that answer took 36 seconds for each new server."""
        with patch("socket.getfqdn", side_effect=AssertionError):
            for kind in (app.web_panel.Projects, api_bridge.Bridge):
                with kind(("127.0.0.1", 0), app.Handler) as server:
                    self.assertEqual(server.server_port, server.server_address[1])

    def test_wrong_guesses_only_lock_out_the_sender(self):
        self.serve()
        fields = dict(secret=link.pair_start(self.ws), name="Phone")
        first = [("X-Forwarded-For", "100.64.0.1")]
        second = [("X-Forwarded-For", "100.64.0.2")]
        for _ in range(5):
            self.assertEqual(self.http("/pair", fields=dict(fields, secret="bad"), headers=first)[0], 403)
        self.assertEqual(self.http("/pair", fields=fields, headers=first)[0], 403)
        self.assertEqual(self.http("/pair", fields=fields, headers=second)[0], 200)

    def test_new_and_existing_phones_bind_to_serve_login(self):
        self.serve()
        owner = [("Tailscale-User-Login", "one@example.invalid")]
        other = [("Tailscale-User-Login", "two@example.invalid")]
        legacy = self.pair()
        fields = dict(secret=link.pair_start(self.ws), name="New")
        status, headers, _ = self.http("/pair", fields=fields, headers=owner)
        self.assertEqual(status, 200)
        for cookie in (headers["Set-Cookie"].split(";")[0], legacy):
            self.assertEqual(self.http("/projects", cookie, headers=owner)[0], 200)
            self.assertEqual(self.http("/projects", cookie, headers=other)[0], 401)
            self.assertEqual(self.http("/projects", cookie)[0], 401)
            self.assertEqual(self.http("/installed", cookie, {}, headers=owner)[0], 200)

    def test_idle_reader_stops_and_is_removed(self):
        server = self.serve()
        cookie = self.pair()
        path = f"/p/{link.project_id(self.ws)}/data"
        self.assertEqual(self.http(path, cookie)[0], 200)
        reader = server.readers[self.ws]
        deadline = time.monotonic() + 5
        while reader.users and time.monotonic() < deadline:
            time.sleep(0.01)  # The answer arrives before the server has finished with the reader.
        with patch.object(reader.screen, "stop") as stop:
            server.expire_readers()
            stop.assert_not_called()
            reader.last_used -= 3600
            server.expire_readers()
            stop.assert_called_once()
        self.assertNotIn(self.ws, server.readers)

    def test_public_surface_origin_cookie_and_desktop_only_controls(self):
        server = self.serve()
        icons = [f"/quebee-{size}.png" for size in (180, 192, 512)]
        self.assertCountEqual([path for path in server.assets if path.endswith(".png")], icons)
        token = link.pair_start(self.ws)
        fields = dict(secret=token, name="My phone")
        for opts in (dict(host="localhost"), dict(origin=""), dict(origin="null"), dict(origin=self.origin + "/"),
                     dict(headers=[("Origin", self.origin)]), dict(headers=[("Host", self.address)])):
            self.assertEqual(self.http("/pair", fields=fields, **opts)[0], 403)
        for path in ("/pair", "/data", "/projects", "/push", "/notice", "/phone", "/p/0123456789abcdef/data"):
            self.assertEqual(self.http(path)[0], 401)
        for path in ("/", *server.assets):
            self.assertEqual(self.http(path, host="127.0.0.1")[0], 403)
            status, headers, body = self.http(path)
            self.assertEqual(status, 200)
            self.assertNotIn(b"shop", body)
            self.assertNotIn(token.encode(), body)
            self.assertEqual(headers["Cache-Control"], "no-store")
            if path == "/":
                self.assertIn(b"showPairing()", body)
                self.assertIn(b'href="/quebee-180.png"', body)
                self.assertNotIn(b"function managers()", body)
                self.assertNotIn(b"NONCE", body)
                self.assertNotIn("unsafe", headers["Content-Security-Policy"])
            if path.endswith(".png"):
                n = int(path[-7:-4])
                self.assertEqual(body[16:24], n.to_bytes(4, "big") * 2)
                self.assertLess(len(body), 12000)
            if path.endswith("webmanifest"):
                manifest = json.loads(body)
                self.assertEqual((manifest["name"], manifest["display"], manifest["start_url"]), ("Quebee", "standalone", "/"))
                self.assertEqual([icon["src"] for icon in manifest["icons"]], icons)
        cookie = self.pair()
        status, headers, page = self.http("/", cookie)
        self.assertEqual(status, 200)
        self.assertIn(cookie, headers["Set-Cookie"])
        self.assertIn(b"function managers()", page)
        self.assertNotIn(cookie.encode(), page)
        self.assertEqual(self.http("/projects", cookie + "; " + cookie)[0], 401)
        self.assertEqual(self.http("/projects", cookie, host="localhost")[0], 403)
        for path in ("/phone", "/pair", "/serve", "/devices", "/p/0123456789abcdef/phone"):
            self.assertEqual(self.http(path, cookie, {"action": "off"})[0], 404)
        self.assertEqual(len(link.devices()), 1)
        self.assertEqual(len(self.calls), 1)

    def test_history_needs_the_paired_phone_and_the_right_project(self):
        self.serve()
        a, b = map(link.project_id, (self.ws, self.second))
        path = "/p/" + a + "/history?before=2"
        self.assertEqual(self.http(path)[0], 401)
        cookie = self.pair()
        app.web_panel.relay_state.post(self.ws, "manager", "message", "Old answer")
        self.assertEqual(self.http(path, cookie, {})[0], 404)
        self.assertEqual(self.http(path.replace(a,b), cookie)[0], 404)
        self.assertEqual(self.http(path, cookie, host="other.invalid")[0], 403)
        status, _, body = self.http(path, cookie)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["chat"][0]["text"], "Old answer")
        self.assertFalse(json.loads(body)["more"])

    def test_two_projects_two_phones_and_revoke(self):
        self.serve()
        first = self.pair()
        second = self.pair(self.second, "Android")
        a, b = map(link.project_id, (self.ws, self.second))
        self.assertEqual(json.loads(self.http("/projects", first)[2]), {a: "shop", b: "other"})
        item = {"action": "add", "text": "Only here"}
        self.assertEqual(self.http("/p/" + a + "/todo", first, item, origin="http://" + self.address)[0], 403)
        self.assertEqual(self.http("/p/" + a + "/todo", first, item)[0], 200)
        self.assertEqual(self.http("/p/" + b + "/relay", second, {"action": "off"})[0], 200)
        for key, expected in ((a, ["Only here"]), (b, [])):
            status, _, body = self.http("/p/" + key + "/data", second)
            self.assertEqual(status, 200)
            self.assertEqual([r["text"] for r in json.loads(body)["todo"]["open"]], expected)
        self.assertEqual(self.http("/p/123456789abcdef0/data", second)[0], 404)
        app.manage(self.ws, {"action": "remove", "id": link.devices()[0]["id"]})
        self.assertEqual(self.http("/projects", first)[0], 401)
        self.assertEqual(self.http("/p/" + a + "/todo", first, item)[0], 401)
        self.assertEqual(self.http("/projects", second)[0], 200)
        app.manage(self.ws, {"action": "off"})
        self.assertEqual(self.calls[-1][-1], "off")
        self.assertFalse(link.devices())
        self.assertFalse(app.projects())

    def test_the_quota_can_be_read_now_from_the_phone_and_for_another_project(self):
        started = []
        self.mock(patch.object(app.web_panel.dashboard.Dashboard, "start", lambda screen, *call: started.append((screen.workspaces[0], *call))))
        self.serve()
        a, b = map(link.project_id, (self.ws, self.second))
        quota = "/p/" + a + "/quota"
        self.assertEqual(self.http(quota, fields={})[0], 401)
        cookie = self.pair()
        self.assertEqual(self.http(quota, cookie)[0], 404)
        self.assertEqual(self.http(quota, cookie, {}, origin="http://" + self.address)[0], 403)
        self.assertEqual(self.http(quota, cookie, {"project": "shop"})[0], 400)
        self.assertFalse(started)
        app.start(self.second)
        call = "asked", "dashboard.py", "--refresh", "--unlisted"
        for key, ws in ((a, self.ws), (b, self.second)):
            self.assertEqual(self.http("/p/" + key + "/quota", cookie, {})[0], 200)
            self.assertEqual(self.http("/p/" + key + "/quota", cookie, {})[0], 200)  # A second press starts nothing.
            self.assertEqual(started, [(ws, *call)])
            started.clear()

        desktop = self.serve(app.web_panel.Server(0, app.web_panel.Reader(self.ws, False)))
        self.addCleanup(desktop.stop_readers)
        host = f"127.0.0.1:{self.port_number}"
        for path, ws in ((desktop.path, self.ws), (desktop.root + f"p/{b}/", self.second)):
            self.assertEqual(self.http(path + "quota", fields={}, host=host, origin="http://" + host)[0], 200)
            self.assertEqual(started, [(ws, *call)])
            started.clear()

    def test_start_watch_and_restart_on_new_port(self):
        first = self.serve()
        cookie = self.pair()
        with patch.object(app, "launch") as start, patch.object(app, "running", return_value=False):
            with link.store() as data:
                data["auto"] = False
            app.start(self.second)
            self.assertNotIn(self.second, app.projects().values())
            app.web_panel.relay_state.set_enabled(self.second, True)
            app.start(self.second)
            self.assertNotIn(self.second, app.projects().values())
            with link.store() as data:
                data["auto"] = True
            app.start(self.second)
            self.assertEqual(start.call_count, 3)
        second = self.serve()
        self.assertNotEqual(first.server_port, second.server_port)
        self.assertEqual(self.calls[-1][-1], "http://127.0.0.1:" + str(second.server_port))
        self.assertIn(link.project_id(self.second), json.loads(self.http("/projects", cookie)[2]))

    def test_opening_a_panel_puts_the_project_on_the_phone_unless_turned_off(self):
        plain = self.root / "plain"
        plain.mkdir()
        app.start(self.ws)  # Also before the first phone.
        app.start(plain)
        self.assertEqual(app.projects(), {link.project_id(self.ws): self.ws})
        self.serve()
        cookie = self.pair()
        self.assertIs(app.manage(self.ws, {"action": "status"})["auto"], True)
        app.web_panel.relay_state.set_enabled(self.second, True)
        with link.store() as data:
            link.remember(data, self.second, False)  # As written by v4.8.1.
        self.assertIn(self.second, app.projects().values())
        self.assertIsNone(app.manage(self.ws, {"action": "auto"}))
        self.assertIsNone(app.manage(self.ws, {"action": "auto", "on": 0}))
        result = app.manage(self.ws, {"action": "auto", "on": False})
        self.assertEqual((result["auto"], result["shared"]), (False, True))
        self.assertIn(self.second, app.projects().values())  # Nothing disappears from the phone.
        third = self.root / "deep/shop"
        (third / ".orchestration").mkdir(parents=True)
        app.start(third)
        self.assertNotIn(third, app.projects().values())
        self.assertIn(third, app.projects(phone=False).values())
        self.assertFalse(app.manage(third, {"action": "status"})["shared"])
        self.assertTrue(app.manage(third, {"action": "auto", "on": True})["shared"])
        names = json.loads(self.http("/projects", cookie)[2])
        self.assertCountEqual(names.values(), [self.root.name + "/shop", "other", "deep/shop"])

    def test_a_chat_starts_the_phone_only_when_turned_on_and_only_for_the_user(self):
        import hook_events as hook

        payload = {"session_id": "chat", "cwd": str(self.ws)}
        self.serve()
        self.pair(self.second)
        copy = self.root / "copy"
        (copy / ".orchestration").mkdir(parents=True)
        (copy / ".git").write_text("gitdir: elsewhere\n")
        with patch.object(app, "launch") as launch, patch.object(app, "running", return_value=False) as running, \
                patch.object(hook, "_manager_session", return_value=True) as manager:
            hook._start_phone("claude", payload, self.ws)
            self.assertFalse(app.manage(self.ws, {"action": "status"})["start"])  # Off at first.
            launch.reset_mock()
            self.assertIsNone(app.manage(self.ws, {"action": "start", "on": "yes"}))
            self.assertNotIn(self.ws, app.projects().values())
            self.assertTrue(app.manage(self.ws, {"action": "start", "on": True})["start"])
            launch.reset_mock()
            for client in ("claude", "codex", "antigravity"):
                hook._start_phone(client, payload, self.ws)
            self.assertEqual(launch.call_count, 3)
            self.assertIn(self.ws, app.projects().values())
            hook._start_phone("claude", payload, copy)
            self.assertEqual(launch.call_count, 4)
            self.assertNotIn(copy, app.projects(phone=False).values())
            running.return_value = True
            hook._start_phone("claude", payload, self.ws)
            running.return_value = False
            manager.return_value = False  # For example a worker or claude -p.
            hook._start_phone("claude", payload, self.ws)
            manager.return_value = True
            with patch.dict(os.environ, QUEBEE_RELAY_TURN="1"):
                hook._start_phone("claude", payload, self.ws)
            app.manage(self.ws, {"action": "off"})
            hook._start_phone("claude", payload, self.ws)  # No phone is paired.
            self.assertEqual(launch.call_count, 4)

    def test_the_panel_on_the_computer_changes_projects_in_place(self):
        app.start(self.second)
        reader = app.web_panel.Reader(self.ws, False)
        desktop = self.serve(app.web_panel.Server(0, reader))
        self.addCleanup(desktop.stop_readers)
        a, b = map(link.project_id, (self.ws, self.second))
        host = f"127.0.0.1:{self.port_number}"
        own, other = desktop.path, desktop.root + f"p/{b}/"
        self.assertEqual(own, desktop.root + f"p/{a}/")
        self.assertEqual(desktop.projects(), {a: self.ws, b: self.second})
        self.assertEqual(self.http(other, host=host)[2].count(b"<main>"), 1)
        data = json.loads(self.http(other + "data", host=host)[2])
        self.assertEqual((data["project"], data["projects"]), ("other", {a: "shop", b: "other"}))
        item = {"action": "add", "text": "Only here"}

        def send(path, fields, origin="http://" + host):
            return self.http(path, fields=fields, host=host, origin=origin)[0]

        self.assertEqual(send(other + "todo", item, ""), 403)
        self.assertEqual(send(other + "todo", item), 200)
        opened = json.loads(self.http(other + "data", host=host)[2])["todo"]["open"]
        self.assertEqual([row["text"] for row in opened], ["Only here"])
        self.assertFalse(reader.read()["todo"]["open"])
        self.assertEqual(list(desktop.readers), [self.second])  # The own project has its one reader.
        unknown = desktop.root + "p/" + "0" * 16 + "/"
        self.assertEqual(send(unknown + "todo", item), 404)
        self.assertEqual(send(unknown + "phone", {"action": "status"}), 404)
        self.assertEqual(self.http(unknown + "data", host=host)[0], 404)
        self.assertEqual(self.http("/p/" + b + "/data", host=host)[0], 404)  # Never without the token.
        self.assertEqual(self.http(other + "data", host="other.invalid")[0], 403)
        self.assertEqual(send(other + "phone", {"action": "auto", "on": False}), 200)
        self.assertEqual(self.http(other + "history?before=2", host=host)[0], 200)

    def test_a_slow_project_does_not_hold_up_another(self):
        self.serve()
        cookie = self.pair()
        self.pair(self.second)
        started, release = threading.Event(), threading.Event()

        def snapshot(reader, now):
            if reader.workspace == self.ws:
                started.set()
                release.wait(3)
            return {"project": reader.workspace.name}

        def read(ws):
            return self.http(f"/p/{link.project_id(ws)}/data", cookie)[0]

        with patch.object(app.web_panel.Reader, "snapshot", snapshot), ThreadPoolExecutor(2) as pool:
            slow = pool.submit(read, self.ws)
            try:
                self.assertTrue(started.wait(2))
                self.assertEqual(pool.submit(read, self.second).result(2), 200)
            finally:
                release.set()
            self.assertEqual(slow.result(), 200)

    def test_an_open_page_learns_that_there_is_a_newer_one(self):
        server = self.serve()
        cookie = self.pair()
        path = f"/p/{link.project_id(self.ws)}/data"
        status, headers, page = self.http("/", cookie)
        self.assertEqual((status, headers["X-Quebee-Page"]), (200, server.page_id))
        self.assertIn(f' data-phone="{server.page_id}">'.encode(), page)
        self.assertEqual(self.http(path, cookie)[1]["X-Quebee-Page"], server.page_id)
        self.assertEqual(self.http(path, cookie, headers=[("X-Quebee-Page", None)])[0], 404)  # Pages up to v4.9.0 then load "/".

    def test_only_an_older_server_is_replaced(self):
        import hook_events as hook

        mine = app.version_of()
        for data, old in (({}, False), ({"listener": 1}, True), ({"listener": 1, "server": {"port": 2, "version": mine}}, True),
                          ({"listener": 1, "server": {"port": 1, "version": "4.9.0"}}, app.link.auto_update.newer(mine, "4.9.0")),
                          ({"listener": 1, "server": {"port": 1, "version": mine}}, False),
                          ({"listener": 1, "server": {"port": 1, "version": "99.0.0"}}, False)):
            self.assertIs(link.outdated(data), old, data)
        payload = {"session_id": "chat", "cwd": str(self.ws)}
        with link.store() as data:
            data["listener"] = 1
        with patch.object(app, "launch") as launch, patch.object(app, "running", return_value=True) as running, \
                patch.object(hook, "_manager_session", return_value=True) as manager:
            for client in ("claude", "codex", "antigravity"):
                hook._start_phone(client, payload, self.ws)  # Also if the phone does not start with the chat.
            self.assertEqual(launch.call_count, 3)
            running.return_value = False
            hook._start_phone("claude", payload, self.ws)  # A server that was off stays off.
            running.return_value, manager.return_value = True, False
            hook._start_phone("claude", payload, self.ws)
            manager.return_value = True
            with patch.dict(os.environ, QUEBEE_RELAY_TURN="1"):
                hook._start_phone("claude", payload, self.ws)  # It has the sign-in of one account only.
            with link.store() as data:
                data["server"] = {"port": 1, "version": mine}
            hook._start_phone("claude", payload, self.ws)
            self.assertEqual(launch.call_count, 3)
            self.assertEqual(app.projects(), {})

    def test_real_lifetime_lock_and_last_phone_leaving(self):
        ready = Queue()
        self.mock(patch.object(app, "print", create=True, side_effect=lambda line, **kw: ready.put(json.loads(line))))
        secret = link.pair_start(self.ws)
        thread = threading.Thread(target=app.run, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 4)
        self.addCleanup(app.manage, self.ws, {"action": "off"})
        self.assertEqual(ready.get(timeout=4), {"origin": self.origin})
        self.port_number = int(self.calls[-1][-1].rsplit(":", 1)[1])
        self.assertEqual(self.http("/pair", fields={"name": "Tab", "secret": secret})[0], 200)
        app.run()
        self.assertEqual(ready.get(timeout=1), {"origin": self.origin})
        self.assertEqual(len(self.calls), 1)
        app.manage(self.ws, {"action": "remove", "id": link.devices()[0]["id"]})
        thread.join(4)
        self.assertFalse(thread.is_alive())
        self.assertEqual(self.calls[-1][-1], "off")

    def test_desktop_qr_fallback_and_approval(self):
        reader = app.web_panel.Reader(self.ws, False)
        desktop = self.serve(app.web_panel.Server(0, reader))
        path = desktop.path + "phone"
        host = f"127.0.0.1:{self.port_number}"

        def act(action, **fields):
            result = self.http(path, fields=dict(fields, action=action), host=host, origin="http://" + host)
            self.assertEqual(result[0], 200)
            return json.loads(result[2])

        self.assertEqual(self.http(path, fields={"action": "pair"}, host=host)[0], 403)
        with patch.object(app, "launch", return_value={"origin": self.origin}), patch.object(app.qr, "svg", wraps=app.qr.svg) as svg:
            result = act("pair")
            self.assertIn("<svg", result["svg"])
            url = svg.call_args.args[0]
            self.assertTrue(url.startswith(self.origin + "/#pair="))
            self.assertNotIn(desktop.path, url)
            browser = link.pair_finish(url.split("=")[-1], "Browser")
            code = act("code", id=link.device_of(browser)["id"])["code"]
            self.assertRegex(code, r"^\d{8}$")
            self.assertIsNone(link.pair_finish(url.split("=")[-1], "Old"))
            self.assertIsNotNone(link.pair_finish(code, "First"))
            self.assertIsNone(link.device_of(browser))
            self.assertEqual(len(link.devices()), 1)
            self.assertIsNone(link.pair_finish(code, "Again"))
            act("share")
        url = "https://login.tailscale.com/f/serve?node=example"
        problem = link.PhoneError("Open this link to allow HTTPS and Serve in Tailscale. {0}", url)
        with patch.object(app, "launch", return_value=app.error(problem)) as launch:
            result = act("status")
            launch.assert_called_once_with(wait=True)
        self.assertEqual(result["approval"], url)
        self.assertIn("bağlantıyı", result["error"]["tr"])
        self.assertNotIn("hash", json.dumps(result))

    def notices(self, cookie):
        return json.loads(self.http("/notice", cookie)[2])["notices"]

    def test_each_phone_fetches_the_latest_notice_of_each_project_once(self):
        self.serve()
        first, second = self.pair(), self.pair(self.second)
        for i, cookie in enumerate((first, second)):
            self.http("/push", cookie, {"endpoint": f"https://web.push.apple.com/id/{i}"})
        a, b = map(link.project_id, (self.ws, self.second))
        row = web_push.relay_state.post(self.ws, "manager", "question", "Ready?", options=["Yes"])
        web_push.relay_state.save_state(self.ws, phase="running", question=row["id"])
        with link.store() as data:
            for device in data["devices"]:
                device["notice"] = dict(title="shop", body="Ready?", project=a, at=5, question=row["id"], options=["Yes"])
        with patch.object(web_push, "send"):
            web_push.deliver("Quebee · other", "Old", 2, cwd=self.second)
            web_push.deliver("Quebee · other", "New", 4, cwd=self.second)
            web_push.deliver("Quebee · shop", "Late", 1, cwd=self.ws)
            web_push.deliver("Quebee", "General", 3)
            notices = {n["project"]: n for n in self.notices(first)}
            self.assertEqual({k: n["body"] for k, n in notices.items()}, {a: "Ready?", b: "New", None: "General"})
            self.assertEqual(notices[a]["options"], ["Yes"])
            web_push.deliver("Quebee · other", "Late", 3, cwd=self.second)
            again = json.loads(self.http("/notice", first)[2])  # For a push that came together with the last one.
            self.assertEqual((again["project"], [n["body"] for n in again["notices"]]), (a, ["Ready?"]))
            self.assertEqual({n["project"]: n for n in self.notices(second)}, notices)
            web_push.deliver("Quebee · shop", "Gone", 6, cwd=self.ws)
            with link.store() as data:
                del data["projects"][a]
            self.assertEqual([n["body"] for n in self.notices(first)], ["New"])
            web_push.deliver("Quebee · other", "Still here", 7, cwd=self.second)
            self.assertNotIn("Gone", link._path().read_text())

    def test_a_slow_sender_keeps_notices_for_a_newly_shared_project(self):
        self.serve()
        cookie = self.pair()
        self.http("/push", cookie, {"endpoint": "https://web.push.apple.com/id/1"})

        def conversation(ws, limit=None):
            if ws == self.ws:
                with link.store() as data:
                    link.remember(data, self.second, True)
                web_push.deliver("Quebee · other", "New project", 2, cwd=self.second)
            return {}, [], {1: dict(id=1, text="First project")}

        with patch.object(web_push.relay_state, "conversation", conversation):
            web_push.deliver("Quebee · shop", "First project", 1, 1, cwd=self.ws)
            self.assertCountEqual([n["body"] for n in self.notices(cookie)], ["First project", "New project"])

    def test_a_question_reaches_the_phone_when_the_chat_cannot_be_read(self):
        self.serve()
        cookie = self.pair()
        self.http("/push", cookie, {"endpoint": "https://web.push.apple.com/id/1"})
        with patch.object(web_push.relay_state, "conversation", side_effect=OSError("busy")):
            web_push.deliver("Quebee · shop", "Which color?", 1, 1, cwd=self.ws)
            notice, = self.notices(cookie)
        self.assertEqual((notice["body"], notice.get("options")), ("Which color?", None))

    def test_subfolder_and_same_name_use_the_right_question(self):
        twin = self.second / self.ws.name
        inner = twin / "src"
        inner.mkdir(parents=True)
        device = link.device_of(link.pair_finish(link.pair_start(twin), "Phone"))["id"]
        with link.store() as data:
            link.remember(data, self.ws, True)
        web_push.subscribe(device, "https://web.push.apple.com/id/1")
        store = web_push.relay_state
        row = store.post(twin, "manager", "question", "Ready?", options=["Yes", "No"])
        store.save_state(twin, phase="running", question=row["id"])
        with patch.object(web_push.Path, "cwd", return_value=inner), patch.object(web_push, "send") as send:
            web_push.deliver("Quebee · shop", "Ready?", 1, row["id"])
            web_push.deliver("Quebee", "Ready?", 2, row["id"])
            web_push.deliver("Quebee", "Update", 3)
            notice = web_push.take(device)
            self.assertEqual(notice["project"], link.project_id(twin))
            self.assertEqual(notice["options"], row["options"])
            send.assert_called_once_with(device)

    def test_approval_options_only_for_actions_that_can_be_approved_here(self):
        self.serve()
        cookie = self.pair()
        self.http("/push", cookie, {"endpoint": "https://web.push.apple.com/id/1"})
        row = dict(id=7, text="Allow `this`?", options=["Allow", "No"], approve={"do": "commit"}, tr="`Buna` izin ver?")
        conversation = ({}, [], {5: dict(id=5, text="Color?"), 7: row})
        with patch.object(web_push.relay_state, "conversation", return_value=conversation):
            web_push.deliver("Quebee · shop", "Buna izin ver?", 1, 7, cwd=self.ws)
            notice, = self.notices(cookie)
            self.assertEqual((notice["question"], notice["options"], notice["approval"]), (7, row["options"], True))
            web_push.deliver("Quebee · shop", "Other news", 2, cwd=self.ws)
            self.assertEqual(self.notices(cookie)[0]["options"], row["options"])
            for at, action in enumerate(("push", "release"), 3):
                conversation[2][at + 5] = dict(row, id=at + 5, approve={"do": action})
                web_push.deliver("Quebee · shop", "Allow this?", at, at + 5, cwd=self.ws)
                self.assertNotIn("options", self.notices(cookie)[0])

    def test_a_late_notice_is_dropped_after_an_answer_or_close(self):
        store = web_push.relay_state
        device = link.device_of(link.pair_finish(link.pair_start(self.ws), "Phone"))["id"]
        web_push.subscribe(device, "https://web.push.apple.com/id/1")
        row = store.post(self.ws, "manager", "question", "Which color?", options=["Blue", "Red"])
        with patch.object(web_push, "send") as send:
            web_push.deliver("Quebee · shop", "Other news", 1, cwd=self.ws)
            for at, question in enumerate((None, row["id"]), 2):
                with self.subTest(question=question):
                    store.save_state(self.ws, phase="running", question=question)
                    if question:
                        store.post(self.ws, "user", "answer", "Red", to=question)
                    web_push.deliver("Quebee · shop", "Which color?", at, row["id"], cwd=self.ws)
                    self.assertEqual(web_push.take(device)["body"], "Other news")
            send.assert_called_once_with(device)

    def test_an_answer_can_arrive_while_the_phone_is_offline(self):
        store = web_push.relay_state
        device = link.device_of(link.pair_finish(link.pair_start(self.ws), "Phone"))["id"]
        web_push.subscribe(device, "https://web.push.apple.com/id/1")
        row = store.post(self.ws, "manager", "question", "Which color?", options=["Blue", "Red"])
        store.save_state(self.ws, phase="running", question=row["id"])
        with patch.object(web_push, "send") as send:
            web_push.deliver("Quebee · shop", "Which color?", 1, row["id"], cwd=self.ws)
            send.assert_called_once_with(device)
        store.post(self.ws, "user", "answer", "Red", to=row["id"])
        self.assertEqual(web_push.take(device), {"notices": []})

    def test_a_notice_carries_the_options_of_the_open_question(self):
        self.serve()
        cookie = self.pair()
        self.http("/push", cookie, {"endpoint": "https://web.push.apple.com/id/1"})
        store = app.web_panel.relay_state
        store.set_enabled(self.ws, True)
        row = store.post(self.ws, "manager", "question", "Which `color`?", options=["Blue", "Red"])
        store.save_state(self.ws, phase="running", question=row["id"])
        with patch.object(web_push.Path, "cwd", return_value=self.ws):
            web_push.deliver("Quebee", "Which color?", 1, row["id"])
            notice, = self.notices(cookie)
            self.assertEqual((notice["question"], notice["options"]), (row["id"], ["Blue", "Red"]))
            answer = {"action": "answer", "to": row["id"], "text": "Red"}
            with patch.object(app.web_panel.Reader, "start_relay"):
                path = f"/p/{link.project_id(self.ws)}/relay"
                self.assertEqual(self.http(path, cookie, answer)[0], 200)
                self.assertEqual(self.http(path, cookie, answer)[0], 400)
            self.assertEqual(store.chat(self.ws)[-1]["text"], "Red")
            web_push.deliver("Quebee", "Another manager took over.", 2)
        self.assertNotIn("options", self.notices(cookie)[0])

    def test_notification_child_redaction_empty_push_and_offline_delivery(self):
        self.serve()
        cookies = [self.pair(), self.pair(self.second)]
        for i, cookie in enumerate(cookies):
            self.assertEqual(self.http("/installed", cookie, {})[0], 200)
            self.assertEqual(self.http("/push", cookie, {"endpoint": f"https://web.push.apple.com/id/{i}"})[0], 200)
        with patch.object(notify, "command", return_value=None), patch.object(subprocess, "Popen") as child:
            self.assertFalse(notify.send("Quebee · other", "password=secret123", cwd=self.second))
            self.assertEqual(child.call_args.kwargs["cwd"], self.second)
            self.assertEqual(child.call_count, 1)
            self.assertFalse(self.push.called)
            env = child.call_args.kwargs["env"]
            self.assertNotIn("secret123", env["QUEBEE_NOTIFY_BODY"])
        self.push.return_value.request.side_effect = [OSError("offline"), None]
        web_push.deliver(env["QUEBEE_NOTIFY_TITLE"], env["QUEBEE_NOTIFY_BODY"], int(env["QUEBEE_NOTIFY_AT"]), cwd=child.call_args.kwargs["cwd"])
        self.assertEqual([c.args[2] for c in self.push.return_value.request.call_args_list], [b"", b""])
        for cookie in cookies:
            notice, = self.notices(cookie)
            self.assertEqual(notice["project"], link.project_id(self.second))
            self.assertEqual((notice["title"], notice["body"]), (self.second.name, "[REDACTED]"))
        devices = app.manage(self.ws, {"action": "status"})["devices"]
        self.assertTrue(all(d["installed"] and d["notices"] for d in devices))
        self.assertNotIn("secret123", link._path().read_text())


# The real functions ask Tailscale.
TAILSCALE = """

def tailscale():
    return "invented"


def _run(program, *args):
    file = config_dir() / "tailscale.json"
    if args[0] == "status":
        return {"BackendState": "Running", "Self": {"DNSName": "pc.tail1.ts.net."}}
    if args[:2] == ("serve", "status"):
        return json.loads(file.read_text()) if file.exists() else {}
    web = {"TCP": {"17443": {"HTTPS": True}}, "Web": {"pc.tail1.ts.net:17443": {"Handlers": {"/": {"Proxy": args[-1]}}}}}
    file.write_text("{}" if args[-1] == "off" else json.dumps(web))
    return {}
"""


class UpdateTests(unittest.TestCase):
    """Real servers from a copy of the files that changes like in an update."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home = Path(folder.name).resolve()
        change = patch.dict(os.environ, HOME=str(home), USERPROFILE=str(home), XDG_CONFIG_HOME=str(home / "config"),
                            QUEBEE_RELAY_HOME=str(home / "relay"), ORCHESTRATION_SHARED_QUOTA=str(home / "quota.json"))
        change.start()
        self.addCleanup(change.stop)
        self.scripts = home / "skills/qb-benchmarks/scripts"
        shutil.copytree(app.HERE.parent, self.scripts.parent, ignore=shutil.ignore_patterns("__pycache__"))
        (self.scripts.parent / "VERSION").write_text("9.9.9")
        with (self.scripts / "phone_link.py").open("a", encoding="utf-8") as stream:
            stream.write(TAILSCALE)
        server = self.scripts / "phone_server.py"
        server.write_text(server.read_text(encoding="utf-8").replace("SETTLED = 5 ", "SETTLED = 1 "), encoding="utf-8")
        with link.store() as data:
            data["devices"] = [dict(id="a" * 32, name="Phone", hash="b" * 64)]
        self.addCleanup(self.wait, lambda: not app.running())
        self.addCleanup(self.leave)

    def leave(self):
        with link.store() as data:
            data["devices"] = []

    def start(self):
        result = subprocess.run([sys.executable, "-B", "-c", "import sys; sys.path.insert(0, sys.argv[1]); import phone_server as p\n"
                                 "print(p.json.dumps(p.launch(wait=True)))", str(self.scripts)], capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual(json.loads(result.stdout or "{}"), {"origin": "https://pc.tail1.ts.net:17443"}, result.stderr)
        return self.listener()

    def listener(self):
        with link.store() as data:
            return data.get("listener")

    def worker(self):
        port = self.listener()
        with link.store() as data:
            host = data["serve"]["address"]
        with closing(HTTPConnection("127.0.0.1", port, timeout=5)) as conn:
            conn.request("GET", "/worker.js", headers={"Host": host})
            response = conn.getresponse()
            return response.status, response.read()

    def wait(self, test, seconds=30):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            with suppress(OSError):
                if test():
                    return True
            time.sleep(0.05)
        return False

    def test_an_update_reaches_a_running_server(self):
        first = self.start()
        self.assertEqual(self.start(), first)  # The same version stays.
        worker = self.scripts / "phone_worker.js"
        worker.write_bytes(worker.read_bytes() + b"// next\n")
        self.assertTrue(self.wait(lambda: self.worker()[1].endswith(b"// next\n")))
        second = self.listener()
        self.assertNotEqual(first, second)
        # A new server that cannot start does not take the phone away.
        server = self.scripts / "phone_server.py"
        good = server.read_bytes()
        server.write_bytes(b"broken(")
        time.sleep(5)
        self.assertEqual((self.listener(), self.worker()[0]), (second, 200))
        server.write_bytes(good)
        self.assertTrue(self.wait(lambda: self.listener() != second and self.worker()[0] == 200))

    def test_a_server_from_before_the_update_is_replaced(self):
        first = self.start()
        with link.store() as data:
            del data["server"]  # As with v4.9.0.
        second = self.start()
        self.assertNotEqual(first, second)
        self.assertEqual(self.worker()[0], 200)
        with self.assertRaises(OSError), closing(HTTPConnection("127.0.0.1", first, timeout=5)) as conn:
            conn.connect()


@unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
class PageTests(unittest.TestCase):
    def node(self, source):
        script = "const assert=require('node:assert/strict');\n(async()=>{\n" + source + "\n})();"
        result = subprocess.run(["node", "-"], input=script, capture_output=True, encoding="utf-8", timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr[-1500:])

    def page(self, setup, checks, *, pairing=False):
        code = re.search(r"<script[^>]*>(.*)</script>", panel.PAGE.read_text(encoding="utf-8"), re.S)[1]
        if pairing:
            code = code.split("// Panel only")[0] + "showPairing();"
        data = app.web_panel.Reader(None, True).snapshot(panel.base.NOW)
        data["demo"] = False
        browser = panel.BROWSER.replace("const fetch=", "let fetch=")
        self.node('const LANG="en", DATA=' + json.dumps(data) + ";\n" + browser + """
            const reply=(status,result)=>({status,ok:status===200,headers:{get:name=>name==="X-Quebee-Page" ? null : "application/json"},json:async()=>result});
            const history={replaceState(...args){sent.push(args);location.hash=""}};
            location.pathname="/"; location.search="";
            location.replace=path=>sent.push(path);
            """ + setup + "\n" + code + "\nawait tick(); await tick();\n" + checks)

    def test_a_newer_page_waits_until_no_text_can_be_lost(self):
        self.page("""
            let reloads=0; location.reload=()=>reloads++;
        """, """
            let fields=[]; document.activeElement=null;
            document.querySelectorAll=()=>fields;
            const offer=id=>{newerPage=id; loadNewer(); return reloads}, field=(value,chat)=>({value,type:"text",closest:()=>chat});
            assert.equal(offer(null),0);
            assert.equal(offer(pageId),0);
            fields=[field("half a task",null)]; assert.equal(offer("b"),0);
            fields=[]; document.activeElement={matches:()=>true}; assert.equal(offer("b"),0);
            document.activeElement=null; relaySending=true; assert.equal(offer("b"),0);
            relaySending=false; fields=[field("kept by the chat",{})]; assert.equal(offer("b"),1);
            assert.equal(offer("b"),1);  // Never again and again.
            assert.equal(offer("c"),2);
        """)

    def test_api_key_clears_before_reply_and_cost_precedes_trial(self):
        self.page("""
            DATA.api={providers:{DeepSeek:"provider.example"},accounts:[],store:"file"};
            Node.prototype.querySelectorAll=function(s){return this.all().filter(n=>n.matches(s))};
            Node.prototype.replaceChildren=function(...nodes){this.textContent="";this.append(...nodes)};
        """, """
            await press("add-api");
            assert.ok(text().includes("0600"));
            const password=body.all().find(n=>n.type==="password");
            password.value="invented";
            answer=[true,{draft:"ticket",models:[],status:401,unit:"USD"}];
            find("api-next").onclick();
            assert.ok(!password.value);
            await tick();
            assert.ok(sent[0][0]==="api" && sent[0][1].key==="invented");
            assert.ok(text().includes("did not accept the key"));
            assert.ok(find("api-missing").hidden);  // Without a list, the field is open.
            const [model,nickname]=body.all().filter(n=>n.type==="text");
            model.value="demo"; nickname.value=" Mine ";
            const limit=body.all().find(n=>n.type==="number"), open=body.all().find(n=>n.type==="checkbox");
            limit.valueAsNumber=8;
            answer=[true,{missing:["demo"]}];
            await press("api-next");
            assert.ok(sent[1][1].unit==="USD" && sent[1][1].name==="Mine" && text().includes("No price found for demo"));
            limit.valueAsNumber=20000;
            answer=[true,{low:true,estimate:"12000"}];
            await press("api-next");
            assert.ok(sent[2][1].unit==="tokens" && sent[2][1].limit===20000);
            open.checked=true; open.onchange();
            assert.ok(body.all().find(n=>n.childNodes?.includes(limit)).hidden);
            answer=[true,{quote:"reviewed",estimate:"0.015",models:["demo","other"],unlisted:["other"]}];
            await press("api-next");
            assert.ok(text().includes("Paid trials") && text().includes("0.015") && text().includes("none"));
            assert.ok(sent.length===4 && sent[3][1].action==="review" && sent[3][1].limit===null);
            assert.ok(text().includes("other · not in the provider's list"));
            answer=[true,{models:["demo"],failed:[{model:"other",en:"Unknown name.",tr:"Bilinmeyen ad."}]}];
            await press("api-next");
            assert.ok(text().includes("Added · demo") && text().includes("other · not added · Unknown name."));
            assert.ok(sent[4][1].action==="try" && !JSON.stringify(sent.slice(1)).includes("invented"));
            assert.ok(!JSON.stringify(stored).includes("invented"));
        """)

    def test_api_model_suggestions_and_continue(self):
        self.page("""
            DATA.api={providers:{DeepSeek:"provider.example"},accounts:[],store:"file"};
            Node.prototype.querySelectorAll=function(s){return this.all().filter(n=>n.matches(s))};
            Node.prototype.replaceChildren=function(...nodes){this.textContent="";this.append(...nodes)};
        """, """
            await press("add-api");
            body.all().find(n=>n.type==="password").value="invented";
            answer=[true,{draft:"ticket",models:["deep-seek/one","DeepSeek-2","glm-4","glm-4-air"],status:200,unit:"tokens"}];
            await press("api-next");
            await press("api-missing");
            const field=body.all().find(n=>n.type==="text"), checks=body.all().filter(n=>n.type==="checkbox");
            body.all().find(n=>n.type==="number").valueAsNumber=20000;
            field.value="DeepSeek"; field.oninput();
            assert(find("suggest-deep-seek/one") && find("suggest-DeepSeek-2") && !find("suggest-glm-4"));
            await press("api-next");
            assert(text().includes("Choose one of these models.") && sent.length===1);
            await press("suggest-deep-seek/one");
            assert(checks[0].checked && !field.value && !find("suggest-DeepSeek-2"));
            field.value="G.L.M4, unknown"; field.oninput();
            answer=[true,{quote:"reviewed",estimate:"5000",models:["deep-seek/one","glm-4","unknown"],unlisted:["unknown"]}];
            await press("api-next");
            assert(checks[2].checked);
            assert.deepEqual(sent[1][1].models,["deep-seek/one","glm-4","unknown"]);
            assert(text().includes("unknown · not in the provider's list"));
        """)

    def test_desktop_token_leaves_history_and_survives_reload(self):
        for reload in (False, True):
            self.page("""
                const token="/"+ "a".repeat(43) + "/";
                location.pathname=token;
                location.hash="";
                const routes=[];
                const original=fetch;
                fetch=async(route,options)=>{routes.push(route);return original("data",options)};
                """ + ('stored["qb-panel"]=token; location.pathname="/panel/";' if reload else ""), """
                assert.equal(stored["qb-panel"],token);
                assert.equal(routes[0],token+"data");
                """ + ("" if reload else 'assert.equal(sent[0][2],"/panel/");'))

    def test_camera_fragment_is_removed_then_exchanged_only_by_post(self):
        self.page("""
            document.documentElement.setAttribute("data-phone","");
            location.hash="#pair="+"a".repeat(32);
            navigator.userAgent="Safari iPhone";
            fetch=async(route,options)=>{
              sent.push([route,options.method,options.body]);
              return reply(route==="/projects"?401:200,{});
            };
        """, """
            assert.deepEqual(sent[0],[null,"","/"]);
            assert.equal(sent[1][0],"/projects");
            assert.deepEqual(sent[2],["/pair","POST",JSON.stringify({secret:"a".repeat(32),name:"iPhone"})]);
            assert.equal(sent[3],"/");
        """, pairing=True)

    def test_chat_project_switch_and_permission_only_on_tap(self):
        self.page("""
            document.documentElement.setAttribute("data-phone","");
            DATA.api={providers:{DeepSeek:"provider.example"},accounts:[],store:"file"};
            location.search="?chat=0123456789abcdef";
            const Notification=window.Notification={permission:"default",requestPermission:async()=>{sent.push("tap");return "granted"}};
            window.PushManager={};
            navigator.serviceWorker={addEventListener:()=>{},register:async()=>{},ready:Promise.resolve({active:{
              postMessage(text,ports){sent.push(text);ports[0].postMessage(true);ports[0].close()}
            }})};
            fetch=async(route,options)=>{
              sent.push(route);
              return reply(200,route==="/projects"?{"0123456789abcdef":"Shop","aaaaaaaaaaaaaaaa":"Book"}:structuredClone(DATA));
            };
        """, """
            assert.equal(tab,"chat");
            assert(sent.includes("/installed"));
            assert(sent.includes("/p/0123456789abcdef/data"));
            assert(!sent.includes("tap"));
            assert(!find("notices"));
            go("general");
            assert(!find("add-api") && !shortcuts().includes("api"));
            go("settings");
            assert(find("notices"));
            await press("notices");
            assert.deepEqual(sent.slice(-2),["tap","subscribe"]);
            Object.assign(data.relay.candidates[0],{api:true,on:false,label:"My API"});
            go("managers");
            assert(text().includes("My API") && text().includes("Costs money") && !find("add-api"));
            assert(!find("phone-off"));
            find("project").oninput({target:{value:"aaaaaaaaaaaaaaaa"}});
            assert.equal(sent.at(-1),"/?chat=aaaaaaaaaaaaaaaa");
        """)

    def test_settings_and_keyboard_keep_the_project_draft(self):
        self.page("""
            document.documentElement.setAttribute("data-phone","");
            document.cookie="quebee_theme=light";
            fetch=async route=>reply(200,route==="/projects"?{"0123456789abcdef":"Shop","aaaaaaaaaaaaaaaa":"Book"}
              :structuredClone(DATA));
        """, """
            const rootNode=document.documentElement, hidden=()=>rootNode.hasAttribute("data-typing");
            assert.equal(rootNode.getAttribute("data-theme"),"light");
            const field=find("relay-text");
            field.focus(); listeners.focusin({target:field});
            assert(!hidden());
            field.value="Later"; field.oninput({target:field});
            innerHeight=340; listeners.resize(); await load();
            assert(hidden()); assert.equal(find("relay-text"),field);
            innerHeight=600; listeners.resize(); assert(!hidden());
            listeners.focusin({target:field}); listeners.focusout({target:field}); assert(!hidden());
            go("settings");
            assert(find("settings-project")); assert(!find("phone-pair"));
            await press("appearance-dark");
            assert.match(document.cookie,/quebee_theme=dark/);
            assert.equal(rootNode.getAttribute("data-theme"),"dark");
            await press("language-tr");
            assert.match(document.cookie,/quebee_lang=tr/);
            assert(text().includes("Görünüm"));
            await press("settings-back");
            assert.equal(find("relay-text").value,"Later");
        """)

    def test_an_unsent_text_belongs_to_its_project_also_from_the_home_screen(self):
        opened = """
            document.documentElement.setAttribute("data-phone","");
            stored["quebee-draft-0123456789abcdef"]='["For the shop",null]';
            stored["quebee-draft-aaaaaaaaaaaaaaaa"]='["For the book",null]';
            location.search="%s";
            fetch=async route=>reply(200,route==="/projects"?{"0123456789abcdef":"Shop","aaaaaaaaaaaaaaaa":"Book"}
              :route==="/notice"?{project:"aaaaaaaaaaaaaaaa"}:structuredClone(DATA));
        """
        for search, text, key in (("", "For the shop", "0123456789abcdef"), ("?chat=last", "For the book", "aaaaaaaaaaaaaaaa"),
                                  ("?chat=aaaaaaaaaaaaaaaa", "For the book", "aaaaaaaaaaaaaaaa")):
            with self.subTest(search=search):
                self.page(opened % search, f"""
                    go("chat"); const field=find("relay-text"); assert.equal(field.value,"{text}");
                    field.value="Longer"; field.oninput({{target:field}});
                    assert.equal(JSON.parse(stored["quebee-draft-{key}"])[0],"Longer");
                    assert.equal(Object.keys(stored).length,2);
                """)

    def test_phone_history_uses_the_open_project(self):
        self.page("""
            document.documentElement.setAttribute("data-phone","");
            location.search="?chat=0123456789abcdef";
            const row=DATA.relay.chat[1];
            DATA.relay.chat=Array.from({length:200},(_,i)=>({...row,id:i+3}));
            DATA.relay.question=DATA.relay.approval=null;
            flowHeight=20000;
            fetch=async route=>{
              sent.push(route);
              if (route==="/projects") return reply(200,{"0123456789abcdef":"Shop"});
              if (route.endsWith("history?before=3")) return reply(200,{chat:[row],more:false});
              return reply(200,structuredClone(DATA));
            };
        """, """
            flowTop=0; listeners.scroll({target:$(".flow")}); await tick();
            assert.equal(sent.at(-1),"/p/0123456789abcdef/history?before=3");
            assert(find("message-2"));
        """)

    def test_desktop_project_switch_keeps_the_page_and_the_setting_is_a_switch(self):
        self.page("""
            const token="/"+"a".repeat(43)+"/";
            location.pathname=token+"p/0123456789abcdef/";
            location.hash="";
            DATA.projects={"0123456789abcdef":"Shop","aaaaaaaaaaaaaaaa":"Book"};
            const original=fetch;
            fetch=async(route,options)=>original(route.split("/").at(-1),options);
            answer=[true,{ready:true,shared:false,auto:false,start:false,devices:[{id:"a",name:"iPhone"}]}];
        """, """
            assert.equal(stored["qb-panel"],token+"p/0123456789abcdef/");
            assert.equal(find("project").value,"0123456789abcdef");
            go("settings"); await tick(); await tick();
            assert(find("phone-share"));
            assert(!text().includes("open its panel once"));
            assert.equal(find("phone-auto").getAttribute("aria-checked"),"false");
            await press("phone-auto");
            assert.deepEqual(sent.at(-1),["phone",{action:"auto",on:true}]);
            assert(text().includes("turn on “Start with my chat”"));
            answer[1].start=true;
            await press("phone-start");
            assert.deepEqual(sent.at(-1),["phone",{action:"start",on:true}]);
            assert.equal(find("phone-start").getAttribute("aria-checked"),"true");
            assert(!text().includes("turn on “Start"));
            go("chat");
            find("project").oninput({target:{value:"0123456789abcdef"}});
            assert.equal(sent.at(-1)[0],"phone");
            find("project").oninput({target:{value:"aaaaaaaaaaaaaaaa"}});
            assert.equal(sent.at(-1),token+"p/aaaaaaaaaaaaaaaa/#chat");
            data.projects=choices={"0123456789abcdef":"Shop"};
            go("settings");
            assert(text().includes("open its panel once"));
        """)

    def test_a_new_user_sees_one_step_at_a_time_and_then_one_suggestion_a_day(self):
        self.page("""
            DATA.guide={new:true,reading:false,profile:false,job:false,phone:false};
            const groups=DATA.groups; DATA.groups={};
            DATA.relay.enabled=DATA.relay.handover=false; DATA.relay.phase="off";
            const jar={};
            Object.defineProperty(document,"cookie",{get:()=>Object.entries(jar).map(row=>row.join("=")).join("; "),
              set:line=>{const [key,value]=line.split(";")[0].split("="); jar[key]=value}});
            let written; navigator.clipboard={writeText:async value=>{written=value}};
        """, """
            assert(text().includes("0 / 3") && text().includes("Sign in to one AI app"));
            assert(text().includes("One is enough") && !text().includes("Open a new chat in this project"));
            data.guide.reading=true; render(); assert(!text().includes("0 / 3")); data.guide.reading=false;
            data.groups=groups; render();
            assert(text().includes("1 / 3") && text().includes("Open a new chat in this project"));
            const copies=body.all().filter(n=>n.key?.startsWith("copy-"));
            assert.equal(copies.length,Object.keys(groups).length);
            await press(copies[0].key);
            assert(written.startsWith("/qb-opus Set up Quebee") && written.includes("Look at the project first"));
            assert(text().includes("Copied"));
            data.guide.empty=true; render(); assert(text().includes("ask me what I want to build")); data.guide.empty=false;
            data.guide.profile=true; render();
            assert(text().includes("2 / 3") && text().includes("Start small"));
            data.guide.empty=true; render();
            assert(text().includes("Make a plan together") && !text().includes("small bug")); data.guide.empty=false; render();
            data.guide.new=false; render(); assert(!text().includes("2 / 3")); data.guide.new=true; render();
            await press("guide-hide");
            assert(!text().includes("2 / 3"));
            assert(text().includes("Suggestion"));
            data.guide.job=true; render();
            assert(text().includes("Go on when your quota ends") && !text().includes("Manage from your phone"));
            await press("tip-later");
            assert(!text().includes("Suggestion"));  // Not two on one day.
            assert.equal(jar.quebee_seen,"start.relay");
            jar.quebee_tip=1; render();
            assert(text().includes("Suggestion") && !text().includes("Go on when your quota ends"));
            jar.quebee_tips="off"; render();
            assert(!text().includes("Suggestion"));
            go("settings"); await press("open-guide");
            for (const words of ["What you can do","Go on when your quota ends","Manage from your phone","All features"]) assert(text().includes(words));
            await press("tips"); assert.match(document.cookie,/quebee_tips=on/);
            lang="tr"; render(); assert(text().includes("Neler yapabilirsin")); lang="en";
            await press("guide-back"); assert.equal(tab,"settings");
            go("guide"); listeners.keydown({key:"Escape",target:body,preventDefault(){}}); assert.equal(tab,"settings");
            data.guide=null; go("general"); assert(!text().includes("Suggestion"));
        """)

    def test_a_new_phone_starts_with_its_own_steps_until_they_are_done(self):
        for android, relay, search, starts in ((False, False, "", True), (True, False, "", True), (False, True, "", False),
                                               (False, False, "?chat=0123456789abcdef", False)):
            with self.subTest(android=android, relay=relay, search=search):
                self.page(f"""
                    document.documentElement.setAttribute("data-phone","");
                    location.search="{search}";
                    navigator.userAgent={'"Android"' if android else '"iPhone"'};
                    navigator.standalone=false;
                    DATA.relay.enabled={str(relay).lower()};
                    fetch=async route=>reply(200,route==="/projects"?{{"0123456789abcdef":"Shop"}}:structuredClone(DATA));
                """, f"""
                    assert.equal(tab,{'"welcome"' if starts else '"chat"'});
                    if (tab==="welcome") {{
                      assert(text().includes("Your phone is connected") && text().includes("Turn on the chat"));
                      assert(!find("open-guide"));
                      data.relay.enabled=true; render(); assert(text().includes("Your phone is ready"));
                      await press("welcome-done"); assert.equal(tab,"chat"); assert.match(document.cookie,/quebee_seen=welcome/);
                    }}
                """)

    def test_desktop_approval_link_and_steps_in_both_languages(self):
        self.page("""
            const approval="https://login.tailscale.com/f/serve?node=example";
            answer=[true,{devices:[],error:{en:"Approve "+approval,tr:"Onayla "+approval},approval}];
        """, """
            go("settings"); await tick();
            assert(text().includes("Connected phones"));
            assert.equal($("main a").href,approval);
            assert.equal($("main a").rel,"noopener noreferrer");
            await press("language-tr");
            assert(text().includes("Bağlı telefonlar"));
            assert(text().includes("Onayla"));
            answer=[true,{ready:true,shared:true,devices:[{id:"a",name:"iPhone",installed:true,notices:true}]}];
            await managePhone();
            assert.equal((text().match(/✓/g)||[]).length,5);
            assert(find("remove-a"));
        """)

    def worker(self, checks):
        worker = (app.HERE / "phone_worker.js").read_text(encoding="utf-8")
        self.node("""
            const events={}, notices=[], calls=[], actions=[], old=[], shown=[];
            let offline=false, status=200, news={title:"News",body:"Read",project:"0123456789abcdef"};
            const manager={getSubscription:async()=>({options:{applicationServerKey:Uint8Array.of(0)},
              unsubscribe:async()=>actions.push("drop")}),
              subscribe:async options=>{actions.push(Array.from(options.applicationServerKey));return {endpoint:"new"}}};
            const self={navigator:{language:"en"},addEventListener:(name,fn)=>events[name]=fn,
              registration:{showNotification:(...args)=>{shown.push(["show",args[1].tag]);notices.push(args)},
                getNotifications:async({tag})=>old.filter(row=>row.tag===tag),pushManager:manager},
              clients:{matchAll:async()=>[],openWindow:path=>actions.push(path)}};
            const fetch=async(path,options)=>{
              if(offline) throw Error("offline");
              calls.push([path,options]);
              return {ok:status===200,status,json:async()=>path==="/notice"?news:{key:"AQI"}};
            };
            """ + worker + """
            let done;
            const waitUntil=p=>done=p;
            async function push() {
              events.push({waitUntil});await done;
              return {title:notices.at(-1)[0],...notices.at(-1)[1],close(){}};
            }
            async function click(notification,action="") {
              events.notificationclick({waitUntil,action,notification});await done;
            }
        """ + checks)

    def test_worker_replaces_the_older_notice_itself(self):
        self.worker("""
            const tag="qb-0123456789abcdef";
            for (const name of [tag,"qb-other"]) old.push({tag:name,close:()=>shown.push(["close",name])});
            assert.equal((await push()).silent,false);
            news={...news,shown:true};
            assert.equal((await push()).silent,true);  // Nothing new: the last notice again, without a sound.
            assert.deepEqual(shown,[["close",tag],["show",tag],["close",tag],["show",tag]]);
        """)

    def test_worker_offline_push_click_and_vapid_change(self):
        self.worker("""
            offline=true;
            events.push({waitUntil});await done;
            assert.equal(notices[0][1].body,"Quebee has news for you");
            events.fetch({request:{mode:"navigate"},respondWith:waitUntil});
            const page=await (await done).text();
            assert.match(page,/The computer cannot be reached/);assert.match(page,/Try again/);
            assert.match(page,/Tailscale/);assert.match(page,/prefers-color-scheme:dark/);
            self.navigator.language="tr-TR";
            events.fetch({request:{mode:"navigate"},respondWith:waitUntil});
            assert.match(await (await done).text(),/Bilgisayara ulaşılamıyor.*Tekrar dene/s);
            self.navigator.language="en";
            offline=false;
            events.push({waitUntil});await done;
            assert.equal(notices.length,2);assert.equal(notices[1][1].body,"Read");
            assert.equal(notices[1][1].icon,"/quebee-192.png");
            assert.equal(calls[0][1].credentials,"same-origin");assert.equal(calls[0][1].cache,"no-store");
            events.notificationclick({waitUntil,notification:{...notices[1][1],close(){}}});await done;
            events.pushsubscriptionchange({waitUntil});await done;
            assert.deepEqual(actions,["/?chat=0123456789abcdef","drop",[1,2]]);
            assert.deepEqual(JSON.parse(calls.at(-1)[1].body),{endpoint:"new"});
        """)

    def test_worker_tags_and_focus_without_navigation(self):
        self.worker("""
            const first=news, second={...first,project:"aaaaaaaaaaaaaaaa"};
            news={notices:[first,second,{...first,project:null}]};
            await push();
            const tags=notices.map(([,n])=>n.tag);
            assert.equal(new Set(tags).size,3);
            news={notices:[first]};
            const current=await push();
            assert.equal(current.tag,tags[0]);
            news={notices:[]};
            assert.equal((await push()).body,"Quebee has news for you");
            const other={url:"https://phone/?chat="+second.project,navigate:async path=>actions.push(path)};
            const same={url:"https://phone/?chat="+first.project,focus:()=>actions.push("focus")};
            self.clients.matchAll=async()=>[other,same];
            await click(current);
            same.url="https://phone/";
            same.postMessage=(data,[port])=>{
              assert.deepEqual(data,{type:"quebee-chat",project:first.project});
              port.postMessage(true);port.close();
            };
            await click(current);
            self.clients.matchAll=async()=>[other];
            other.navigate=async path=>{actions.push(path);return same};
            await click(current);
            assert.deepEqual(actions,["focus","focus","/?chat="+first.project,"focus"]);
        """)

    def test_worker_answer_and_failed_answer_tap(self):
        self.worker("""
            // iPhone has no maxActions. Android shows up to two buttons.
            news={title:"shop",body:"Color?",project:"0123456789abcdef",question:7,options:["Blue","Red"]};
            assert.deepEqual((await push()).actions,[]);
            self.Notification={maxActions:2};
            const asked=await push();
            assert.deepEqual(asked.actions,[{action:"0",title:"Blue"},{action:"1",title:"Red"}]);
            await click(asked,"1");
            assert.equal(calls.at(-1)[0],"/p/0123456789abcdef/relay");
            assert.deepEqual(JSON.parse(calls.at(-1)[1].body),{action:"answer",to:7,text:"Red"});
            assert.match(notices.at(-1)[1].body,/sent: Red/);
            status=400;
            await click(asked,"0");
            assert.match(notices.at(-1)[1].body,/not sent/);
            offline=true;
            await click(asked,"0");
            const failed=notices.at(-1)[1];
            assert.match(failed.body,/not sent/);
            assert.deepEqual(actions,[]);
            await click({...failed,close(){}});
            assert.deepEqual(actions,["/?chat=0123456789abcdef"]);
        """)

    def test_worker_approval_uses_english_answers(self):
        self.worker("""
            self.navigator.language="tr-TR";
            self.Notification={maxActions:2};
            news={notices:[{...news,approval:true,question:8,options:["Allow","No"]}]};
            const asked=await push();
            assert.deepEqual(asked.actions.map(a=>a.title),["İzin ver","Hayır"]);
            for (const [i,text] of ["Allow","No"].entries()) {
              await click(asked,String(i));
              assert.deepEqual(JSON.parse(calls.at(-1)[1].body),{action:"answer",to:8,text});
            }
            assert.equal(notices.at(-1)[1].body,"Yanıtın gönderildi: Hayır");
            news.lang="en";
            assert.equal((await push()).actions[0].title,"Allow");
            self.Notification.maxActions=1;
            assert.deepEqual((await push()).actions,[]);
        """)
