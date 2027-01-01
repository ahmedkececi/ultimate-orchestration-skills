"""Give a single worker a temporary loopback endpoint."""

from contextlib import contextmanager, suppress
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import queue
import re
import secrets
import socket
from socketserver import TCPServer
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


def local(url):
    """A model on this computer answers late because it works. A second request would only slow it down."""
    host = urlsplit(url).hostname or ""
    return host in ("localhost", "::1") or re.fullmatch(r"127(?:\.\d+){3}", host) is not None


def silent(head):
    """Has the provider only confirmed the request so far?"""
    return not any(line.startswith(b"data:") and not any(name in line for name in EARLY) for line in head.split(b"\n")[:-1])


def forward(reply, write, clean, data=b""):
    """Pass on whole lines. Events and JSON cannot be read before the end of a line anyway."""
    rest = b""
    while True:
        if not data and reply.length != 0:  # None for chunks and answers without a length.
            data = reply.read1(65536)  # Unlike readline(), it reports a missing last chunk.
        if not data:
            break
        lines, end, tail = data.rpartition(b"\n")
        if end:
            write(clean(rest + lines + end))
            rest = b""
        rest += tail
        data = b""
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
PATIENCE = 30  # Seconds. Healthy answers began within 21, also with a long first message.
EARLY = (b'"message_start"', b'"ping"', b'"response.created"', b'"response.in_progress"', b'"response.queued"')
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
        done, tries = queue.Queue(), []

        def send():
            tries.append(Try(server, route, raw, headers, done))
            threading.Thread(target=tries[-1].run, daemon=True).start()

        started = False
        try:
            send()
            try:
                found = done.get(timeout=PATIENCE)
            except queue.Empty:  # Some requests get stuck at the provider. A second one is often answered at once.
                if server.active and not local(server.card["base_url"]):
                    headers.pop("Idempotency-Key", None)  # With the same key, the provider could wait for the stuck one.
                    server.unanswered += len(raw) // 3  # The provider may count both. Rather too many tokens than too few.
                    send()
                found = done.get()
            if not found.good and len(tries) == 2:
                found = done.get()  # One failed. The other can still answer.
            if found.reply is None:
                raise HTTPException("No answer.")
            reply, clean = found.reply, hide(found.key)
            # Never copy other headers, reason phrases, cookies or redirect targets.
            if not found.good:
                failed = 400 <= reply.status <= 599
                body = problem(reply, clean) if failed else b""
                server.refused[:] = [reply.status, error_name(body)]
                return self.refuse(reply.status if failed else 502, body,
                                   [(name, reply.headers[name]) for name in RETRY
                                    if re.fullmatch(r"[\w ,:.-]{1,40}", reply.headers.get(name, ""))])
            started = server.answered = True
            for other in tries:
                if other is not found:
                    other.close()
            self.close_connection = True
            self.send_response(reply.status)
            self.send_header("Content-Type", "text/event-stream" if found.stream else "application/json")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self.end_headers()
            forward(reply, self.chunk, clean, found.head)
            self.chunk(b"")
        except (HTTPException, OSError, ValueError):
            if not started:
                server.refused[:] = [502, ""]
                self.refuse(502)
        finally:
            for one in tries:
                one.close()


class Try:
    """One request to the provider, up to the point where it really begins to answer."""

    def __init__(self, server, route, raw, headers, done):
        self.server, self.route, self.raw, self.headers, self.done = server, route, raw, dict(headers), done
        self.peer = self.reply = None
        self.head, self.good, self.stream, self.closed = b"", False, False, False
        self.upstream = connection(server.card["base_url"], 600)  # As long as the clients wait themselves.

    def run(self):
        try:
            self.upstream.connect()
            self.peer = self.upstream.sock
            self.server.peers.add(self.peer)
            if self.closed or not self.server.active:
                raise HTTPException("Not needed any more.")
            self.key = self.server.secret
            self.headers["Authorization"] = "Bearer " + self.key
            self.upstream.request("POST", urlsplit(self.server.card["base_url"]).path.rstrip("/") + self.route, self.raw, self.headers)
            reply = self.upstream.getresponse()
            self.good = 200 <= reply.status < 300 and reply.getheader("Content-Encoding", "identity") == "identity"
            self.stream = reply.getheader("Content-Type", "").startswith("text/event-stream")
            while self.good and self.stream and reply.length != 0 and silent(self.head):
                data = reply.read1(65536)
                if not data:
                    break
                self.head += data
            self.reply = reply
        except (HTTPException, OSError, ValueError, AttributeError):  # AttributeError: closed while it was reading.
            self.good = False
        self.done.put(self)

    def close(self):
        self.closed = True
        self.server.peers.discard(self.peer)
        if self.peer:
            with suppress(OSError):
                self.peer.shutdown(socket.SHUT_RDWR)
        if self.reply or not self.peer:
            with suppress(OSError):
                self.upstream.close()


class Bridge(ThreadingHTTPServer):
    timeout = 1  # Fallback if the wakeup connection fails.

    def server_bind(self):
        """Without HTTPServer's question for the name of this computer. In some networks the answer takes half a minute."""
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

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
        server.peers, server.refused, server.answered, server.unanswered = set(), [], False, 0
        server.active = True
        thread = threading.Thread(target=server.serve, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}"
        try:
            yield dict(card, base_url=url + ("/v1" if card["runner"] == "codex" else ""), refused=server.refused, answered=lambda: server.answered,
                       unanswered=lambda: server.unanswered), token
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
