"""The local browser panel serves snapshots and accepts to-do changes."""

import colorsys
from datetime import timedelta
import gzip
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import unittest
from unittest.mock import Mock, patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_panel as base  # noqa: E402
import dashboard
import todo
import web_panel


class WebPanelTests(unittest.TestCase):
    def setUp(self):
        base.PanelTests.setUp(self)
        relay = patch.object(web_panel, "relay_state", None)  # test_relay_panel.py tests it.
        relay.start()
        self.addCleanup(relay.stop)

    log_unit = base.PanelTests.log_unit
    proof = base.PanelTests.proof

    def serve(self, demo=True):
        reader = web_panel.Reader(self.ws, demo)
        server = web_panel.Server(0, reader)
        self.addCleanup(server.server_close)
        server.publish(reader.snapshot(base.NOW))
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.server = server
        self.path = server.path
        self.reader = reader

    def request(self, path, method="GET", hosts=(), headers=(), body=b""):
        connection = HTTPConnection(*self.server.server_address, timeout=3)
        try:
            connection.putrequest(method, path, skip_host=bool(hosts))
            for host in hosts:
                connection.putheader("Host", host)
            for name, value in headers:
                connection.putheader(name, value)
            connection.endheaders(body)
            response = connection.getresponse()
            body = response.read()
            return response.status, response.headers, body if response.headers["Content-Encoding"] else body.decode()
        finally:
            connection.close()

    def post(self, body, *, path="todo", hosts=(), origin=None, media="application/json", headers=()):
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        origin = f"http://127.0.0.1:{self.server.server_port}" if origin is None else origin
        fields = [("Content-Length", str(len(body))), ("Content-Type", media), *headers]
        if origin:
            fields.append(("Origin", origin))
        return self.request(self.path + path, "POST", hosts, fields, body)

    def test_todo_rejects_other_origins_and_unexpected_requests(self):
        self.serve(False)
        before = base.tree(self.root)
        good = {"action": "add", "text": "Write the outline"}
        for body, options in (
                (good, {"path": "todo?other"}), (good, {"hosts": ("outside.invalid",)}),
                (good, {"origin": ""}), (good, {"origin": "null"}),
                (good, {"origin": f"http://localhost:{self.server.server_port}"}),
                (good, {"headers": (("Origin", f"http://127.0.0.1:{self.server.server_port}"),)}),
                (good, {"media": "text/plain"}), (good, {"headers": (("Content-Length", "0"),)}),
                (b"x" * 2049, {}), (b"{", {}), (b"[]", {}),
                (b'{"action":"open","action":"add","text":"Duplicate"}', {}),
                (dict(good, project=str(self.ws)), {}), ({"action": "drop", "number": True}, {}),
                ({"action": "start", "number": "1"}, {}), ({"action": "open", "number": 1, "client": "/bin/sh"}, {}),
                ({"action": "add", "text": "x" * 301}, {}), ({"action": "add", "text": "two\nlines"}, {})):
            with self.subTest(body=body, options=options):
                status, headers, reply = self.post(body, **options)
                self.assertGreaterEqual(status, 400)
                self.assertEqual(headers.get_content_type(), "application/json")
                message = json.loads(reply)["message"]
                self.assertEqual(len(message.splitlines()), 1)
                self.assertNotIn(str(self.ws), message)
                self.assertNotIn(self.path, message)
        self.assertEqual(self.request(self.path + "todo")[0], 404)
        self.assertEqual(base.tree(self.root), before)

    def test_the_page_gets_the_reasons_in_both_languages(self):
        base.write(self.state, "provider-state.json", {"claude": {"status": "up"}})
        self.serve(False)
        reasons = {"en": "Because", "tr": "Çünkü"}
        with patch.object(web_panel.dashboard.Dashboard, "reasons", lambda view, provider: [reasons[view.lang]]):
            data = self.reader.snapshot(base.NOW)
        self.assertEqual(set(data["reasons"]["en"]), set(data["groups"]))
        self.assertTrue(data["groups"])
        for lang, text in reasons.items():
            self.assertEqual({row for rows in data["reasons"][lang].values() for row in rows}, {text})

    def test_the_user_can_ask_for_the_quota_now(self):
        self.serve(False)
        reader = self.server.reader
        with patch.object(reader.screen, "start", side_effect=lambda name, *_: reader.screen.processes.update({name: None})) as start:
            self.assertEqual(self.post({"all": True}, path="quota")[0], 400)
            self.assertEqual(self.post({}, path="quota", origin="http://outside.invalid")[0], 403)
            start.assert_not_called()
            for _ in range(2):  # A second press does not start a second reading.
                status, _, body = self.post({}, path="quota", headers=(("Accept-Language", "tr"),))
                self.assertEqual((status, json.loads(body)["message"]), (200, "Kotalar okunuyor."))
            start.assert_called_once_with("asked", "dashboard.py", "--refresh", "--unlisted")
            self.assertTrue(reader.reading())
            reader.screen.processes.clear()
            self.assertFalse(reader.reading())
            self.assertEqual(json.loads(self.post({}, path="quota")[2])["message"], "The quota was read just now.")

    def test_todo_edits_only_the_page_project_and_shows_handoff(self):
        self.serve(False)
        other = self.root / "second"
        other.mkdir()
        todo.add(other, "Leave this project alone")
        self.reader.screen.workspaces.append(other)
        before = base.tree(other)
        base.panel.manager_lock.claim_lock(self.ws, who="test", now=base.NOW)
        for text in ("   <b>Write this</b>   ", "Second", "Third"):
            self.assertEqual(self.post({"action": "add", "text": text})[0], 200)
        self.assertEqual(self.post({"action": "drop", "number": 3})[0], 200)
        self.assertEqual(self.post({"action": "done", "number": 2})[0], 200)
        data = self.reader.snapshot(base.NOW)["todo"]
        self.assertEqual(data["manager"], "busy")
        self.assertEqual([(r["number"], r["text"]) for r in data["open"]], [(1, "<b>Write this</b>")])
        self.assertEqual([r["number"] for r in data["closed"]], [2, 3])
        self.assertEqual(self.post({"action": "start", "number": 1})[0], 200)
        self.assertTrue(self.reader.snapshot(base.NOW)["todo"]["open"][0]["asked"])
        self.assertIn("item 1", todo.handoff(self.ws, "codex"))
        row, = self.reader.snapshot(base.NOW)["todo"]["open"]
        self.assertFalse(row["asked"])
        self.assertEqual(row["state"], "in_progress")
        self.assertEqual(base.tree(other), before)
        (self.ws / todo.DEFAULT).write_bytes(b"\xff")
        self.assertTrue(self.reader.snapshot(base.NOW)["todo"]["unreadable"])

    def test_todo_windows_are_fixed_and_limited(self):
        self.serve(False)
        todo.add(self.ws, "Literal `text` and $(text)")
        todo.startup(self.ws, "codex", manager=lambda: True)
        action = {"action": "open", "number": 1, "client": "codex"}
        with patch("shutil.which", side_effect=lambda name: name if name in ("claude", "codex") else None), \
                patch("qb.window", return_value=True) as window:
            self.assertEqual(self.reader.snapshot(base.NOW)["todo"]["clients"], ["codex", "claude"])
            self.assertGreaterEqual(self.post(dict(action, client="agy"))[0], 400)
            self.assertEqual(self.post(action)[0], 200)
            self.assertGreaterEqual(self.post(action)[0], 400)
            window.assert_called_once()
            command, ws = window.call_args.args
            self.assertEqual((command[0], ws), ("codex", self.ws))
            self.assertIn("item 1", command[-1])
            self.assertNotIn("Literal", command[-1])

    def test_demo_todo_changes_only_memory(self):
        before = base.tree(self.root)
        with patch.object(todo, "panel_list", side_effect=AssertionError), patch("qb.window", side_effect=AssertionError):
            self.serve()
            self.assertTrue(self.reader.snapshot(base.NOW)["todo"]["open"])
            self.assertEqual(self.post({"action": "add", "text": "Sample only"})[0], 200)
            rows = self.reader.snapshot(base.NOW)["todo"]["open"]
            number = next(r["number"] for r in rows if r["text"] == "Sample only")
            self.assertEqual(self.post({"action": "start", "number": number})[0], 200)
            self.assertTrue(self.reader.snapshot(base.NOW)["todo"]["open"][-1]["asked"])
        self.assertEqual(base.tree(self.root), before)

    def test_loopback_and_token_on_both_routes(self):
        self.serve()
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        with web_panel.Server(0) as other:
            self.assertNotEqual(self.path, other.path)
        for path in ("/", "/data", "/wrong/", "/wrong/data", self.path + "data?extra", "/" + self.path + "data"):
            status, _, body = self.request(path)
            self.assertEqual(status, 404)
            self.assertNotIn(self.path, body)
        with patch("subprocess.Popen", side_effect=AssertionError):
            for path in (self.path, self.path + "data"):
                status, headers, body = self.request(path)
                self.assertEqual(status, 200)
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertEqual(headers["Referrer-Policy"], "no-referrer")
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
                self.assertNotIn("Access-Control-Allow-Origin", headers)
                policy = headers["Content-Security-Policy"]
                for rule in ("default-src 'none'", "frame-ancestors 'none'", "connect-src 'self'", "base-uri 'none'"):
                    self.assertIn(rule, policy)
                self.assertNotIn("unsafe", policy)

    def test_reload_page_contains_no_token_and_cannot_read_data(self):
        self.serve()
        for path in (self.path, "/panel/", self.path):
            status, _, body = self.request(path)
            self.assertEqual(status, 200)
            self.assertNotIn(self.path, body)
        self.assertEqual(self.request("/panel/data")[0], 404)

    def test_host_methods_and_traversal(self):
        self.serve()
        local = "127.0.0.1:" + str(self.server.server_port)
        for hosts in [("outside.invalid",), (local + ".invalid",), ("localhost:0",), (local, local), ("",)]:
            self.assertEqual(self.request(self.path + "data", hosts=hosts)[0], 403)
        for method in ("POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS", "TRACE", "CONNECT"):
            status, headers, _ = self.request(self.path + "data", method)
            self.assertEqual(status, 405)
            self.assertEqual(headers["Allow"], "GET")
        for path in ("../web_panel.py", "%2e%2e/README.md", "data/../data", "..%2fdata", "data/"):
            self.assertEqual(self.request(self.path + path)[0], 404)

    def test_names_are_data_only_and_unknown_fields_stay_private(self):
        name = "<script>alert(1)</script>"
        self.log_unit(name, finish=None)
        base.unit.append_event(self.ws / base.unit.LOG, name, "started", time=base.READ,
                               shared_work={"secret": "private-field"})
        before = base.tree(self.root)
        self.serve(False)
        page = self.request(self.path)[2]
        self.assertNotIn(name, page)
        self.assertIn("textContent", page)
        page = page.replace("http://www.w3.org/2000/svg", "")  # The name of a format. Nothing is loaded from there.
        page = re.sub(r'away\("https://[^"]+"', "", page)  # Links for the user to open. Nothing is loaded from there either.
        self.assertNotRegex(page, r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|https?://|(?:src|href)=['\"]//")
        _, headers, body = self.request(self.path + "data")
        self.assertEqual(headers.get_content_type(), "application/json")
        self.assertNotIn("private-field", body)
        self.assertEqual(json.loads(body)["jobs"][0]["id"], name)
        self.assertEqual(base.tree(self.root), before)

    def test_demo_never_reads_the_project_or_logs(self):
        self.log_unit("private-unit", finish=None)
        with patch.object(dashboard, "collect", side_effect=AssertionError), \
                patch.object(dashboard, "load_settings", side_effect=AssertionError), \
                patch("subprocess.Popen", side_effect=AssertionError):
            self.serve()
            body = self.request(self.path + "data")[2]
        data = json.loads(body)
        self.assertTrue(data["demo"])
        self.assertNotIn("private-unit", body)
        self.assertNotIn(str(self.ws), body)
        self.assertEqual(len(data["groups"]["codex"]), 6)
        self.assertEqual(len(data["spend"]["daily"]), 30)
        self.assertTrue(any(job["checks"] and job["cost"] and job["files"] for job in data["jobs"]))

    def test_the_guide_follows_what_the_user_has_done(self):
        folder, settings = self.ws / ".orchestration", self.root / "guide" / "panel.json"
        for name in ("project-profile.md", "units.jsonl", "orchestration-checkpoint.md", "orchestration-ledger.md"):
            (folder / name).unlink(missing_ok=True)
        with patch.object(web_panel.dashboard, "settings_path", return_value=settings):
            reader = web_panel.Reader(self.ws, False)
            with patch("phone_link.devices", return_value=[]):
                self.assertEqual(reader.guide(), dict(new=True, empty=True, reading=False, profile=False, job=False, phone=False))
            reader.screen.remember(web_panel.datetime.now().astimezone())
            self.assertTrue(web_panel.Reader(self.ws, False).guide()["new"])  # Closing the panel does not end the steps.
            (folder / "project-profile.md").touch()
            for name in (".claude", "CLAUDE.md", "README.md"):
                (self.ws / name).touch()
            self.assertTrue(reader.guide()["empty"])
            (self.ws / "app.py").touch()
            with patch("phone_link.devices", return_value=[{"id": "a", "name": "Phone"}]):
                self.assertEqual(reader.guide(), dict(new=True, empty=False, reading=False, profile=True, job=False, phone=True))
            with patch("phone_link.devices", side_effect=ValueError):
                self.assertFalse(reader.guide()["phone"])
            (folder / "orchestration-checkpoint.md").write_text("Work")  # A manager may work without a unit log.
            self.assertEqual([reader.guide()[key] for key in ("new", "job")], [False, True])
            (folder / "orchestration-checkpoint.md").unlink()
            guide = web_panel.Reader(self.ws, False).guide()  # The same after an update or in another project.
            self.assertEqual([guide[key] for key in ("new", "job")], [False, False])
            settings.write_text(json.dumps({"seen": {"a": "2026-12-01T00:00:00Z"}}))  # From before the guide existed.
            self.assertFalse(web_panel.Reader(self.ws, False).guide()["new"])
        self.assertIsNone(web_panel.Reader(None, True).guide())

    def test_a_later_reading_of_the_quota_does_not_hide_the_guide(self):
        reader = web_panel.Reader(self.ws, False)
        reader.screen.processes = {"quota": None}
        self.assertTrue(reader.guide()["reading"])
        reader.screen.processes = {}
        self.assertFalse(reader.guide()["reading"])
        reader.screen.processes = {"quota": None}
        self.assertFalse(reader.guide()["reading"])
        reader.screen.processes = {}

    def test_browser_opens_once_unless_disabled(self):
        for extra in ([], ["--no-open"]):
            with patch.object(web_panel.webbrowser, "open") as browser, patch("builtins.print") as output, \
                    patch.object(web_panel.Server, "pause", side_effect=KeyboardInterrupt):
                web_panel.main(["--demo", "--workspace", str(self.ws), "--port", "0", *extra])
            url = output.call_args.args[0]
            self.assertRegex(url, r"^http://127\.0\.0\.1:\d+/[\w-]{40,}/$")
            if extra:
                browser.assert_not_called()
            else:
                browser.assert_called_once_with(url)

    def test_saved_quota_unit_proof_and_spend(self):
        self.log_unit("finished", "accepted")
        self.proof("finished")
        base.write(self.state, "provider-state.json", {"claude": {"observed_at": base.READ, "five_hour_pct": 40}})
        reader = web_panel.Reader(self.ws, False)
        reader.screen.report = {"today": "2026-12-20", "days": 30, "unread": 0, "unpriced": {},
                                "entries": [["2026-12-20", "claude", "account", "demo", 2, 400]],
                                "sessions": [{"start": base.NOW.timestamp() - 240, "cwd": str(self.ws),
                                              "models": {"demo": [2, 400]}}]}
        data = reader.snapshot(base.NOW)
        self.assertFalse(data["demo"])
        self.assertEqual(data["groups"]["claude"][0]["windows"]["five_hour"]["pct"], 40)
        job = data["jobs"][0]
        self.assertEqual(job["cost"]["tokens"], 400)
        self.assertEqual(job["checks"][0]["command"], "test")
        self.assertEqual(data["spend"]["periods"][1]["total"], 2)
        self.assertNotIn("output_tail", json.dumps(data))

    def test_history_is_private_read_only_and_paged(self):
        self.serve()
        relay = self.reader.relay
        for i in range(408):
            relay.add("manager", "message", str(i), unknown="private")
        path = self.path + "history?before=220"
        self.assertEqual(self.request(path, hosts=("outside.invalid",))[0], 403)
        self.assertEqual(self.request("/wrong/history?before=220")[0], 404)
        self.assertEqual(self.post({}, path="history?before=220")[0], 405)
        for bad in ("", "-1", "0", "2&before=1", "2/"):
            self.assertEqual(self.request(self.path + "history?before=" + bad)[0], 404)
        status, headers, body = self.request(path)
        self.assertEqual((status, headers["Cache-Control"]), (200, "no-store"))
        self.assertNotIn("private", body)
        page = json.loads(body)
        self.assertEqual([row["id"] for row in page["chat"]], list(range(20, 220)))
        self.assertTrue(page["more"])
        page = json.loads(self.request(self.path + "history?before=20")[2])
        self.assertFalse(page["more"])
        self.assertEqual(page["chat"][0]["id"], 1)
        self.assertEqual(len(self.reader.relay_snapshot()["chat"]), 200)

    def test_only_changed_parts_are_sent_and_packed(self):
        self.serve()
        _, headers, body = self.request(self.path + "data")
        state = json.loads(body)
        marks = state.pop("marks")
        self.assertEqual(state.keys(), marks.keys())
        have = ("X-Quebee-Have", ",".join("=".join(row) for row in marks.items()))
        self.assertEqual(json.loads(self.request(self.path + "data", headers=[have])[2]), {"marks": marks})
        data = self.reader.snapshot(base.NOW + timedelta(seconds=1))
        data["queue"] = [{"id": "new", "after": []}]
        self.server.publish(data)
        self.assertEqual(json.loads(self.request(self.path + "data", headers=[have])[2])["queue"], data["queue"])
        self.assertNotIn("words", json.loads(self.request(self.path + "data", headers=[have])[2]))
        _, headers, packed = self.request(self.path + "data", headers=[("Accept-Encoding", "gzip, br"), ("X-Quebee-Have", "odd,=,a=b=c")])
        self.assertEqual(headers["Content-Encoding"], "gzip")
        self.assertEqual(json.loads(gzip.decompress(packed))["queue"], data["queue"])

    def test_idle_browser_does_not_request_a_live_session(self):
        reader = web_panel.Reader(self.ws, False)
        with patch.object(reader.screen, "poll") as poll, patch.object(reader, "snapshot"):
            reader.read(looking=False)
            self.assertFalse(poll.call_args.args[1])
            reader.due = 0
            reader.read(looking=True)
            self.assertTrue(poll.call_args.args[1])

    def test_reading_is_live_but_never_a_burden(self):
        reader, clock = web_panel.Reader(None, True), Mock(side_effect=lambda: clock.now, now=100.0)
        def slow(now):
            clock.now += took
            return {"n": clock.now}
        with patch.object(web_panel.time, "monotonic", clock), patch.object(reader, "snapshot", side_effect=slow) as snapshot:
            for took, pause in ((.02, 1), (.3, 3), (4, 5)):
                before = reader.pause
                for expected in (min(before, pause), pause):  # One slow reading alone does not count.
                    clock.now += 10
                    reader.read()
                    self.assertAlmostEqual(reader.pause, expected)
                count = snapshot.call_count
                reader.read()  # A second phone asks at the same time.
                self.assertEqual(snapshot.call_count, count)
            reader.due = 0.0  # A change by the user.
            reader.read()
            self.assertEqual(snapshot.call_count, count + 1)

    def test_details_are_cut_and_the_facts_of_an_ended_unit_are_kept(self):
        self.log_unit("open")
        self.log_unit("ended", "accepted")
        base.unit.append_event(self.ws / base.unit.LOG, "open", "note", time=base.READ, notes=[f"<b>{n}" for n in range(17)],
                               choice={"chosen": {"score": 88, "headroom": 61, "reason_codes": ["expires_soon"]}})
        reader = web_panel.Reader(self.ws, False)
        with patch.object(dashboard, "job_facts", wraps=dashboard.job_facts) as facts, \
                patch.object(dashboard, "job_details", return_value=([("a", "1", "0")] * 40, None)):
            for _ in range(2):
                data = reader.snapshot(base.NOW)
            self.assertEqual([call.args[0]["id"] for call in facts.call_args_list], ["open", "ended"])
            with patch.object(web_panel, "REST", 0):
                reader.snapshot(base.NOW)
            self.assertEqual([call.args[0]["id"] for call in facts.call_args_list], ["open", "ended", "open"])
            with patch.object(web_panel, "RECHECK", -1):
                reader.snapshot(base.NOW)
            self.assertEqual(facts.call_args.args[0]["id"], "ended")
        job = next(job for job in data["jobs"] if job["id"] == "open")
        self.assertEqual((job["kind"], len(job["files"]), job["count"]["files"]), ("check", 15, 40))
        self.assertEqual((len(job["notes"]), job["count"]["notes"], job["notes"][0]), (15, 17, "<b>0"))
        self.assertEqual(job["choice"]["en"][0], "Score 88, 61% quota left.")
        self.assertIn("Kalite", job["choice"]["tr"][1])
        self.assertIn("git diff", job["next"])

    def test_stages_budgets_queue_and_no_daily_estimates(self):
        empty = web_panel.Reader(self.ws, False).snapshot(base.NOW)
        self.assertEqual((empty["budgets"], empty["queue"], empty["unread"]), ([], [], []))
        base.write(self.state, "work-queue.json", {"units": [{"unit": "later", "after": ["now"]}]})
        base.write(self.state, "provider-state.json", {"claude": {
            "observed_at": base.READ, "weekly_pct": 20, "weekly_resets_at": "2026-12-24T12:00:00Z"}})
        row = {"pool": "lab", "name": "lab", "spent": 27.0, "limit": 50.0, "unit": "USD", "pct": 54.0, "period": "total"}
        with patch.object(base.unit.connect_ai, "budgets", return_value=[row]), \
                patch.object(base.unit.connect_ai, "load",
                             return_value={"lab": {"auto_name": "lab", "budget": "lab", "key_env": "LAB_KEY"}}):
            data = web_panel.Reader(self.ws, False).snapshot(base.NOW)
        self.assertEqual(data["queue"], [{"id": "later", "after": ["now"]}])
        self.assertEqual(data["budgets"], [{key: value for key, value in row.items() if key != "pool"}])
        self.assertNotIn("daily", data)
        self.assertNotIn("daily", data["groups"]["claude"][0])
        self.assertNotIn("LAB_KEY", json.dumps(data))
        demo = web_panel.Reader(None, True).snapshot(base.NOW)
        self.assertEqual({job["kind"] for job in demo["jobs"]}, set(dashboard.KINDS))

    def test_connections_have_the_name_of_their_ai(self):
        name = "<b>Night</b>"
        base.write(self.state, "ai-connections.json", {"lab": base.connection(name=name), "spare": base.connection()})
        base.write(self.state, "provider-state.json", {"spare": {"observed_at": base.READ, "five_hour_pct": 40}})
        for uid, pool in (("u1", "lab"), ("u2", "spare")):
            base.unit.append_event(self.ws / base.unit.LOG, uid, "started", time=base.READ, target="api", account=pool,
                                   lane={"model": "demo", "effort": "high", "pool": pool, "runner": "claude"},
                                   role="coding", base="a" * 40, owned=["src"])
        before = base.tree(self.root)
        data = web_panel.Reader(self.ws, False).snapshot(base.NOW)
        self.assertEqual({job["id"]: job["connection"] for job in data["jobs"]}, {"u1": name, "u2": "DeepSeek-2"})
        self.assertEqual([account["name"] for account in data["groups"]["other"]], ["DeepSeek-2"])
        self.assertEqual(base.tree(self.root), before)
        demo = web_panel.Reader(None, True).snapshot(base.NOW)
        self.assertLessEqual({"Claude-1", "DeepSeek-1"}, {row["name"] for row in demo["budgets"]})
        self.assertIn("DeepSeek-1", [job["connection"] for job in demo["jobs"]])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_the_page_shortens_numbers_like_the_terminal(self):
        page = Path(web_panel.__file__).with_suffix(".html").read_text(encoding="utf-8")
        rule = re.search(r"^function short\(.*?^}$", page, re.M | re.S)[0]
        values = [0, 999, 1000, 84230, 84250, 999949, 999950, 1640000, 2000000, 999950000, 1250000000]
        for lang in ("en", "tr"):
            script = (f"const local = (en, tr) => {json.dumps(lang)} === 'tr' ? tr : en;\n{rule}\n"
                      f"console.log(JSON.stringify([...{values}.map(v => short(v)), short(9999.5, 'exact'), short(12500, 'exact')]))")
            done = subprocess.run(["node", "-e", script], capture_output=True, encoding="utf-8", check=True)
            self.assertEqual(json.loads(done.stdout), [*(base.panel.short(value, lang) for value in values), "exact",
                                                       base.panel.short(12500, lang)])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_a_waiting_row_shows_its_connection(self):
        page = Path(web_panel.__file__).with_suffix(".html").read_text(encoding="utf-8")
        code = "\n".join(re.search(rule, page, re.M | re.S)[0] for rule in (
            r"^const accountOf = .*?;$", r"^const phrase = .*?;$", r"^const place = .*?;$", r"^function jobRow\(.*?^}$"))
        script = """
            const data = {groups:{}}, t = word => word, marker = () => "", emblem = () => "", overdue = () => false, providerColor = () => "", chevron = () => "";
            const span = (cls, ...children) => children.join(""), button = (key, action, cls, ...children) => children.join("");
            const el = (tag, cls, ...children) => children.join("");
            const job = {id:"u1", kind:"check", words:["no result"], model:"Opus 5.6", connection:"Night shift"};
            let tab = "general";
            const general = jobRow(job);
            tab = "jobs";
            console.log(JSON.stringify([general, jobRow(job)]));"""
        done = subprocess.run(["node", "-e", code + script], capture_output=True, encoding="utf-8", check=True)
        self.assertEqual(json.loads(done.stdout), ["u1Opus 5.6 · Night shiftno result"] * 2)

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_review_due_only_for_required_reviews(self):
        page = Path(web_panel.__file__).with_suffix(".html").read_text(encoding="utf-8")
        code = page[page.index("  const review = job.review"):page.index("  if (job.notes.length)")]
        for state in ("required", "waived", "not-reviewed"):
            script = f'const job={{review:{{state:"{state}"}}}}, rows=[], t=x=>x, div=Array, section=Array;\n'
            done = subprocess.run(["node", "-e", script + code + "console.log(JSON.stringify(rows))"],
                                  capture_output=True, encoding="utf-8", check=True)
            self.assertEqual("review due" in done.stdout, state == "required")

    def test_page_remembers_the_view_and_loads_nothing_from_outside(self):
        page = web_panel.Path(web_panel.__file__).with_suffix(".html").read_text(encoding="utf-8")
        self.assertIn("quebee_view", page)
        self.assertNotIn("localStorage", page)  # It would forget the choice with each new port.
        self.assertEqual(page.count("fetch("), 1)
        self.assertNotRegex(page, r"@import|url\(|<link|<img|<iframe|eval\(|new Function")

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_todo_page_offers_start_choices_in_order(self):
        page = Path(web_panel.__file__).with_suffix(".html").read_text(encoding="utf-8")
        rule = re.search(r"^function todoChoices\(.*?^}$", page, re.M | re.S)
        self.assertIsNotNone(rule)
        script = """
            const data = {demo:false, todo:{clients:["agy","codex"]}};
            const t = key => key;
            console.log(JSON.stringify(["busy","idle","none"].map(manager => {
              data.todo.manager = manager;
              const [message, actions] = todoChoices();
              return [message, actions.map(([action, client]) => [action, client])];
            })));
            """
        done = subprocess.run(["node", "-e", rule[0] + script], capture_output=True, encoding="utf-8", check=True)
        self.assertEqual(json.loads(done.stdout), [
            ["todo busy", [["start", None]]],
            ["todo idle", [["start", None], ["open", "agy"], ["open", "codex"]]],
            ["todo window", [["open", "agy"], ["open", "codex"], ["start", None]]],
        ])
        self.assertIn("todoDraft", page)
        self.assertNotRegex(page, r"\b(?:confirm|prompt)\(")

    def test_empty_then_broken_state(self):
        reader = web_panel.Reader(self.ws, False)
        data = reader.snapshot(base.NOW)
        self.assertEqual(data["jobs"], [])
        self.assertEqual(data["groups"], {})
        (self.state / "provider-state.json").write_text("{", encoding="utf-8")
        self.assertIsNone(reader.snapshot(base.NOW))

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_page_keeps_the_error_status_when_json_cannot_be_read(self):
        page = Path(web_panel.__file__).with_suffix(".html").read_text(encoding="utf-8")
        code = "\n".join(re.search(r"^async function " + name + r"\(.*?^}$", page, re.M | re.S)[0]
                         for name in ("request", "load", "update"))
        script = """
            const render = () => {}, setTimeout = () => 0, document = {}, phone = false;
            let newerPage;
            let marks = {}, data = {project:"Last project"}, problem = "", tab="general", response;
            const fetch = async () => response;
            const reply = (status, body) => ({
              status, ok:status<400, headers:{get:()=>"application/json; charset=utf-8"},
              json:async()=>JSON.parse(body)
            });
            (async () => {
              const seen = [];
              for (const [status,body] of [[503,""],[503,"{"],[200,"{"]]) {
                response = reply(status,body);
                await update();
                seen.push([problem,data.project]);
              }
              response = reply(400,'{"message":"Item 1 is closed."}');
              const [,result] = await request("todo",{method:"POST"});
              console.log(JSON.stringify([seen,result]));
            })();
            """
        done = subprocess.run(["node", "-e", code + script], capture_output=True, encoding="utf-8", check=True)
        self.assertEqual(json.loads(done.stdout), [
            [["invalid", "Last project"], ["invalid", "Last project"], ["offline", "Last project"]],
            {"message": "Item 1 is closed."},
        ])


class Palette(unittest.TestCase):
    """The rules above the theme colors in web_panel.html."""

    def setUp(self):
        self.page = (Path(web_panel.__file__).parent / "web_panel.html").read_text(encoding="utf-8")
        css = re.sub(r"/\*.*?\*/", "", self.page.split("<style", 1)[1].split("</style>", 1)[0], flags=re.S)
        self.rules, self.dark, self.light = [], {}, {}
        for names, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css.split(">", 1)[1]):
            names = " ".join(names.split())
            for key, value in re.findall(r"([\w-]+)\s*:\s*([^;]+)", body):
                theme = {":root": self.dark, ":root[data-theme=light]": self.light}.get(names)
                if theme is not None and key.startswith("--"):
                    theme[key[2:]] = value.strip()
                else:
                    self.rules.append((names, key, value.strip()))
        self.light = {**self.dark, **self.light}

    def rgb(self, theme, value):
        value = value.strip()
        mixed = re.fullmatch(r"color-mix\(in srgb,(.+?) ([\d.]+)%,(.+)\)", value)
        if mixed:
            share = float(mixed[2]) / 100
            return [a * share + b * (1 - share) for a, b in zip(self.rgb(theme, mixed[1]), self.rgb(theme, mixed[3]))]
        name = re.fullmatch(r"(?:var\(--)?([\w-]+)\)?", value)
        if name and name[1] in theme:
            return self.rgb(theme, theme[name[1]])
        value = {"white": "#ffffff"}.get(value, value)
        self.assertRegex(value, r"^#[0-9a-f]{6}$")
        return [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]

    def contrast(self, theme, a, b):
        def light(color):
            parts = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in self.rgb(theme, color)]
            return .2126 * parts[0] + .7152 * parts[1] + .0722 * parts[2] + .05
        low, high = sorted((light(a), light(b)))
        return high / low

    def test_words_and_signs_can_be_read(self):
        words = [(w, b) for w in ("ink", "dim", "sub", "accent", "warn", "full", "good", "bad")
                 for b in ("page", "card", "hover")]
        words += [("ink", "soft"), ("ink", "tag"), ("good", "yes"), ("dim", "soft"), ("warn", "tag"), ("bad", "danger"), ("accent-ink", "lime"),
                  ("accent-ink", "amber"), ("accent-ink", "warn-fill"), ("picked-ink", "picked")]
        for theme, name in ((self.dark, "dark"), (self.light, "light")):
            for least, pairs in ((4.5, words), (3, [("focus", b) for b in ("page", "card", "hover", "soft")])):
                for a, b in pairs:
                    with self.subTest(theme=name, color=a, on=b):
                        self.assertGreaterEqual(self.contrast(theme, a, b), least)

    def test_light_colors_stay_lively_and_in_one_family(self):
        for name in ("accent", "warn", "full", "good"):
            self.assertEqual(self.light[name], "var(--ink)", name)
        for name, low, high, strong in (("sign", 75, 110, .7), ("switch", 75, 110, .7), ("lime", 75, 110, .7), ("fill", 75, 110, .7), ("yes", 75, 110, .7),
                                        ("warn-fill", 38, 60, .9), ("amber", 38, 60, .9), ("tag", 38, 60, .9), ("claude", 10, 28, .9)):
            hue, bright, full = colorsys.rgb_to_hls(*self.rgb(self.light, name))
            with self.subTest(color=name):
                self.assertTrue(low <= hue * 360 <= high, hue * 360)
                self.assertGreaterEqual(full, strong)
                self.assertGreaterEqual(bright, .42)  # Darker than this the green looks like an old leaf.
        page = self.rgb(self.light, "page")
        self.assertLess(max(page) - min(page), .02)
        for name, theme in (("dark", self.dark), ("light", self.light)):
            self.assertIn('"%s"' % theme["page"], self.page.split('$("#theme-color")')[1].split("\n")[0], name)

    def test_each_color_keeps_its_job(self):
        for names, key, value in self.rules:
            with self.subTest(rule=names, key=key):
                if key == "color":
                    self.assertNotRegex(value, r"--(warn-fill|bad-fill|fill|amber|focus|switch)\b" if ".lanes" not in names else "^$")
                    if "--sign" in value:
                        self.assertTrue(all(re.search(r"svg|\.(sign|mark)\b", name) for name in names.split(",")))
                elif re.match("background|border|outline|box-shadow", key) and ".mine" not in names:
                    self.assertNotRegex(value, r"--(warn|accent|full)\)")

    def test_buttons_keep_their_meaning(self):
        def value(name, key):
            return [v for names, k, v in self.rules if k == key and name in re.split(r",\s*", names)]
        self.assertFalse(value(".pair .big", "color"))  # It hid the words of the main button.
        self.assertEqual(value(".live", "display"), ["flex"])
        self.assertTrue(value(".spin", "width") and value("select", "background"))
        self.assertEqual(value(".big.delete", "background"), ["var(--danger)"])
        hover = next(names for names, _, _ in self.rules if names.startswith("button:hover:not("))
        for name in (".primary", ".delete", ".bad", ".urgent", ".full"):
            self.assertIn(name, hover)
        self.assertRegex(self.page, r'action:"remove",pool:account\.pool\},saved\),"big delete"')
        self.assertIn("welcome:local(", self.page)
        # Without averages the prices of the models once fell below their names.
        rows = [v for names, key, v in self.rules if key == "grid-template-columns" and ".model.plain" in names]
        self.assertEqual([len(re.sub(r"\([^)]*\)", "", v).split()) for v in rows], [3, 3])
        self.assertIn('div("money model"+(cards ? "" : " plain")', self.page)
        # 100% fell below its name while the figure beside it stayed up. Now all of them shrink together.
        figures = [names for names, key, _ in self.rules if key == "font-size" and ".quota-toggle .gauge" in names and re.search(r"\bb$", names)
                   and names.startswith(".quota")]
        self.assertEqual(figures, [".quota .quota-toggle .gauge b", ".quota:has(.gauge b.three) .quota-toggle .gauge b"])
        self.assertIn('free>=99.5 ? " three"', self.page)
        # The frame after a number key is the border of the slanted shape itself.
        self.assertEqual(value("nav:has(button[aria-current]:focus-visible)::before", "border"), ["2px solid var(--ink)"])
        self.assertEqual(value("nav:has(button[aria-current]:focus-visible) button", "outline"), ["none"])
        # Each key number is shown, also beside a count. "3 late" next to the key 4 looked like the key 3.
        self.assertIn(("nav:is(:hover,:focus-within) kbd", "display", "block"), self.rules)
        self.assertIn(("nav :is(.pill,.run,kbd)", "text-box", "trim-both cap alphabetic"), self.rules)
        # A rule for the arrow of a job also moved the sign inside its tile.
        self.assertFalse([names for names, key, _ in self.rules if key == "grid-area" and re.search(r"\.job svg|\.emblem svg", names)])
