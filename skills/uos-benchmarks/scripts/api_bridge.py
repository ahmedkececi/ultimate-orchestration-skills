"""Give a single worker a temporary loopback endpoint."""

from contextlib import contextmanager, suppress
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import socket
import threading
from urllib.parse import urlsplit

import shared_quota


def connection(url, timeout):
    address = urlsplit(url)
    client = HTTPSConnection if address.scheme == "https" else HTTPConnection
    return client(address.hostname, address.port, timeout=timeout)


def forward(reply, output, key):
    # Keep just the possible start of a key, even across HTTP chunk boundaries.
    pending = b""
    while True:
        chunk = reply.read1(65536)
        if not chunk:
            output.write(pending)
            return
        data = (pending + chunk).replace(key, b"[removed]")
        end = data.find(key[:1], max(0, len(data) - len(key) + 1))
        while end >= 0 and not key.startswith(data[end:]):
            end = data.find(key[:1], end + 1)
        if end < 0:
            end = len(data)
        output.write(data[:end])
        pending = data[end:]


class Handler(BaseHTTPRequestHandler):
    timeout = 15

    def log_message(self, *args):
        pass

    def refuse(self, status):
        self.send_response(status)
        self.end_headers()

    def do_POST(self):
        server = self.server
        auth = self.headers.get_all("Authorization", [])
        if not (len(auth) == 1 and secrets.compare_digest(auth[0].encode(), b"Bearer " + server.token)):
            return self.refuse(403)
        claude = server.card["runner"] == "claude"
        path, _, query = self.requestline.split()[1].partition("?")
        if claude:
            if path not in ("/v1/messages", "/v1/messages/count_tokens") or query not in ("", "beta=true"):
                return self.refuse(404)
            route = self.path
        elif path == "/v1/responses" and not query:
            route = "/responses"
        else:
            return self.refuse(404)
        try:
            length, = self.headers.get_all("Content-Length", [])
            if "Transfer-Encoding" in self.headers or not 0 < int(length) <= 32 * 1024 * 1024:
                raise ValueError
            raw = self.rfile.read(int(length))
            body = json.loads(raw.decode("utf-8"), object_pairs_hook=shared_quota._unique)
            if len(raw) != int(length) or not isinstance(body, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return self.refuse(400)
        if body.get("model") not in server.card["models"] or not server.active:
            return self.refuse(403)
        self.relay(route, raw)

    def relay(self, route, raw):
        server = self.server
        headers = {"Content-Type": "application/json"}
        for name in ("Accept", "anthropic-version", "anthropic-beta"):
            if name in self.headers:
                headers[name] = self.headers[name]
        base = server.card["base_url"]
        upstream = connection(base, 180)
        peer = None
        started = False
        try:
            upstream.connect()
            peer = upstream.sock
            server.peers.add(peer)
            if not server.active:
                return
            key = server.secret
            headers["Authorization"] = "Bearer " + key
            upstream.request("POST", urlsplit(base).path.rstrip("/") + route, raw, headers)
            with upstream.getresponse() as reply:
                # Never copy upstream diagnostics, reason phrases, cookies or redirect targets.
                if not 200 <= reply.status < 300 or reply.getheader("Content-Encoding", "identity") != "identity":
                    return self.refuse(reply.status if 400 <= reply.status <= 599 else 502)
                started = True
                self.send_response(reply.status)
                stream = reply.getheader("Content-Type", "").startswith("text/event-stream")
                self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
                self.end_headers()
                forward(reply, self.wfile, key.encode())
        except (HTTPException, OSError, ValueError):
            if not started:
                self.refuse(502)
        finally:
            server.peers.discard(peer)
            upstream.close()


class Bridge(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass  # No tracebacks from untrusted requests or provider responses.


@contextmanager
def worker(card, key):
    if not key:
        yield card, key
        return
    token = secrets.token_urlsafe(32)
    with Bridge(("127.0.0.1", 0), Handler) as server:
        server.card, server.secret, server.token = card, key, token.encode()
        server.peers = set()
        server.active = True
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}"
        try:
            yield dict(card, base_url=url + ("/v1" if card["runner"] == "codex" else "")), token
        finally:
            server.active = False
            server.secret = ""
            for peer in server.peers.copy():
                with suppress(OSError):
                    peer.shutdown(socket.SHUT_RDWR)
            server.shutdown()
            thread.join()
