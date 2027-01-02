"""RFC 6979 known answers and Web Push over a fake HTTPS connection."""

import base64
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "qb-benchmarks" / "scripts"))
import phone_link
import web_push as push


def decode(segment):
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


class ES256Tests(unittest.TestCase):
    def test_rfc6979_appendix_a_2_5(self):
        # Published test key, NIST P-256 and SHA-256.
        private = 0xC9AFA9D845BA75166B5C215767B1D6934E50C3DB36E89B127B8A622B120F6721
        public = bytes.fromhex("04"
                               "60FED4BA255A9D31C961EB74C6356D68C049B8923B61FA6CE669622E60F29FB6"
                               "7903FE1008B8BC99A41AE9E95628BC64F2F1B20C2D7E9F5177A3C294D4462299")
        self.assertEqual(decode(push._public(private)), public)
        vectors = [
            (b"sample", 0xA6E3C57DD01ABE90086538398355DD4C3B17AA873382B0F24D6129493D8AAD60,
             "EFD48B2AACB6A8FD1140DD9CD45E81D69D2C877B56AAF991C34D0EA84EAF3716",
             "F7CB1C942D657C41D436C7A1B6E29F65F3E900DBB9AFF4064DC4AB2F843ACDA8"),
            (b"test", 0xD16B6AE827F17175E040871A1C7EC3500192C4C92677336EC2537ACAEE0008E0,
             "F1ABB023518351CD71D881567B1EA663ED3EFCF6C5132B354F28D3B0B7D38367",
             "019F4113742A2B14BD25926B49C649155F267E60D3814B4C0CC84250E46F0083"),
        ]
        for message, k, r, s in vectors:
            digest = int.from_bytes(hashlib.sha256(message).digest(), "big")
            self.assertEqual(next(push._nonces(private, digest)), k)
            self.assertEqual(push._sign(private, message), bytes.fromhex(r + s))


class PushTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, HOME=folder.name, USERPROFILE=folder.name, XDG_CONFIG_HOME=folder.name)
        env.start()
        self.addCleanup(env.stop)
        self.path = Path(folder.name) / "quebee" / "phone.json"
        key = phone_link.pair_finish(phone_link.pair_start(), "My phone")
        self.id = phone_link.device_of(key)["id"]
        self.endpoint = "https://web.push.apple.com/Q/private"
        mock = patch.object(push, "HTTPSConnection")
        self.connect = mock.start()
        self.addCleanup(mock.stop)
        self.connection = self.connect.return_value
        self.response = self.connection.getresponse.return_value.__enter__.return_value
        self.response.status = 201

    def test_vapid_request_and_private_storage(self):
        output = io.StringIO()
        now = 1800000000
        with redirect_stdout(output), redirect_stderr(output), patch.object(push.time, "time", return_value=now):
            key = push.public_key()
            push.subscribe(self.id, self.endpoint)
            self.assertTrue(push.send(self.id))
            self.assertEqual(push.public_key(), key)
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(len(decode(key)), 65)
        self.assertEqual(decode(key)[0], 4)
        self.assertNotIn("=", key)
        self.connect.assert_called_once_with("web.push.apple.com", timeout=push.TIMEOUT)
        self.assertLessEqual(push.TIMEOUT, 5)
        method, target, body, headers = self.connection.request.call_args.args
        self.assertEqual((method, target, body), ("POST", "/Q/private", b""))
        self.assertEqual(set(headers), {"Authorization", "TTL", "Topic"})
        self.assertGreater(int(headers["TTL"]), 0)
        token, public = headers["Authorization"].split(", k=")
        self.assertEqual(public, key)
        self.assertTrue(token.startswith("vapid t="))
        header, claims, signature = token[8:].split(".")
        self.assertEqual(json.loads(decode(header)), {"typ": "JWT", "alg": "ES256"})
        fields = json.loads(decode(claims))
        self.assertEqual(fields["aud"], "https://web.push.apple.com")
        self.assertTrue(now < fields["exp"] <= now + 86400)
        self.assertTrue(fields["sub"].startswith("https://"))
        private = json.loads(self.path.read_text())["vapid"]
        self.assertTrue(private not in str(headers))
        self.assertEqual(decode(signature), push._sign(int(private, 16), f"{header}.{claims}".encode()))
        self.assertEqual(phone_link.devices(), [{"name": "My phone", "id": self.id}])
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_allowlist_applies_before_saving_and_again_before_sending(self):
        for url in (self.endpoint, "https://updates.push.services.mozilla.com/wpush/v2/id",
                    "https://fcm.googleapis.com:443/fcm/send/id",
                    "https://wns2-db5p.notify.windows.com/w/?token=abc%2Fdef"):
            push.subscribe(self.id, url)
        for bad in ("http://web.push.apple.com/Q/id", "https://web.push.apple.com.bad.example/Q/id",
                    "https://notfcm.googleapis.com/a", "https://127.0.0.1/a", "https://[::1]/a",
                    "https://someone@fcm.googleapis.com/a", "https://fcm.googleapis.com@other.test/a",
                    "https://example.com\\@web.push.apple.com/a", "https://web.push.apple.com:8443/a",
                    "https://web.push.apple.com/a\r\nX: 1", "https://web.push.apple.com/a#b",
                    "https://web.push.apple.com//bad.example/path", None, "https://[invalid/"):
            with self.assertRaises(phone_link.PhoneError):
                push.subscribe(self.id, bad)
        self.assertTrue(push.send(self.id))
        self.assertEqual(self.connection.request.call_args.args[1], "/w/?token=abc%2Fdef")
        with phone_link.store() as data:
            data["devices"][0]["endpoint"] = "https://127.0.0.1/private"
        with self.assertRaises(phone_link.PhoneError):
            push.send(self.id)
        self.connect.assert_called_once()

    def test_redirects_and_transient_errors_keep_subscription(self):
        push.subscribe(self.id, self.endpoint)
        for status in (301, 307, 401, 429, 503):
            self.response.status = status
            self.assertFalse(push.send(self.id))
        self.assertEqual(self.connect.call_count, 5)
        self.connection.request.side_effect = TimeoutError
        self.assertFalse(push.send(self.id))
        self.connection.request.side_effect = None
        self.response.status = 201
        self.assertTrue(push.send(self.id))

    def test_timeout_even_if_name_lookup_stalls(self):
        release = Event()
        self.addCleanup(release.set)
        self.connect.side_effect = lambda *a, **kw: (release.wait(2), self.connection)[1]
        with patch.object(push, "TIMEOUT", 0.05):
            self.assertIsNone(push._post("web.push.apple.com", "/Q/id", "fake"))

    def test_gone_removes_only_the_old_subscription(self):
        for self.response.status in (404, 410):
            push.subscribe(self.id, self.endpoint)
            self.connect.reset_mock()
            self.assertFalse(push.send(self.id))
            self.assertFalse(push.send(self.id))
            self.connect.assert_called_once()
            self.assertEqual(len(phone_link.devices()), 1)
        push.subscribe(self.id, self.endpoint)
        self.connection.request.side_effect = lambda *args: push.subscribe(self.id, self.endpoint + "2")
        self.assertFalse(push.send(self.id))
        self.connection.request.side_effect = None
        self.response.status = 201
        self.assertTrue(push.send(self.id))
        self.assertEqual(self.connection.request.call_args.args[1], "/Q/private2")
        phone_link.forget(self.id)
        self.assertFalse(push.send(self.id))
        with self.assertRaises(phone_link.PhoneError):
            push.subscribe(self.id, self.endpoint)

    def test_corrupt_key_is_not_replaced_or_echoed(self):
        with phone_link.store() as data:
            data["vapid"] = "broken-key"
        with self.assertRaises(phone_link.PhoneError) as exc:
            push.public_key()
        self.assertNotIn("broken-key", str(exc.exception))
        self.assertEqual(json.loads(self.path.read_text())["vapid"], "broken-key")


if __name__ == "__main__":
    unittest.main()
