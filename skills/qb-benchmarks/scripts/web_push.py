"""Payload-free Web Push (RFC 8030 and RFC 8292).

Give public_key() to PushManager.subscribe as applicationServerKey. Save
only the endpoint with subscribe(device_id, endpoint), using the ID from
phone_link.device_of(). The service worker fetches waiting notices on push.
"""

import base64
from contextlib import closing, suppress
import hashlib
import hmac
from http.client import HTTPException, HTTPSConnection
import json
import os
from pathlib import Path
import re
import secrets
import sys
from threading import Thread
import time
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from check_updates import DEFAULT_REPO
from phone_link import PhoneError, project_id, store
import relay_state


# NIST P-256. Only fixed-base multiplication is needed for public keys and ES256.
# As with other Python big-integer operations, this is not constant-time.
P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
     0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)


def _add(a, b):
    if a is None or b is None:
        return b if a is None else a
    x, y = a
    u, v = b
    if x != u:
        slope = (v - y) * pow(u - x, -1, P) % P
    elif (y + v) % P == 0:
        return None
    else:
        slope = (3 * x * x - 3) * pow(2 * y, -1, P) % P
    X = (slope * slope - x - u) % P
    return X, (slope * (x - X) - y) % P


def _point(scalar):
    # Maintain adjacent multiples. One addition and one doubling per bit.
    points = [None, G]
    for i in range(255, -1, -1):
        bit = (scalar >> i) & 1
        points[1 - bit] = _add(*points)
        points[bit] = _add(points[bit], points[bit])
    return points[0]


def _octets(number):
    return number.to_bytes(32, "big")


def _nonces(private, digest):
    """RFC 6979 §3.2, with both qlen and hlen equal to 256."""
    seed = _octets(private) + _octets(digest % N)
    key, value = bytes(32), b"\x01" * 32
    for marker in (b"\x00", b"\x01"):
        key = hmac.digest(key, value + marker + seed, "sha256")
        value = hmac.digest(key, value, "sha256")
    while True:
        value = hmac.digest(key, value, "sha256")
        candidate = int.from_bytes(value, "big")
        if 0 < candidate < N:
            yield candidate
        key = hmac.digest(key, value + b"\x00", "sha256")
        value = hmac.digest(key, value, "sha256")


def _sign(private, message):
    digest = int.from_bytes(hashlib.sha256(message).digest(), "big")
    for k in _nonces(private, digest):
        r = _point(k)[0] % N
        s = pow(k, -1, N) * (digest + r * private) % N
        if r and s:
            return _octets(r) + _octets(s)  # JWS uses fixed-width r || s.


def _private(data):
    if "vapid" not in data:
        data["vapid"] = _octets(secrets.randbelow(N - 1) + 1).hex()
    value = data["vapid"]
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value) or not 0 < int(value, 16) < N:
        raise PhoneError("Quebee cannot read the notification key.")
    return int(value, 16)


def _base64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _public(private):
    x, y = _point(private)
    return _base64(b"\x04" + _octets(x) + _octets(y))


def public_key():
    """The machine's uncompressed P-256 public key in base64url form."""
    with store() as data:
        private = _private(data)
    return _public(private)


def _authorization(private, host):
    # Keep the JWT stable within an hour, including across processes.
    claims = {"aud": "https://" + host, "exp": (int(time.time()) // 3600 + 12) * 3600,
              "sub": "https://github.com/" + DEFAULT_REPO}
    header = _base64(b'{"typ":"JWT","alg":"ES256"}')
    token = header + "." + _base64(json.dumps(claims, separators=(",", ":")).encode())
    signature = _base64(_sign(private, token.encode("ascii")))
    return f"vapid t={token}.{signature}, k={_public(private)}"


HOSTS = {"web.push.apple.com", "fcm.googleapis.com", "updates.push.services.mozilla.com"}
TIMEOUT = 5


def _endpoint(value):
    error = PhoneError("This notification address is not supported.")
    if not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,4096}", value) or "#" in value or "\\" in value:
        raise error
    try:
        url = urlsplit(value)
    except ValueError:
        raise error from None
    host = url.hostname
    if (url.scheme != "https" or not host or url.netloc.lower() not in (host, host + ":443")
            or not url.path.startswith("/") or url.path.startswith("//") or url.path == "/"):
        raise error
    if host not in HOSTS and not re.fullmatch(r"wns[0-9]*-[a-z0-9-]{1,50}\.notify\.windows\.com", host):
        raise error
    return host, url.path + ("?" + url.query if url.query else "")


def subscribe(device_id, endpoint):
    _endpoint(endpoint)
    with store() as data:
        for device in data["devices"]:
            if device["id"] == device_id:
                _private(data)
                device["endpoint"] = endpoint
                return
        raise PhoneError("This phone is no longer paired.")


def unsubscribe(device_id, *, expected=None):
    with store() as data:
        for device in data["devices"]:
            if device["id"] == device_id and (expected is None or device.get("endpoint") == expected):
                device.pop("endpoint", None)
                device.pop("notice", None)
                device.pop("notices", None)


def _post(host, path, authorization):
    result = []

    def request():
        # A phone that is off gets the notice within a day. This performs one direct request and never follows redirects.
        try:
            with closing(HTTPSConnection(host, timeout=TIMEOUT)) as connection:
                # One empty push fetches all notices. With a topic only the last one waits for a phone that is off.
                connection.request("POST", path, b"", {"Authorization": authorization, "TTL": "86400", "Topic": "quebee"})
                with connection.getresponse() as response:
                    result.append(response.status)
        except (OSError, HTTPException, ValueError):
            pass

    # Bound the caller's wait even if DNS or a slow peer outlasts the socket timeout.
    worker = Thread(target=request, daemon=True)
    worker.start()
    worker.join(TIMEOUT)
    return result[0] if result else None


def send(device_id):
    """Return whether the push service accepted the empty message."""
    with store() as data:
        endpoint = next((d.get("endpoint") for d in data["devices"] if d["id"] == device_id), None)
        if not endpoint:
            return False
        host, path = _endpoint(endpoint)
        private = _private(data)
    status = _post(host, path, _authorization(private, host))
    if status in (404, 410):
        unsubscribe(device_id, expected=endpoint)
    return status is not None and 200 <= status < 300


def known(data):
    """All projects of this computer that still exist. The panel on the computer lists them."""
    found = {}
    for key, row in data.get("projects", {}).items():
        ws = Path(row["path"])
        with suppress(OSError, ValueError):
            if ws.is_absolute() and ws.is_dir() and ws.resolve() == ws and project_id(ws) == key:
                found[key] = ws
    return found


def available(data):
    """The projects that a paired phone can open."""
    found = {}
    for key, ws in known(data).items():
        with suppress(OSError, ValueError):
            if data["projects"][key]["connected"] or data.get("auto", True) and relay_state.settings(ws)["enabled"]:
                found[key] = ws
    return found


def names(choices):
    """Names for a list. Two folders with the same name also show the folder around them."""
    seen = [ws.name for ws in choices.values()]
    return {key: ws.name if seen.count(ws.name) == 1 else f"{ws.parent.name}/{ws.name}" for key, ws in choices.items()}


def _save(notices, notice, closed=()):
    key = notice["project"] or ""
    if key in notices:
        old = notices[key]
        number = old.get("question")
        if old["at"] >= notice["at"] or (number and number not in closed and notice.get("question") in (None, number)):
            return False
    notices[key] = notice
    return True


def _notices(device, allowed):
    notices = device.setdefault("notices", {})
    old = device.pop("notice", None)
    if old:
        _save(notices, old)
    for key in notices.keys() - allowed - {""}:
        del notices[key]
    return notices


def take(device_id):
    with store() as data:
        choices = available(data)
        gone = data.get("projects", {}).keys() - choices.keys()
    saved = []
    with store() as data:
        for device in data["devices"]:
            if device["id"] == device_id:
                notices = _notices(device, data.get("projects", {}).keys() - gone)
                saved = [dict(row) for row in notices.values()]
                for row in notices.values():
                    row["shown"] = True
                break
    # An answer may have arrived while the phone was offline. Read chat outside the phone lock.
    current = [row for row in saved if _question(choices.get(row.get("project")), row, row.get("question"))]
    if not current:
        return {"notices": []}
    waiting = [row for row in current if not row.get("shown")]
    last = max(current, key=lambda row: row["at"])
    # Two pushes can arrive together. The second shows the last notice again, in its old place.
    return dict(last, shown=True, notices=waiting or [last])


def _question(ws, notice, number):
    """Add buttons only while the question still needs an answer."""
    if not number or not ws:
        return True
    try:
        _, chat, opened = relay_state.conversation(ws, limit=None)
    except (OSError, ValueError):
        return True  # Without buttons, but nobody misses a question.
    question = opened.get(number)
    # The answer can arrive before the manager clears the question.
    if not question or any(row.get("kind") == "answer" and row.get("to") == number for row in chat):
        return False
    if question.get("approve"):
        if question["approve"]["do"] != "commit":
            return True
        notice["approval"] = True
    notice.update(question=question["id"], options=question.get("options") or [])
    return True


def deliver(title, body, at, question=0, *, cwd=None):
    """Run only in the notification child."""
    folder = (Path(cwd) if cwd else Path.cwd()).resolve()
    with store() as data:
        rows = data.get("projects", {})
        project = next((key for path in (folder, *folder.parents) if (key := project_id(path)) in rows), None)
        pending = {row["question"] for device in data["devices"]
                   for row in (device.get("notices", {}).get(project), device.get("notice"))
                   if row and row.get("project") == project and row.get("question")}
    choices = available(data)
    ws = choices.get(project)
    if ws:
        title = ws.name
    elif project in rows:
        return
    else:
        project = None
    notice = {"title": title, "body": body, "at": at, "project": project}
    if ws and question:
        notice["question"] = question  # Even approvals without buttons need an answer.
    if not _question(ws, notice, question):
        return
    # Check outside the phone lock. A newer question saved meanwhile stays protected.
    closed = {number for number in pending if not question and not _question(ws, {}, number)}
    gone = rows.keys() - choices.keys()
    ids = []
    with store() as data:
        allowed = data.get("projects", {}).keys() - gone
        if project and project not in allowed:
            return
        for device in data["devices"]:
            if device.get("endpoint") and _save(_notices(device, allowed), notice, closed):
                ids.append(device["id"])
    for device_id in ids:
        with suppress(Exception):
            send(device_id)
