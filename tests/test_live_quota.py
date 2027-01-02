import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from contextlib import suppress
from unittest.mock import Mock, patch

import _test_env  # noqa: F401

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "qb-benchmarks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import dashboard
import live_quota
import read_quota
import resolve_lanes as lanes
import runners
import unit
from state_lock import file_mutex

# It answers like `codex app-server`. The file "answer" holds the result, "asked" one mark for each question.
SERVER = """import json, os, pathlib, sys
home = pathlib.Path(os.environ["CODEX_HOME"])
for line in sys.stdin:
    row = json.loads(line)
    if row.get("method") == "initialize":
        print(json.dumps({"id": row["id"], "result": {}}), flush=True)
        print(json.dumps({"method": "notice"}), flush=True)
    elif row.get("method") == "account/rateLimits/read":
        with open(home / "asked", "a") as stream:
            stream.write("x")
        if not (home / "answer").exists():
            sys.exit(1)
        print(json.dumps({"id": row["id"], "result": json.loads((home / "answer").read_text())}), flush=True)
"""


AGY = r"""
import json, os, sys, time
from pathlib import Path
home = Path(os.environ["HOME"])
mode = (home / "mode").read_text()
def send(**data):
    print(json.dumps(data), flush=True)
def update(session, **data):
    send(method="session/update", params=dict(sessionId=session, update=data))
for line in sys.stdin:
    row = json.loads(line)
    method, params = row["method"], row["params"]
    assert row["jsonrpc"] == "2.0"
    if method == "initialize":
        send(id=row["id"], result={"protocolVersion": 1})
    elif method == "session/new":
        assert params["mcpServers"] == [] and Path(params["cwd"]).samefile(Path.cwd())
        if mode == "signed-out":
            send(id=row["id"], error={"code": -32000})
            continue
        update("other" if mode == "old" else "here", sessionUpdate="available_commands_update",
               availableCommands=[{"name": "usage"}])
        send(id=row["id"], result={"sessionId": "here"})
    else:
        assert method == "session/prompt" and params == {"sessionId": "here", "prompt": [{"type":"text","text":"/usage"}]}
        with (home / "asked").open("a") as stream:
            print(os.getpid(), time.monotonic(), file=stream)
        if mode == "hang":
            time.sleep(60)
        if mode == "exit":
            sys.exit(1)
        if mode == "switch":
            (home / ".gemini" / "google_accounts.json").write_text('{"active":"other"}')
        text = ("### Quota\n- **Gemini Models**\n  - Weekly Limit Remaining: 88% (resets 2099-01-03 15:30 +03)\n"
                "  - Five Hour Limit Remaining: 96% (resets 2099-01-01 04:27 +03)\n")
        if mode == "wrong":
            text = text.replace("Gemini", "Claude")
        update("other", sessionUpdate="agent_message_chunk", content={"text":"bad"})
        for chunk in (text[:23], text[23:]):
            update("here", sessionUpdate="agent_message_chunk", content={"text":chunk})
        send(id=row["id"], result={"stopReason":"end_turn"})
"""

WRITER = r"""
import sqlite3, sys
db = sqlite3.connect(sys.argv[1])
assert db.execute("pragma journal_mode=wal").fetchone()[0] == "wal"
db.execute("pragma wal_autocheckpoint=0")
db.execute("create table t(n integer)")
db.execute("insert into t values(0)")
db.commit()
with open(sys.argv[2], "ab", buffering=0) as stream:
    for _ in range(3):
        with open(sys.argv[1] + "-wal", "rb") as wal:
            print(wal.seek(0, 2), flush=True)
        if not sys.stdin.readline():
            break
        assert db.execute("pragma wal_checkpoint(restart)").fetchone()[0] == 0
        db.execute("update t set n=n+1")
        db.commit()
        stream.write(b'{"usage":1}\n')
db.close()
"""


def remove(folder):
    """On Windows a program that just ended can still hold its files."""
    for _ in range(50):
        try:
            return folder.cleanup()
        except PermissionError:
            time.sleep(.1)
    folder.cleanup()


class LiveQuotaTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(remove, folder)
        self.root = Path(folder.name).resolve()
        self.home = self.root / ".codex"
        self.home.mkdir()
        (self.home / "auth.json").write_text(json.dumps({"tokens": {"account_id": "a", "access_token": "sample"}}))
        (self.root / "server.py").write_text(SERVER)
        (self.root / "agy.py").write_text(AGY)
        clean = {key: value for key, value in os.environ.items() if key not in ("CODEX_HOME", "ORCHESTRATION_SHARED_QUOTA", "GEMINI_DAEMON_DIR")}
        clean.update(HOME=str(self.root), USERPROFILE=str(self.root), XDG_CONFIG_HOME=str(self.root / "config"))
        start = subprocess.Popen

        def popen(command, **options):
            if command[-2:] == ["fake-agy", "acp"]:
                command = [*command[:-2], sys.executable, "-B", str(self.root / "agy.py"), "acp"]
            return start([sys.executable, str(self.root / "server.py"), *command[2:]] if "app-server" in command else command, **options)

        for change in (patch.dict(os.environ, clean, clear=True), patch.object(read_quota, "find_agy", return_value="fake-agy"),
                       patch.object(live_quota.subprocess, "Popen", popen)):
            change.start()
            self.addCleanup(change.stop)

    def answer(self, five, week=5, **more):
        reset = int(time.time()) + 3600
        (self.home / "answer").write_text(json.dumps({"rateLimits": {
            "limitId": "codex", "primary": {"usedPercent": five, "windowDurationMins": 300, "resetsAt": reset},
            "secondary": {"usedPercent": week, "windowDurationMins": 10080, "resetsAt": reset + 90000}}, **more}))

    def log(self, five, minutes):
        """A session row from some minutes ago, without an account, as Codex writes it."""
        at = datetime.now(timezone.utc) - timedelta(minutes=minutes)
        path = self.home / "sessions" / f"{five}.jsonl"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"timestamp": at.isoformat(), "type": "event_msg", "payload": {
            "type": "token_count", "rate_limits": {"limit_id": "codex", "primary": {
                "used_percent": five, "window_minutes": 300, "resets_at": int(time.time()) + 3600}}}}) + "\n")
        os.utime(path, (at.timestamp(), at.timestamp()))

    def read(self):
        return read_quota.read_codex(self.home, datetime.now(timezone.utc), explicit_codex_home=True)["five_hour_pct"]

    def asked(self):
        path = self.home / "asked"
        return len(path.read_text()) if path.exists() else 0

    def project(self, name):
        ws = self.root / name
        (ws / ".orchestration").mkdir(parents=True)
        (ws / ".orchestration" / "provider-state.json").write_text('{"codex": {"status": "up"}}')
        return ws

    def pct(self, ws):
        return json.loads((ws / ".orchestration" / "provider-state.json").read_text())["codex"].get("five_hour_pct")

    def wait_for(self, condition, seconds=30):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if condition():
                return
            time.sleep(.02)
        self.fail("Timed out waiting for " + str(condition))

    def gemini(self, mode):
        (self.root / "mode").write_text(mode)
        (self.root / ".gemini").mkdir(exist_ok=True)
        login = live_quota.login_name("gemini")
        client = live_quota.Gemini(login, lambda login: None)
        client.start()
        self.addCleanup(client.join, 3)
        self.addCleanup(client.stop)
        return client

    def test_codex_request_distinguishes_refusal_from_a_lost_reply(self):
        ready = 'input()\nprint(\'{"id":1,"result":{}}\', flush=True)\ninput()\ninput()\n'
        for case, server in (("before", "input()"), ("after", ready),
                             ("refused", ready + 'print(\'{"id":2,"error":{"code":-1}}\')')):
            with self.subTest(case=case):
                (self.root / "server.py").write_text(server)
                with self.assertRaises(live_quota.NO_ANSWER) as error:
                    live_quota.codex_request(self.home, "thread/queue/add", {})
                self.assertEqual(isinstance(error.exception, live_quota.Unanswered), case == "after")

    def test_codex_request_uses_the_server_that_a_terminal_shares(self):
        (self.root / "server.py").write_text('''import json, os, pathlib, sys
stream, asked = sys.stdin.buffer, []
if "proxy" not in sys.argv:
    sys.exit(1)
while stream.readline() != b"\\r\\n":
    pass
def say(data, first=129):
    size = len(data)
    sys.stdout.buffer.write(bytes([first, size]) if size < 126 else bytes([first, 126]) + size.to_bytes(2, "big") if size < 65536
                            else bytes([first, 127]) + size.to_bytes(8, "big"))
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()
sys.stdout.buffer.write(b"HTTP/1.1 101 Switching Protocols\\r\\n\\r\\n")
sys.stdout.buffer.flush()
while len(asked) < 4:
    first, size = stream.read(2)
    size &= 127
    if size > 125:
        size = int.from_bytes(stream.read(2 if size == 126 else 8), "big")
    mask, data = stream.read(4), stream.read(size)
    row = json.loads(bytes(byte ^ mask[at % 4] for at, byte in enumerate(data)))
    asked.append(row["method"])
    if "id" in row:
        say(b"", 137)
        answer = json.dumps({"id": row["id"], "result": {"asked": asked, "size": len(data), "text": row["params"].get("text"), "chat": row["params"].get("threadId"), "thread": {"id": "new"}}}).encode()
        say(answer[:9], 1)
        say(answer[9:], 128)
say(b\'{"method":"turn/completed"}\')
''')
        for size in (10, 300, 70000):
            answer = live_quota.codex_request(self.home, "thread/compact/start", {"threadId": "t", "text": "ş" * size}, shared=True,
                                              first=("thread/resume", {"threadId": "t"}), until="turn/completed")
            self.assertEqual(answer["text"], "ş" * size)
            self.assertEqual(answer["asked"], ["initialize", "initialized", "thread/resume", "thread/compact/start"])
            self.assertEqual(answer["chat"], "new")
        with self.assertRaises(live_quota.NO_ANSWER):
            live_quota.codex_request(self.home, "thread/loaded/list", {})

    def test_google_refresh_keeps_legacy_reading(self):
        root = self.root / ".gemini"
        root.mkdir()
        token = root / "oauth_creds.json"
        token.write_text("{}")
        info = token.stat()
        old = live_quota.shared_quota._digest(str([(str(token), info.st_ino, info.st_mtime_ns, info.st_size)]))
        live_quota.publish("gemini||" + old, {"source_time": datetime.now(timezone.utc).isoformat(), "weekly_pct": 33})
        login = live_quota.login_name("gemini")
        self.assertEqual(live_quota.heard(login)["weekly_pct"], 33)
        token.write_text('{"access_token":"renewed"}')
        self.assertEqual(live_quota.login_name("gemini"), login)
        self.assertEqual(live_quota.heard(login)["weekly_pct"], 33)
        account = root / "google_accounts.json"
        account.write_text('{"active":"a"}')
        first = live_quota.login_name("gemini")
        account.write_text('{"active":"b"}')
        self.assertNotEqual(live_quota.login_name("gemini"), first)

    def test_old_inactive_notes_are_removed(self):
        old, recent = "gemini||gone", "claude||recent"
        for key in (old, recent):
            live_quota.note(key, [5])
        active = live_quota.login_name("codex", self.home)
        live_quota.note(active, [3])
        os.utime(live_quota._path(active), (1, 1))
        os.utime(live_quota._path(old), (1, 1))
        live_quota.due(live_quota.login_name("gemini"))
        self.assertTrue(live_quota._path(active).is_file())
        self.assertTrue(live_quota._path(recent).is_file())
        self.assertFalse(live_quota._path(old).exists())

    def test_busy_notes_are_not_overwritten(self):
        for login in ("claude||", "gemini||"):
            with live_quota.file_mutex(live_quota._path(login).with_suffix(".lock")):
                live_quota.note(login, [50])
                if login.startswith("claude"):
                    windows = {k: {"utilization": 20, "resets_at": int(time.time()) + 3600}
                               for k in ("five_hour", "seven_day")}
                    live_quota._claude_said(windows, login, lambda: login)
                else:
                    worker = live_quota.Gemini(login, self.fail)
                    with patch.object(worker, "_question", side_effect=ValueError):
                        worker.run()
                self.assertEqual(live_quota._read(login), {})

    def test_one_session_reads_again_after_one_and_three_seconds(self):
        client = self.gemini("normal")
        path = self.root / "asked"
        self.wait_for(lambda: path.exists() and path.read_text())
        client.used()  # A slow start of the client can use up the first two turns.
        self.wait_for(lambda: len(path.read_text().splitlines()) >= 3)
        rows = [line.split() for line in path.read_text().splitlines()[:3]]
        self.assertEqual(len({pid for pid, _ in rows}), 1)
        first, second, third = (float(stamp) for _, stamp in rows)
        # The client stamps the arrival, which is late when the computer is busy.
        self.assertGreaterEqual(second - first, .5)
        self.assertGreaterEqual(third - first, 1.5)
        live_quota.switched("project", "gemini|other|")
        self.assertEqual(live_quota.paced(client.login, self.fail, project="project")["five_hour_pct"], 4)
        client.last -= 121
        client.wake.set()
        client.join(20)
        self.assertFalse(client.is_alive())

    def test_missing_agy_leaves_the_ordinary_reader_its_turn(self):
        with patch.object(read_quota, "find_agy", return_value=None):
            client = self.gemini("normal")
            client.join(20)
        self.assertTrue(live_quota.Gemini.paused(client.login))
        self.assertTrue(live_quota.due(client.login))

    def test_wrong_text_hang_exit_and_unadvertised_usage_fall_back_for_ten_minutes(self):
        with patch.object(live_quota, "TIMEOUT", 4):
            for mode in ("wrong", "exit", "hang", "old", "signed-out"):
                with self.subTest(mode=mode):
                    live_quota._write("gemini||", {})
                    (self.root / "asked").write_text("")
                    client = self.gemini(mode)
                    client.join(30)
                    self.assertTrue(client.failed)
                    self.assertIsNone(live_quota.heard(client.login))
                    self.assertGreater(live_quota._read(client.login)["retry_acp"], time.time() + 595)
                    self.assertTrue(live_quota.due(client.login))
                    self.assertFalse(live_quota.due(client.login))
                    retry = self.gemini("normal")
                    retry.join(30)
                    self.assertTrue(retry.failed)
                    self.assertEqual(len((self.root / "asked").read_text().splitlines()), int(mode not in ("old", "signed-out")))

    def test_a_google_sign_in_during_the_question_discards_the_answer(self):
        client = self.gemini("switch")
        client.join(20)
        self.assertFalse(client.is_alive())
        self.assertNotEqual(client.login, live_quota.login_name("gemini"))
        self.assertIsNone(live_quota.heard(client.login))
        self.assertIsNone(live_quota.heard(live_quota.login_name("gemini")))

    def test_dashboard_shares_the_result_and_stops_a_hung_client(self):
        for mode in ("normal", "hang"):
            with self.subTest(mode=mode):
                (self.root / "mode").write_text(mode)
                (self.root / "asked").write_text("")
                live_quota._write("gemini||", {})
                folder = self.root / ".gemini/antigravity-cli/conversations"
                folder.mkdir(parents=True, exist_ok=True)
                projects = [self.project(mode + str(n)) for n in range(2)]
                for ws in projects:
                    (ws / lanes.WORKSPACE_STATE).write_text('{"gemini": {"status": "up"}}')
                screen = dashboard.Dashboard(projects, settings={})
                self.addCleanup(screen.stop)
                screen.watched = ["gemini||"]
                screen.next_spend = screen.next_quota = time.monotonic() + 60
                now = datetime.now(timezone.utc)
                with patch.object(screen, "start") as slow:
                    screen.poll(now)
                    self.assertFalse(screen.gemini)
                    (folder / (mode + ".db")).write_text("new")
                    screen.poll(now)
                    self.wait_for(lambda: (self.root / "asked").read_text())
                    if mode == "normal":
                        self.wait_for(lambda: all(json.loads((ws / lanes.WORKSPACE_STATE).read_text())["gemini"].get(
                            "weekly_pct") == 12 for ws in projects))
                    slow.assert_not_called()
                    client, = screen.gemini.values()
                    self.assertFalse(live_quota.due(client.login))
                    start = time.monotonic()
                    screen.stop()
                    self.assertLess(time.monotonic() - start, 3)
                    self.assertFalse(client.is_alive())

    def test_crash_closes_the_pipe_and_kills_even_a_hung_client(self):
        child = """import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from state_lock import file_mutex
with file_mutex(Path('busy')):
    Path('ready').touch()
    time.sleep(60)
"""
        panel = """import os, subprocess, sys, time
from pathlib import Path
process = subprocess.Popen([sys.executable, "-I", "-B", sys.argv[1], sys.executable, "-B", "-c",
                            sys.argv[2], sys.argv[3]], stdin=subprocess.PIPE)
while not Path("ready").exists():
    time.sleep(.02)
os._exit(17)
"""
        result = subprocess.run([sys.executable, "-B", "-c", panel, live_quota.__file__, child, str(SCRIPTS)],
                                cwd=self.root, timeout=8)
        self.assertEqual(result.returncode, 17)
        with file_mutex(self.root / "busy", timeout_sec=3):
            pass

    def test_open_writer_and_reused_wal(self):
        db = self.root / ".gemini/antigravity-cli/conversations/a.db"
        log = self.root / ".claude/projects/one/a.jsonl"
        for path in (log, db):
            path.parent.mkdir(parents=True)
        logins = ["claude||", "gemini||"]
        with subprocess.Popen([sys.executable, "-B", "-c", WRITER, str(db), str(log)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as writer:
            watch = live_quota.Watch()
            try:
                size = int(writer.stdout.readline())
                self.assertEqual(watch.news(logins), set())
                for windows in (os.name == "nt", True):
                    watch.WINDOWS = windows
                    watch.news(logins)
                    if windows:
                        # Neither the main database nor the reused WAL has to show a new timestamp on NTFS.
                        stamp = live_quota.Watch._stamp
                        watch._stamp = lambda path: (1, 1) if ".db" in path.name else stamp(watch, path)
                        watch.news(logins)
                    writer.stdin.write(b"go\n")
                    writer.stdin.flush()
                    self.assertEqual(int(writer.stdout.readline()), size)
                    found = set()

                    def both():
                        found.update(watch.news(logins))
                        return found == {"claude", "gemini"}

                    self.wait_for(both, 2)
                    self.assertEqual(watch.news(logins), set())
            finally:
                watch.close()
                writer.stdin.close()
            self.assertEqual(writer.wait(3), 0)

    def test_new_folder_and_partial_line_are_seen_without_relisting_unchanged_folders(self):
        watch = live_quota.Watch()
        logins = ["claude||"]
        self.assertEqual(watch.news(logins), set())
        path = self.root / ".claude/projects/one/chat.jsonl"
        path.parent.mkdir(parents=True)
        path.write_bytes(b'{"usage":1}\n{"usage":' + b" " * 5000)
        self.assertEqual(watch.news(logins), {"claude"})
        with patch.object(Path, "glob", side_effect=AssertionError):
            self.assertEqual(watch.news(logins), set())
            with path.open("ab") as stream:
                stream.write(b"1}\n")
            self.assertEqual(watch.news(logins), {"claude"})
            self.assertEqual(watch.news(logins), set())

    def test_the_newest_of_live_answer_and_session_log_counts(self):
        self.answer(40)
        self.assertTrue(live_quota.ask_codex(self.home))
        self.assertEqual(self.read(), 40)  # Also without any session.
        self.log(12, minutes=240)
        self.assertEqual(self.read(), 40)
        self.log(44, minutes=0)
        self.assertEqual(self.read(), 44)
        (self.home / "auth.json").write_text(json.dumps({"tokens": {"account_id": "b", "access_token": "sample"}}))
        self.assertIsNone(live_quota.saved_codex(self.home, datetime.now(timezone.utc)))

    def test_a_blocked_account_is_full(self):
        self.answer(62, ordinaryUsageAllowed=False)
        self.assertTrue(live_quota.ask_codex(self.home))
        self.assertEqual(self.read(), 100)

    def test_without_an_answer_the_logs_count(self):
        self.log(12, minutes=240)
        self.assertFalse(live_quota.ask_codex(self.home))
        self.assertEqual(self.read(), 12)
        (self.home / "auth.json").write_text(json.dumps({"OPENAI_API_KEY": "sample", "tokens": {"account_id": "a"}}))
        self.assertFalse(live_quota.ask_codex(self.home))
        self.assertEqual(self.asked(), 1)

    def test_questions_follow_the_use_and_a_refusal_makes_them_rare(self):
        clock, used = [10_000.0], [0]

        def wait(login, value=(1, 1)):
            """Seconds until the next question. `value` is its answer."""
            start = clock[0]
            while not live_quota.due(login):
                clock[0] += 1
            live_quota.note(login, value)
            return clock[0] - start

        with patch.object(live_quota.time, "time", lambda: clock[0]), \
                patch.object(live_quota, "activity", lambda login: used[0]):
            for login, gap, again, idle in (("codex||", 15, 30, 60), ("gemini||", 8, 30, 60), ("claude||", 5, 30, 120)):
                with self.subTest(login):
                    used[0] = 0
                    self.assertEqual([wait(login), wait(login)], [0, idle])
                    used[0] = clock[0] + 1
                    self.assertEqual([wait(login), wait(login)], [gap, idle])
                    used[0] = clock[0] - 1  # The answer came just before the question.
                    self.assertEqual(wait(login), again)
            used[0] = 9e9  # Claude works all the time.
            clock[0] += 3600
            waits = [wait("claude||") for _ in range(7)]
            self.assertEqual(waits[:4], [0, 5, 5, 5])
            self.assertTrue(all(100 < seconds <= 120 for seconds in waits[4:]), waits)
            waits = [wait("claude||", (85, 1)) for _ in range(4)]  # Near the limit the last saved questions count too.
            self.assertEqual(waits[1:3], [5, 5])
            wait("claude||", None)
            self.assertGreaterEqual(wait("claude||", None), 120)
            self.assertGreaterEqual(wait("claude||", None), 240)
            self.assertGreaterEqual(wait("claude||"), 480)
            self.assertLessEqual(wait("claude||"), 120)

    def test_a_reading_that_the_user_asks_for_does_not_wait_for_its_turn(self):
        for login in ("claude||", "codex||", "gemini||"):
            with self.subTest(login), patch.object(live_quota.time, "time", return_value=10_000) as clock:
                self.assertTrue(live_quota.due(login))
                live_quota.note(login, [20, 20])
                clock.return_value += live_quota.PRESSED - 1
                self.assertFalse(live_quota.due(login, now=True))
                clock.return_value += 1
                self.assertFalse(live_quota.due(login))
                self.assertTrue(live_quota.due(login, now=True))
                live_quota.note(login, None)  # Refused: asking on would only make the pause longer.
                clock.return_value += live_quota.PRESSED
                self.assertFalse(live_quota.due(login, now=True))
                clock.return_value += 60
                self.assertTrue(live_quota.due(login, now=True))

    def test_claude_can_be_asked_after_the_clock_goes_back(self):
        with patch.object(live_quota.time, "time", return_value=10_000):
            self.assertTrue(live_quota.due("claude||"))
            live_quota.note("claude||", None)
        with patch.object(live_quota.time, "time", return_value=9_000):
            self.assertTrue(live_quota.due("claude||"))
            self.assertFalse(live_quota.due("claude||"))

    def test_a_shorter_session_is_read_from_the_start(self):
        path = self.root / "session.jsonl"
        for size in (40, 4_000_100):
            with self.subTest(size):
                path.write_bytes(b'{"usage": 1}\n' + b' ' * size)
                self.assertTrue(live_quota.Watch._has(path, b'"usage"', size + 100, path.stat().st_size))

    def test_new_answers_are_noticed_at_once(self):
        day = self.home / "sessions" / f"{datetime.now():%Y/%m/%d}"
        chats = self.root / ".claude" / "projects" / "one"
        gemini = self.root / ".gemini" / "antigravity-cli" / "conversations"
        for folder in (day, chats, gemini):
            folder.mkdir(parents=True)
            (folder / ("a.db" if folder == gemini else "a.jsonl")).write_text('{"usage": 1, "rate_limits": 1}\n')
        logins = [live_quota.codex_login(self.home), "claude||", "gemini||"]
        watch, clock = live_quota.Watch(), [0]

        def add(path, text):
            with path.open("a") as stream:
                stream.write(text)

        with patch.object(live_quota.time, "monotonic", lambda: clock[0]):
            self.assertEqual((watch.news([]), clock.__setitem__(0, 6), watch.news(logins)), (set(), None, set()))
            add(day / "a.jsonl", '{"message": 1}\n')
            add(chats / "a.jsonl", '{"message": 1}\n')
            self.assertEqual(watch.news(logins), set())  # A step without an answer.
            add(day / "a.jsonl", '{"rate_limits": 2}\n')
            self.assertEqual((watch.news(logins), watch.news(logins)), ({"codex"}, set()))
            add(chats / "a.jsonl", '{"usage": 2}\n')
            add(gemini / "a.db", "x")
            self.assertEqual(watch.news(logins), {"claude", "gemini"})
            live_quota.publish("claude||", {"source_time": datetime.now(timezone.utc).isoformat()})
            self.assertEqual(watch.news(logins), {""})
            add(chats / "b.jsonl", '{"usage": 1}\n')
            clock[0] += 6
            self.assertEqual(watch.news(logins), {"claude"})
        self.assertGreater(live_quota.activity(logins[0]), time.time() - 60)

    def test_projects_share_one_question(self):
        self.answer(40)
        one, two = self.project("one"), self.project("two")
        self.assertEqual(dashboard.refresh([one, two], now=False), [])
        dashboard.refresh([one, two], now=False)
        self.assertEqual((self.pct(one), self.pct(two), self.asked()), (40, 40, 1))
        self.answer(41)
        self.assertEqual(dashboard.refresh([one]), [])
        self.assertEqual(self.asked(), 1)  # The last answer is a moment old.
        with patch.object(live_quota, "PRESSED", 0):
            self.assertEqual(dashboard.refresh([one]), [])  # A key press does not wait for the next turn.
        self.assertEqual((self.pct(one), self.asked()), (41, 2))

    def test_another_account_in_the_same_folder_shares_nothing(self):
        self.answer(8)
        ws = self.project("one")
        dashboard.refresh([ws], now=False)
        (self.home / "auth.json").write_text(json.dumps({"tokens": {"account_id": "b", "access_token": "sample"}}))
        self.answer(99)
        dashboard.refresh([ws], now=False)
        self.assertEqual((self.pct(ws), self.asked()), (99, 2))
        names = set()
        for folder, account in (("x", "1"), ("y", "1"), ("y", "2")):
            (self.root / folder).mkdir(exist_ok=True)
            (self.root / folder / ".claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": account}}))
            with patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(self.root / folder)):
                names.add(live_quota.login_name("claude"))
        self.assertEqual(len(names), 3)

    def test_an_older_reading_never_replaces_a_newer_one(self):
        now = datetime.now(timezone.utc)
        for pct, seconds in ((98, 0), (14, 21)):
            live_quota.publish("gemini||", {"source_time": (now - timedelta(seconds=seconds)).isoformat(), "five_hour_pct": pct})
        live_quota.due("gemini||")
        self.assertEqual(live_quota.paced("gemini||", self.fail)["five_hour_pct"], 98)
        self.answer(8)
        ws = self.project("one")
        dashboard.refresh([ws], now=False)
        self.log(97, minutes=0)  # Codex worked between two questions.
        dashboard.refresh([ws], now=False)
        self.assertEqual((self.pct(ws), self.asked()), (97, 1))

    def test_a_saved_answer_keeps_its_own_time(self):
        self.answer(40)
        live_quota.ask_codex(self.home)
        start = datetime.now(timezone.utc)
        for minutes in (1, 6):
            now = start + timedelta(minutes=minutes)
            entry = read_quota.apply_reading({}, read_quota.read_codex(self.home, now, explicit_codex_home=True))["codex"]
            seen = lanes._quota_observation(entry, "five_hour")
            began = {"started_at": (start - timedelta(minutes=9)).isoformat()}  # The work ended after the answer.
            self.assertFalse(lanes._covers_completion(began, seen, start + timedelta(seconds=45)))
            self.assertTrue(lanes._covers_completion(began, seen, start - timedelta(seconds=45)))
            # The accounts stay open for new work: nothing newer is known.
            self.assertIsNone(lanes._evaluate_window(entry, seen, "codex", "five_hour", now, timedelta(minutes=5), False)[1])

    def test_a_reading_of_the_account_before_a_sign_in_is_dropped(self):
        now = datetime.now(timezone.utc)
        old = {"source_time": now.isoformat(), "five_hour_pct": 86}
        self.assertIsNone(live_quota.paced("claude||a", lambda: old, current=lambda: "claude||b"))
        self.assertIsNone(live_quota.heard("claude||a"))
        newer = {"source_time": (now + timedelta(seconds=-1)).isoformat(), "five_hour_pct": 98}
        live_quota.publish("gemini||", newer)
        late = {"source_time": (now - timedelta(seconds=9)).isoformat(), "five_hour_pct": 14}
        self.assertEqual(live_quota.paced("gemini||", lambda: late)["five_hour_pct"], 98)

    def test_claude_names_its_quota_with_each_answer(self):
        ws = self.project("one")
        (ws / ".orchestration" / "provider-state.json").write_text('{"claude": {"status": "up"}}')
        reset = int(time.time()) + 3600
        event = {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {
            "five_hour": {"utilization": 0.17, "resetsAt": reset}, "seven_day": {"utilization": 0.02, "resetsAt": reset + 9999}}}}
        (self.root / "event.json").write_text(json.dumps(event))
        live_quota.publish("claude||", {"source_time": "2026-01-01T00:00:00Z", "extra_windows": {"x": {"pct": 3}}, "plan": "max",
                                          "models": {}, "models_at": live_quota.lanes.format_iso_precise(live_quota.datetime.now(live_quota.timezone.utc))})
        spec = runners.Command([sys.executable, "-c", "print(open('event.json').read())"], None, b"", self.root, "claude")
        runners.run(spec, timeout=20)
        with patch.object(unit, "read_pool", side_effect=AssertionError):  # No question is needed now.
            dashboard.refresh([ws], now=False)
        entry = json.loads((ws / ".orchestration" / "provider-state.json").read_text())["claude"]
        self.assertEqual((entry["five_hour_pct"], entry["weekly_pct"]), (17, 2))
        self.assertEqual(live_quota.paced("claude||", self.fail)["extra_windows"], {"x": {"pct": 3}})
        info = event["rate_limit_info"]
        info["unifiedWindows"]["five_hour"]["utilization"] = 0.94
        for odd, current in (({"unifiedWindows": {"five_hour": {}}}, "claude||"), (None, "claude||"), (info, "claude||other")):
            live_quota.hear_claude(odd, "claude||", lambda: current)
        unit.keep_fresh(ws, "claude", ask=False)
        self.assertEqual(live_quota.heard("claude||")["five_hour_pct"], 17)
        live_quota.hear_claude(info, "claude||", lambda: "claude||")
        unit.keep_fresh(ws, "claude", ask=False)  # What a running manager looks at between two steps.
        self.assertEqual(json.loads((ws / ".orchestration" / "provider-state.json").read_text())["claude"]["five_hour_pct"], 94)

    def test_an_open_chat_names_the_quota_only_for_the_same_account(self):
        now = live_quota.datetime.now(live_quota.timezone.utc)
        week, other = (live_quota.lanes.format_iso_precise(now + live_quota.timedelta(days=days)) for days in (3, 2))
        soon = live_quota.lanes.format_iso_precise(now + live_quota.timedelta(hours=2))
        login = live_quota.login_name("claude")

        def say(five, end, drop=()):
            limits = [{"kind": "five_hour", "percentUsed": five, "resetsAt": soon},
                      {"kind": "seven_day", "percentUsed": 27, "resetsAt": end}, {"kind": "spend_limit", "percentUsed": 1}]
            live_quota.hear_session([row for row in limits if row["kind"] not in drop])
            return (live_quota.heard(login) or {}).get("five_hour_pct")

        self.assertIsNone(say(56, week))  # Nothing proves yet whose quota this is.
        live_quota.publish(login, {"five_hour_pct": 50, "weekly_pct": 27, "weekly_resets_at": week, "plan": "max",
                                   "source_time": live_quota.lanes.format_iso_precise(now - live_quota.timedelta(minutes=2))})
        self.assertEqual(say(90, other), 50)
        self.assertEqual(say(90, week, drop=["five_hour"]), 50)
        for odd in (None, 5, [1], {}, [{"kind": "seven_day"}]):
            live_quota.hear_session(odd)
        self.assertEqual(say(57, week), 57)
        self.assertEqual(live_quota.heard(login)["plan"], "max")

    def test_a_failed_login_is_named(self):
        login = {"pool": "codex", "name": "spare", "folder": str(self.root / ".codex-spare"), "own": True}
        with patch.object(dashboard, "relay_logins", return_value=[login]):
            self.answer(1)
            self.assertEqual(dashboard.refresh([self.project("one")], now=False), ["codex-spare"])

    def test_an_expired_sign_in_is_looked_up_again_soon(self):
        old = {"five_hour_pct": 10, "weekly_pct": 20, "source_time": "2020-01-01T00:00:00Z", "sign_in": "expired"}
        gone = read_quota.QuotaError("expired", kind="auth_expired")
        clock = [time.time()]
        with patch.object(time, "time", lambda: clock[0]), patch.object(live_quota, "activity", lambda login: clock[0]):
            for name, answer in (("cached", old), ("nothing", gone)):
                login, read = f"claude||{name}", Mock(side_effect=[answer] * 8)
                for _ in range(8):  # No pause grows, and no saved question is lost.
                    with suppress(read_quota.QuotaError):
                        live_quota.paced(login, read)
                    self.assertEqual(live_quota.expired(login), clock[0])
                    clock[0] += 29
                    self.assertFalse(live_quota.due(login))
                    clock[0] += 1
                self.assertEqual(read.call_count, 8)
                stamp = live_quota.lanes.format_iso_precise(datetime.now(timezone.utc))
                live_quota.paced(login, lambda: {"five_hour_pct": 1, "weekly_pct": 2, "source_time": stamp})
                self.assertEqual(live_quota.expired(login), 0)
            waits = []
            for _ in range(3):  # Here each look starts Claude Code to renew the sign-in, so the pause still grows.
                with self.assertRaises(read_quota.QuotaError):
                    live_quota.paced("claude|own|", Mock(side_effect=read_quota.QuotaError("x", kind="auth_not_renewed")))
                self.assertEqual(live_quota.expired("claude|own|"), clock[0])
                waits.append(live_quota._read("claude|own|")["wait"])
                clock[0] += 500
            self.assertEqual(waits, [120, 240, 480])

    def test_only_a_quick_network_failure_gives_back_the_question(self):
        for elapsed in (1, 2, 12):
            login = f"claude||{elapsed}"
            clock = [10_000]

            def offline():
                clock[0] += elapsed
                raise read_quota.QuotaError("No network", kind="network_error")

            with self.subTest(elapsed=elapsed), patch.object(time, "time", lambda: clock[0]), \
                    patch.object(time, "monotonic", lambda: clock[0]), patch.object(live_quota, "activity", return_value=20_000):
                with self.assertRaises(read_quota.QuotaError):
                    live_quota.paced(login, offline)
                self.assertEqual(live_quota._read(login)["saved"], live_quota.BURST - (elapsed >= 2))
                clock[0] += 14
                self.assertFalse(live_quota.due(login))
                clock[0] += 1
                self.assertTrue(live_quota.due(login))


if __name__ == "__main__":
    unittest.main()
