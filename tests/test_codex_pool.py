"""Tests for codex_pool.py using temporary homes, mocked binaries, and isolated workspaces."""

from contextlib import redirect_stderr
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

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_resolve_lanes import SCRIPTS_DIR  # noqa: E402

import codex_pool  # noqa: E402

SCRIPT = SCRIPTS_DIR / "codex_pool.py"
FIVE_RESET = "2099-01-01T05:00:00Z"
WEEK_RESET = "2099-01-02T00:00:00Z"
TODAY = "2026-12-20"


FAKE_CODEX_PY = r"""from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import signal
import sys

args = sys.argv[1:]
home = Path(os.environ["CODEX_HOME"])

if len(args) >= 2 and args[0] == "login" and args[1] == "status":
    logged_in = (home / "logged_in").exists()
    print("Logged in using ChatGPT" if logged_in else "Not logged in", file=sys.stderr)
    sys.exit(0)

if "--trap-signal" in args:
    def _on_sig(signum, _frame):
        (home / "signal_received").write_text(str(signum), encoding="utf-8")
        sys.exit(31)
    signal.signal(signal.SIGTERM, _on_sig)
    signal.signal(signal.SIGINT, _on_sig)

result = {"home": str(home), "args": args}
if args and args[-1] == "Reply with exactly OK.":
    result["probe_stdin"] = sys.stdin.read()
    result["cwd"] = str(Path.cwd())
print(json.dumps(result), flush=True)
print("fake codex stderr", file=sys.stderr, flush=True)

if "--wait-stdin" in args or "--echo-stdin" in args:
    data = sys.stdin.read()
    if "--echo-stdin" in args:
        print(data.rstrip("\n"), flush=True)

for arg in args:
    if arg.startswith("--exit="):
        sys.exit(int(arg.split("=", 1)[1]))
"""

FAKE_READ_QUOTA_PY = r"""from contextlib import redirect_stderr
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import sys
import time

args = sys.argv[1:]
def flag_val(flag):
    return args[args.index(flag) + 1] if flag in args else None

if "--write" in args:
    if os.environ.get("POOL_TEST_FAIL_WRITE"):
        print("read_quota: simulated write failure", file=sys.stderr)
        sys.exit(1)
    ws = Path(flag_val("--workspace"))
    state_path = ws / ".orchestration" / "provider-state.json"
    if not state_path.exists():
        print(f"read_quota: {state_path} does not exist", file=sys.stderr)
        sys.exit(1)
    if os.environ.get("POOL_TEST_SLOW_WRITE"):
        time.sleep(0.25)
    state = json.loads(state_path.read_text(encoding="utf-8"))
    provider = flag_val("--provider")
    state[provider] = {
        "status": "up",
        "five_hour_pct": float(flag_val("--five-hour")) if flag_val("--five-hour") is not None else None,
        "weekly_pct": float(flag_val("--weekly")) if flag_val("--weekly") is not None else None,
        "five_hour_resets_at": flag_val("--five-hour-resets"),
        "weekly_resets_at": flag_val("--weekly-resets"),
    }
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    sys.exit(0)

home = Path(flag_val("--codex-home"))
shared_to_fill = os.environ.get("POOL_TEST_FILL_SHARED_AFTER_HOME_LOCK")
if shared_to_fill and (home / ".orchestration-busy.json").exists():
    Path(shared_to_fill).write_text(json.dumps({"codex": {
        "status": "up",
        "five_hour_pct": 10,
        "weekly_pct": 99,
        "observed_at": datetime.now(timezone.utc).isoformat(),
    }}), encoding="utf-8")
quota_file = home / "quota.json"
if not quota_file.exists():
    print(f"read_quota: No Codex sessions directory at {home / 'sessions'}.", file=sys.stderr)
    sys.exit(1)
print(quota_file.read_text(encoding="utf-8"))
"""


def make_fake_codex_bin(root):
    py_path = Path(root) / "fake_codex_impl.py"
    py_path.write_text(FAKE_CODEX_PY, encoding="utf-8")
    if os.name == "nt":
        wrapper = Path(root) / "fake_codex.cmd"
        wrapper.write_text(
            f'@echo off\r\n"{sys.executable}" -B "{py_path}" %*\r\nexit /b %ERRORLEVEL%\r\n',
            encoding="utf-8",
        )
        return str(wrapper)
    wrapper = Path(root) / "fake_codex"
    wrapper.write_text(f"#!{sys.executable}\n{FAKE_CODEX_PY}", encoding="utf-8")
    os.chmod(wrapper, 0o700)
    return str(wrapper)


class CodexPoolTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        (self.ws / ".orchestration").mkdir(parents=True)
        self.state_file = self.ws / ".orchestration" / "provider-state.json"
        self.state_file.write_text("{}", encoding="utf-8")
        self.config_file = self.ws / ".orchestration" / "codex-pool.json"
        self.fake_bin = make_fake_codex_bin(self.root)
        self.fake_rq = self.root / "fake_read_quota.py"
        self.fake_rq.write_text(FAKE_READ_QUOTA_PY, encoding="utf-8")

    def _setup_pool(self, seats, *, thresholds=None):
        homes_cfg = []
        for spec in seats:
            name = spec["name"]
            home_dir = self.root / "homes" / name
            home_dir.mkdir(parents=True, exist_ok=True)
            if spec.get("logged_in", True):
                (home_dir / "logged_in").write_text("", encoding="utf-8")
            if "pid" in spec and spec["pid"] is not None:
                (home_dir / codex_pool.BUSY_FILENAME).write_text(
                    json.dumps({"pid": spec["pid"], "started_at": "2026-12-20T00:00:00Z"}),
                    encoding="utf-8",
                )
            if "quota" in spec and spec["quota"] is not None:
                q5, qw = spec["quota"]
                (home_dir / "quota.json").write_text(
                    json.dumps(
                        {
                            "five_hour_pct": q5,
                            "weekly_pct": qw,
                            "five_hour_resets_at": FIVE_RESET,
                            "weekly_resets_at": WEEK_RESET,
                        }
                    ),
                    encoding="utf-8",
                )
            homes_cfg.append(
                {
                    "name": name,
                    "path": str(home_dir),
                    "expires": spec.get("expires", "2027-01-16"),
                    "tier": spec.get("tier", "business"),
                }
            )
        self.config_file.write_text(
            json.dumps(
                {
                    "thresholds": thresholds or {"five_hour": 90, "weekly": 95},
                    "homes": homes_cfg,
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    def _env(self, extra=None):
        env = {
            **os.environ,
            "CODEX_POOL_CONFIG": str(self.config_file),
            "CODEX_POOL_READ_QUOTA": str(self.fake_rq),
        }
        if extra:
            env.update(extra)
        return env

    def _run(self, *args, env=None, input_text=None):
        return subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                str(SCRIPT),
                "--workspace",
                str(self.ws),
                "--bin",
                self.fake_bin,
                "--today",
                TODAY,
                *args,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            input=input_text,
            env=self._env(env),
            timeout=15,
        )

    def test_isolated_help_exits_0(self):
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPT), "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("status", proc.stdout)
        self.assertIn("select", proc.stdout)
        self.assertIn("run", proc.stdout)

    def test_config_validation_rejects_invalid_configs(self):
        bad_configs = [
            "[]",
            json.dumps({"thresholds": {"five_hour": 101, "weekly": 95}, "homes": []}),
            json.dumps({"thresholds": {"five_hour": 90, "weekly": -1}, "homes": []}),
            json.dumps({"thresholds": {"five_hour": True, "weekly": 95}, "homes": []}),
            json.dumps(
                {
                    "thresholds": {"five_hour": 90, "weekly": 95},
                    "homes": [{"name": "w1", "path": "/tmp/a", "expires": "2027-02-30", "tier": "business"}],
                }
            ),
            json.dumps(
                {
                    "thresholds": {"five_hour": 90, "weekly": 95},
                    "homes": [{"name": "w1", "path": "/tmp/a", "expires": None, "tier": "enterprise"}],
                }
            ),
            json.dumps(
                {
                    "thresholds": {"five_hour": 90, "weekly": 95},
                    "homes": [
                        {"name": "dup", "path": "/tmp/a", "expires": None, "tier": "business"},
                        {"name": "dup", "path": "/tmp/b", "expires": None, "tier": "personal"},
                    ],
                }
            ),
            json.dumps(
                {
                    "thresholds": {"five_hour": 90, "weekly": 95},
                    "homes": [{"name": "../escape", "path": "/tmp/a", "expires": None, "tier": "business"}],
                }
            ),
        ]
        for idx, raw in enumerate(bad_configs):
            with self.subTest(case=idx):
                p = self.root / f"bad_{idx}.json"
                p.write_text(raw, encoding="utf-8")
                with self.assertRaises(codex_pool.PoolError):
                    codex_pool.load_config(p)

    def test_status_and_select_priority_and_skipping(self):
        self._setup_pool(
            [
                {"name": "personal_zero", "tier": "personal", "quota": (0, 0)},
                {"name": "near_full", "tier": "business", "quota": (1, 89)},
                {"name": "work_b", "tier": "business", "quota": (30, 40)},
                {"name": "work_a", "tier": "business", "quota": (40, 10), "expires": TODAY},  # expires today = valid!
                {"name": "five_full", "tier": "business", "quota": (90, 0)},
                {"name": "week_full", "tier": "business", "quota": (0, 95)},
                {"name": "expired_seat", "tier": "business", "expires": "2026-12-19", "quota": (0, 0)},
                {"name": "logged_out", "tier": "business", "logged_in": False, "quota": (0, 0)},
                {"name": "busy_seat", "tier": "business", "pid": os.getpid(), "quota": (0, 0)},
            ]
        )
        # business beats personal_zero; work_a & work_b both have max(5h, wk)==40 -> name tie-break picks work_a!
        sel = self._run("select", "--json")
        self.assertEqual(sel.returncode, 0, sel.stderr)
        self.assertEqual(json.loads(sel.stdout)["name"], "work_a")

        # --tier personal picks personal_zero
        sel_p = self._run("select", "--tier", "personal")
        self.assertEqual(sel_p.returncode, 0, sel_p.stderr)
        self.assertEqual(sel_p.stdout.strip(), "personal_zero")

        # status --json reports all flags and reasons cleanly
        st = self._run("status", "--json")
        self.assertEqual(st.returncode, 0, st.stderr)
        by_name = {row["name"]: row for row in json.loads(st.stdout)}
        self.assertFalse(by_name["work_a"]["expired"])
        self.assertTrue(by_name["expired_seat"]["expired"])
        self.assertFalse(by_name["logged_out"]["logged_in"])
        self.assertTrue(by_name["busy_seat"]["busy"])
        self.assertTrue(any("5h at/above" in r for r in by_name["five_full"]["reasons"]))
        self.assertTrue(any("weekly at/above" in r for r in by_name["week_full"]["reasons"]))

        # A brand-new home stays visible, and the measured seat receives normal work.
        self._setup_pool(
            [
                {"name": "used", "tier": "business", "quota": (5, 10)},
                {"name": "fresh", "tier": "business", "quota": None},
            ]
        )
        sel_fresh = self._run("select", "--json")
        self.assertEqual(sel_fresh.returncode, 0, sel_fresh.stderr)
        self.assertEqual(json.loads(sel_fresh.stdout)["name"], "used")
        status = self._run("status", "--json")
        fresh = next(seat for seat in json.loads(status.stdout) if seat["name"] == "fresh")
        self.assertIsNone(fresh["five_hour_pct"])
        self.assertIsNone(fresh["weekly_pct"])
        st_text = self._run("status")
        self.assertIn("fresh (business)", st_text.stdout)
        self.assertIn("5h unknown", st_text.stdout)

    def test_no_eligible_seat_exits_5_in_select_and_run(self):
        self._setup_pool(
            [
                {"name": "expired", "expires": "2020-01-01", "quota": (0, 0)},
                {"name": "logged_out", "logged_in": False, "quota": (0, 0)},
            ]
        )
        sel = self._run("select", "--json")
        self.assertEqual(sel.returncode, 5, sel.stderr)
        body = json.loads(sel.stdout)
        self.assertIsNone(body["selected"])
        self.assertEqual(
            body["reasons"],
            [
                {"name": "expired", "reasons": ["expired"]},
                {"name": "logged_out", "reasons": ["not logged in"]},
            ],
        )
        run_inelig = self._run("run", "--home", "expired", "--", "exec", "hi")
        self.assertEqual(run_inelig.returncode, 5)
        run_missing = self._run("run", "--home", "does-not-exist", "--", "exec", "hi")
        self.assertEqual(run_missing.returncode, 5)
        self.assertIn("not in config", run_missing.stderr)

    def test_run_rechecks_bound_account_under_home_lock(self):
        self._setup_pool([{"name": "work", "quota": (10, 10)}])
        home = self.root / "homes" / "work"
        self.state_file.write_text(json.dumps({"codex-work": {"account": "original-id"}}), encoding="utf-8")
        for account in (None, "other-id", "original-id"):
            with self.subTest(account=account):
                (home / "quota.json").write_text(json.dumps({
                    "account": account, "five_hour_pct": 10, "weekly_pct": 10,
                }), encoding="utf-8")
                selected = self._run("select", "--json")
                self.assertEqual(selected.returncode, 0, selected.stderr)
                self.assertNotIn("provider_account", selected.stdout)
                res = self._run("run", "--home", "work", "--", "exec", "hi")
                if account == "original-id":
                    self.assertEqual(res.returncode, 0, res.stderr)
                else:
                    self.assertEqual(res.returncode, 5, res.stderr)
                    self.assertIn("account changed or unverified", res.stderr)
                    self.assertNotIn("fake codex stderr", res.stderr)
                self.assertFalse((home / codex_pool.BUSY_FILENAME).exists())

    def test_run_passes_codex_home_args_exit_code_records_quota_and_releases_lock(self):
        self._setup_pool(
            [
                {"name": "work1", "quota": (0, 0)},
                {"name": "work2", "quota": (15, 25)},
            ]
        )
        res = self._run(
            "run",
            "--home",
            "work2",
            "--",
            "exec",
            "--echo-stdin",
            "arg with spaces",
            "--exit=23",
            input_text="stdin passthrough\n",
        )
        self.assertEqual(res.returncode, 23, res.stderr)
        out_lines = res.stdout.strip().splitlines()
        payload = json.loads(out_lines[0])
        self.assertEqual(Path(payload["home"]).resolve(), (self.root / "homes" / "work2").resolve())
        self.assertEqual(payload["args"], ["exec", "--echo-stdin", "arg with spaces", "--exit=23"])
        self.assertEqual(out_lines[1], "stdin passthrough")
        self.assertIn("codex_pool: work2 (5h 15%, weekly 25%)", res.stderr)
        self.assertIn("fake codex stderr", res.stderr)
        self.assertFalse((self.root / "homes" / "work2" / codex_pool.BUSY_FILENAME).exists())

        state = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.assertIn("codex-work2", state)
        self.assertEqual(state["codex-work2"]["five_hour_pct"], 15.0)
        self.assertEqual(state["codex-work2"]["weekly_pct"], 25.0)
        self.assertEqual(state["codex-work2"]["five_hour_resets_at"], FIVE_RESET)
        self.assertEqual(state["codex-work2"]["weekly_resets_at"], WEEK_RESET)

    def test_concurrent_run_with_stale_lock_allows_only_one_winner_and_releases_lock(self):
        # Seed a dead/stale PID lock (99999999).
        self._setup_pool([{"name": "work1", "quota": (5, 10), "pid": 99999999}])
        cmd = [
            sys.executable,
            "-I",
            "-B",
            str(SCRIPT),
            "--workspace",
            str(self.ws),
            "--bin",
            self.fake_bin,
            "--today",
            TODAY,
            "run",
            "--",
            "exec",
            "--wait-stdin",
        ]
        popen_kw = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "env": self._env(),
        }
        with subprocess.Popen(cmd, **popen_kw) as p1, subprocess.Popen(cmd, **popen_kw) as p2:
            try:
                # Wait until one finishes with exit 5 (busy).
                deadline = time.monotonic() + 10.0
                loser = None
                winner = None
                while time.monotonic() < deadline:
                    if p1.poll() is not None:
                        loser, winner = p1, p2
                        break
                    if p2.poll() is not None:
                        loser, winner = p2, p1
                        break
                    time.sleep(0.05)

                self.assertIsNotNone(loser, "Expected one concurrent process to exit 5 (busy)")
                l_out, l_err = loser.communicate(timeout=5)
                self.assertEqual(loser.returncode, 5, l_err)
                self.assertIn("busy", l_err)
                self.assertEqual(l_out, "")

                # Winner holds live PID lock until stdin closes.
                lock_file = self.root / "homes" / "work1" / codex_pool.BUSY_FILENAME
                self.assertTrue(lock_file.exists())
                lock_data = json.loads(lock_file.read_text(encoding="utf-8"))
                self.assertEqual(lock_data["pid"], winner.pid)

                w_out, w_err = winner.communicate(input="", timeout=5)
                self.assertEqual(winner.returncode, 0, w_err)
                self.assertFalse(lock_file.exists())
            except BaseException:
                for p in (p1, p2):
                    if p.poll() is None:
                        p.kill()
                raise

    def test_concurrent_post_run_quota_writes_preserve_both_seats(self):
        self._setup_pool(
            [
                {"name": "work1", "quota": (5, 7)},
                {"name": "work2", "quota": (8, 12)},
            ]
        )
        env = self._env({"POOL_TEST_SLOW_WRITE": "1"})

        def spawn_seat(name):
            return subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    str(SCRIPT),
                    "--workspace",
                    str(self.ws),
                    "--bin",
                    self.fake_bin,
                    "--today",
                    TODAY,
                    "run",
                    "--home",
                    name,
                    "--",
                    "exec",
                    "--wait-stdin",
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                env=env,
            )

        with spawn_seat("work1") as a, spawn_seat("work2") as b:
            try:
                # Wait for both children to print their startup line before releasing stdin.
                self.assertTrue(a.stdout.readline())
                self.assertTrue(b.stdout.readline())
                a.stdin.close()
                b.stdin.close()
                a.wait(timeout=10)
                b.wait(timeout=10)
            except BaseException:
                for p in (a, b):
                    if p.poll() is None:
                        p.kill()
                raise
            a_err = a.stderr.read()
            b_err = b.stderr.read()
            self.assertEqual(a.returncode, 0, a_err)
            self.assertEqual(b.returncode, 0, b_err)
        state = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.assertEqual(sorted(state.keys()), ["codex-work1", "codex-work2"])

    def test_lock_released_on_missing_binary_and_on_quota_write_error(self):
        self._setup_pool([{"name": "work1", "quota": (3, 0)}])
        # Quota write error warns on stderr but preserves child exit code and removes lock.
        res = self._run("run", "--", "exec", "--exit=12", env={"POOL_TEST_FAIL_WRITE": "1"})
        self.assertEqual(res.returncode, 12, res.stderr)
        self.assertIn("warning: failed to record quota for work1", res.stderr)
        self.assertFalse((self.root / "homes" / "work1" / codex_pool.BUSY_FILENAME).exists())

        # Missing binary at spawn time releases lock cleanly.
        seat = {
            "name": "work1",
            "path": str(self.root / "homes" / "work1"),
            "expires": None,
            "tier": "business",
            "reasons": [],
        }
        err_buf = io.StringIO()
        with redirect_stderr(err_buf):
            code = codex_pool.run_with_candidates(
                [seat],
                {"five_hour": 90.0, "weekly": 95.0},
                str(self.root / "definitely-missing-codex-bin"),
                ["exec", "hi"],
                self.ws,
                read_quota_override=str(self.fake_rq),
            )
        self.assertEqual(code, 127)
        self.assertIn("definitely-missing-codex-bin", err_buf.getvalue())
        self.assertFalse((self.root / "homes" / "work1" / codex_pool.BUSY_FILENAME).exists())

    def test_timed_out_quota_write_preserves_worker_exit_and_releases_lock(self):
        self._setup_pool([{"name": "work1", "quota": (3, 10)}])
        config = codex_pool.load_config(self.config_file)
        home, = config["homes"]
        original_run = subprocess.run

        def timeout_write(command, *args, **kwargs):
            if "--write" in command:
                raise subprocess.TimeoutExpired(command, kwargs["timeout"])
            return original_run(command, *args, **kwargs)

        for expected in (0, 7):
            with self.subTest(worker_exit=expected):
                stderr = io.StringIO()
                with patch.object(codex_pool.subprocess, "run", side_effect=timeout_write), redirect_stderr(stderr):
                    code = codex_pool.run_with_candidates(
                        [{**home, "reasons": []}], config["thresholds"], sys.executable,
                        ["-c", f"raise SystemExit({expected})"], self.ws,
                        read_quota_override=str(self.fake_rq),
                    )
                self.assertEqual(code, expected)
                self.assertIn("warning: failed to record quota for work1", stderr.getvalue())
                self.assertIn("timed out", stderr.getvalue())
                self.assertFalse((Path(home["path"]) / codex_pool.BUSY_FILENAME).exists())
                self.assertEqual(json.loads(self.state_file.read_text(encoding="utf-8")), {})

    def test_external_quota_with_unknown_window_clears_previous_value(self):
        bundled = SCRIPTS_DIR / "read_quota.py"
        # Older overrides may only accept numbers on their manual write path.
        self.fake_rq.write_text(
            "import subprocess\nimport sys\n"
            "if '--write' in sys.argv:\n"
            "    if 'unknown' in sys.argv:\n"
            "        raise SystemExit('unsupported manual quota value')\n"
            f"    raise SystemExit(subprocess.call([sys.executable, '-I', '-B', {str(bundled)!r}, *sys.argv[1:]]))\n"
            + FAKE_READ_QUOTA_PY,
            encoding="utf-8",
        )
        for five, weekly in ((None, 35), (15, None), (None, None)):
            with self.subTest(five=five, weekly=weekly):
                self._setup_pool([{"name": "work1", "quota": (five, weekly)}])
                stored = {"five_hour_pct": 10, "weekly_pct": 30, "seat_label": "retained"}
                self.state_file.write_text(json.dumps({"codex-work1": stored}), encoding="utf-8")
                home, = codex_pool.load_config(self.config_file)["homes"]
                codex_pool.record_post_run_quota(home, self.ws, read_quota_override=str(self.fake_rq))
                updated = json.loads(self.state_file.read_text(encoding="utf-8"))["codex-work1"]
                self.assertEqual((updated["five_hour_pct"], updated["weekly_pct"]), (five, weekly))
                self.assertEqual(updated["seat_label"], "retained")

    @unittest.skipIf(os.name == "nt", "POSIX signal forwarding test")
    def test_run_forwards_sigterm_to_child_and_releases_lock(self):
        self._setup_pool([{"name": "work1", "quota": (0, 0)}])
        with subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                str(SCRIPT),
                "--workspace",
                str(self.ws),
                "--bin",
                self.fake_bin,
                "--today",
                TODAY,
                "run",
                "--",
                "exec",
                "--wait-stdin",
                "--trap-signal",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=self._env(),
        ) as proc:
            try:
                startup = proc.stdout.readline()
                self.assertIn("work1", startup)
                lock_file = self.root / "homes" / "work1" / codex_pool.BUSY_FILENAME
                self.assertTrue(lock_file.exists())

                proc.send_signal(signal.SIGTERM)
                proc.wait(timeout=10)
            except BaseException:
                if proc.poll() is None:
                    proc.kill()
                raise
            proc_err = proc.stderr.read()
            self.assertEqual(proc.returncode, 31, proc_err)
        sig_file = self.root / "homes" / "work1" / "signal_received"
        self.assertEqual(sig_file.read_text(encoding="utf-8"), str(int(signal.SIGTERM)))
        self.assertFalse(lock_file.exists())


if __name__ == "__main__":
    unittest.main()
