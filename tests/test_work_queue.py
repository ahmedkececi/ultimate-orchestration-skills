"""Exercise the queue with a local runner and real unit status."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "qb-benchmarks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

RUNNER = '''
import argparse
import json
from pathlib import Path
import time

parser = argparse.ArgumentParser()
parser.add_argument("command", choices=["start"])
for name in ("unit", "role", "unit-size", "brief"):
    parser.add_argument("--" + name, required=True)
parser.add_argument("--check", action="append", required=True)
parser.add_argument("--owns", nargs="+", required=True)
for name in ("accept", "copy", "restricted-data", "high-stakes", "review"):
    parser.add_argument("--" + name, action="store_true")
args = parser.parse_args()
plan = json.loads(Path("runner.json").read_text())
options = plan.get(args.unit, {})

def record(event, **details):
    with open("calls.jsonl", "a", encoding="utf-8") as out:
        out.write(json.dumps([event, args.unit, details]) + "\\n")

record("start", **{**vars(args), "brief": Path(args.brief).read_text()})
if options.get("ready"):
    print(args.unit, flush=True)
deadline = time.monotonic() + (60 if options.get("ready") else 5)
while options.get("gate") and not Path(options["gate"]).exists():
    if time.monotonic() > deadline:
        raise SystemExit(9)
    time.sleep(0.01)
if args.accept and not options.get("code"):
    row = dict(schema_version=1, id=args.unit, event="closed", result="accepted",
               owned=args.owns, base="HEAD", lane={})
    with open(".orchestration/units.jsonl", "a", encoding="utf-8") as out:
        out.write(json.dumps(row) + "\\n")
record("end")
raise SystemExit(options.get("code", 0))
'''


class QueueTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(folder.cleanup)
        self.ws = Path(folder.name)
        self.runner = self.ws / "run.py"
        self.runner.write_text(RUNNER, encoding="utf-8")
        self.configure()
        (self.ws / "brief.txt").write_text("First brief", encoding="utf-8")

    def configure(self, **options):
        (self.ws / "runner.json").write_text(json.dumps(options), encoding="utf-8")

    def command(self, *args, lang="en"):
        return [sys.executable, "-I", "-B", str(SCRIPTS / "work_queue.py"),
                "--workspace", str(self.ws), "--lang", lang, *args]

    def queue(self, *args, lang="en", code=0):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            try:
                actual = self.module.main(self.command(*args, lang=lang)[4:])
            except SystemExit as error:
                actual = error.code
        self.assertEqual(actual, code, out.getvalue())
        return out.getvalue().splitlines()

    @property
    def module(self):
        import work_queue

        return work_queue

    def start_queue(self):
        runner = patch.object(self.module, "RUN", self.runner)
        notice = patch.object(self.module.notify, "send")
        self.addCleanup(runner.stop)
        self.addCleanup(notice.stop)
        runner.start()
        return notice.start()

    def add(self, unit, *paths, after=(), copy=False):
        self.queue("add", "--unit", unit, "--role", "coding", "--unit-size", "m",
                   "--brief", "brief.txt", "--owns", *paths, "--check", "python -B check.py",
                   *(["--after", *after] if after else []), *(["--copy"] if copy else []))

    def calls(self):
        path = self.ws / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def events(self):
        return [(event, unit) for event, unit, _ in self.calls()]

    def row(self, uid, **fields):
        with (self.ws / ".orchestration/units.jsonl").open("a", encoding="utf-8") as out:
            row = {"schema_version": 1, "id": uid, "base": "HEAD", "owned": [], "lane": {}, **fields}
            out.write(json.dumps(row) + "\n")

    def wait_for(self, condition, timeout=4):
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            if condition():
                return
            time.sleep(0.01)
        self.fail(f"Timed out. Calls: {self.calls()}")

    def test_commands_explain_queue_order_and_external_owners(self):
        self.start_queue()
        (self.ws / ".orchestration").mkdir()
        self.row("outside", event="started", time="2026-01-01T00:00:00Z")
        self.add("dependent", "src", after=("outside",))
        self.add("overlap", "src/main.py")
        self.add("other", "notes.md")
        self.assertEqual(self.queue("next"), ["other"])
        self.queue("move", "overlap", "first")
        self.assertEqual(self.queue("next"), ["overlap"])
        self.queue("move", "other", "before", "overlap")
        self.assertEqual(self.queue("next"), ["other"])
        self.queue("pause")
        self.assertTrue(any("duraklatıldı" in line for line in self.queue("next", lang="tr")))
        self.queue("work")
        self.assertEqual(self.calls(), [])
        self.queue("go")
        self.queue("drop", "other")
        self.queue("move", "overlap", "before", "dependent")
        self.row("owner", event="started", time="2026-01-01T00:00:00Z", owned=["src"])
        lines = self.queue("next")
        self.assertEqual(len(lines), 2)
        self.assertIn("owner", lines[0])
        self.assertIn("outside", lines[1])
        self.assertEqual(self.queue("list", lang="tr"), ["overlap sırada", "dependent sırada"])

    def test_copy_and_manager_acceptance(self):
        notice = self.start_queue()
        self.add("parent", "src", copy=True)
        self.add("child", "notes.md", after=("parent",))
        self.add("last", "test.py", after=("child",))
        (self.ws / "brief.txt").write_text("Revised brief", encoding="utf-8")
        self.queue("work")
        _, _, parent = self.calls()[0]
        self.assertEqual(parent["brief"], "First brief")
        self.assertEqual(parent["owns"], ["src"])
        self.assertEqual(parent["check"], ["python -B check.py"])
        self.assertTrue(parent["copy"])
        self.assertFalse(parent["accept"])
        self.assertEqual(self.events(), [("start", "parent"), ("end", "parent")])
        self.assertIn("parent finished", self.queue("list"))
        self.assertTrue(any("parent" in line and "accept" in line for line in self.queue("next")))
        notice.assert_called_once()
        self.row("parent", event="closed", result="accepted")
        self.assertEqual(self.queue("next"), ["child"])
        self.queue("work", "--accept")
        _, _, child = self.calls()[2]
        self.assertEqual(child["brief"], "Revised brief")
        self.assertTrue(child["accept"])
        self.assertEqual(self.queue("list"), ["parent accepted", "child accepted", "last accepted"])

    def test_handover_acceptance_uses_only_recorded_attempts(self):
        self.start_queue()
        self.add("u1", "src")
        self.add("next", "src", after=("u1",))
        self.row("u1", event="closed", result="rejected")
        self.row("u1-2", event="closed", result="accepted")
        folder = self.ws / ".orchestration/runs/u1"
        folder.mkdir(parents=True)
        (folder / "job.json").write_text(json.dumps({"attempts": ["u1", "u1-4"]}))
        self.assertNotEqual(self.queue("next"), ["next"])
        self.row("u1-4", event="closed", result="accepted")
        self.assertIn("u1 accepted", self.queue("list"))
        self.assertEqual(self.queue("next"), ["next"])
        self.queue("work")
        self.assertEqual(self.events(), [("start", "next"), ("end", "next")])

    def test_bad_dependencies_are_refused_at_add(self):
        self.start_queue()
        args = ["add", "--unit", "a", "--role", "coding", "--unit-size", "s",
                "--brief", "brief.txt", "--owns", "x", "--check", "test", "--after"]
        self.assertIn("missing", " ".join(self.queue(*args, "missing", code=1)))
        self.add("a", "x")
        self.add("b", "y", after=("a",))
        self.add("c", "z", after=("b",))
        self.queue("drop", "a")
        self.assertIn("cycle", " ".join(self.queue(*args, "c", code=1)))
        self.assertIn("2 blocked", " ".join(self.queue("work", code=1)))

    def test_failed_and_blocked_are_counted(self):
        notice = self.start_queue()
        self.configure(a={"code": 1})
        self.add("a", "x")
        self.add("b", "y", after=("a",))
        self.add("c", "z", after=("b",))
        self.assertIn("1 failed, 2 blocked", " ".join(self.queue("work", code=1)))
        self.assertIn("1 failed, 2 blocked", notice.call_args.args[1])

    def test_queue_passes_checks_and_routing_and_reads_old_briefs(self):
        self.start_queue()
        self.add("old", "x")
        path = self.ws / self.module.QUEUE
        data = self.module.load(path)
        data["units"][0].update(check="pytest", copy="Saved text")
        self.module.save(path, data)
        self.queue("add", "--unit", "new", "--role", "coding", "--unit-size", "s",
                   "--brief", "brief.txt", "--owns", "src", "--check", "pytest", "--check", "make test",
                   "--restricted-data", "--high-stakes", "--review")
        self.queue("work")
        old, new = [args for event, uid, args in self.calls() if event == "start"]
        self.assertEqual((old["brief"], old["check"], old["copy"]), ("Saved text", ["pytest"], False))
        self.assertEqual(new["check"], ["pytest", "make test"])
        self.assertTrue(new["restricted_data"] and new["high_stakes"] and new["review"])

    def test_parallel_workers_respect_file_order_and_the_limit(self):
        self.start_queue()
        self.configure(a={"gate": "a.go"}, b={"gate": "b.go"})
        self.add("a", "src")
        self.add("same", "src/main.py")
        self.add("b", "test.py")
        self.add("c", "notes.md")

        start = subprocess.Popen

        def launch(argv, *args, **kwargs):
            if argv[3] == str(self.runner) and "c" in argv:
                self.assertTrue(any(("end", uid) in self.events() for uid in ("a", "b")))
            child = start(argv, *args, **kwargs)
            if argv[3] == str(self.runner) and "b" in argv:
                self.wait_for(lambda: ("start", "b") in self.events() and ("start", "a") in self.events())
                self.assertNotIn(("start", "same"), self.events())
                self.assertNotIn(("start", "c"), self.events())
                (self.ws / "a.go").touch()
                (self.ws / "b.go").touch()
            return child

        with patch.object(self.module.subprocess, "Popen", side_effect=launch):
            self.queue("work", "--max", "2")
        events = self.events()
        self.assertTrue(all(args["copy"] for event, _, args in self.calls() if event == "start"))
        self.assertLess(events.index(("end", "a")), events.index(("start", "same")))
        self.assertEqual({uid for event, uid in events if event == "end"}, {"a", "same", "b", "c"})

    def test_failures_and_decisions_leave_other_work_ready(self):
        notice = self.start_queue()
        self.configure(fail={"code": 1}, decide={"code": 2})
        self.add("fail", "src")
        self.add("wait-fail", "one", after=("fail",))
        self.add("decide", "two")
        self.add("wait-decide", "three", after=("decide",))
        self.add("keep-going", "src/main.py")
        notice.side_effect = lambda *_: self.assertNotIn(("start", "keep-going"), self.events())
        self.queue("work", code=1)
        self.assertEqual([uid for event, uid in self.events() if event == "start"], ["fail", "decide", "keep-going"])
        self.assertIn("fail failed", self.queue("list"))
        self.assertIn("decide waiting for you", self.queue("list"))
        self.assertEqual(len([line for line in self.queue("next") if "accept" in line]), 2)
        notice.assert_called_once()

    def test_quota_stops_dispatch_and_reports_the_reset(self):
        self.start_queue()
        self.configure(a={"code": 3})
        self.add("a", "one")
        self.add("b", "two")
        reset = datetime.now(timezone.utc) + timedelta(hours=2)
        reset_text = reset.isoformat(timespec="minutes")
        (self.ws / ".orchestration/provider-state.json").write_text(json.dumps({
            "codex": {"five_hour_pct": 100, "five_hour_resets_at": reset_text},
            "claude": {"weekly_pct": 100, "resets_at": (reset + timedelta(hours=1)).isoformat()},
        }), encoding="utf-8")
        self.assertTrue(any(reset.astimezone().strftime("%H:%M") in line for line in self.queue("work", code=3)))
        self.assertEqual(self.events(), [("start", "a"), ("end", "a")])
        self.assertEqual(self.queue("list"), ["a queued", "b queued"])

    def test_deadline_and_worker_limit_are_checked(self):
        self.start_queue()
        self.add("a", "one")
        with patch.object(self.module, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 1, 1, 12, 0).astimezone()
            self.queue("work", "--until", "12:00")
        self.assertEqual(self.calls(), [])
        self.queue("work", "--max", "5", code=2)
        self.queue("work", "--until", "25:00", code=2)

    def test_deadline_crosses_midnight_and_lost_work_waits_for_the_user(self):
        self.start_queue()
        with patch.object(self.module, "datetime", wraps=datetime) as clock:
            for now, until, day in (((23, 0), "02:00", 2), ((18, 0), "07:00", 2), ((12, 1), "12:00", 1), ((9, 0), "17:00", 1)):
                clock.now.return_value = datetime(2026, 1, 1, *now).astimezone()
                self.assertEqual(self.module.deadline(until).day, day, (now, until))
        self.add("a", "one")
        path = self.ws / self.module.QUEUE
        path.write_text(path.read_text().replace('"queued"', '"running"'))
        self.assertTrue(any("resume --unit a" in line for line in self.queue("work")))
        self.assertEqual(self.queue("list"), ["a waiting for you"])
        import panel
        self.assertEqual(panel.read_queue(self.ws, {}), [])
        self.assertEqual(self.calls(), [])

    @unittest.skipUnless(os.name == "posix", "needs POSIX signals")
    def test_term_stops_the_runner_and_releases_its_queue_entry(self):
        self.start_queue()
        self.configure(a={"gate": "a.go", "ready": True})
        self.add("a", "one")
        script = (f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); import work_queue as w; "
                  f"w.RUN = w.Path({str(self.runner)!r}); w.notify.send = lambda *_: None; sys.exit(w.main())")
        argv = [sys.executable, "-I", "-B", "-c", script, *self.command("work")[4:]]
        with subprocess.Popen(argv, stdout=subprocess.PIPE, text=True) as worker:
            try:
                self.assertEqual(worker.stdout.readline().strip(), "a")
                worker.send_signal(signal.SIGTERM)
                self.assertNotEqual(worker.wait(timeout=5), 0)
                self.assertEqual(self.queue("list"), ["a waiting for you"])
                self.assertNotIn(("end", "a"), self.events())
            finally:
                (self.ws / "a.go").touch()
                worker.communicate(timeout=5)

    @unittest.skipUnless(os.name == "posix", "needs POSIX signals")
    def test_second_work_is_refused_and_interrupts_drain_then_stop(self):
        notice = self.start_queue()
        self.configure(a={"gate": "a.go", "ready": True}, b={"gate": "b.go", "ready": True})
        self.add("a", "one")
        self.add("b", "two")
        self.add("c", "three")
        script = (f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); import work_queue; "
                  f"from pathlib import Path; work_queue.RUN = Path({str(self.runner)!r}); "
                  "work_queue.notify.send = lambda *_: None; sys.exit(work_queue.main())")
        argv = [sys.executable, "-I", "-B", "-c", script, *self.command("work", "--max", "2")[4:]]
        with subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as worker:
            try:
                self.assertCountEqual([worker.stdout.readline().strip() for _ in range(2)], ["a", "b"])
                self.wait_for(lambda: all(("start", uid) in self.events() for uid in ("a", "b")))
                self.assertTrue(any("already" in line for line in self.queue("work", code=1)))
                self.queue("drop", "a", code=1)
                worker.send_signal(signal.SIGINT)
                (self.ws / "a.go").touch()

                def finished():
                    rows = self.module.load(self.ws / self.module.QUEUE)["units"]
                    return any(row["id"] == "a" and row["state"] == "finished" for row in rows)

                self.wait_for(finished, timeout=30)
                self.assertIsNone(worker.poll())
                worker.send_signal(signal.SIGINT)
                self.wait_for(lambda: worker.poll() is not None, timeout=30)
                out, err = worker.communicate()
            finally:
                (self.ws / "b.go").touch()
                if worker.poll() is None:
                    worker.kill()
        self.assertEqual(worker.returncode, 130, out + err)
        self.assertNotIn(("end", "b"), self.events())
        self.assertNotIn(("start", "c"), self.events())
        self.assertIn("a finished", self.queue("list"))
        self.assertIn("b waiting for you", self.queue("list"))
        notice.assert_not_called()


if __name__ == "__main__":
    unittest.main()
