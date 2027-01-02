"""No real credentials. The optional macOS test owns a unique disposable item."""

import ctypes
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/qb-benchmarks/scripts"))
import secret_store as store


class StoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, XDG_CONFIG_HOME=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        self.value = "invented-' \" " + secrets.token_hex(16)

    def test_private_file(self):
        with patch.object(store.sys, "platform", "linux"), patch.object(store.shutil, "which", return_value=None):
            self.assertEqual(store.backend(), "file")
            store.save("example", self.value)
            path, = store.folder().iterdir()
            self.assertTrue(store.load("example") == self.value)
            if os.name != "nt":
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                path.chmod(0o644)
                with self.assertRaises(ValueError):
                    store.load("example")
                path.chmod(0o600)
            store.delete("example")
            self.assertFalse(path.exists())
            with self.assertRaises(ValueError):
                store.save("../bad", self.value)
            with self.assertRaises(ValueError):
                store.folder(self.root)

    def test_helpers_use_pipes_and_do_not_fall_back(self):
        for platform, helper in (("linux", "secret-tool"), ("darwin", "keychain")):
            with patch.object(store.sys, "platform", platform), patch.object(store.shutil, "which", return_value="yes"), \
                    patch.object(subprocess, "run") as run:
                self.assertEqual(store.backend(), helper)
                data = self.value.encode()
                encoded = data if platform == "linux" else data.hex().encode()
                run.return_value = subprocess.CompletedProcess([], 0, encoded + b"\n")
                store.save("example", self.value)
                self.assertTrue(store.load("example") == self.value)
                store.delete("example")
                self.assertTrue(encoded in run.call_args_list[0].kwargs["input"])
                for call in run.call_args_list:
                    self.assertFalse(encoded in str(call.args).encode() or self.value in str(call.args))
                    if platform == "darwin":
                        self.assertEqual(call.args[0], ["/usr/bin/security", "-i"])
                run.return_value = subprocess.CompletedProcess([], 1, b"", data)
                with self.assertRaises(ValueError) as caught:
                    store.save("example", self.value)
                self.assertFalse(self.value in str(caught.exception))
                self.assertFalse(store.folder().exists())

    def test_user_dpapi(self):
        buffers = []

        def crypt(src, desc, entropy, reserved, prompt, flags, dst):
            self.assertEqual(flags, 1)
            data = ctypes.string_at(src._obj.data, src._obj.size)
            buf = ctypes.create_string_buffer(data[::-1])
            buffers.append(buf)
            dst._obj.size, dst._obj.data = len(data), ctypes.addressof(buf)
            return True

        with patch.object(store.sys, "platform", "win32"), patch.object(ctypes, "windll", create=True) as dll:
            dll.crypt32.CryptProtectData.side_effect = dll.crypt32.CryptUnprotectData.side_effect = crypt
            store.save("example", self.value)
            path, = store.folder().iterdir()
            self.assertFalse(self.value.encode() in path.read_bytes())
            self.assertTrue(store.load("example") == self.value)
            self.assertEqual(dll.kernel32.LocalFree.call_count, 3)  # Saved, checked, read.
            store.delete("example")
            self.assertFalse(path.exists())

    @unittest.skipUnless(sys.platform == "darwin" and os.getenv("QUEBEE_TEST_KEYCHAIN") == "1", "opt-in Keychain test")
    def test_login_keychain(self):
        name = "quebee-test-" + secrets.token_hex(16)
        try:
            store.save(name, self.value)
            self.assertTrue(store.load(name) == self.value)
        finally:
            store.delete(name)
        with self.assertRaises(ValueError):
            store.load(name)
