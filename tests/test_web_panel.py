"""The local browser panel serves only snapshots."""

from http.client import HTTPConnection
import json
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_panel as base  # noqa: E402
import dashboard
import web_panel


class WebPanelTests(unittest.TestCase):
    setUp = base.PanelTests.setUp
    log_unit = base.PanelTests.log_unit
    proof = base.PanelTests.proof

    def serve(self, demo=True):
        server = web_panel.Server(0)
        self.addCleanup(server.server_close)
        server.publish(web_panel.Reader(self.ws, demo).snapshot(base.NOW))
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.server = server
        self.path = server.path

    def request(self, path, method="GET", hosts=()):
        connection = HTTPConnection(*self.server.server_address, timeout=3)
        try:
            connection.putrequest(method, path, skip_host=bool(hosts))
            for host in hosts:
                connection.putheader("Host", host)
            connection.endheaders()
            response = connection.getresponse()
            return response.status, response.headers, response.read().decode()
        finally:
            connection.close()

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

    def test_browser_opens_once_unless_disabled(self):
        for extra in ([], ["--no-open"]):
            with patch.object(web_panel.webbrowser, "open") as browser, patch("builtins.print") as output, \
                    patch.object(web_panel.time, "sleep", side_effect=KeyboardInterrupt):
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

    def test_empty_then_broken_state(self):
        reader = web_panel.Reader(self.ws, False)
        data = reader.snapshot(base.NOW)
        self.assertEqual(data["jobs"], [])
        self.assertEqual(data["groups"], {})
        (self.state / "provider-state.json").write_text("{", encoding="utf-8")
        self.assertIsNone(reader.snapshot(base.NOW))
