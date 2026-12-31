"""Local provider, disposable file store, browser requests and a worker that records what it sees."""

from contextlib import redirect_stderr, redirect_stdout
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_web_panel as panel
import api_accounts
import api_bridge
import connect_ai as ai
import secret_store


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.calls.append((self.path, self.headers.get("Authorization") == "Bearer " + self.server.key))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(dict(data=[dict(id="one"), dict(id=self.server.key), dict(id="two")])).encode())

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        key = self.server.key
        self.server.calls.append((self.path, self.headers.get("Authorization") == "Bearer " + key))
        self.send_response(self.server.status, key)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("X-Debug", key)
        if self.server.status == 307:
            self.send_header("Location", f"http://localhost:{self.server.server_port}/other")
        self.end_headers()
        self.wfile.write(b"data: first\n\n" + key[:8].encode())
        self.server.continue_stream.wait(3)
        self.wfile.write(key[8:].encode() + b"\n\ndata: last\n\n")


def call(address, token, path="/v1/messages", model="one", body=None):
    url = urlsplit(address)
    client = HTTPConnection(url.hostname, url.port, timeout=2)
    client.request("POST", path, body or json.dumps(dict(model=model)), {"Authorization": "Bearer " + token})
    return client.getresponse()


class Accounts(unittest.TestCase):
    serve = panel.WebPanelTests.serve
    post = panel.WebPanelTests.post
    request = panel.WebPanelTests.request

    def setUp(self):
        panel.WebPanelTests.setUp(self)
        self.key = "invented-" + secrets.token_hex(12)
        server = self.provider = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        server.status, server.key, server.calls = 200, self.key, []
        server.continue_stream = threading.Event()
        server.continue_stream.set()
        self.address = f"http://127.0.0.1:{server.server_port}"
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        for change in (patch.dict(os.environ, XDG_CONFIG_HOME=str(self.root / "config")),
                       patch.object(secret_store, "backend", return_value="file")):
            change.start()
            self.addCleanup(change.stop)
        self.serve(False)

    def api(self, action, expected=200, **fields):
        code, _, data = self.post(dict(action=action, **fields), path="api")
        self.assertFalse(self.key in data)
        self.assertEqual(code, expected)
        return json.loads(data)

    def draft(self):
        start = self.api("models", key=self.key, provider="custom", runner="claude", address=self.address)
        self.assertEqual(start["models"], ["one", "two"])
        return start["draft"]

    def test_protection_cost_consent_and_failure(self):
        fields = dict(action="models", provider="custom", key=self.key, runner="claude", address=self.address)
        self.assertEqual(self.post(fields, path="api", origin="null")[0], 403)
        self.assertEqual(self.post(fields, path="api", media="text/plain")[0], 415)
        self.assertEqual(self.post(fields, path="api?x")[0], 405)
        self.api("models", 400, provider="custom", key=self.key, runner="claude", address=self.address + "/" + self.key)
        self.assertFalse(self.provider.calls)
        draft = self.draft()
        self.api("review", 400, draft=draft, models=[self.key], limit=2, unit="USD")
        fields = dict(draft=draft, models=["one"], unit="tokens")
        self.assertTrue(self.api("review", limit=1, **fields)["low"])
        quote = self.api("review", limit=100000, **fields)["quote"]
        self.api("try", 400, draft=draft, quote="incorrect", store="file")
        self.assertFalse(ai.load(self.ws))
        self.assertEqual(self.provider.calls, [("/v1/models", True)])
        with patch.object(ai, "launch", side_effect=ValueError(self.key)):
            self.api("try", 400, draft=draft, quote=quote, store="file")
        self.assertFalse(ai.load(self.ws))
        self.assertFalse(secret_store.folder().exists())
        self.assertNotIn(draft, self.server.api_drafts)

    def test_trial_budget_worker_rotation_and_removal(self):
        real = subprocess.run
        seen = []

        def fake(command, **kwargs):
            env = kwargs["env"]
            self.assertFalse(self.key in str((command, env, kwargs.get("input"))))
            if command[0] != "claude":
                return real(command, **kwargs)
            token = env["ANTHROPIC_AUTH_TOKEN"]
            self.assertFalse(token in seen)
            seen.append(token)
            with call(env["ANTHROPIC_BASE_URL"], token, model=env["ANTHROPIC_MODEL"]) as reply:
                body = reply.read()
                self.assertTrue(reply.status == 200 and b"last" in body)
                self.assertFalse(self.key in str((body, reply.headers, reply.reason)))
            folder = Path(kwargs["cwd"])
            (folder / "uos.txt").write_text("OK\n")
            (folder / "worker.log").write_text(str((command, env, body)))
            data = dict(type="result", subtype="success", result="done", usage=dict(input_tokens=100, output_tokens=10))
            return subprocess.CompletedProcess(command, 0, json.dumps(data).encode(), b"")

        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output), patch.object(subprocess, "run", side_effect=fake):
            draft = self.draft()
            fields = dict(draft=draft, models=["one", "manual"], unit="USD", limit=3)
            self.assertEqual(self.api("review", **fields)["missing"], fields["models"])
            prices = {m: dict(input_usd=10, output_usd=20) for m in fields["models"]}
            review = self.api("review", prices=prices, **fields)
            self.assertAlmostEqual(float(review["estimate"]), 0.28)
            args = dict(draft=draft, quote=review["quote"], store="file")
            pool = self.api("try", **args)["pool"]
            self.api("try", 400, **args)
            card = ai.load(self.ws)[pool]
            self.assertTrue(all(ai.approved(card, model) for model in fields["models"]))
            self.assertFalse((self.state / "project-profile.md").exists())
            ai.launch(self.ws, pool, card, "one", "work", unit="test")
            self.assertEqual(len(seen), 3)
            self.assertEqual(self.provider.calls, [("/v1/models", True)] + [("/v1/messages", True)] * 3)
            with self.assertRaises(ValueError):
                ai.key_for(self.ws, pool, dict(card, base_url="https://elsewhere.invalid"))
            with self.assertRaises(ValueError):
                ai.key_for(self.root / "other", pool, card)
        snapshot = self.reader.snapshot(panel.base.NOW)
        row, = snapshot["api"]["accounts"]
        self.assertAlmostEqual(row["spent"], 0.0036)
        self.assertEqual(row["models"], fields["models"])
        self.assertFalse(self.key in output.getvalue() + json.dumps(snapshot))
        self.assertFalse(ai.binding(self.ws, pool, card)["name"] in (self.ws / "worker.log").read_text())
        for path in self.ws.rglob("*"):
            if path.is_file():
                self.assertFalse(self.key.encode() in path.read_bytes())
        new = "new-" + secrets.token_hex(16)
        self.api("replace", 400, pool=pool, key=new, store="secret-tool")
        self.api("replace", pool=pool, key=new, store="file")
        self.assertTrue(ai.key_for(self.ws, pool, card) == new)
        self.api("remove", pool=pool)
        self.assertFalse(ai.load(self.ws))
        self.assertFalse(list(secret_store.folder().iterdir()))

    def test_stream_with_repeating_prefix_split_across_chunks(self):
        key = b"ababcd-invented"
        for split in range(1, len(key)):
            reply, output = Mock(), io.BytesIO()
            reply.read1.side_effect = [b"first " + key[:split], key[split:] + b" last", b""]
            api_bridge.forward(reply, output, key)
            self.assertTrue(output.getvalue() == b"first [removed] last")

    def test_stream_token_path_model_and_redirect(self):
        card = dict(base_url=self.address, runner="claude", models=["one"])
        self.provider.continue_stream.clear()
        with api_bridge.worker(card, self.key) as (local, token):
            address = local["base_url"]
            for kwargs in (dict(token="wrong"), dict(path="/v1/responses"), dict(path="/v1/messages?url=elsewhere"),
                           dict(model="other"), dict(body='{"model":"other","model":"one"}')):
                with call(address, **{"token": token, **kwargs}) as reply:
                    self.assertGreaterEqual(reply.status, 400)
            self.assertFalse(self.provider.calls)
            with call(address, token, "/v1/messages?beta=true") as reply:
                self.assertEqual(reply.readline(), b"data: first\n")
                self.provider.continue_stream.set()
                self.assertTrue(b"[removed]" in reply.read())
            for status in (307, 401):
                self.provider.status = status
                with call(address, token) as reply:
                    self.assertEqual(reply.status, 502 if status == 307 else 401)
                    self.assertFalse(self.key in str((reply.headers, reply.reason, reply.read())))
            self.assertEqual(len(self.provider.calls), 3)
        with self.assertRaises(OSError):
            call(address, token)

    def test_listed_prices_and_manual_model(self):
        start = self.api("models", provider="GLM", key=self.key)
        self.assertFalse(start["models"])
        quote = self.api("review", draft=start["draft"], unit="USD", limit=1, models=["glm-5.3"])
        self.assertIn("quote", quote)
        self.api("cancel", draft=start["draft"])
        with patch.object(api_accounts, "model_list", return_value=[]):
            draft = self.api("models", provider="DeepSeek", key=self.key)["draft"]
        quote = self.api("review", draft=draft, unit="USD", limit=1, models=["deepseek-flash"])
        self.assertIn("quote", quote)
        self.assertFalse(self.provider.calls)

    def test_expiry_and_storage_must_match_the_warning(self):
        draft = self.draft()
        self.server.api_drafts[draft]["expires"] = 0
        self.server.service_actions()
        self.assertFalse(self.server.api_drafts)
        draft = self.draft()
        result = self.api("review", draft=draft, models=["one"], unit="tokens", limit=100000)
        with patch.object(ai, "launch") as launch:
            self.api("try", 400, draft=draft, quote=result["quote"], store="secret-tool")
            launch.assert_not_called()

    def test_codex_only_forwards_responses(self):
        card = dict(base_url=self.address + "/v1", runner="codex", models=["one"])
        with api_bridge.worker(card, self.key) as (local, token):
            with call(local["base_url"], token) as reply:
                self.assertEqual(reply.status, 404)
            with call(local["base_url"], token, "/v1/responses") as reply:
                self.assertTrue(reply.status == 200 and self.key.encode() not in reply.read())
        self.assertEqual(self.provider.calls, [("/v1/responses", True)])
