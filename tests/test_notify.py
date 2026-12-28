"""Phone notification tests using a local ntfy stand-in."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
from queue import Queue
import subprocess
import sys
import tempfile
from threading import Event, Thread
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "uos-benchmarks" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import notify


class PhoneTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, XDG_CONFIG_HOME=folder.name,
                         ORCHESTRATION_SHARED_QUOTA=str(Path(folder.name) / "other" / "shared-quota.json"))
        env.start()
        self.addCleanup(env.stop)
        self.settings = Path(folder.name) / "uos" / "notify.json"
        self.url = "http://127.0.0.1:1/private-topic"

    def cli(self, *args):
        return subprocess.run([sys.executable, "-I", "-B", str(SCRIPTS / "notify.py"), "phone", *args],
                              capture_output=True, text=True, timeout=8)

    def server(self, *, status=200, hold=False):
        received = Queue()
        release = Event()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                received.put((self.path, self.headers["Title"], self.rfile.read(int(self.headers["Content-Length"]))))
                if hold:
                    release.wait(8)
                    return
                self.send_response(status)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def close():
            release.set()
            server.shutdown()
            server.server_close()
            thread.join()

        self.addCleanup(close)
        self.url = f"http://127.0.0.1:{server.server_port}/private-topic"
        return received

    def test_setup_status_and_off_keep_address_private(self):
        default = self.cli()
        self.assertEqual((default.returncode, default.stdout.splitlines()[0]), (0, "1. Install the ntfy app."))
        setup = self.cli("--url", self.url)
        self.assertEqual(setup.returncode, 0, setup.stderr)
        self.assertIn("through that server", setup.stdout)
        self.assertIn("Anyone who knows the topic", setup.stdout)
        self.assertIn("long random topic", setup.stdout)
        self.assertIn(self.url, self.settings.read_text(encoding="utf-8"))
        enabled = self.cli()
        self.assertEqual((enabled.returncode, enabled.stdout.strip()), (0, "Phone notices are on."))
        disabled = self.cli("--off")
        self.assertEqual((disabled.returncode, disabled.stdout.strip()), (0, "Phone notices are off."))
        self.assertFalse(self.settings.exists())
        for result in (setup, enabled, disabled):
            self.assertNotIn("private-topic", result.stdout + result.stderr)

    def test_unset_phone_suggests_a_fresh_topic_without_saving(self):
        topics = []
        for _ in range(2):
            install, subscribe, command = self.cli().stdout.splitlines()
            self.assertIn("Install the ntfy app", install)
            topic = subscribe.split()[-1].rstrip(".")
            self.assertRegex(topic, r"^[A-Za-z0-9_-]{20,}$")
            self.assertEqual(subscribe, f"2. Subscribe to this topic on ntfy.sh: {topic}")
            self.assertEqual(command, f"3. Run: uos phone --url https://ntfy.sh/{topic}")
            topics.append(topic)
        self.assertNotEqual(*topics)
        self.assertFalse(self.settings.parent.exists())

    def test_bad_addresses_are_rejected_without_printing_them(self):
        for url in ("http://192.0.2.1/private-topic", "ftp://127.0.0.1/private-topic",
                    "https://user:key@127.0.0.1/private-topic", "http://127.0.0.1:bad/private-topic"):
            with self.subTest(scheme=url.split(":")[0]):
                result = self.cli("--url", url)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("private-topic", result.stdout + result.stderr)
                self.assertFalse(self.settings.exists())

    def test_explicit_phone_test_posts_and_reports_only_status(self):
        received = self.server()
        self.assertEqual(self.cli("--url", self.url).returncode, 0)
        result = self.cli("--test")
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "Test notice sent."))
        self.assertEqual(received.get(timeout=2), ("/private-topic", "UOS", b"Phone notices are on."))

    def test_test_failure_does_not_disclose_the_address(self):
        self.server(status=503)
        self.assertEqual(self.cli("--url", self.url).returncode, 0)
        result = self.cli("--test")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("private-topic", result.stdout + result.stderr)

    def test_send_stays_local_by_default_and_for_private_text(self):
        with patch.object(notify, "command", return_value=None), patch.object(notify.subprocess, "Popen") as start:
            self.assertFalse(notify.send("UOS", "Notifications are on."))
            start.assert_not_called()
        self.assertEqual(self.cli("--url", self.url).returncode, 0)
        with patch.object(notify, "command", return_value=None), patch.object(notify.subprocess, "Popen") as start:
            self.assertFalse(notify.send("UOS · PrivateProject", "unit is done"))
            for body in ("/private/path", "PrivateProject", "model output", "api-key=secret"):
                self.assertFalse(notify.send("UOS", body))
            start.assert_not_called()

    def test_phone_only_notice_shows_nothing_here(self):
        with patch.object(notify.subprocess, "Popen") as start:
            self.assertFalse(notify.phone("UOS", "1 done"))
            start.assert_not_called()
        received = self.server()
        self.assertEqual(self.cli("--url", self.url).returncode, 0)
        with patch.object(notify, "command", side_effect=AssertionError):
            self.assertFalse(notify.phone("UOS · PrivateProject", "u1 is done"))
            self.assertTrue(notify.phone("UOS", "1 done"))
        process = notify._started[-1]
        self.addCleanup(process.wait, 8)
        self.assertEqual(received.get(timeout=3), ("/private-topic", "UOS", b"1 done"))
        self.assertEqual(process.wait(timeout=2), 0)

    def test_dashboard_summaries_keep_the_original_text(self):
        received = self.server()
        self.assertEqual(self.cli("--url", self.url).returncode, 0)
        for body in ("1 done, 2 waiting for you", "1 iş bitti, 2 iş seni bekliyor", "Bildirimler açık."):
            with self.subTest(body=body), patch.object(notify, "command", return_value=None):
                self.assertTrue(notify.send("UOS", body))
                process = notify._started[-1]
                self.addCleanup(process.wait, 8)
                self.assertEqual(received.get(timeout=3), ("/private-topic", "UOS", body.encode()))
                self.assertEqual(process.wait(timeout=2), 0)

    def test_send_detaches_limits_text_and_times_out(self):
        received = self.server(hold=True)
        self.assertEqual(self.cli("--url", self.url).returncode, 0)
        body = ", ".join(f"{kind}: {i}" for i, kind in enumerate((
            "context errors", "context warnings", "units open over 24h", "stale reservations", "unknown ages",
            "quota issues", "lane errors", "unmeasured lanes", "manager lock errors", "target errors",
            "locked or parked targets", "tracked local files", "yellow health", "red health")))
        self.assertGreater(len(body), 200)
        with patch.object(notify, "command", return_value=None):
            self.assertTrue(notify.send("UOS", body))
        process = notify._started[-1]
        self.addCleanup(process.wait, 8)
        self.assertIsNone(process.poll())
        self.assertEqual(received.get(timeout=3), ("/private-topic", "UOS", body[:197].encode()))
        self.assertEqual(process.wait(timeout=6), 0)
