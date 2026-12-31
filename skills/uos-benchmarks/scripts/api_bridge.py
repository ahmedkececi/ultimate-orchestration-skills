"""Give a single worker a temporary loopback endpoint."""

from contextlib import contextmanager, suppress
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
import secrets
import socket
import sys
import threading
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import shared_quota


def connection(url, timeout):
    address = urlsplit(url)
    client = HTTPSConnection if address.scheme == "https" else HTTPConnection
    # Without a port, http.client looks for one in an IPv6 address.
    return client(address.hostname, address.port or (443 if address.scheme == "https" else 80), timeout=timeout)


def hide(key):
    """Remove the key from a line. JSON can write each of its characters as an escape, too."""
    forms = (rf"(?:{re.escape(char)}|\\+u{ord(char):04x}" + (r"|\\+[/\"\\])" if char in '/"\\' else ")") for char in key)
    pattern = re.compile("".join(forms).encode(), re.IGNORECASE)
    return lambda line: pattern.sub(b"[removed]", line)


def forward(reply, write, clean):
    """Pass on whole lines. Events and JSON cannot be read before the end of a line anyway."""
    rest = b""
    while reply.length != 0:  # None for chunks and answers without a length.
        data = reply.read1(65536)  # Unlike readline(), it reports a missing last chunk.
        if not data:
            break
        lines, end, tail = data.rpartition(b"\n")
        if end:
            write(clean(rest + lines + end))
            rest = b""
        rest += tail
    if rest:
        write(clean(rest))
    if reply.length:
        raise HTTPException("The answer ended early.")


def problem(reply, clean):
    """What the client needs to handle an error: its type, code and message, without anything else."""
    with suppress(ValueError, AttributeError, RecursionError, HTTPException, OSError):
        found = json.loads(reply.read(65536))["error"]
        fields = {name: found[name] for name in ("type", "code", "message") if isinstance(found.get(name), str)}
        text = json.dumps({"type": "error", "error": {name: value[:500] for name, value in fields.items()}})
        return clean(text.encode())
    return b""


def error_name(body):
    """The short name of an error, such as terms_not_accepted. Free text of the provider stays out."""
    with suppress(ValueError, KeyError):
        error = json.loads(body)["error"]
        return next((error[key] for key in ("code", "type") if re.fullmatch(r"[a-z_]{3,40}", error.get(key, ""))), "")
    return ""


PASSED = ("Accept", "anthropic-version", "anthropic-beta", "Idempotency-Key")
RETRY = ("Retry-After", "retry-after-ms", "x-should-retry")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # Its chunks show the client whether an answer is complete.
    timeout = 15

    def log_message(self, *args):
        pass

    def refuse(self, status, body=b"", headers=()):
        self.close_connection = True
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def chunk(self, data):
        self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))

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
        for name in PASSED:
            if name in self.headers:
                headers[name] = self.headers[name]
        base = server.card["base_url"]
        upstream = connection(base, 600)  # As long as the clients wait themselves.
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
            clean = hide(key)
            with upstream.getresponse() as reply:
                # Never copy other headers, reason phrases, cookies or redirect targets.
                if not 200 <= reply.status < 300 or reply.getheader("Content-Encoding", "identity") != "identity":
                    failed = 400 <= reply.status <= 599
                    body = problem(reply, clean) if failed else b""
                    server.refused[:] = [reply.status, error_name(body)]
                    return self.refuse(reply.status if failed else 502, body,
                                       [(name, reply.headers[name]) for name in RETRY
                                        if re.fullmatch(r"[\w ,:.-]{1,40}", reply.headers.get(name, ""))])
                started = server.answered = True
                self.close_connection = True
                self.send_response(reply.status)
                stream = reply.getheader("Content-Type", "").startswith("text/event-stream")
                self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
                self.send_header("Transfer-Encoding", "chunked")
                self.send_header("Connection", "close")
                self.end_headers()
                forward(reply, self.chunk, clean)
                self.chunk(b"")
        except (HTTPException, OSError, ValueError):
            if not started:
                server.refused[:] = [502, ""]
                self.refuse(502)
        finally:
            server.peers.discard(peer)
            upstream.close()


class Bridge(ThreadingHTTPServer):
    timeout = 1  # Fallback if the wakeup connection fails.

    def serve(self):
        while self.active:
            self.handle_request()

    def verify_request(self, request, client_address):
        return self.active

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
        server.peers, server.refused, server.answered = set(), [], False
        server.active = True
        thread = threading.Thread(target=server.serve, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}"
        try:
            yield dict(card, base_url=url + ("/v1" if card["runner"] == "codex" else ""), refused=server.refused, answered=lambda: server.answered), token
        finally:
            server.active = False
            server.secret = ""
            for peer in server.peers.copy():
                with suppress(OSError):
                    peer.shutdown(socket.SHUT_RDWR)
            # Wake the accept loop immediately, including when no request was made.
            with suppress(OSError):
                socket.create_connection(server.server_address, timeout=0.1).close()
            thread.join()
