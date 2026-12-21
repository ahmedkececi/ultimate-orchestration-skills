"""Multi-seat Codex CODEX_HOME pool manager: status, select, and PID-locked run."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from read_quota import is_pid_alive  # noqa: E402
from resolve_lanes import format_iso_utc  # noqa: E402


TIERS = ("business", "personal")
DEFAULT_CONFIG_REL = Path(".orchestration/codex-pool.json")
BUSY_FILENAME = ".orchestration-busy.json"
MUTEX_FILENAME = ".orchestration-busy.lock"
STATE_MUTEX_FILENAME = ".provider-state.lock"
EXIT_NO_SEAT = 5
_HOME_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NO_QUOTA_LOG_RE = re.compile(
    r"^(?:read_quota:\s*)?No (?:Codex sessions directory|\*\.jsonl session logs|Codex rate_limits record)\b",
    re.MULTILINE,
)

USAGE = """codex_pool.py [--config PATH] [--workspace DIR] status [--json] [--bin CODEX]
codex_pool.py [--config PATH] [--workspace DIR] select [--tier business|personal] [--json] [--bin CODEX]
codex_pool.py [--config PATH] [--workspace DIR] run [--home NAME] [--bin CODEX] -- <codex args...>"""


class PoolError(Exception):
    """Configuration or runtime error in codex_pool."""


def _configure_stdio():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _valid_pct(value):
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
        and 0.0 <= float(value) <= 100.0
    )


def _valid_iso_date(value):
    if value is None:
        return True
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return False
    try:
        dt = datetime.strptime(value, "%Y-%m-%d")
        return dt.strftime("%Y-%m-%d") == value
    except ValueError:
        return False


def _expand_home_path(raw_path):
    if raw_path == "~":
        return os.path.abspath(os.path.expanduser("~"))
    if raw_path.startswith("~/") or (os.name == "nt" and raw_path.startswith("~\\")):
        return os.path.abspath(os.path.join(os.path.expanduser("~"), raw_path[2:]))
    return os.path.abspath(os.path.expanduser(raw_path))


def load_config(config_path):
    """Load and strictly validate codex-pool.json."""
    path = Path(config_path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as err:
        raise PoolError(f"Failed to read config {path}: {err}") from err
    if not isinstance(raw, dict):
        raise PoolError("Config must be a JSON object with 'thresholds' and 'homes'.")

    thresholds = raw.get("thresholds")
    homes_raw = raw.get("homes")
    if (
        not isinstance(thresholds, dict)
        or not _valid_pct(thresholds.get("five_hour"))
        or not _valid_pct(thresholds.get("weekly"))
        or not isinstance(homes_raw, list)
    ):
        raise PoolError("Config requires valid 'thresholds' (five_hour, weekly in 0-100) and a 'homes' array.")

    norm_thresholds = {
        "five_hour": float(thresholds["five_hour"]),
        "weekly": float(thresholds["weekly"]),
    }

    seen_names = set()
    homes = []
    for entry in homes_raw:
        if not isinstance(entry, dict):
            raise PoolError("Each home entry in 'homes' must be a JSON object.")
        name = entry.get("name")
        raw_path = entry.get("path")
        expires = entry.get("expires", None)
        tier = entry.get("tier")
        if (
            not isinstance(name, str)
            or not _HOME_NAME_RE.fullmatch(name)
            or name in seen_names
            or not isinstance(raw_path, str)
            or not raw_path.strip()
            or not _valid_iso_date(expires)
            or tier not in TIERS
        ):
            raise PoolError(f"Invalid home configuration ({name!r}).")
        seen_names.add(name)
        homes.append(
            {
                "name": name,
                "path": _expand_home_path(raw_path.strip()),
                "expires": expires,
                "tier": tier,
            }
        )
    return {"thresholds": norm_thresholds, "homes": homes}


@contextmanager
def _file_mutex(lock_path, *, timeout_sec=15.0):
    """Cross-platform exclusive file lock using fcntl.flock (POSIX) or msvcrt.locking (Windows)."""
    path = Path(lock_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if os.name == "nt":
            import msvcrt

            deadline = time.monotonic() + timeout_sec
            while True:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise PoolError(f"Timed out waiting for lock {path}")
                    time.sleep(0.02)
            try:
                yield
            finally:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
    finally:
        os.close(fd)


def _read_busy_record(busy_path):
    """Read busy JSON file; returns (exists, record_or_None). Unlinks corrupt files."""
    try:
        raw = busy_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False, None
    try:
        return True, json.loads(raw)
    except ValueError:
        try:
            busy_path.unlink()
        except FileNotFoundError:
            pass
        return False, None


def check_busy(home_dir, *, is_alive=None):
    """Check whether home_dir has a live PID-verified .orchestration-busy.json lock.

    Cleans up stale/dead lock files safely under the directory mutex.
    """
    check_alive = is_alive if is_alive is not None else is_pid_alive
    root = Path(home_dir)
    if not root.is_dir():
        return False, None
    busy_path = root / BUSY_FILENAME
    mutex_path = root / MUTEX_FILENAME
    try:
        with _file_mutex(mutex_path):
            exists, record = _read_busy_record(busy_path)
            if not exists:
                return False, None
            pid = record.get("pid") if isinstance(record, dict) else None
            if type(pid) is int and pid > 0 and check_alive(pid):
                return True, None
            try:
                busy_path.unlink()
            except FileNotFoundError:
                pass
            return False, None
    except OSError as err:
        return False, str(err)


def acquire_lock(home_dir, record, *, is_alive=None):
    """Atomically acquire .orchestration-busy.json if free or held by a dead PID.

    Returns (acquired_bool, error_str_or_None).
    """
    check_alive = is_alive if is_alive is not None else is_pid_alive
    root = Path(home_dir)
    if not root.is_dir():
        return False, f"home directory does not exist: {root}"
    busy_path = root / BUSY_FILENAME
    mutex_path = root / MUTEX_FILENAME
    payload = json.dumps(record, ensure_ascii=True) + "\n"
    try:
        with _file_mutex(mutex_path):
            exists, current = _read_busy_record(busy_path)
            if exists:
                pid = current.get("pid") if isinstance(current, dict) else None
                if type(pid) is int and pid > 0 and check_alive(pid):
                    return False, "busy"
                try:
                    busy_path.unlink()
                except FileNotFoundError:
                    pass
            fd = os.open(str(busy_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                handle = os.fdopen(fd, "w", encoding="utf-8")
            except BaseException:
                os.close(fd)
                try:
                    busy_path.unlink()
                except FileNotFoundError:
                    pass
                raise
            try:
                with handle:
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
            except BaseException:
                try:
                    busy_path.unlink()
                except FileNotFoundError:
                    pass
                raise
            return True, None
    except FileExistsError:
        return False, "busy"
    except OSError as err:
        return False, str(err)


def release_lock(home_dir, expected_record):
    """Release .orchestration-busy.json only if it still matches expected_record."""
    root = Path(home_dir)
    if not root.is_dir():
        return None
    busy_path = root / BUSY_FILENAME
    mutex_path = root / MUTEX_FILENAME
    try:
        with _file_mutex(mutex_path):
            exists, current = _read_busy_record(busy_path)
            if exists and current == expected_record:
                try:
                    busy_path.unlink()
                except FileNotFoundError:
                    pass
        return None
    except OSError as err:
        return str(err)


def _read_quota_cmd(read_quota_override=None):
    override = read_quota_override or os.environ.get("CODEX_POOL_READ_QUOTA")
    if override:
        resolved = os.path.abspath(override)
        if not resolved.endswith(".py") and os.access(resolved, os.X_OK):
            return [resolved]
        return [sys.executable, "-I", "-B", resolved]
    sibling = os.path.join(_SCRIPT_DIR, "read_quota.py")
    return [sys.executable, "-I", "-B", sibling]


def read_home_quota(home, *, read_quota_override=None):
    """Read quota for one CODEX_HOME via read_quota.py --codex-home."""
    cmd = [*_read_quota_cmd(read_quota_override), "--codex-home", home["path"], "--format", "json"]
    empty = {
        "five_hour_pct": None,
        "weekly_pct": None,
        "five_hour_resets_at": None,
        "weekly_resets_at": None,
        "quota_error": None,
    }
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as err:
        return {**empty, "quota_error": str(err)}

    if proc.returncode != 0:
        err_text = (proc.stderr or "").strip() or f"read_quota exit {proc.returncode}"
        if proc.returncode == 1 and _NO_QUOTA_LOG_RE.search(err_text):
            return empty
        return {**empty, "quota_error": err_text}

    try:
        data = json.loads(proc.stdout)
        five = data.get("five_hour_pct")
        weekly = data.get("weekly_pct")
        if (five is not None and not _valid_pct(five)) or (weekly is not None and not _valid_pct(weekly)):
            raise ValueError("invalid percentage")
        return {
            "five_hour_pct": float(five) if five is not None else None,
            "weekly_pct": float(weekly) if weekly is not None else None,
            "five_hour_resets_at": data.get("five_hour_resets_at"),
            "weekly_resets_at": data.get("weekly_resets_at"),
            "quota_error": None,
        }
    except (ValueError, TypeError, AttributeError):
        return {**empty, "quota_error": "invalid JSON output from read_quota.py"}


def quota_reasons(thresholds, quota):
    reasons = []
    if quota.get("quota_error"):
        reasons.append(f"quota unreadable ({quota['quota_error']})")
    five = quota.get("five_hour_pct")
    weekly = quota.get("weekly_pct")
    if (five if five is not None else 0.0) >= thresholds["five_hour"]:
        reasons.append(f"5h at/above threshold ({five:g}% >= {thresholds['five_hour']:g}%)")
    if (weekly if weekly is not None else 0.0) >= thresholds["weekly"]:
        reasons.append(f"weekly at/above threshold ({weekly:g}% >= {thresholds['weekly']:g}%)")
    return reasons


def _resolve_codex_bin(codex_bin):
    if os.name == "nt":
        return shutil.which(codex_bin) or codex_bin
    return codex_bin


def check_login_status(home, codex_bin):
    """Run `codex login status` with CODEX_HOME set to home['path']."""
    env = {**os.environ, "CODEX_HOME": home["path"]}
    resolved_bin = _resolve_codex_bin(codex_bin)
    try:
        proc = subprocess.run(
            [resolved_bin, "login", "status"],
            capture_output=True,
            text=True,
            timeout=15,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as err:
        return False, f"login check failed ({err})"
    combined = f"{proc.stdout}\n{proc.stderr}"
    logged_in = proc.returncode == 0 and not re.search(r"\bnot logged in\b", combined, re.IGNORECASE)
    if not logged_in:
        return False, "not logged in"
    return True, None


def inspect_home(home, codex_bin, today, thresholds, *, read_quota_override=None, is_alive=None):
    logged_in, login_reason = check_login_status(home, codex_bin)
    busy, lock_err = check_busy(home["path"], is_alive=is_alive)
    expired = home["expires"] is not None and home["expires"] < today
    quota = read_home_quota(home, read_quota_override=read_quota_override)

    reasons = []
    if login_reason:
        reasons.append(login_reason)
    if expired:
        reasons.append("expired")
    if busy:
        reasons.append("busy")
    elif lock_err:
        reasons.append(f"lock check failed ({lock_err})")
    reasons.extend(quota_reasons(thresholds, quota))

    return {
        **home,
        "logged_in": logged_in,
        "busy": busy,
        "expired": expired,
        **quota,
        "reasons": reasons,
    }


def sort_candidates(seats):
    """Prioritize business over personal, then lowest max(5h or 0, weekly or 0), then name."""
    def key(seat):
        tier_rank = 0 if seat["tier"] == "business" else 1
        usage = max(seat["five_hour_pct"] or 0.0, seat["weekly_pct"] or 0.0)
        return (tier_rank, usage, seat["name"].lower(), seat["name"])

    return sorted(seats, key=key)


def format_status_line(seat):
    def fmt_win(pct, resets):
        p = "unknown" if pct is None else f"{pct:g}%"
        r = resets or "reset unknown"
        return f"{p} ({r})"

    parts = [
        f"{seat['name']} ({seat['tier']})",
        f"5h {fmt_win(seat['five_hour_pct'], seat['five_hour_resets_at'])}, "
        f"wk {fmt_win(seat['weekly_pct'], seat['weekly_resets_at'])}",
        f"login {'yes' if seat['logged_in'] else 'no'}",
        "busy" if seat["busy"] else "idle",
        "expired" if seat["expired"] else "valid",
    ]
    if seat["reasons"]:
        parts.append(", ".join(seat["reasons"]))
    return " · ".join(parts)


def record_post_run_quota(home, workspace, *, read_quota_override=None):
    """Record post-run quota under codex-<name> in <workspace>/.orchestration/provider-state.json."""
    quota = read_home_quota(home, read_quota_override=read_quota_override)
    if quota.get("quota_error") or (quota["five_hour_pct"] is None and quota["weekly_pct"] is None):
        raise PoolError(quota.get("quota_error") or "no readable quota percentages")

    args = [
        *_read_quota_cmd(read_quota_override),
        "--source",
        "manual",
        "--provider",
        f"codex-{home['name']}",
        "--write",
        "--workspace",
        str(workspace),
    ]
    for flag, val in (
        ("--five-hour", quota["five_hour_pct"]),
        ("--weekly", quota["weekly_pct"]),
        ("--five-hour-resets", quota["five_hour_resets_at"]),
        ("--weekly-resets", quota["weekly_resets_at"]),
    ):
        if val is not None:
            args.extend([flag, str(val)])

    orch_dir = Path(workspace) / ".orchestration"
    if not orch_dir.is_dir():
        raise PoolError(f"{orch_dir} does not exist")
    mutex_path = orch_dir / STATE_MUTEX_FILENAME
    with _file_mutex(mutex_path):
        proc = subprocess.run(args, capture_output=True, text=True, timeout=15)
        if proc.returncode != 0:
            err_msg = (proc.stderr or "").strip() or f"read_quota exit {proc.returncode}"
            raise PoolError(err_msg)


def _no_eligible_seat(statuses, *, as_json=False):
    reasons = [{"name": s["name"], "reasons": list(s["reasons"])} for s in statuses]
    if as_json:
        print(json.dumps({"selected": None, "reasons": reasons}, indent=2, ensure_ascii=True))
    else:
        if reasons:
            detail = " · ".join(f"{r['name']}: {', '.join(r['reasons'])}" for r in reasons)
            print(f"codex_pool: no eligible seat ({detail}).", file=sys.stderr)
        else:
            print("codex_pool: no eligible seat (no matching homes).", file=sys.stderr)
    return EXIT_NO_SEAT


def run_with_candidates(
    candidates,
    thresholds,
    codex_bin,
    codex_args,
    workspace,
    *,
    read_quota_override=None,
    is_alive=None,
):
    """Acquire per-home lock, execute codex, record post-run quota, and always release lock."""
    args_preview = " ".join(codex_args)[:80]

    for seat in candidates:
        record = {
            "pid": os.getpid(),
            "started_at": format_iso_utc(datetime.now(timezone.utc)),
            "args": args_preview,
        }
        acquired, lock_err = acquire_lock(seat["path"], record, is_alive=is_alive)
        if not acquired:
            seat["reasons"].append("busy" if lock_err == "busy" else f"lock failed ({lock_err})")
            continue

        try:
            fresh_quota = read_home_quota(seat, read_quota_override=read_quota_override)
            new_reasons = quota_reasons(thresholds, fresh_quota)
            if new_reasons:
                seat["reasons"].extend(new_reasons)
                continue

            five_show = fresh_quota["five_hour_pct"] if fresh_quota["five_hour_pct"] is not None else 0
            wk_show = fresh_quota["weekly_pct"] if fresh_quota["weekly_pct"] is not None else 0
            print(
                f"codex_pool: {seat['name']} (5h {five_show:g}%, weekly {wk_show:g}%)",
                file=sys.stderr,
                flush=True,
            )

            env = {**os.environ, "CODEX_HOME": seat["path"]}
            child = None
            prev_handlers = {}

            def _forward_signal(signum, _frame):
                if child is not None and child.poll() is None:
                    try:
                        if os.name == "nt":
                            child.terminate()
                        else:
                            child.send_signal(signum)
                    except OSError:
                        pass

            for sig_name in ("SIGINT", "SIGTERM"):
                sig = getattr(signal, sig_name, None)
                if sig is not None:
                    try:
                        prev_handlers[sig] = signal.getsignal(sig)
                        signal.signal(sig, _forward_signal)
                    except (ValueError, OSError):
                        pass

            try:
                try:
                    child = subprocess.Popen([_resolve_codex_bin(codex_bin), *codex_args], env=env)
                except FileNotFoundError as err:
                    print(f"codex_pool: {codex_bin}: {err}", file=sys.stderr)
                    return 127
                except OSError as err:
                    print(f"codex_pool: {codex_bin}: {err}", file=sys.stderr)
                    return 126

                while True:
                    try:
                        rc = child.wait()
                        break
                    except KeyboardInterrupt:
                        _forward_signal(signal.SIGINT, None)
                exit_code = (128 + abs(rc)) if rc < 0 else rc
            finally:
                for sig, handler in prev_handlers.items():
                    try:
                        signal.signal(sig, handler)
                    except (ValueError, OSError):
                        pass

            try:
                record_post_run_quota(seat, workspace, read_quota_override=read_quota_override)
            except (PoolError, OSError) as err:
                print(
                    f"codex_pool: warning: failed to record quota for {seat['name']} ({err}).",
                    file=sys.stderr,
                )
            return exit_code
        finally:
            rel_err = release_lock(seat["path"], record)
            if rel_err:
                print(
                    f"codex_pool: warning: failed to release lock for {seat['name']} ({rel_err}).",
                    file=sys.stderr,
                )

    return None


def _build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--config",
        default=argparse.SUPPRESS,
        metavar="PATH",
        help="Path to codex-pool.json (default: $CODEX_POOL_CONFIG or <workspace>/.orchestration/codex-pool.json).",
    )
    common.add_argument(
        "--workspace",
        default=argparse.SUPPRESS,
        metavar="DIR",
        help="Workspace root for default config and provider-state.json (default: .).",
    )
    common.add_argument(
        "--bin",
        dest="codex_bin",
        default=argparse.SUPPRESS,
        metavar="CODEX",
        help="Codex binary path or name (default: codex).",
    )
    common.add_argument(
        "--today",
        default=argparse.SUPPRESS,
        metavar="YYYY-MM-DD",
        help="Override local date for expiration checks (for tests).",
    )

    parser = argparse.ArgumentParser(
        prog="codex_pool.py",
        description="Manage a multi-seat CODEX_HOME pool (status, select, PID-locked run).",
        parents=[common],
    )
    sub = parser.add_subparsers(dest="command")

    p_status = sub.add_parser("status", parents=[common], help="Inspect all configured Codex homes.")
    p_status.add_argument("--json", dest="as_json", action="store_true", help="Output JSON.")

    p_select = sub.add_parser("select", parents=[common], help="Select the best eligible Codex home.")
    p_select.add_argument("--tier", choices=TIERS, default=None, help="Restrict selection to one tier.")
    p_select.add_argument("--json", dest="as_json", action="store_true", help="Output JSON.")

    p_run = sub.add_parser("run", parents=[common], help="Run codex under a PID-locked eligible home.")
    p_run.add_argument("--home", default=None, metavar="NAME", help="Pin execution to a specific home name.")

    return parser


def main(argv=None):
    _configure_stdio()
    raw_argv = list(sys.argv[1:] if argv is None else argv)

    if "--" in raw_argv:
        sep = raw_argv.index("--")
        head_argv = raw_argv[:sep]
        codex_args = raw_argv[sep + 1 :]
        has_sep = True
    else:
        head_argv = raw_argv
        codex_args = []
        has_sep = False

    parser = _build_parser()
    args = parser.parse_args(head_argv)

    if not args.command:
        parser.error("A subcommand is required: status, select, or run.")

    if args.command == "run":
        if not has_sep or not codex_args:
            parser.error("`run` requires `-- <codex args...>` with at least one argument.")
        if args.home is not None and not args.home.strip():
            parser.error("--home cannot be empty.")
    else:
        if has_sep:
            parser.error("`--` is only valid with the `run` subcommand.")

    codex_bin = getattr(args, "codex_bin", "codex")
    if not codex_bin or not codex_bin.strip():
        parser.error("--bin cannot be empty.")

    raw_today = getattr(args, "today", None)
    if raw_today is not None:
        if not _valid_iso_date(raw_today):
            parser.error(f"Invalid --today date (expected YYYY-MM-DD): {raw_today!r}")
        today = raw_today
    else:
        today = datetime.now().date().isoformat()

    workspace = Path(getattr(args, "workspace", ".")).resolve()
    raw_config = getattr(args, "config", None)
    config_path = (
        Path(raw_config)
        if raw_config is not None
        else (
            Path(os.environ["CODEX_POOL_CONFIG"])
            if os.environ.get("CODEX_POOL_CONFIG")
            else workspace / DEFAULT_CONFIG_REL
        )
    )

    try:
        cfg = load_config(config_path)
    except PoolError as err:
        print(f"codex_pool: {err}", file=sys.stderr)
        return 1

    homes = cfg["homes"]
    thresholds = cfg["thresholds"]

    if args.command == "run" and args.home is not None:
        homes = [h for h in homes if h["name"] == args.home]
        if not homes:
            return _no_eligible_seat([{"name": args.home, "reasons": ["not in config"]}], as_json=False)
    elif args.command == "select" and args.tier is not None:
        homes = [h for h in homes if h["tier"] == args.tier]

    statuses = [inspect_home(h, codex_bin, today, thresholds) for h in homes]

    if args.command == "status":
        if args.as_json:
            print(json.dumps(statuses, indent=2, ensure_ascii=True))
        else:
            for seat in statuses:
                print(format_status_line(seat))
        return 0

    eligible = sort_candidates([s for s in statuses if not s["reasons"]])

    if args.command == "select":
        if eligible:
            best = eligible[0]
            if args.as_json:
                print(json.dumps(best, indent=2, ensure_ascii=True))
            else:
                print(best["name"])
            return 0
        return _no_eligible_seat(statuses, as_json=args.as_json)

    # run
    if eligible:
        exit_code = run_with_candidates(eligible, thresholds, codex_bin, codex_args, workspace)
        if exit_code is not None:
            return exit_code
    return _no_eligible_seat(statuses, as_json=False)


if __name__ == "__main__":
    sys.exit(main())
