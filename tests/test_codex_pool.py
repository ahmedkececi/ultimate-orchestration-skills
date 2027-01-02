"""Tests for codex_pool.py using temporary homes, mocked binaries, and isolated workspaces."""

from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import random
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from test_resolve_lanes import SCRIPTS_DIR, authorized_lane, profile_text, resolve_lanes, run_script  # noqa: E402

import codex_pool  # noqa: E402
import shared_quota  # noqa: E402

SCRIPT = SCRIPTS_DIR / "codex_pool.py"
FIVE_RESET = "2099-01-01T05:00:00Z"
WEEK_RESET = "2099-01-02T00:00:00Z"
TODAY = "2026-12-20"
WORKER_ARGS = ("exec", "-m", "gpt-6.2-sol", "-c", "model_reasoning_effort=high", "--", "synthetic")


FAKE_CODEX_PY = r"""from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import signal
import sys
import time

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

if "--trap-signal" in args:
    # A signal that arrives just before a blocking read would wait for the read.
    for _ in range(1200):
        time.sleep(0.05)
elif "--wait-stdin" in args or "--echo-stdin" in args:
    data = sys.stdin.read()
    if "--echo-stdin" in args:
        print(data.rstrip("\n"), flush=True)

if os.environ.get("POOL_TEST_EXIT"):
    sys.exit(int(os.environ["POOL_TEST_EXIT"]))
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
    # Like the real writer, leave a recorded outage alone.
    state[provider] = {
        "status": "up",
        **state.get(provider, {}),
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
quota = json.loads(quota_file.read_text(encoding="utf-8"))
locked_five_hour = os.environ.get("POOL_TEST_LOCKED_FIVE_HOUR")
if locked_five_hour is not None and (home / ".orchestration-busy.json").exists():
    quota["five_hour_pct"] = float(locked_five_hour)
print(json.dumps(quota))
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
                (home_dir / "auth.json").write_text('{"OPENAI_API_KEY": "fake"}', encoding="utf-8")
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
            timeout=60,
        )

    def _reserve_work_unit(self, five_hour=82, *, unit="trial"):
        now = datetime.now(timezone.utc)
        state = json.loads(self.state_file.read_bytes())
        state["codex-work"] = {
            "status": "up",
            "five_hour_pct": five_hour,
            "weekly_pct": 10,
            "observed_at": now.isoformat(),
        }
        self.state_file.write_text(json.dumps(state), encoding="utf-8")
        (self.ws / resolve_lanes.WORKSPACE_PROFILE).write_text(
            profile_text(authorized_lane("gpt-6.2-sol", "high", "codex")), encoding="utf-8",
        )
        result = resolve_lanes.resolve_from_paths(
            workspace=self.ws, now=now, account="codex-work", candidate="gpt-6.2-sol:high",
            unit_size="m", unit=unit,
        )
        self.assertTrue(result["pending_unit"]["stored"], result)
        self.assertEqual(result["candidate"]["projected_five_hour_pct"], max(
            five_hour, state.get("codex", {}).get("five_hour_pct", 0),
        ) + 7)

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
                # Without an account the reading cannot replace the bound account's quota.
                self.assertEqual(selected.returncode, 5 if account is None else 0, selected.stderr)
                self.assertNotIn("provider_account", selected.stdout)
                res = self._run("run", "--home", "work", "--", "exec", "hi")
                if account == "original-id":
                    self.assertEqual(res.returncode, 0, res.stderr)
                else:
                    self.assertEqual(res.returncode, 5, res.stderr)
                    self.assertIn("account changed or unverified" if account else "Cannot verify the Codex account",
                                  res.stderr)
                    self.assertNotIn("fake codex stderr", res.stderr)
                self.assertFalse((home / codex_pool.BUSY_FILENAME).exists())

    def _sharing(self, name="desk", *args):
        path = self.root / name / "shared.json"
        env = patch.dict(os.environ, ORCHESTRATION_SHARED_QUOTA=str(path))
        env.start()
        self.addCleanup(env.stop)
        result = run_script("shared_quota.py", *(args or ("enable",)))
        self.assertEqual(result.returncode, 0, result.stderr)
        return path

    def test_other_project_counts_for_selection_and_launch(self):
        self._sharing()
        self._setup_pool([{"name": "work", "quota": (80, 10)}])
        shared_quota.reserve(self.root / "other", "codex-work", "job", 7, 2)
        with self.subTest(command="select"):
            selected = self._run("select", "--json")
            self.assertEqual(json.loads(selected.stdout).get("five_hour_reserved_pct"), 7)
        with self.subTest(command="run"):
            proc = self._run("run", "--unit-size", "m", "--", *WORKER_ARGS)
            self.assertEqual(proc.returncode, 5, proc.stderr)
            self.assertIn("94% >= 90%", proc.stderr)
            self.assertEqual(proc.stdout, "")

    def test_corrupt_shared_store_blocks_selection_and_launch(self):
        self._setup_pool([{"name": "work", "quota": (30, 10)}])
        self._sharing().write_text("{")
        for args in (("select",), ("run", "--", *WORKER_ARGS)):
            with self.subTest(command=args[0]):
                proc = self._run(*args)
                self.assertEqual(proc.returncode, 5, proc.stderr)
                self.assertIn("shared quota", proc.stderr.lower())
                self.assertEqual(proc.stdout, "")

    def test_newer_linked_reading_blocks_selection(self):
        self._setup_pool([{"name": "work", "quota": (30, 10)}])
        folder = self.root / "sync"
        folder.mkdir()
        self._sharing("laptop", "link", "--folder", str(folder))
        now = datetime.now(timezone.utc)
        reading = {"five_hour_pct": 96, "observed_at": now.isoformat(), "five_hour_resets_at": FIVE_RESET}
        shared_quota.share_readings(self.ws, {"codex-work": reading}, now)
        self._sharing("desk", "link", "--folder", str(folder))
        path = self.root / "homes/work/quota.json"
        local = json.loads(path.read_bytes())
        local["source_time"] = (now - timedelta(minutes=1)).isoformat()
        path.write_text(json.dumps(local))
        proc = self._run("select")
        self.assertEqual(proc.returncode, 5, proc.stderr)
        self.assertIn("96% >= 90%", proc.stderr)

    def test_shared_worker_start_and_finish(self):
        path = self._sharing()
        self._setup_pool([{"name": "work", "quota": (82, 10)}])
        self._reserve_work_unit()
        cmd = [sys.executable, "-I", "-B", str(SCRIPT), "--workspace", str(self.ws), "--bin", self.fake_bin,
               "--today", TODAY, "run", "--unit", "trial", "--", *WORKER_ARGS, "--wait-stdin"]
        with subprocess.Popen(cmd, env=self._env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as proc:
            proc.stdout.readline()
            running, = json.loads(path.read_bytes())["reservations"].values()
            _, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0, err)
        done, = json.loads(path.read_bytes())["reservations"].values()
        self.assertEqual((running["status"], done["status"]), ("started", "finished"))
        finish = json.loads(self.state_file.read_bytes())["_pending"]["trial"]["finished_at"]
        self.assertEqual(datetime.fromisoformat(done["expires"]) - shared_quota.FINISHED_TTL,
                         resolve_lanes.parse_iso_utc(finish))

    def test_run_rechecks_pending_cost_under_home_lock(self):
        self._setup_pool([{"name": "work", "quota": (82, 10)}])
        self._reserve_work_unit()
        initial = self.state_file.read_bytes()
        for flags, quota, reason in (
            ((), 87, "projected 5h at/above threshold (94% >= 90%)"),
            (("--unit", "trial"), 87, "projected 5h at/above threshold (94% >= 90%)"),
            ((), 99, "5h at/above threshold (99% >= 90%)"),
        ):
            with self.subTest(flags=flags, quota=quota):
                proc = self._run(
                    "run", "--home", "work", *flags, "--", *WORKER_ARGS,
                    env={"POOL_TEST_LOCKED_FIVE_HOUR": str(quota)},
                )
                self.assertEqual(proc.returncode, codex_pool.EXIT_NO_SEAT, proc.stderr)
                self.assertIn(reason, proc.stderr)
                self.assertEqual(proc.stdout, "")
                self.assertEqual(self.state_file.read_bytes(), initial)
                self.assertFalse((self.root / "homes" / "work" / codex_pool.BUSY_FILENAME).exists())

    def test_run_charges_matching_unit_once_and_marks_worker_exit(self):
        self._setup_pool([{"name": "work", "quota": (82, 10)}])
        self._reserve_work_unit()
        initial_pending = json.loads(self.state_file.read_bytes())["_pending"]

        proc = self._run("run", "--home", "work", "--", *WORKER_ARGS)

        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["args"], list(WORKER_ARGS))
        pending = json.loads(self.state_file.read_bytes())["_pending"]
        finished_at = resolve_lanes.parse_iso_utc(pending["trial"].pop("finished_at"))
        started_at = resolve_lanes.parse_iso_utc(pending["trial"].pop("started_at"))
        self.assertGreaterEqual(started_at, resolve_lanes.parse_iso_utc(pending["trial"]["created_at"]))
        self.assertGreater(finished_at, started_at)
        self.assertEqual(pending, initial_pending)

    def test_run_counts_other_units_reservations(self):
        self._setup_pool([{"name": "work", "quota": (82, 10)}])
        self._reserve_work_unit()
        state = json.loads(self.state_file.read_bytes())
        state["_pending"]["peer"] = {**state["_pending"]["trial"], "effort": "medium"}
        self.state_file.write_text(json.dumps(state), encoding="utf-8")

        proc = self._run("run", "--home", "work", "--", *WORKER_ARGS)

        self.assertEqual(proc.returncode, codex_pool.EXIT_NO_SEAT, proc.stderr)
        self.assertIn("projected 5h at/above threshold (96% >= 90%)", proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(json.loads(self.state_file.read_bytes()), state)

    def test_run_with_unit_size_projects_without_provider_state(self):
        self._setup_pool([{"name": "work", "quota": (87, 10)}])
        self.state_file.unlink()

        for flags, reason in (
            ((), "projected 5h at/above threshold (94% >= 90%)"),
            (("--unit", "missing"), "pending unit 'missing' not found"),
        ):
            with self.subTest(flags=flags):
                proc = self._run("run", "--home", "work", *flags, "--unit-size", "M", "--", *WORKER_ARGS)
                self.assertEqual(proc.returncode, codex_pool.EXIT_NO_SEAT, proc.stderr)
                self.assertIn(reason, proc.stderr)
                self.assertEqual(proc.stdout, "")
                self.assertFalse(self.state_file.exists())

    def test_run_without_unit_size_or_provider_state_uses_raw_quota(self):
        self._setup_pool([{"name": "work", "quota": (87, 10)}])
        self.state_file.unlink()

        proc = self._run("run", "--home", "work", "--", *WORKER_ARGS)

        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["args"], list(WORKER_ARGS))

    def test_run_rejects_invalid_pending_or_calibration_state(self):
        self._setup_pool([{"name": "work", "quota": (10, 10)}])
        for section in ("_pending", "_calibration"):
            with self.subTest(section=section):
                self.state_file.write_text(json.dumps({section: []}), encoding="utf-8")
                proc = self._run("run", "--home", "work", "--", *WORKER_ARGS)
                self.assertEqual(proc.returncode, codex_pool.EXIT_NO_SEAT, proc.stderr)
                self.assertIn("quota state unreadable", proc.stderr)
                self.assertIn(section, proc.stderr)
                self.assertEqual(proc.stdout, "")

    def test_run_rejects_explicit_unit_with_different_effort(self):
        self._setup_pool([{"name": "work", "quota": (10, 10)}])
        self._reserve_work_unit(10)

        proc = self._run(
            "run", "--home", "work", "--unit", "trial",
            "--", "exec", "--model", "gpt-6.2-sol", "--config", "model_reasoning_effort=low",
        )

        self.assertEqual(proc.returncode, codex_pool.EXIT_NO_SEAT, proc.stderr)
        self.assertIn("unit 'trial' model or effort does not match", proc.stderr)
        self.assertEqual(proc.stdout, "")

    def test_run_rejects_explicit_unit_owned_by_another_seat(self):
        self._setup_pool([{"name": "work", "quota": (10, 10)}, {"name": "wrongseat", "quota": (10, 10)}])
        self._reserve_work_unit(10, unit="u1")
        initial = self.state_file.read_bytes()

        proc = self._run("run", "--home", "wrongseat", "--unit", "u1", "--", *WORKER_ARGS)

        self.assertEqual(proc.returncode, codex_pool.EXIT_NO_SEAT, proc.stderr)
        self.assertIn("pending unit 'u1' belongs to a different seat (codex-work)", proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(self.state_file.read_bytes(), initial)

    def test_run_rejects_missing_or_expired_explicit_unit(self):
        self._setup_pool([{"name": "work", "quota": (10, 10)}])
        self._reserve_work_unit(10, unit="expired")
        state = json.loads(self.state_file.read_bytes())
        state["_pending"]["expired"]["created_at"] = (
            datetime.now(timezone.utc) - resolve_lanes.PENDING_TTL
        ).isoformat()
        self.state_file.write_text(json.dumps(state), encoding="utf-8")

        for unit, size in (("missing", ()), ("expired", ()), ("missing", ("--unit-size", "m")),
                           ("expired", ("--unit-size", "m"))):
            with self.subTest(unit=unit, size=size):
                proc = self._run("run", "--home", "work", "--unit", unit, *size, "--", *WORKER_ARGS)
                self.assertEqual(proc.returncode, codex_pool.EXIT_NO_SEAT, proc.stderr)
                self.assertIn(f"pending unit '{unit}' not found or expired", proc.stderr)
                self.assertEqual(proc.stdout, "")

        self.state_file.unlink()
        with self.subTest(state_file_missing=True):
            proc = self._run("run", "--home", "work", "--unit", "missing", "--", *WORKER_ARGS)
            self.assertEqual(proc.returncode, codex_pool.EXIT_NO_SEAT, proc.stderr)
            self.assertIn("pending unit 'missing' not found (no provider-state.json)", proc.stderr)
            self.assertEqual(proc.stdout, "")

    def test_run_rejects_a_size_that_differs_from_the_reservation(self):
        self._setup_pool([{"name": "work", "quota": (84, 10)}])
        self._reserve_work_unit(82)
        initial = self.state_file.read_bytes()

        # xs would fit under the 90% threshold; the reserved m does not.
        proc = self._run("run", "--home", "work", "--unit", "trial", "--unit-size", "xs", "--", *WORKER_ARGS)
        self.assertEqual(proc.returncode, codex_pool.EXIT_NO_SEAT, proc.stderr)
        self.assertIn("unit 'trial' is reserved as size 'm', not 'xs'", proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(self.state_file.read_bytes(), initial)

        self._setup_pool([{"name": "work", "quota": (10, 10)}])
        self.state_file.write_text("{}", encoding="utf-8")
        self._reserve_work_unit(10)
        proc = self._run("run", "--home", "work", "--unit", "trial", "--unit-size", "m", "--", *WORKER_ARGS)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_run_rechecks_the_model_quota(self):
        model = "gpt-6.2-sol"
        observed = datetime.now(timezone.utc).isoformat()
        cases = (
            ({"five_hour_pct": 9, "weekly_pct": 96, "observed_at": observed}, "weekly at/above threshold (96% >= 90%)"),
            ({"five_hour_pct": 85, "weekly_pct": 15, "observed_at": observed}, "projected 5h at/above threshold (92% >= 90%)"),
            ({"status": "down", "observed_at": observed}, f"model '{model}' quota:"),
            ({"status": "up", "observed_at": None}, None),
            ({"five_hour_pct": 9, "weekly_pct": 15, "observed_at": observed}, None),
        )
        for entry, reason in cases:
            for flags in (("--unit", "trial"), ()) if entry is cases[0][0] else (("--unit", "trial"),):
                with self.subTest(entry=entry, flags=flags):
                    self._setup_pool([{"name": "work", "quota": (10, 10)}])
                    self.state_file.write_text("{}", encoding="utf-8")
                    self._reserve_work_unit(10)
                    state = json.loads(self.state_file.read_bytes())
                    state[model] = entry
                    self.state_file.write_text(json.dumps(state), encoding="utf-8")
                    proc = self._run("run", "--home", "work", *flags, "--", *WORKER_ARGS)
                    if reason is None:
                        self.assertEqual(proc.returncode, 0, proc.stderr)
                    else:
                        self.assertEqual(proc.returncode, codex_pool.EXIT_NO_SEAT, proc.stderr)
                        self.assertIn(reason, proc.stderr)
                        self.assertEqual(proc.stdout, "")

        # Without a reservation or size, the raw model quota still applies.
        self.state_file.write_text(json.dumps({model: cases[0][0]}), encoding="utf-8")
        proc = self._run("run", "--home", "work", "--", *WORKER_ARGS)
        self.assertEqual(proc.returncode, codex_pool.EXIT_NO_SEAT, proc.stderr)
        self.assertIn(f"model '{model}' quota: weekly at/above threshold", proc.stderr)

    def _edit_state(self, **entries):
        state = json.loads(self.state_file.read_bytes())
        for key, fields in entries.items():
            state.setdefault(key.replace("_", "-"), {}).update(fields)
        self.state_file.write_text(json.dumps(state), encoding="utf-8")

    def test_run_respects_an_account_outage_and_probe_confirms_recovery(self):
        now = datetime.now(timezone.utc)
        for key in ("codex_work", "codex"):
            for down_until, run_reason, probe_allowed in (
                (now + timedelta(hours=1), "down until", False),
                (now - timedelta(minutes=1), "Confirm recovery with one probe", True),
                (None, "down (no down_until)", False),
            ):
                with self.subTest(key=key, down_until=down_until):
                    self._setup_pool([{"name": "work", "quota": (10, 10)}])
                    self.state_file.write_text("{}", encoding="utf-8")
                    self._reserve_work_unit(10)
                    self._edit_state(**{key: {
                        "status": "down", "down_until": down_until and down_until.isoformat(),
                        "five_hour_pct": 10, "weekly_pct": 10, "observed_at": now.isoformat(),
                    }})
                    before = self.state_file.read_bytes()
                    proc = self._run("run", "--home", "work", "--unit", "trial", "--", *WORKER_ARGS)
                    self.assertEqual((proc.returncode, proc.stdout), (codex_pool.EXIT_NO_SEAT, ""), proc.stderr)
                    self.assertIn(run_reason, proc.stderr)
                    self.assertEqual(self._run("select").returncode, codex_pool.EXIT_NO_SEAT)
                    self.assertEqual(self.state_file.read_bytes(), before)
                    probe = self._run("probe", "--home", "work")
                    self.assertEqual(probe.returncode, 0 if probe_allowed else codex_pool.EXIT_NO_SEAT, probe.stderr)
                    # A successful probe ends the outage; nothing else does.
                    proc = self._run("run", "--home", "work", "--unit", "trial", "--", *WORKER_ARGS)
                    self.assertEqual(proc.returncode, 0 if probe_allowed else codex_pool.EXIT_NO_SEAT, proc.stderr)

    def test_a_probe_under_another_account_keeps_the_outage(self):
        for login, reserved, status in (("test-b", True, "down"), ("test-a", True, "up"), ("test-b", False, "up")):
            with self.subTest(login=login, reserved=reserved):
                self._setup_pool([{"name": "work", "quota": (10, 10)}])
                self.state_file.write_text("{}", encoding="utf-8")
                self._reserve_work_unit(10)
                now = datetime.now(timezone.utc)
                self._edit_state(codex_work={
                    "account": "test-a", "status": "down", "down_until": (now - timedelta(minutes=1)).isoformat(),
                })
                if not reserved:
                    state = json.loads(self.state_file.read_bytes())
                    del state["_pending"]
                    self.state_file.write_text(json.dumps(state), encoding="utf-8")
                home = self.root / "homes" / "work"
                (home / "auth.json").write_text(json.dumps({"account_id": login}), encoding="utf-8")
                (home / "sessions").mkdir(exist_ok=True)
                window = {"used_percent": 10, "resets_at": int(now.timestamp()) + 1800}
                (home / "sessions" / "activity.jsonl").write_text("".join(json.dumps({
                    "timestamp": now.isoformat(), "type": "event_msg",
                    "payload": {"type": "token_count", "rate_limits": {
                        "account_id": account, "primary": {**window, "window_minutes": 300},
                        "secondary": {**window, "window_minutes": 10080},
                    }},
                }) + "\n" for account in ("test-a", "test-b")), encoding="utf-8")
                probe = self._run("probe", "--home", "work", env={"CODEX_POOL_READ_QUOTA": ""})
                self.assertEqual(probe.returncode, 0, probe.stderr)
                entry = json.loads(self.state_file.read_bytes())["codex-work"]
                self.assertEqual((entry["status"], entry["account"]), (status, "test-a" if reserved else login))

    def test_a_failed_probe_keeps_the_outage(self):
        self._setup_pool([{"name": "work", "quota": (10, 10)}])
        now = datetime.now(timezone.utc)
        self.state_file.write_text(json.dumps({"codex-work": {
            "status": "down", "down_until": (now - timedelta(minutes=1)).isoformat(), "observed_at": now.isoformat(),
        }}), encoding="utf-8")
        self.assertEqual(self._run("probe", "--home", "work", env={"POOL_TEST_EXIT": "7"}).returncode, 7)
        self.assertEqual(json.loads(self.state_file.read_bytes())["codex-work"]["status"], "down")

    def test_run_uses_the_newest_measurement_from_the_log_or_the_state(self):
        now = datetime.now(timezone.utc)
        for account in ("test-a", None):
            for log_age, log_pct, state_age, state_pct, reason in (
                (120, 10, 1, 98, "weekly at/above threshold (98% >= 90%)"),
                (1, 98, 120, 10, "weekly at/above threshold (98% >= 90%)"),
                (1, 10, 120, 98, None),
                (120, 98, 1, 10, None),
            ):
                with self.subTest(account=account, log=(log_age, log_pct), state=(state_age, state_pct)):
                    self._setup_pool([{"name": "work"}])
                    self.state_file.write_text("{}", encoding="utf-8")
                    self._reserve_work_unit(10)
                    sessions = self.root / "homes" / "work" / "sessions"
                    sessions.mkdir(exist_ok=True)
                    window = {"used_percent": 10, "resets_at": int(now.timestamp()) + 1800}
                    (sessions / "activity.jsonl").write_text(json.dumps({
                        "timestamp": (now - timedelta(seconds=log_age)).isoformat(), "type": "event_msg",
                        "payload": {"type": "token_count", "rate_limits": {
                            "account_id": "test-a",
                            "primary": {**window, "window_minutes": 300},
                            "secondary": {**window, "used_percent": log_pct, "window_minutes": 10080},
                        }},
                    }) + "\n", encoding="utf-8")
                    stamp = (now - timedelta(seconds=state_age)).isoformat()
                    self._edit_state(codex_work={"weekly_pct": state_pct, "observed_at": stamp, "account": account})
                    proc = self._run("run", "--home", "work", "--unit", "trial", "--", *WORKER_ARGS,
                                     env={"CODEX_POOL_READ_QUOTA": ""})
                    if reason is None and (account or log_age < state_age):
                        self.assertEqual(proc.returncode, 0, proc.stderr)
                    else:
                        self.assertEqual((proc.returncode, proc.stdout), (codex_pool.EXIT_NO_SEAT, ""), proc.stderr)
                        # Without a stored account, a newer unattributed reading cannot be replaced either.
                        self.assertIn(reason if reason and (account or log_age < state_age) else "Cannot attribute",
                                      proc.stderr)

    def test_run_counts_observed_usage_of_a_finished_unit_once(self):
        self._setup_pool([{"name": "work", "quota": (80, 10)}])
        self._reserve_work_unit(74, unit="first")
        second = resolve_lanes.resolve_from_paths(
            workspace=self.ws, account="codex-work", candidate="gpt-6.2-sol:high", unit_size="m", unit="second",
        )
        self.assertEqual(second["candidate"]["projected_five_hour_pct"], 88)
        resolve_lanes.mark_unit_finished(self.state_file, unit="first")
        # 80 observed + 1 still open for the first unit + 7 for the second.
        proc = self._run("run", "--home", "work", "--unit", "second", "--", *WORKER_ARGS)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_standalone_run_leaves_room_for_reserved_units(self):
        args = ("--", "exec", "-m", "gpt-6.2-sol", "-c", "model_reasoning_effort=low", "hi")
        for limit, code in ((90, 0), (85, codex_pool.EXIT_NO_SEAT)):
            with self.subTest(limit=limit):
                self._setup_pool([{"name": "work", "quota": (82, 10)}], thresholds={"five_hour": limit, "weekly": 90})
                self.state_file.write_text("{}", encoding="utf-8")
                self._reserve_work_unit(82)
                proc = self._run("run", "--home", "work", *args)
                self.assertEqual(proc.returncode, code, proc.stderr)
                if code:
                    self.assertIn("projected 5h at/above threshold (89% >= 85%)", proc.stderr)

    def test_run_rechecks_lane_authorization(self):
        profile = self.ws / resolve_lanes.WORKSPACE_PROFILE
        for text, reason in (
            (profile_text(authorized_lane("gpt-6.2-sol", "xhigh", "codex")), "no longer authorizes"),
            (None, "project profile unreadable"),
            ("# Project profile\n", "declares no authorized lanes"),
            (profile_text(), "no longer authorizes"),
            ("<!-- orchestration-lanes:v1 -->\n```json\n[{}]\n```\n", "project profile unreadable"),
        ):
            with self.subTest(reason=reason):
                self._setup_pool([{"name": "work", "quota": (10, 10)}])
                self.state_file.write_text("{}", encoding="utf-8")
                self._reserve_work_unit(10)
                if text is None:
                    profile.unlink()
                else:
                    profile.write_text(text, encoding="utf-8")
                proc = self._run("run", "--home", "work", "--unit", "trial", "--", *WORKER_ARGS)
                self.assertNotIn("finished_at", json.loads(self.state_file.read_bytes())["_pending"]["trial"])
                self.assertEqual((proc.returncode, proc.stdout), (codex_pool.EXIT_NO_SEAT, ""), proc.stderr)
                self.assertIn(reason, proc.stderr)

    def test_run_rejects_finished_explicit_unit(self):
        self._setup_pool([{"name": "work", "quota": (10, 10)}])
        self._reserve_work_unit(10, unit="done")
        state = json.loads(self.state_file.read_bytes())
        state["_pending"]["done"]["finished_at"] = datetime.now(timezone.utc).isoformat()
        self.state_file.write_text(json.dumps(state), encoding="utf-8")

        proc = self._run("run", "--home", "work", "--unit", "done", "--", *WORKER_ARGS)

        self.assertEqual(proc.returncode, codex_pool.EXIT_NO_SEAT, proc.stderr)
        self.assertIn("pending unit 'done' is already finished", proc.stderr)
        self.assertEqual(proc.stdout, "")

        state.pop("_pending")
        state["_finished_units"] = {"done": "completed"}
        self.state_file.write_text(json.dumps(state), encoding="utf-8")

        proc = self._run("run", "--home", "work", "--unit", "done", "--unit-size", "m", "--", *WORKER_ARGS)

        self.assertEqual(proc.returncode, codex_pool.EXIT_NO_SEAT, proc.stderr)
        self.assertIn("pending unit 'done' is already finished", proc.stderr)
        self.assertEqual(proc.stdout, "")

    def test_run_rejects_unit_size_without_pending_unit_or_model_and_effort(self):
        self._setup_pool([{"name": "work", "quota": (10, 10)}])

        proc = self._run("run", "--home", "work", "--unit-size", "m", "--", "exec", "synthetic")

        self.assertEqual(proc.returncode, codex_pool.EXIT_NO_SEAT, proc.stderr)
        self.assertIn("--unit-size requires Codex model (-m) and reasoning effort (-c model_reasoning_effort=...)", proc.stderr)
        self.assertEqual(proc.stdout, "")

    def test_run_accepts_normalized_reservation_owner_and_marks_padded_unit_id(self):
        self._setup_pool([{"name": "work", "quota": (10, 10)}])
        self._reserve_work_unit(10)
        state = json.loads(self.state_file.read_bytes())
        pending = state["_pending"]
        snap = pending.pop("trial")
        snap["pool"] = "codex"
        snap["reservations"][" CODEX-WORK "] = snap["reservations"].pop("codex-work")
        pending[" trial "] = snap
        self.state_file.write_text(json.dumps(state), encoding="utf-8")

        proc = self._run("run", "--home", "work", "--unit", "trial", "--", *WORKER_ARGS)

        self.assertEqual(proc.returncode, 0, proc.stderr)
        pending = json.loads(self.state_file.read_bytes())["_pending"]
        self.assertIn("finished_at", pending[" trial "])

    def test_run_projects_shared_calibration_and_pending_safety_margin(self):
        self._setup_pool([{"name": "work", "quota": (84, 10)}])
        self._reserve_work_unit(10)
        state = json.loads(self.state_file.read_bytes())
        state["codex"] = {
            "five_hour_pct": 83,
            "weekly_pct": 89,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "supported_windows": ["five_hour"],
        }
        state["_calibration"] = {"pools": {"codex": {
            "samples": 1, "five_hour_per_m": 6, "weekly_per_m": 20, "updated_at": datetime.now(timezone.utc).isoformat(),
        }}}

        for margin, home_total, shared_total in ((None, 91, 90.5), (2, 94, 95)):
            with self.subTest(margin=margin):
                state["_pending"]["trial"]["request"]["safety_margin"] = margin
                self.state_file.write_text(json.dumps(state), encoding="utf-8")
                proc = self._run("run", "--home", "work", "--unit", "trial", "--", *WORKER_ARGS)
                self.assertEqual(proc.returncode, codex_pool.EXIT_NO_SEAT, proc.stderr)
                self.assertIn(f"projected 5h at/above threshold ({home_total}% >= 90%)", proc.stderr)
                self.assertIn(f"shared codex projected 5h at/above threshold ({shared_total}% >= 90%)", proc.stderr)
                self.assertNotIn("weekly at/above threshold", proc.stderr)
                self.assertEqual(proc.stdout, "")

    def test_parse_codex_model_effort(self):
        for flags in (
            ("-m", "gpt-6.2-sol", "-c", "model_reasoning_effort=high"),
            ("--model", "gpt-6.2-sol", "--config", "model_reasoning_effort='HIGH'"),
            ("--model=gpt-6.2-sol", '-c=model_reasoning_effort="High"'),
            ("--model=gpt-6.2-sol", '--config=model_reasoning_effort="high"'),
        ):
            with self.subTest(flags=flags):
                args = ("exec", *flags, "-c", "irrelevant=1", "--", "--model=prompt")
                self.assertEqual(codex_pool._parse_codex_model_effort(args), ("gpt-6.2-sol", "high"))
        self.assertEqual(codex_pool._parse_codex_model_effort(("exec", "synthetic")), (None, None))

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
                l_out, l_err = loser.communicate(timeout=60)
                self.assertEqual(loser.returncode, 5, l_err)
                self.assertIn("busy", l_err)
                self.assertEqual(l_out, "")

                # Winner holds live PID lock until stdin closes.
                lock_file = self.root / "homes" / "work1" / codex_pool.BUSY_FILENAME
                self.assertTrue(lock_file.exists())
                lock_data = json.loads(lock_file.read_text(encoding="utf-8"))
                self.assertEqual(lock_data["pid"], winner.pid)

                w_out, w_err = winner.communicate(input="", timeout=60)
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
                a.wait(timeout=60)
                b.wait(timeout=60)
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
        with redirect_stderr(err_buf), \
                patch.object(codex_pool, "check_login_status", return_value=(True, None)):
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
                with patch.object(codex_pool.subprocess, "run", side_effect=timeout_write), \
                        patch.object(codex_pool, "check_login_status", return_value=(True, None)), \
                        redirect_stderr(stderr):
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
                proc.wait(timeout=60)
            except BaseException:
                if proc.poll() is None:
                    proc.kill()
                raise
            proc_err = proc.stderr.read()
            self.assertEqual(proc.returncode, 31, proc_err)
        sig_file = self.root / "homes" / "work1" / "signal_received"
        self.assertEqual(sig_file.read_text(encoding="utf-8"), str(int(signal.SIGTERM)))
        self.assertFalse(lock_file.exists())


    @unittest.skipIf(os.name == "nt", "POSIX signal forwarding test")
    def test_a_stop_while_the_worker_starts_is_not_lost(self):
        self._setup_pool([{"name": "work1", "quota": (0, 0)}])
        start = subprocess.Popen

        def stopped_at_once(command, **options):
            if command[1:] != ["exec"]:
                return start(command, **options)
            child = start([sys.executable, "-c", "import time; time.sleep(20)"], **options)
            os.kill(os.getpid(), signal.SIGTERM)  # Popen has not returned yet.
            return child

        with patch.dict(os.environ, self._env()), patch.object(codex_pool.subprocess, "Popen", stopped_at_once), \
                redirect_stderr(io.StringIO()):
            code = codex_pool.main(["--workspace", str(self.ws), "--bin", self.fake_bin, "--today", TODAY,
                                    "run", "--", "exec"])
        self.assertEqual(code, 128 + signal.SIGTERM)


class LauncherResolverParityTests(unittest.TestCase):
    """The launcher must refuse exactly what the resolver refuses for the same recorded reading."""

    MODEL = "gpt-6.2-sol"

    def test_random_states_get_the_same_verdict(self):
        rng = random.Random(20261222)
        now = datetime.now(timezone.utc).replace(microsecond=0)

        def at(minutes):
            return (now + timedelta(minutes=minutes)).isoformat()

        def change():
            entry = {
                "five_hour_pct": rng.choice([None, 0, 40, 70, 80, 85, 89, 90, 95]),
                "weekly_pct": rng.choice([5, 50, 80, 86, 89, 90, 99]),
                "observed_at": at(rng.choice([-1, -1, -2, -3, -9])),
            }
            if rng.random() < 0.25:
                entry.update(status="down", down_until=rng.choice([None, at(60), at(-10)]))
            if rng.random() < 0.2:
                entry["five_hour_resets_at"] = at(rng.choice([-1, 30, 200]))
            return entry

        verdicts = set()
        with tempfile.TemporaryDirectory() as tmp:
            launch_ws, gate_ws = Path(tmp) / "launch", Path(tmp) / "gate"
            for ws in (launch_ws, gate_ws):
                (ws / ".orchestration").mkdir(parents=True)
                (ws / resolve_lanes.WORKSPACE_PROFILE).write_text(
                    profile_text(authorized_lane(self.MODEL, "high", "codex")), encoding="utf-8",
                )
            launch_file, gate_file = (ws / resolve_lanes.WORKSPACE_STATE for ws in (launch_ws, gate_ws))
            for number in range(250):
                scopes = ["codex-work", *(key for key in ("codex", self.MODEL) if rng.random() < 0.5)]
                launch_file.write_text(json.dumps({
                    key: {"five_hour_pct": 5, "weekly_pct": 10, "observed_at": at(-4)} for key in scopes
                }), encoding="utf-8")
                units = []
                for index in range(rng.randint(0, 3)):
                    gate = resolve_lanes.resolve_from_paths(
                        workspace=launch_ws, account="codex-work", candidate=f"{self.MODEL}:high",
                        unit_size=rng.choice(["xs", "s", "m"]), unit=f"u{index}",
                        now=now - timedelta(minutes=4) + timedelta(seconds=index + 1),
                    )
                    self.assertTrue(gate["pending_unit"]["stored"])
                    units.append(f"u{index}")
                own = rng.choice(units) if units and rng.random() < 0.6 else None
                state = json.loads(launch_file.read_bytes())
                for unit in units:
                    if unit != own and (own is None or rng.random() < 0.4):
                        state["_pending"][unit]["finished_at"] = at(-3)
                for key in scopes:
                    state[key].update(change() if rng.random() < 0.6 else {"observed_at": at(-2)})
                state["codex-work"]["account"] = "a"
                launch_file.write_text(json.dumps(state), encoding="utf-8")

                reading = {
                    "source": "codex", "origin": "session_log", "account": "a",
                    "five_hour_pct": rng.choice([10, 60, 75, 80, 84, 88, 92]),
                    "weekly_pct": rng.choice([10, 60, 85, 88, 91]),
                    "five_hour_resets_at": at(100), "weekly_resets_at": at(5000), "resets_at": at(100),
                    "observed_at": at(0), "source_time": at(rng.choice([-1, -2, -3, -30])), "stale": False,
                }
                size = state["_pending"][own]["unit_size"] if own else rng.choice(["xs", "s", "m", "l"])
                reasons, _, _ = codex_pool.evaluate_seat(
                    launch_ws, {"five_hour": 100, "weekly": 100}, {"name": "work"},
                    {**{key: reading[key] for key in ("five_hour_pct", "weekly_pct", "five_hour_resets_at",
                                                      "weekly_resets_at")}, "quota_error": None, "reading": reading},
                    ["-m", self.MODEL, "-c", "model_reasoning_effort=high"],
                    launch=True, unit=own, unit_size=size, now=now,
                )

                recorded = codex_pool.apply_reading(state, {**reading, "provider": "codex-work"})
                gate_file.write_text(json.dumps(recorded), encoding="utf-8")
                if own:
                    # The gate already counts the reservation; release it to charge the unit once.
                    resolve_lanes.cancel_unit(gate_file, unit=own, unstarted=True, now=now)
                gate = resolve_lanes.resolve_from_paths(
                    workspace=gate_ws, account="codex-work", candidate=f"{self.MODEL}:high", unit_size=size, now=now,
                )["candidate"]
                self.assertEqual(not reasons, gate["dispatch_ok"], (number, own, size, reasons, gate, recorded))
                verdicts.add((not reasons, own is not None))
        self.assertEqual(len(verdicts), 4)  # Both outcomes occurred with and without a reservation.


class CodexPoolParsingTests(unittest.TestCase):
    def test_attached_and_config_model_options(self):
        expected = ("gpt-6.2-sol", "high")
        for args in (
            ["exec", "-m", "gpt-6.2-sol", "-c", "model_reasoning_effort=high"],
            ["exec", "-mgpt-6.2-sol", "-cmodel_reasoning_effort=high"],
            ["exec", "-m=gpt-6.2-sol", "-c=model_reasoning_effort=high"],
            ["exec", "-c", 'model="gpt-6.2-sol"', "-c", 'model_reasoning_effort="high"'],
            ["exec", "-c", "model=other", "-m", "gpt-6.2-sol", "--config=model_reasoning_effort=high"],
        ):
            with self.subTest(args=args):
                self.assertEqual(codex_pool._parse_codex_model_effort(args), expected)
        self.assertEqual(codex_pool._parse_codex_model_effort(["exec", "--", "-mx"]), (None, None))

    def test_percentage_validation_rejects_unusable_numbers(self):
        self.assertTrue(codex_pool._valid_pct(100))
        for value in (10**400, float("nan"), float("inf"), -1, True, "5"):
            self.assertFalse(codex_pool._valid_pct(value))

    def test_undecodable_busy_file_is_discarded(self):
        with tempfile.TemporaryDirectory() as tmp:
            busy = Path(tmp) / codex_pool.BUSY_FILENAME
            busy.write_bytes(b"\xff\xfe")
            self.assertEqual(codex_pool.check_busy(tmp), (False, None))
            self.assertFalse(busy.exists())


if __name__ == "__main__":
    unittest.main()
