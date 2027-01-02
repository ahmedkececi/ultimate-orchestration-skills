"""Local desktop notification tests."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import _test_env  # noqa: F401


SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "qb-benchmarks" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import notify


class NotifyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        env = patch.dict(os.environ, XDG_CONFIG_HOME=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        notify._started.clear()

    def test_commands_keep_text_out_of_scripts(self):
        text = '"; touch /tmp/x; $(id)'
        argv, extra = notify.command("Quebee", text, "darwin")
        self.assertEqual(argv[0], "osascript")
        self.assertEqual(argv[-2:], ["Quebee", text])
        self.assertEqual(extra, {})

        argv, extra = notify.command("Quebee", text, "win32")
        self.assertEqual(argv[0], "powershell")
        self.assertNotIn(text, " ".join(argv))
        self.assertEqual(extra, {"QUEBEE_NOTIFY_TITLE": "Quebee", "QUEBEE_NOTIFY_BODY": text})

        with patch.object(notify.shutil, "which", return_value="/usr/bin/notify-send"):
            self.assertEqual(notify.command("Quebee", text, "linux"), (["notify-send", "--", "Quebee", text], {}))
        with patch.object(notify.shutil, "which", return_value=None):
            self.assertIsNone(notify.command("Quebee", text, "linux"))

    def test_send_starts_local_notifier_and_handles_missing_or_failing_tools(self):
        finished = MagicMock()
        finished.poll.return_value = 0
        running = MagicMock()
        running.poll.return_value = None
        notify._started[:] = [finished]

        with patch.object(notify, "command", return_value=(["notify-send", "--", "Quebee", "1 done"], {"EXTRA": "1"})), \
                patch.object(notify.subprocess, "Popen", return_value=running) as popen:
            self.assertTrue(notify.send("Quebee", "1 done"))
        self.assertEqual(notify._started, [running])
        self.assertEqual(popen.call_args.args[0], ["notify-send", "--", "Quebee", "1 done"])
        self.assertEqual(popen.call_args.kwargs["env"]["EXTRA"], "1")

        with patch.object(notify, "command", return_value=None), patch.object(notify.subprocess, "Popen") as popen:
            self.assertFalse(notify.send("Quebee", "1 done"))
            popen.assert_not_called()

        with patch.object(notify, "command", return_value=(["osascript"], {})), \
                patch.object(notify.subprocess, "Popen", side_effect=OSError):
            self.assertFalse(notify.send("Quebee", "1 done"))

    def test_a_notice_is_short_and_starts_with_the_point(self):
        for text, notice in (
                ("Done.", "Done."),
                ("## Done\n- **Form** in `a.py`, see [the page](https://example.com/x)", "Done Form in a.py, see the page"),
                ("The form works. It keeps the draft. " + "More details follow here. " * 9, None),
                ("word " * 60, "word " * 22 + "word…"),
                ("x" * 300, "x" * 119 + "…")):
            found = notify.short(text)
            self.assertLessEqual(len(found), notify.LONGEST)
            self.assertEqual(found, notice or "The form works. It keeps the draft. " + " ".join(["More details follow here."] * 3))
        long = "The old price list has two currencies. " * 5 + "Which one should the shop show? I would take the first."
        self.assertEqual(notify.short(long, question=True), "Which one should the shop show?")

    def test_marks_cannot_hide_a_password_in_a_question(self):
        for label in ("**Password:**", "Pass**word**:", "[Password](help):"):
            text = "Uzun bir açıklama var. " * 9 + f"Şifre {label} demoPa55 kullanılsın mı?"
            self.assertEqual(notify.short(text, question=True), "Şifre [REDACTED] kullanılsın mı?")
        self.assertEqual(notify.short("ghp__1234567890"), "[REDACTED]")

    def test_old_notify_json_is_ignored(self):
        self.assertFalse(hasattr(notify, "phone"))
        old = self.root / "quebee" / "notify.json"
        old.parent.mkdir(parents=True)
        for content in ('{"url": "https://ntfy.sh/example-topic"}', "{broken json"):
            with self.subTest(content=content):
                old.write_text(content, encoding="utf-8")
                with patch.object(notify, "command", return_value=None), patch.object(notify.subprocess, "Popen") as popen:
                    self.assertFalse(notify.send("Quebee", "1 done"))
                    popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
