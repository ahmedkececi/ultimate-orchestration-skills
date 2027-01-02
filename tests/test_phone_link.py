"""Pairing and private Serve tests. No Tailscale daemon or network required."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "qb-benchmarks" / "scripts"))
import phone_link as phone


class PhoneTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, HOME=folder.name, USERPROFILE=folder.name, XDG_CONFIG_HOME=folder.name)
        env.start()
        self.addCleanup(env.stop)
        self.path = Path(folder.name) / "quebee" / "phone.json"

    def test_two_phones_reopen_and_revoke_independently(self):
        keys = []
        for name in ("Phone", "İkinci telefon"):
            secret = phone.pair_start()
            self.assertNotIn(secret, self.path.read_text())
            key = phone.pair_finish(secret, name)
            self.assertGreaterEqual(len(key), 43)
            self.assertIsNone(phone.pair_finish(secret, "Replay"))
            self.assertEqual(phone.device_of(key)["name"], name)
            keys.append(key)
        devices = phone.devices()
        self.assertEqual([set(row) for row in devices], [{"name", "id"}] * 2)
        self.assertNotEqual(keys[0], keys[1])
        for key in keys:
            self.assertNotIn(key, self.path.read_text())
        self.assertIsNone(phone.device_of("a" * 43))
        self.assertIsNone(phone.device_of(None))
        self.assertTrue(phone.forget(devices[0]["id"]))
        self.assertFalse(phone.forget(devices[0]["id"]))
        self.assertIsNone(phone.device_of(keys[0]))
        self.assertEqual(phone.device_of(keys[1]), devices[1])
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
            for path in self.path.parent.iterdir():
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_expiry_replacement_and_attempts(self):
        with patch.object(phone.time, "time", return_value=1000):
            old = phone.pair_start()
            new = phone.pair_start()
            self.assertIsNone(phone.pair_finish(old, "Old"))
        with patch.object(phone.time, "time", return_value=1300):
            self.assertIsNone(phone.pair_finish(new, "Late"))
        secret = phone.pair_start()
        for bad in (None, "💡", "A" * 32, "", "B" * 32):
            self.assertIsNone(phone.pair_finish(bad, "Phone"))
        self.assertIsNone(phone.pair_finish(secret, "Phone"))
        self.assertEqual(phone.devices(), [])
        with self.assertRaises(phone.PhoneError):
            phone.pair_finish(phone.pair_start(), "bad\nname")

    def test_rotating_senders_still_have_a_total_limit(self):
        secret = phone.pair_start()
        for sender in range(20):
            self.assertIsNone(phone.pair_finish("bad", "Phone", sender=str(sender)))
        self.assertIsNone(phone.pair_finish(secret, "Phone", sender="another"))

    def test_only_one_simultaneous_exchange(self):
        secret = phone.pair_start()
        with ThreadPoolExecutor(2) as pool:
            keys = list(pool.map(lambda name: phone.pair_finish(secret, name), ["A", "B"]))
        self.assertEqual(sum(map(bool, keys)), 1)
        self.assertEqual(len(phone.devices()), 1)

    def test_icon_transfer_cannot_revive_a_removed_phone(self):
        browser = phone.pair_finish(phone.pair_start(), "Browser")
        device = phone.device_of(browser)["id"]
        code = phone.pair_start(transfer=device)
        for _ in range(5):
            self.assertIsNone(phone.pair_finish("wrong", "Icon"))
        self.assertIsNone(phone.pair_finish(code, "Icon"))
        self.assertIsNotNone(phone.device_of(browser))
        code = phone.pair_start(transfer=device)
        phone.forget(device)
        self.assertIsNone(phone.pair_finish(code, "Icon"))
        self.assertEqual(phone.devices(), [])

    def test_invalid_data_is_not_overwritten(self):
        phone.pair_start()
        self.path.write_text("broken")
        with self.assertRaises(phone.PhoneError):
            phone.pair_start()
        self.assertEqual(self.path.read_text(), "broken")

    @unittest.skipIf(os.name == "nt", "Windows symlinks can require elevated privileges")
    def test_no_link_at_config_directory_data_or_lock(self):
        other = self.path.parents[1] / "other"
        other.mkdir()
        for path in (self.path.parent, self.path, self.path.with_name(".phone.json.lock")):
            path.parent.mkdir(exist_ok=True)
            path.symlink_to(other)
            with self.assertRaises((ValueError, OSError)):
                phone.pair_start()
            path.unlink()
        alias = self.path.parents[1] / "alias"
        alias.symlink_to(other)
        with patch.dict(os.environ, XDG_CONFIG_HOME=str(alias / "config")):
            with self.assertRaises(ValueError):
                phone.pair_start()
        self.assertEqual(list(other.iterdir()), [])

    def test_program_fallbacks_and_missing(self):
        with patch.object(phone.shutil, "which", return_value=None), patch.object(os, "access", return_value=True), \
                patch.object(Path, "is_file", return_value=True):
            with patch.object(sys, "platform", "darwin"):
                self.assertTrue(phone.tailscale().replace("\\", "/").endswith("/Tailscale.app/Contents/MacOS/Tailscale"))
            with patch.object(sys, "platform", "win32"):
                self.assertTrue(phone.tailscale().replace("\\", "/").endswith("/Tailscale/tailscale.exe"))
            with patch.object(sys, "platform", "linux"), self.assertRaises(phone.PhoneError) as caught:
                phone.status()
            self.assertIn("Install", str(caught.exception))
            self.assertIn("kur", caught.exception.text("tr"))


class ServeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dns = "pc.test-net.ts.net"
        self.port = str(phone.HTTPS_PORT)
        self.address = self.dns + ":" + self.port
        self.status = {"BackendState": "Running", "Self": {"DNSName": self.dns + "."}}
        self.config = None
        self.calls = []
        self.approval = None
        for mock in (patch.dict(os.environ, HOME=folder.name, XDG_CONFIG_HOME=folder.name),
                     patch.object(phone, "tailscale", return_value="fake"),
                     patch.object(subprocess, "run", side_effect=self.run_client)):
            mock.start()
            self.addCleanup(mock.stop)

    def run_client(self, cmd, *, stdin, capture_output, timeout, env, creationflags=0):
        if os.name == "nt":
            self.assertTrue(creationflags & subprocess.CREATE_NO_WINDOW)
        self.assertEqual(stdin, subprocess.DEVNULL)
        if sys.platform == "darwin":
            self.assertEqual(env["TAILSCALE_BE_CLI"], "1")
        self.assertTrue(capture_output)
        self.assertLessEqual(timeout, 10)
        if cmd == ["fake", "status", "--json"]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps(self.status).encode(), b"")
        if cmd == ["fake", "serve", "status", "--json"]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps(self.config).encode(), b"")
        self.calls.append(cmd)
        self.assertEqual(cmd[:5], ["fake", "serve", "--bg", "--https=" + self.port, "--set-path=/"])
        if isinstance(self.approval, Exception):
            raise self.approval
        if self.approval:
            return self.approval
        if self.config is None:
            self.config = {}
        self.config.setdefault("TCP", {})[self.port] = {"HTTPS": True}
        handlers = self.config.setdefault("Web", {}).setdefault(self.address, {"Handlers": {}})["Handlers"]
        if cmd[-1] == "off":
            del handlers["/"]
            if not handlers:
                del self.config["TCP"][self.port]
                del self.config["Web"][self.address]
        else:
            handlers["/"] = {"Proxy": cmd[-1]}
        return subprocess.CompletedProcess(cmd, 0, b"Available within your tailnet", b"")

    def test_missing_login_or_https_and_consent_on_timeout_or_exit(self):
        self.status["BackendState"] = "NeedsLogin"
        with self.assertRaisesRegex(phone.PhoneError, "sign in") as error:
            phone.serve(8123)
        self.assertIn("giriş yap", error.exception.text("tr"))
        self.status.update(BackendState="Running", CertDomains=None)
        with self.assertRaisesRegex(phone.PhoneError, "HTTPS"):
            phone.status()
        url = "https://login.tailscale.com/f/serve?node=example&x=1"
        out = ("Serve is not enabled. Visit\n  " + url + "\n").encode()
        for self.approval in (subprocess.TimeoutExpired([], 5, output=out),
                              subprocess.CompletedProcess([], 1, b"", out),
                              subprocess.CompletedProcess([], 0, out, b"")):
            with self.assertRaises(phone.PhoneError) as error:
                phone.serve(8123)
            for lang in ("en", "tr"):
                self.assertIn(url, error.exception.text(lang))

    def test_stable_origin_and_precise_off(self):
        self.config = {"TCP": {"443": {"HTTPS": True}}, "Web": {self.dns + ":443": {"Handlers": {}}}}
        self.assertEqual(phone.status(), self.dns)
        url = phone.serve(8123)
        self.assertEqual(url, "https://" + self.address)
        self.assertEqual(phone.serve(8124), url)
        with self.assertRaises(phone.PhoneError):
            phone.serve(8123, False)
        handlers = self.config["Web"][self.address]["Handlers"]
        handlers["/user"] = {"Text": "leave me"}
        phone.serve(8124, False)
        self.assertEqual([cmd[5:] for cmd in self.calls], [["http://127.0.0.1:8123"],
                         ["http://127.0.0.1:8124"], ["http://127.0.0.1:8124", "off"]])
        self.assertEqual(handlers, {"/user": {"Text": "leave me"}})
        self.assertEqual(self.config["TCP"]["443"], {"HTTPS": True})

    def test_zero_exit_without_a_mapping_and_repeated_off(self):
        self.approval = subprocess.CompletedProcess([], 0, b"", b"")
        with self.assertRaisesRegex(phone.PhoneError, "Serve"):
            phone.serve(8123)
        self.approval = None
        phone.serve(8123)
        phone.serve(8123, False)
        phone.serve(8123, False)
        self.assertEqual(len(self.calls), 3)

    def rename(self, *, keep):
        """Tailscale can move our entry to the new name or leave it under the old one."""
        old, self.dns = self.address, "new-pc.other-net.ts.net"
        self.address = self.dns + ":" + self.port
        self.status["Self"]["DNSName"] = "New-PC.other-net.ts.net."
        if not keep:
            self.config["Web"][self.address] = self.config["Web"].pop(old)
        return old

    def test_renamed_computer(self):
        for keep in (False, True):
            for on in (True, False):
                with self.subTest(keep=keep, on=on):
                    self.setUp()
                    phone.serve(8123)
                    self.rename(keep=keep)
                    if on:
                        self.assertEqual(phone.serve(8124), "https://" + self.address)
                    else:
                        phone.serve(8123, False)
                    # The name is stored, so turning it on again works too.
                    self.assertEqual(phone.serve(8125), "https://" + self.address)
                    self.assertEqual(self.config["Web"][self.address], {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8125"}}})

    def test_a_changed_entry_under_the_old_name_is_not_ours(self):
        phone.serve(8123)
        old = self.rename(keep=True)
        self.config["Web"][old]["Handlers"]["/"] = {"Text": "user's page"}
        with self.assertRaises(phone.PhoneError):
            phone.serve(8123)
        self.assertEqual(len(self.calls), 1)

    def test_never_adopt_or_remove_an_unowned_entry(self):
        tcp = {"TCP": {self.port: {"HTTPS": True}}}
        for self.config in (tcp, {"Foreground": {"other": tcp}}, {"AllowFunnel": {self.address: True}},
                            dict(tcp, Web={self.address: {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8123"}}}})):
            for on in (True, False):
                with self.assertRaises(phone.PhoneError):
                    phone.serve(8123, on)
        for bad in (True, 0, 65536, "1234 off"):
            with self.assertRaises(phone.PhoneError):
                phone.serve(bad)
        self.assertFalse(self.calls)

    def test_someone_changed_our_proxy(self):
        phone.serve(8123)
        self.config["Web"][self.address]["Handlers"]["/"] = {"Text": "user's page"}
        with self.assertRaises(phone.PhoneError):
            phone.serve(8123, False)
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
