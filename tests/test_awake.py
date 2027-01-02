"""The computer stays awake only while asked."""

import io
import os
from contextlib import redirect_stdout
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/qb-benchmarks/scripts"))
import awake
from state_lock import replace_file


class AwakeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, XDG_CONFIG_HOME=folder.name)
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(awake.stop)

    def say(self, *words):
        out = io.StringIO()
        with redirect_stdout(out):
            code = awake.main([*words, "--lang", "en"])
        return code, out.getvalue()

    @unittest.skipIf(os.name == "nt", "Windows uses a system call.")
    def test_holds_only_while_on(self):
        hold = awake.Awake()
        with patch.object(subprocess, "Popen") as start:
            for on in (False, True, True, False):
                hold(on)
            self.assertEqual(start.call_count, 1)
            self.assertIn(str(os.getpid()), " ".join(start.call_args[0][0]))
            start.return_value.terminate.assert_called_once()
            start.side_effect = FileNotFoundError
            hold(True)  # A computer without the program still runs the relay.
            self.assertFalse(hold.works())
            hold(False)

    @unittest.skipIf(sys.platform.startswith("linux"), "Needs a session manager.")
    def test_a_new_process_holds_until_off(self):
        self.assertIn("can sleep", self.say("status")[1])
        code, text = self.say("--hours", "2")
        self.assertEqual(code, 0, text)
        self.assertIn("stays awake until", text)
        first = awake.current()
        self.assertAlmostEqual(first["until"], time.time() + 7200, delta=30)
        self.assertEqual(self.say("on")[0], 0)  # A new one replaces the old one.
        time.sleep(2.5)
        self.assertNotEqual(awake.current()["token"], first["token"])
        self.assertIn("can sleep", self.say("off")[1])
        time.sleep(2.5)
        self.assertFalse(awake._path().exists())

    def test_a_reader_never_ends_the_hold(self):
        """Windows refuses to replace a file that another program reads."""
        awake._save(dict(token="mine", until=0, seen=0))
        busy = PermissionError()
        busy.winerror = 32
        with patch.object(os, "replace", side_effect=[busy, busy, None]) as replace:
            replace_file("draft", "path")
        self.assertEqual(replace.call_count, 3)
        with patch.object(os, "replace", side_effect=PermissionError) as replace, self.assertRaises(PermissionError):
            replace_file("draft", "path")
        self.assertEqual(replace.call_count, 1)

        with awake._path().open(encoding="utf-8") as reader:
            closing = threading.Timer(.3, reader.close)
            closing.start()
            awake._save(dict(token="next", until=0, seen=0))
            closing.join()
        self.assertTrue(awake._ours("next"))
        with patch.object(Path, "read_text", side_effect=PermissionError):
            self.assertTrue(awake._ours("next"))
        awake.stop()
        self.assertFalse(awake._ours("next"))

    def test_refusal_stops_polling(self):
        with patch.object(subprocess, "Popen") as start, patch.object(time, "sleep") as wait:
            start.return_value.poll.return_value = 1
            self.assertFalse(awake.start(1))
            self.assertLessEqual(wait.call_count, 1)
            self.assertFalse(awake._path().exists())

    def test_says_so_when_the_computer_does_not_allow_it(self):
        with patch.object(subprocess, "Popen"), patch.object(time, "sleep"):
            code, text = self.say("on")
        self.assertEqual(code, 1)
        self.assertIn("could not", text)
        self.assertIsNone(awake.current())


if __name__ == "__main__":
    unittest.main()
