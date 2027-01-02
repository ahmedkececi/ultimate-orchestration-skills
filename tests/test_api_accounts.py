"""Local provider, disposable file store, browser requests and a worker that records what it sees."""

from contextlib import redirect_stderr, redirect_stdout
from http.client import HTTPConnection, IncompleteRead
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_web_panel as panel
import api_accounts
import api_bridge
import connect_ai as ai
import secret_store
import relay_state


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


class Removal(unittest.TestCase):
    def test_removing_an_account_clears_its_place(self):
        panel.base.PanelTests.setUp(self)
        handler = Mock()
        handler.read_json.return_value = dict(action="remove", pool="lab")
        card = dict(runner="codex", base_url="http://127.0.0.1", key_env="QUEBEE_PANEL_0123456789abcdef",
                    limit="tokens", budget="lab", total_tokens=100000, models=["one"], trials={}, data_class="publishable")
        card["trials"]["one"] = dict(passed=True, date="2026-01-01", digest=ai.digest(card))
        (self.ws / ai.CARDS).write_text(json.dumps({"lab": card}))
        with patch.dict(os.environ, QUEBEE_RELAY_HOME=str(self.root / "relay"), XDG_CONFIG_HOME=str(self.root / "config")), \
                patch.object(relay_state, "_accounts", return_value=[]), patch.object(ai, "remove_key"):
            relay_state.switch(self.ws, "api:lab", True)
            self.assertTrue(relay_state.api_managers(self.ws)["api:lab"]["on"])
            panel.web_panel.Handler.api_action(handler, self.ws)
            handler.reply.assert_called_once()
            self.assertFalse(relay_state.api_managers(self.ws))
            self.assertFalse(relay_state.candidates(self.ws))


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
        self.assertFalse(list(secret_store.folder().iterdir()))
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
            (folder / "qb.txt").write_text("OK\n")
            (folder / "worker.log").write_text(str((command, env, body)))
            data = dict(type="result", subtype="success", result="done", usage=dict(input_tokens=100, output_tokens=10))
            return subprocess.CompletedProcess(command, 0, json.dumps(data).encode(), b"")

        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output), patch.object(subprocess, "run", side_effect=fake):
            draft = self.draft()
            fields = dict(draft=draft, models=["one", "manual"], unit="USD", limit=3)
            self.assertEqual(self.api("review", **fields)["missing"], fields["models"])
            prices = {m: dict(input_usd=10, output_usd=20) for m in fields["models"]}
            with patch.object(ai, "use_listed_prices", side_effect=lambda ws, card, partial: card.update(model_prices=prices)):
                review = self.api("review", **fields)
            self.assertAlmostEqual(float(review["estimate"]), 0.12)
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
        for wrong in (0, -5, "7", True, None):
            self.api("limit", 400, pool=pool, amount=wrong)
        self.assertEqual(ai.budgets(self.ws, pool)[0]["limit"], row["limit"])
        self.api("limit", pool=pool, amount=750)
        changed, = ai.budgets(self.ws, pool)
        self.assertEqual((changed["limit"], changed["spent"]), (750, row["spent"]))
        self.assertTrue(ai.key_for(self.ws, pool, ai.load(self.ws)[pool]) == new)  # The account is still the approved one.
        self.api("remove", pool=pool)
        self.assertFalse(ai.load(self.ws))
        self.assertFalse(list(secret_store.folder().iterdir()))

    def test_the_key_is_removed_in_every_json_spelling(self):
        key = "ab/cd+invented=1"
        clean = api_bridge.hide(key)
        for text in (key, "".join(f"\\u{ord(c):04X}" for c in key), key.replace("/", "\\/"), key.replace("+", "\\u002b"),
                     json.dumps(json.dumps(key).replace("=", "\\u003d"))[3:-3]):
            self.assertEqual(clean(b'data: {"a":"' + text.encode() + b'"}\n'), b'data: {"a":"[removed]"}\n')

    def test_an_answer_that_ends_early_does_not_look_complete(self):
        card = dict(base_url=self.address, runner="claude", models=["one"])
        body = b'{"a":\n1}'
        for head, sent, whole in (("Content-Length: 20", body, False), ("Content-Length: 8", body, True),
                                  ("Transfer-Encoding: chunked", b"8\r\n" + body + b"\r\n", False),
                                  ("Transfer-Encoding: chunked", b"8\r\n" + body + b"\r\n0\r\n\r\n", True)):
            def answer(handler):
                handler.rfile.read(int(handler.headers["Content-Length"]))
                handler.close_connection = True
                handler.wfile.write(b"HTTP/1.1 200 OK\r\n" + head.encode() + b"\r\n\r\n" + sent)
            with self.subTest(head=head, whole=whole), patch.object(Provider, "do_POST", answer), \
                    api_bridge.worker(card, self.key) as (local, token), call(local["base_url"], token) as reply:
                self.assertEqual(reply.status, 200)
                if whole:
                    self.assertEqual(reply.read(), body)
                else:
                    with self.assertRaises(IncompleteRead):
                        reply.read()

    def stuck(self, plan, home=False):
        """What the client gets if the provider treats its first and second request like this."""
        card, seen, gone = dict(base_url=self.address, runner="claude", models=["one"]), [], []
        lock = threading.Lock()

        def answer(handler):
            handler.rfile.read(int(handler.headers["Content-Length"]))
            with lock:
                seen.append(handler.headers["Idempotency-Key"])
                kind = plan[len(seen) - 1]
            if kind == "error":
                handler.send_response(529)
                handler.send_header("Content-Length", "0")
                return handler.end_headers()
            if kind != "nothing":
                handler.send_response(200)
                handler.send_header("Content-Type", "text/event-stream")
                handler.end_headers()
                handler.wfile.write(b'event: message_start\ndata: {"type": "message_start"}\n\nevent: ping\ndata: {"type": "ping"}\n\n')
            if kind == "answer":
                handler.wfile.write(b'event: content_block_start\ndata: {"type": "content_block_start"}\n\n')
            else:
                handler.connection.settimeout(5)
                gone.append(handler.rfile.read(1))  # Ends as soon as Quebee hangs up.
            handler.close_connection = True

        with patch.object(Provider, "do_POST", answer), patch.object(api_bridge, "PATIENCE", 0.3), \
                patch.object(api_bridge, "local", return_value=home), api_bridge.worker(card, self.key) as (local, token):
            url = urlsplit(local["base_url"])
            client = HTTPConnection(url.hostname, url.port, timeout=2)
            client.request("POST", "/v1/messages", json.dumps(dict(model="one")), {"Authorization": "Bearer " + token, "Idempotency-Key": "once"})
            try:
                with client.getresponse() as reply:
                    result = reply.status, reply.read().count(b"content_block_start")
            except OSError:  # Python 3.9 has a name of its own for a timeout.
                result = None
            count = local["unanswered"]()
        for _ in range(50):
            if len(gone) == sum(kind in ("nothing", "start") for kind in plan[:len(seen)]):
                break
            time.sleep(0.05)
        self.assertEqual(gone, [b""] * len(gone))
        return result, seen, count > 0, len(gone)

    def test_a_request_that_gets_stuck_is_sent_once_more(self):
        for first in ("nothing", "start"):
            self.assertEqual(self.stuck([first, "answer"]), ((200, 2), ["once", None], True, 1))
        self.assertEqual(self.stuck(["answer"]), ((200, 2), ["once"], False, 0))
        self.assertEqual(self.stuck(["error"]), ((529, 0), ["once"], False, 0))  # The client decides about this one.
        self.assertEqual(self.stuck(["nothing", "nothing"]), (None, ["once", None], True, 2))  # Never a third one.
        self.assertEqual(self.stuck(["nothing"], home=True), (None, ["once"], False, 1))

    def test_a_model_on_this_computer_may_take_its_time(self):
        for url, here in (("http://localhost:11434", True), ("http://127.0.0.1:1", True), ("http://[::1]:1/v1", True),
                          ("https://api.example.com", False), ("https://127.example.com", False)):
            self.assertEqual(api_bridge.local(url), here, url)

    def test_both_requests_count_for_the_limit(self):
        with patch.object(ai, "charge") as charge, patch.object(ai, "budget_kind", return_value="tokens"):
            ai.settle(self.ws, "lab", {}, "2026-01", dict(refused=[], answered=lambda: True, unanswered=lambda: 70), (10, 5, 3, 2))
        self.assertEqual(charge.call_args.args[-1], (80, 5, 3, 2))

    def test_an_error_keeps_what_the_client_needs(self):
        card = dict(base_url=self.address, runner="claude", models=["one"])
        seen = []

        def answer(handler):
            handler.rfile.read(int(handler.headers["Content-Length"]))
            seen.append(handler.headers["Idempotency-Key"])
            error = dict(type="rate_limit_error", message="Slow down " + self.key, param="hidden")
            data = json.dumps(dict(error=error, internal="hidden")).encode()
            handler.send_response(429)
            for name, value in (("Retry-After", "7"), ("x-should-retry", "true"), ("Set-Cookie", "hidden"),
                                ("Content-Length", str(len(data)))):
                handler.send_header(name, value)
            handler.end_headers()
            handler.wfile.write(data)
        with patch.object(Provider, "do_POST", answer), api_bridge.worker(card, self.key) as (local, token):
            url = urlsplit(local["base_url"])
            client = HTTPConnection(url.hostname, url.port, timeout=2)
            client.request("POST", "/v1/messages", json.dumps(dict(model="one")),
                           {"Authorization": "Bearer " + token, "Idempotency-Key": "once"})
            with client.getresponse() as reply:
                data = reply.read()
                self.assertEqual((reply.status, reply.headers["Retry-After"], reply.headers["x-should-retry"]), (429, "7", "true"))
        self.assertEqual(json.loads(data)["error"], dict(type="rate_limit_error", message="Slow down [removed]"))
        self.assertNotIn("hidden", str(reply.headers) + data.decode())
        self.assertEqual(seen, ["once"])

    def test_nothing_is_paid_when_the_key_cannot_be_saved(self):
        draft = self.draft()
        fields = dict(draft=draft, models=["one"], unit="tokens", limit=100000)
        quote = self.api("review", **fields)["quote"]
        with patch.object(ai, "launch") as launch, patch.object(secret_store, "save", side_effect=ValueError):
            self.api("try", 400, draft=draft, quote=quote, store="file")
            launch.assert_not_called()
        self.assertFalse(ai.load(self.ws))

    def test_an_account_can_be_removed_when_its_key_is_gone(self):
        for gone in ("*.key", "*"):
            draft = self.draft()
            quote = self.api("review", draft=draft, models=["one"], unit="tokens", limit=100000)["quote"]
            with patch.object(ai, "launch"):
                pool = self.api("try", draft=draft, quote=quote, store="file")["pool"]
            for path in secret_store.folder().glob(gone):
                path.unlink()
            with self.assertRaises(ValueError):
                ai.key_for(self.ws, pool, ai.load(self.ws)[pool])
            self.api("remove", pool=pool)
            self.assertFalse(ai.load(self.ws))
            self.assertFalse(list(secret_store.folder().iterdir()))

    def test_an_ipv6_address_needs_no_port(self):
        for url, port in (("http://[::1]/v1", 80), ("https://[::1]/v1", 443), ("http://[::1]:81/v1", 81)):
            client = api_bridge.connection(url, 1)
            self.assertEqual((client.host, client.port), ("::1", port))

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

    def test_every_form_of_an_address_works(self):
        for runner, forms, base in (
                ("claude", ("https://a.test/v1", "a.test", " https://a.test/v1/messages/ ", "https://a.test/v1/chat/completions"), "https://a.test"),
                ("claude", ("https://a.test/anthropic/", "a.test/anthropic/v1"), "https://a.test/anthropic"),
                ("claude", ("localhost:11434/v1", "http://localhost:11434"), "http://localhost:11434"),
                ("codex", ("https://a.test/v1", "a.test/v1/responses", "https://a.test/v1/models"), "https://a.test/v1")):
            for form in forms:
                self.assertEqual(api_accounts.tidy(form, runner), base)
        with patch.object(api_accounts, "model_list", side_effect=[([], 404), (["one"], None)]) as asked:
            start = self.api("models", key=self.key, provider="custom", runner="codex", address="a.test")
        self.assertEqual([call.args[1] for call in asked.call_args_list], ["/models", "/v1/models"])
        self.assertEqual((start["models"], start["unit"]), (["one"], "tokens"))
        self.assertEqual(self.server.api_drafts[start["draft"]]["card"]["base_url"], "https://a.test/v1")

    def test_an_account_without_a_limit_counts_only(self):
        draft = self.draft()
        quote = self.api("review", draft=draft, models=["one"], unit="tokens", limit=None)["quote"]
        with patch.object(ai, "launch", side_effect=lambda ws, pool, card, *a, **k: ai.charge(ws, pool, card, "2026-12", model="one")):
            pool = self.api("try", draft=draft, quote=quote, store="file")["pool"]
        row, = ai.budgets(self.ws)
        self.assertEqual((row["pool"], row["spent"], row["limit"]), (pool, 12000, ai.NO_LIMIT))
        self.assertEqual(self.reader.snapshot(panel.base.NOW)["api"]["accounts"][0]["limit"], ai.NO_LIMIT)

    def test_a_refused_request_costs_nothing(self):
        real = subprocess.run

        def fake(command, **kwargs):
            if command[0] != "claude":
                return real(command, **kwargs)
            env = kwargs["env"]
            with call(env["ANTHROPIC_BASE_URL"], env["ANTHROPIC_AUTH_TOKEN"], model=env["ANTHROPIC_MODEL"]) as reply:
                reply.read()
            return subprocess.CompletedProcess(command, 1, b"{}", b"")

        for status, spent in ((404, 0), (500, 5000)):  # Nobody knows what a server did before it broke.
            self.provider.status = status
            draft = self.draft()
            quote = self.api("review", draft=draft, models=["one"], unit="tokens", limit=100000)["quote"]
            pool = self.server.api_drafts[draft]["card"]["budget"]
            with patch.object(subprocess, "run", side_effect=fake):
                self.assertIn(f"({status}", self.api("try", 400, draft=draft, quote=quote, store="file")["message"])
            ledger = ai.read(ai.budget_path(self.ws, dict(budget=pool)))
            self.assertEqual(float(ledger["total"][pool]), spent)

    def test_a_model_that_fails_does_not_stop_the_others(self):
        draft = self.draft()
        fields = dict(draft=draft, unit="tokens", limit=100000)
        review = self.api("review", models=["ONE", "one", "Two", "wrong"], **fields)
        self.assertEqual((review["models"], review["unlisted"]), (["one", "two", "wrong"], ["wrong"]))

        def launch(ws, pool, card, model, *args, **kwargs):
            if model == "wrong":
                raise ai.Refused(404, "model_not_found")

        for name, code in (("bad\nname", 400), ("My DeepSeek", 200)):
            review = self.api("review", code, models=["one", "two", "wrong"], name=name, **fields)
        self.assertEqual(review["name"], "My DeepSeek")
        with patch.object(ai, "launch", side_effect=launch):
            result = self.api("try", draft=draft, quote=review["quote"], store="file")
        self.assertEqual((result["models"], [row["model"] for row in result["failed"]]), (["one", "two"], ["wrong"]))
        card = ai.load(self.ws)[result["pool"]]
        self.assertEqual(self.reader.snapshot(panel.base.NOW)["api"]["accounts"][0]["name"], "My DeepSeek")
        self.assertEqual((card["models"], list(card["trials"])), (["one", "two"], ["one", "two"]))
        self.assertTrue(all(ai.approved(card, model) for model in card["models"]))
        self.assertEqual(ai.key_for(self.ws, result["pool"], card), self.key)
        draft = self.draft()
        fields["draft"] = draft
        self.assertIn("another name", self.api("review", 400, models=["one"], name="my deepseek", **fields)["message"])
        quote = self.api("review", models=["one", "two"], **fields)["quote"]
        with patch.object(ai, "launch", side_effect=[None, ai.Refused(401, "unauthorized")]):
            self.api("try", 400, draft=draft, quote=quote, store="file")
        self.assertEqual(len(ai.load(self.ws)), 1)

    def test_errors_name_the_reason_but_no_words_of_the_provider(self):
        for fields, reason in ((dict(address="ftp://a.test"), "server address"), (dict(key="with space"), "API key")):
            answer = self.api("models", 400, **{**dict(key=self.key, provider="custom", runner="claude", address="a.test"), **fields})
            self.assertIn(reason, answer["message"])
        draft = self.draft()
        answer = self.api("review", 400, draft=draft, models=["DeepSeek V4.1 Flash"], unit="tokens", limit=100000)
        self.assertIn("no spaces", answer["message"])
        self.assertIn("Start again", self.api("review", 400, draft="gone", models=["one"], unit="tokens", limit=1)["message"])
        for error, reason in ((ai.Refused(403, "terms_not_accepted"), "terms of use"), (ai.Refused(401, ""), "did not accept the key"),
                              (ai.Refused(503, "busy"), "does not answer"), (ValueError("File missing. Check"), "file tools"),
                              (ValueError("private " + self.key), "Could not add the account")):
            draft = self.draft()
            quote = self.api("review", draft=draft, models=["one"], unit="tokens", limit=100000)["quote"]
            with patch.object(ai, "launch", side_effect=error):
                self.assertIn(reason, self.api("try", 400, draft=draft, quote=quote, store="file")["message"])
        self.assertEqual(api_bridge.error_name(b'{"error": {"code": "http_404", "type": "invalid_request_error"}}'), "invalid_request_error")
        self.assertEqual(api_bridge.error_name(b""), "")

    def test_listed_prices_and_manual_model(self):
        start = self.api("models", provider="GLM", key=self.key)
        self.assertFalse(start["models"])
        quote = self.api("review", draft=start["draft"], unit="USD", limit=1, models=["glm-5.3"])
        self.assertIn("quote", quote)
        self.api("cancel", draft=start["draft"])
        with patch.object(api_accounts, "model_list", return_value=([], 0)):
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
