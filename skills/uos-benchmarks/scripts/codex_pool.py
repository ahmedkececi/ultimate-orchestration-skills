"""Multi-seat Codex CODEX_HOME pool manager: status, select, and PID-locked run."""

import argparse
from contextlib import nullcontext
import copy
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import shared_quota  # noqa: E402
from state_lock import file_mutex as _file_mutex  # noqa: E402
from pool_limits import read_limits  # noqa: E402
from read_quota import _auth_json_account_id, QuotaError, apply_reading, is_pid_alive  # noqa: E402
from resolve_lanes import (  # noqa: E402
    CODEX_SEAT_ID,
    DEFAULT_STALE_MINUTES,
    FIVE_HOUR_MOVE_PCT,
    PENDING_KEY,
    WEEKLY_MOVE_PCT,
    WINDOW_MARGINS,
    WORKSPACE_PROFILE,
    WORKSPACE_STATE,
    _expired_pending,
    _finished_units,
    _is_unconfigured_placeholder,
    _reconcile_reservations,
    _validate_unit_id,
    _quota_time,
    _validate_unit_size,
    _write_json_atomic,
    canonical_model_id,
    estimate_burn,
    format_iso_precise,
    format_iso_utc,
    lane_key,
    normalize_pool,
    normalize_state_key,
    parse_authorized_lanes,
    parse_calibration,
    parse_iso_utc,
    parse_pending,
    parse_provider_state,
    routing_quota,
    state_lock,
)


TIERS = ("business", "personal")
DEFAULT_CONFIG_REL = Path(".orchestration/codex-pool.json")
BUSY_FILENAME = ".orchestration-busy.json"
MUTEX_FILENAME = ".orchestration-busy.lock"
STATE_MUTEX_FILENAME = ".provider-state.lock"
EXIT_NO_SEAT = 5
ENDS_SOON = timedelta(hours=24)
PROBE_ARGS = ("exec", "--sandbox", "read-only", "--skip-git-repo-check", "--", "Reply with exactly OK.")
QUOTA_LIMITS = (
    ("five_hour", "5h", FIVE_HOUR_MOVE_PCT),
    ("weekly", "weekly", WEEKLY_MOVE_PCT),
)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NO_QUOTA_LOG_RE = re.compile(
    r"^(?:read_quota:\s*)?No (?:Codex sessions directory|\*\.jsonl session logs|Codex rate_limits record)\b",
    re.MULTILINE,
)

USAGE = """codex_pool.py [--config PATH] [--workspace DIR] status [--json] [--bin CODEX]
codex_pool.py [--config PATH] [--workspace DIR] select [--tier business|personal] [--json] [--bin CODEX]
codex_pool.py [--config PATH] [--workspace DIR] probe --home NAME [--bin CODEX]
codex_pool.py [--config PATH] [--workspace DIR] run [--home NAME] [--bin CODEX] [--unit ID] [--unit-size SIZE] -- <codex args...>"""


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
        and 0 <= value <= 100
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
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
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
            or not CODEX_SEAT_ID.fullmatch(name)
            or name.lower() in seen_names
            or not isinstance(raw_path, str)
            or not raw_path.strip()
            or not _valid_iso_date(expires)
            or tier not in TIERS
        ):
            raise PoolError(f"Invalid home configuration ({name!r}).")
        seen_names.add(name.lower())
        homes.append(
            {
                "name": name,
                "path": _expand_home_path(raw_path.strip()),
                "expires": expires,
                "tier": tier,
            }
        )
    return {"thresholds": norm_thresholds, "homes": homes}


def _read_busy_record(busy_path, *, clean=True):
    """Read busy JSON file; returns (exists, record_or_None). Unlinks corrupt files if clean."""
    try:
        return True, json.loads(busy_path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return False, None
    except ValueError:
        if clean:
            try:
                busy_path.unlink()
            except FileNotFoundError:
                pass
        return False, None


def _is_held(record, check_alive):
    """A seat stays busy while its launcher or the worker that outlived it is running."""
    if not isinstance(record, dict):
        return False
    pids = (record.get("pid"), record.get("worker_pid"))
    return any(type(pid) is int and pid > 0 and check_alive(pid) for pid in pids)


def _record_worker(home_dir, record, worker_pid):
    """Add the worker's PID to a held lock. Returns an error string, or None."""
    root = Path(home_dir)
    try:
        with _file_mutex(root / MUTEX_FILENAME):
            exists, current = _read_busy_record(root / BUSY_FILENAME)
            if exists and current == record:
                record["worker_pid"] = worker_pid
                _write_json_atomic(root / BUSY_FILENAME, record)
        return None
    except (OSError, ValueError) as err:
        return str(err)


def check_busy(home_dir, *, is_alive=None, clean=True):
    """Check whether home_dir has a live PID-verified .orchestration-busy.json lock.

    Cleans up stale/dead lock files safely under the directory mutex. With clean=False, it writes nothing.
    """
    check_alive = is_alive if is_alive is not None else is_pid_alive
    root = Path(home_dir)
    if not root.is_dir():
        return False, None
    busy_path = root / BUSY_FILENAME
    mutex_path = root / MUTEX_FILENAME
    try:
        if not clean:
            exists, record = _read_busy_record(busy_path, clean=False)
            return exists and _is_held(record, check_alive), None
        with _file_mutex(mutex_path):
            exists, record = _read_busy_record(busy_path)
            if not exists:
                return False, None
            if _is_held(record, check_alive):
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
                if _is_held(current, check_alive):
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


def _read_quota_cmd(override):
    if override:
        resolved = os.path.abspath(override)
        if not resolved.endswith(".py") and os.access(resolved, os.X_OK):
            return [resolved]
        return [sys.executable, "-I", "-B", resolved]
    sibling = os.path.join(_SCRIPT_DIR, "read_quota.py")
    return [sys.executable, "-I", "-B", sibling]


def read_home_quota(home, *, read_quota_override=None):
    """Read quota for one CODEX_HOME via read_quota.py --codex-home."""
    override = read_quota_override or os.environ.get("CODEX_POOL_READ_QUOTA")
    cmd = [*_read_quota_cmd(override), "--codex-home", home["path"], "--format", "json"]
    empty = {
        "five_hour_pct": None,
        "weekly_pct": None,
        "five_hour_resets_at": None,
        "weekly_resets_at": None,
        "quota_stale": False,
        "quota_error": None,
    }
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
    except (OSError, subprocess.TimeoutExpired) as err:
        return {**empty, "quota_error": str(err)}

    if proc.returncode != 0:
        err_text = (proc.stderr or "").strip() or f"read_quota exit {proc.returncode}"
        try:
            error_kind = json.loads(proc.stdout).get("error_kind")
        except (ValueError, AttributeError):
            error_kind = None
        if proc.returncode == 1 and (
            error_kind == "quota_unavailable" or (override and _NO_QUOTA_LOG_RE.search(err_text))
        ):
            return empty
        return {**empty, "quota_error": err_text}

    try:
        data = json.loads(proc.stdout)
        five = data.get("five_hour_pct")
        weekly = data.get("weekly_pct")
        if (five is not None and not _valid_pct(five)) or (weekly is not None and not _valid_pct(weekly)):
            raise ValueError("invalid percentage")
        stale = data.get("stale") is True or data.get("source_stale") is True
        if data.get("source_time") is not None:
            source_time = parse_iso_utc(data["source_time"], "source_time")
            age = datetime.now(timezone.utc) - source_time
            # The bundled session reader already clears counters after a reset.
            stale = stale or age < timedelta(0)
            if data.get("origin") != "session_log":
                stale = stale or age > timedelta(minutes=DEFAULT_STALE_MINUTES)
        observed_at = data.get("observed_at") or datetime.now(timezone.utc).isoformat()
        return {
            # The reading as read_quota.py --write would store it for this seat.
            "reading": {
                "source": "codex",
                "origin": data.get("origin"),
                "account": data.get("account"),
                "account_inferred": data.get("account_inferred") is True,
                "five_hour_pct": five,
                "weekly_pct": weekly,
                "five_hour_resets_at": data.get("five_hour_resets_at"),
                "weekly_resets_at": data.get("weekly_resets_at"),
                "resets_at": data.get("resets_at"),
                "observed_at": observed_at,
                "source_time": data.get("source_time") or observed_at,
                "stale": stale,
            },
            "five_hour_pct": float(five) if five is not None else None,
            "weekly_pct": float(weekly) if weekly is not None else None,
            "five_hour_resets_at": data.get("five_hour_resets_at"),
            "weekly_resets_at": data.get("weekly_resets_at"),
            "quota_stale": stale,
            "quota_error": None,
        }
    except (ValueError, TypeError, AttributeError):
        return {**empty, "quota_error": "invalid JSON output from read_quota.py"}


def quota_reasons(thresholds, quota, *, allow_unknown=False):
    reasons = []
    if quota.get("quota_error"):
        reasons.append(f"quota unreadable ({quota['quota_error']})")
    stale = quota.get("quota_stale", False)
    if stale and not allow_unknown:
        reasons.append("quota stale")
    for window, label, move_pct in QUOTA_LIMITS:
        if window not in quota.get("supported_windows", ("five_hour", "weekly")):
            continue
        percentage = quota.get(f"{window}_pct")
        threshold = min(thresholds[window], move_pct)
        if percentage is None:
            if not allow_unknown:
                reasons.append(f"{label} quota unknown")
        elif percentage >= threshold:
            reasons.append(f"{label} at/above threshold ({percentage:g}% >= {threshold:g}%)")
    return reasons


def _load_raw_state(workspace):
    """Return provider-state.json as a dict, or None when the workspace has none."""
    try:
        raw = json.loads((Path(workspace) / WORKSPACE_STATE).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None
    if not isinstance(raw, dict):
        raise ValueError("expected a JSON object")
    return raw


def _state_with_reading(raw, home_key, reading, *, strict):
    """Apply a seat's reading in memory with the state writer's own rules.

    A newer measurement already on disk survives, exactly as in read_quota.py --write.
    """
    state = copy.deepcopy(raw)
    if reading is not None:
        reading = {**reading, "provider": home_key}
        try:
            apply_reading(state, reading)
        except QuotaError:
            if strict:
                raise
            state = copy.deepcopy(raw)
            if not _is_stored_account(raw, home_key, reading["account"]):
                # The stored numbers belong to another account. Keep an outage, drop the rest.
                key = next(name for name in state if normalize_state_key(name) == home_key)
                state[key] = {
                    field: state[key][field] for field in ("status", "down_until", "limit") if field in state[key]
                }
                apply_reading(state, reading)
    if not any(normalize_state_key(name) == home_key for name in state):
        state[home_key] = {"status": "up"}
    return state


def _state_quota(state):
    return {
        "five_hour_pct": state["five_hour_usable_pct"],
        "weekly_pct": state["weekly_usable_pct"],
        "quota_stale": state["stale"],
        "supported_windows": state["supported_windows"],
    }


def _state_reasons(thresholds, state, *, probe=False):
    """Apply the resolver's verdict on one constraint, then the pool's configured thresholds."""
    if state["status"] == "down" and not (probe and state["probe_due"]):
        return list(state["reasons"])
    return quota_reasons(thresholds, _state_quota(state), allow_unknown=probe)


def _is_stored_account(raw, home_key, account):
    for key, entry in raw.items():
        if normalize_state_key(key) == home_key:
            if not isinstance(entry, dict):
                raise ValueError(f"invalid state for {home_key}")
            if entry.get("account") and entry["account"] != account:
                return False
    return True


def evaluate_seat(workspace, thresholds, home, quota, codex_args=(), *,
                  launch=False, probe=False, unit=None, unit_size=None, now=None, additional=False, sharing=None):
    """Judge a seat from the state the resolver would see after recording its current reading.

    Returns (reasons, matched unit ID, effective home quota). Account, shared pool and model limits,
    outages, freshness and reservations all come from the resolver's own functions, so the launcher
    cannot start work that the gate rejects. The project state is unchanged.
    """
    eval_now = now if now is not None else datetime.now(timezone.utc)
    home_key = _account_key(home)
    reading = quota.get("reading")
    if quota.get("quota_error"):
        return [f"quota unreadable ({quota['quota_error']})"], None, quota
    if not probe:
        try:
            if read_limits(workspace, eval_now).get("codex") == "close":
                return ["the operator closed the ChatGPT pool for delegated work"], None, quota
        except ValueError as err:
            return [str(err)], None, quota
    try:
        stored = _load_raw_state(workspace)
        raw = stored if stored is not None else {}
        if launch and not probe and not _is_stored_account(raw, home_key, (reading or {}).get("account")):
            return [f"{home_key} account changed or unverified. Refresh quota and repeat the gate."], None, quota
        if reading is None and not probe and not _is_stored_account(raw, home_key, None):
            return [f"{home_key} has no reading that confirms its account"], None, quota
        raw = _state_with_reading(raw, home_key, reading, strict=not probe)
        check = shared_quota.transaction(workspace) if sharing is None and not probe else nullcontext(sharing)
        with check as enabled:
            if enabled:
                # Reconcile local reservations after matching the launching unit.
                _, states, _, _, other = routing_quota(
                    {**raw, PENDING_KEY: {}}, eval_now, DEFAULT_STALE_MINUTES, None, shared_workspace=workspace,
                )
            else:
                states, _ = parse_provider_state(raw, eval_now, DEFAULT_STALE_MINUTES)
                other = None
    except QuotaError as err:
        return [str(err)], None, quota  # read_quota.py --write would refuse this reading too.
    except (OSError, ValueError, OverflowError, RecursionError) as err:
        return [f"quota state unreadable ({err})"], None, quota

    account, shared = states[home_key], states.get("codex")
    effective = {
        **quota,
        "five_hour_pct": account["five_hour_usable_pct"],
        "weekly_pct": account["weekly_usable_pct"],
        "quota_stale": account["stale"],
        **{f"{window}_resets_at": account["observations"].get(window, {}).get("resets_at", quota[f"{window}_resets_at"])
           for window, _, _ in QUOTA_LIMITS},
    }
    reasons = _state_reasons(thresholds, account, probe=probe)
    recovering = account["probe_due"] or (shared is not None and shared["probe_due"])
    if (probe and not reasons and not recovering and not account["stale"]
            and None not in (account["five_hour_usable_pct"], account["weekly_usable_pct"])):
        reasons.append("quota already measured")
    if shared is not None and home_key != "codex":
        reasons.extend(f"shared codex quota: {reason}" for reason in _state_reasons(thresholds, shared, probe=probe))
    if reasons or probe:
        return reasons, None, effective
    if not launch:
        # Other units' reservations count for the choice of a seat as they do for its launch.
        reasons, _ = projected_quota_reasons(
            workspace, thresholds, home_key, raw, states, (), state_exists=stored is not None, now=eval_now,
            other=other, effective=effective)
        return reasons, None, effective
    reasons, own_unit_id = projected_quota_reasons(
        workspace, thresholds, home_key, raw, states, codex_args,
        unit=unit, unit_size=unit_size, state_exists=stored is not None, now=eval_now, additional=additional, other=other,
    )
    return reasons, own_unit_id, effective


def _resolve_codex_bin(codex_bin):
    if os.name == "nt":
        return shutil.which(codex_bin) or codex_bin
    return codex_bin


NOT_LOGGED_IN = "not logged in"


def check_login_status(home, codex_bin):
    """Run `codex login status` with CODEX_HOME set to home['path']."""
    env = {**os.environ, "CODEX_HOME": home["path"]}
    resolved_bin = _resolve_codex_bin(codex_bin)
    try:
        proc = subprocess.run(
            [resolved_bin, "login", "status"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as err:
        return False, f"login check failed ({err})"
    combined = f"{proc.stdout}\n{proc.stderr}"
    logged_in = proc.returncode == 0 and not re.search(r"\bnot logged in\b", combined, re.IGNORECASE)
    if not logged_in:
        return False, NOT_LOGGED_IN
    return True, None


def is_signed_out(home):
    """Return True if the seat's folder shows that no one is signed in, without writing to it.

    `codex login status` creates files there. A login in the system keyring cannot be seen this way and
    counts as signed in.
    """
    root = Path(home["path"])
    try:
        stored = json.loads((root / "auth.json").read_text(encoding="utf-8-sig"))
        if isinstance(stored, dict) and any(stored.get(key) for key in ("tokens", "OPENAI_API_KEY", "account_id")):
            return False
    except (OSError, ValueError, RecursionError):
        pass
    try:
        config = (root / "config.toml").read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return True
    return not re.search(r"""(?m)^\s*cli_auth_credentials_store\s*=\s*["'](?:keyring|auto)["']""", config)


def _account_key(home):
    return f"codex-{home['name'].lower()}"


def _parse_codex_model_effort(codex_args):
    """Read model and reasoning effort overrides before Codex's prompt separator."""
    model = config_model = effort = None
    args = iter(codex_args)
    for arg in args:
        if arg == "--":
            break
        if arg[:2] in ("-m", "-c") and len(arg) > 2:
            # A short option can carry its value directly: -mMODEL, -ckey=value.
            flag, sep, value = arg[:2], True, arg[2:].removeprefix("=")
        else:
            flag, sep, value = arg.partition("=")
        if flag in ("-m", "--model"):
            model = (value if sep else next(args, "")).strip().strip("'\"") or None
        elif flag in ("-c", "--config"):
            config = value if sep else next(args, "")
            key, assignment, value = config.partition("=")
            if assignment and key.strip() == "model_reasoning_effort":
                effort = value.strip().strip("'\"").strip().lower() or None
            elif assignment and key.strip() == "model":
                config_model = value.strip().strip("'\"").strip() or None
    return model or config_model, effort


def _authorization_reasons(workspace, unit_id, snapshot):
    """A reserved lane must still be authorized when its worker starts.

    Units are reserved only under a profile with declared lanes, so a missing declaration is a lost one.
    """
    try:
        lanes = parse_authorized_lanes((Path(workspace) / WORKSPACE_PROFILE).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as err:
        return [f"project profile unreadable ({err})"]
    if lanes is None:
        return ["project profile declares no authorized lanes"]
    request = snapshot.get("request", {})
    lane = lanes.get(lane_key(snapshot["model"], snapshot["effort"], normalize_pool(snapshot.get("route_pool") or "codex")))
    if lane is None or request.get("role", lane["roles"][0]) not in lane["roles"]:
        return [f"unit '{unit_id}' uses a lane that the project profile no longer authorizes"]
    if request.get("restricted_data") and not lane["restricted_data"]:
        return [f"unit '{unit_id}' needs a lane authorized for restricted data"]
    return []


def projected_quota_reasons(workspace, thresholds, home_key, raw, states, codex_args, *,
                            unit=None, unit_size=None, state_exists=True, now, additional=False, other=None, effective=None):
    """Check the next unit's burn against current quota and other active reservations.

    additional means a unit without a reservation, so no existing reservation is taken for it.
    """
    if unit is not None and not state_exists:
        return [f"pending unit '{unit}' not found (no provider-state.json)"], None
    try:
        all_pending = parse_pending(raw)
        pending = {uid: snapshot for uid, snapshot in all_pending.items() if not _expired_pending(snapshot, now)}
        calibration = parse_calibration(raw)
    except (ValueError, OverflowError, RecursionError) as err:
        return [f"projected quota state unreadable ({err})"], None

    arg_model, arg_effort = _parse_codex_model_effort(codex_args)
    arg_model_id = canonical_model_id(arg_model).lower() if arg_model is not None else None

    def matches_args(snapshot):
        return (
            canonical_model_id(snapshot["model"]).lower() == arg_model_id and snapshot["effort"] == arg_effort
        )

    own_unit_id = None
    if unit is not None:
        own_snap = pending.get(unit)
        if own_snap is None:
            if unit in _finished_units(raw):
                return [f"pending unit '{unit}' is already finished"], None
            return [f"pending unit '{unit}' not found or expired"], None
        else:
            if home_key != normalize_state_key(own_snap["pool"]) and home_key not in {
                normalize_state_key(scope) for scope in own_snap.get("reservations", {})
            }:
                return [f"pending unit '{unit}' belongs to a different seat ({own_snap['pool']})"], None
            if own_snap.get("finished_at") is not None:
                return [f"pending unit '{unit}' is already finished"], None
            if own_snap.get("started_at") is not None:
                return [f"pending unit '{unit}' was already started; finish or cancel it and gate a new unit ID"], None
            if arg_model is None or arg_effort is None:
                return [f"pending unit '{unit}' requires Codex model (-m) and reasoning effort "
                        "(-c model_reasoning_effort=...)"], None
            if not matches_args(own_snap):
                return [f"unit {unit!r} model or effort does not match Codex arguments"], None
            if unit_size is not None and unit_size != own_snap["unit_size"]:
                return [
                    f"unit '{unit}' is reserved as size '{own_snap['unit_size']}', not '{unit_size}'; "
                    "cancel it and gate the new size with a new unit ID"
                ], None
            own_unit_id = unit
    else:
        matching = (
            uid for uid, snapshot in pending.items()
            if snapshot.get("finished_at") is None and snapshot.get("started_at") is None
            and arg_model is not None and arg_effort is not None
            and (snapshot["pool"] == home_key or home_key in snapshot.get("reservations", {}))
            and matches_args(snapshot)
            and (unit_size is None or snapshot["unit_size"] == unit_size)
        )

        def created_order(uid):
            created = pending[uid].get("created_at")
            return (parse_iso_utc(created) if created is not None else datetime.min.replace(tzinfo=timezone.utc), uid)

        own_unit_id = None if additional else max(matching, key=created_order, default=None)

    model = arg_model
    cost_args = None
    if own_unit_id is not None:
        own = pending[own_unit_id]
        reasons = _authorization_reasons(workspace, own_unit_id, own)
        if reasons:
            return reasons, None
        model = own["model"]
        cost_args = (own["effort"], own["unit_size"], own.get("request", {}).get("safety_margin"))
    elif unit_size is not None:
        if arg_model is None or arg_effort is None:
            return ["--unit-size requires Codex model (-m) and reasoning effort (-c model_reasoning_effort=...)"], None
        cost_args = (arg_effort, unit_size, None)

    constraints = [(home_key, "")]
    if home_key != "codex" and "codex" in states:
        constraints.append(("codex", "shared codex "))
    model_key = normalize_state_key(model) if model is not None else None
    if (model_key in states and model_key not in ("codex", home_key)
            and not _is_unconfigured_placeholder(states[model_key])):
        model_reasons = _state_reasons(thresholds, states[model_key])
        if model_reasons:
            return [f"model '{model}' quota: {reason}" for reason in model_reasons], None
        constraints.append((model_key, f"model '{model}' "))

    try:
        # Credit usage seen since the last gate to the other units. The launching unit has not
        # started, so it is charged its full estimate once.
        _, outstanding = _reconcile_reservations(all_pending, states, now, cancelled_unit=own_unit_id)
        if other:
            for scope, windows in other.items():
                for window, amount in windows.items():
                    totals = outstanding[scope]
                    totals[window] = totals.get(window, 0) + amount
        costs = {}
        if cost_args is not None:
            effort, size, safety_margin = cost_args
            costs = {
                scope: estimate_burn("codex" if scope == "codex" else home_key, model, effort, size,
                                     calibration=calibration, safety_margin=safety_margin, now=now)
                for scope, _ in constraints
            }
    except (ValueError, OverflowError) as err:
        return [f"projected quota state unreadable ({err})"], None

    reasons = []
    for window, label, move_pct in QUOTA_LIMITS:
        threshold = min(thresholds[window], move_pct)
        for scope, prefix in constraints:
            percentage = states[scope][f"{window}_usable_pct"]
            if percentage is None:
                continue
            estimate = costs.get(scope)
            cost = estimate[f"{window}_pct"] * estimate[WINDOW_MARGINS[window]] if estimate else 0.0
            projected = round(percentage + outstanding.get(scope, {}).get(window, 0.0) + cost, 2)
            if projected >= threshold:
                reasons.append(f"{prefix}projected {label} at/above threshold ({projected:g}% >= {threshold:g}%)")
    if not reasons and effective is not None:
        effective.update({
            f"{window}_reserved_pct": round(outstanding.get(home_key, {}).get(window, 0.0), 2)
            for window, _, _ in QUOTA_LIMITS
        })
    return reasons, own_unit_id


def _change_unit(workspace, unit_id, change):
    """Apply change(snapshot) to a pending unit. The caller holds the state lock."""
    raw = _load_raw_state(workspace) or {}
    pending = raw.get("_pending")
    if not isinstance(pending, dict):
        pending = {}
    stored_id = next((uid for uid in reversed(pending) if uid.strip() == unit_id), None)
    snapshot = pending.get(stored_id)
    if not isinstance(snapshot, dict):
        raise PoolError(f"pending unit '{unit_id}' not found")
    change(snapshot)
    if snapshot.get("finished_at"):
        shared_quota.update(workspace, unit_id, "finished", snapshot["finished_at"])
    elif snapshot.get("started_at"):
        shared_quota.update(workspace, unit_id, "started", snapshot["started_at"])
    _write_json_atomic(Path(workspace) / WORKSPACE_STATE, raw)


def _update_unit(workspace, unit_id, change):
    with state_lock(Path(workspace) / WORKSPACE_STATE):
        _change_unit(workspace, unit_id, change)


def _mark_unit_started(workspace, unit_id):
    """Claim a reservation before its worker starts, so no later run can start it again.

    The caller holds the state lock from the quota check on, so the claim rests on the state it checked.
    """
    def change(snapshot):
        if snapshot.get("started_at") is not None or snapshot.get("finished_at") is not None:
            raise PoolError(f"pending unit '{unit_id}' was already started")
        snapshot["started_at"] = format_iso_precise(datetime.now(timezone.utc))
    _change_unit(workspace, unit_id, change)


def _mark_unit_finished(workspace, unit_id):
    """Record completion for the next quota observation."""
    finished_at = format_iso_precise(datetime.now(timezone.utc))
    try:
        _update_unit(workspace, unit_id, lambda snapshot: snapshot.setdefault("finished_at", finished_at))
    except (PoolError, OSError, ValueError, RecursionError) as err:
        print(f"codex_pool: warning: could not record completion of unit '{unit_id}' ({err}). "
              f"Run resolve_lanes.py --finish-unit {unit_id} --finished-at {finished_at}.", file=sys.stderr)


def _confirm_recovery(workspace, home_key, account):
    """Mark the seat and the shared pool up after a successful probe, if their cooldown has expired.

    An outage recorded for another account stays: this probe says nothing about it.
    """
    path = Path(workspace) / WORKSPACE_STATE
    with state_lock(path):
        raw = _load_raw_state(workspace)
        if raw is None:
            return
        states, _ = parse_provider_state(raw, datetime.now(timezone.utc), DEFAULT_STALE_MINUTES)
        recovered = {
            key for key in (home_key, "codex")
            if key in states and states[key]["probe_due"] and _is_stored_account(raw, key, account)
        }
        for key, entry in raw.items():
            if normalize_state_key(key) in recovered:
                entry.update(status="up", down_until=None, limit=None)
        if recovered:
            _write_json_atomic(path, raw)


def inspect_home(home, codex_bin, today, thresholds, workspace, *, read_quota_override=None, is_alive=None, probe=False):
    logged_in, login_reason = check_login_status(home, codex_bin)
    busy, lock_err = check_busy(home["path"], is_alive=is_alive)
    expired = home["expires"] is not None and home["expires"] < today
    quota_blocks, _, quota = evaluate_seat(
        workspace, thresholds, home, read_home_quota(home, read_quota_override=read_quota_override), probe=probe,
    )
    # Only the local seat alias belongs in status/select output.
    quota = {key: value for key, value in quota.items() if key != "reading"}

    reasons = []
    if login_reason:
        reasons.append(login_reason)
    if expired:
        reasons.append("expired")
    if busy:
        reasons.append("busy")
    elif lock_err:
        reasons.append(f"lock check failed ({lock_err})")
    reasons.extend(quota_blocks)

    return {
        **home,
        "account": _account_key(home),
        "logged_in": logged_in,
        "busy": busy,
        "expired": expired,
        **quota,
        "reasons": reasons,
    }


def ends_soon(resets_at, now):
    """True if a weekly quota starts again within a day. What is left of it is lost then."""
    reset = _quota_time(resets_at)
    return reset is not None and now < reset <= now + ENDS_SOON


def sort_candidates(seats, now=None):
    """Prioritize business over personal, then a weekly quota that ends within a day, then the lowest
    max(5h, weekly) including reservations, then name."""
    now = now or datetime.now(timezone.utc)

    def key(seat):
        tier_rank = 0 if seat["tier"] == "business" else 1
        five, weekly = seat["five_hour_pct"], seat["weekly_pct"]
        usage = math.inf
        if five is not None and weekly is not None:
            usage = max(five + seat.get("five_hour_reserved_pct", 0.0), weekly + seat.get("weekly_reserved_pct", 0.0))
        return (tier_rank, not ends_soon(seat.get("weekly_resets_at"), now), usage, seat["name"].lower(), seat["name"])

    return sorted(seats, key=key)


def _format_quota_pct(pct):
    return "unknown" if pct is None else f"{pct:g}%"


def format_status_line(seat):
    def fmt_win(pct, resets):
        r = resets or "reset unknown"
        return f"{_format_quota_pct(pct)} ({r})"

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
    override = read_quota_override or os.environ.get("CODEX_POOL_READ_QUOTA")
    orch_dir = Path(workspace) / ".orchestration"
    if not orch_dir.is_dir():
        raise PoolError(f"{orch_dir} does not exist")
    writer = override
    if override:
        quota = read_home_quota(home, read_quota_override=override)
        if quota.get("quota_error"):
            raise PoolError(quota["quota_error"])

        five, weekly = quota["five_hour_pct"], quota["weekly_pct"]
        if five is None or weekly is None:
            # Older overrides may only accept numeric manual percentages.
            writer = None
        flags = [
            "--source", "manual", "--provider", _account_key(home),
            "--five-hour", "unknown" if five is None else str(five),
            "--weekly", "unknown" if weekly is None else str(weekly),
        ]
        for flag, value in (("--five-hour-resets", quota["five_hour_resets_at"]),
                            ("--weekly-resets", quota["weekly_resets_at"])):
            if value is not None:
                flags.extend([flag, str(value)])
    else:
        flags = ["--source", "codex", "--codex-home", home["path"], "--codex-pool", _account_key(home)]

    # Legacy external writers may lack the bundled reader’s JSON transaction lock.
    mutex_path = orch_dir / STATE_MUTEX_FILENAME
    args = [*_read_quota_cmd(writer), "--write", "--workspace", str(workspace), *flags]
    with _file_mutex(mutex_path) if override else nullcontext():
        proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
    if proc.returncode != 0:
        raise PoolError((proc.stderr or "").strip() or f"read_quota exit {proc.returncode}")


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
    probe=False,
    unit=None,
    unit_size=None,
):
    """Acquire per-home lock, execute codex, record post-run quota, and always release lock."""
    if probe:
        codex_args = PROBE_ARGS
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
            quota = read_home_quota(seat, read_quota_override=read_quota_override)
            state_path = Path(workspace) / WORKSPACE_STATE
            own_unit_id, fresh_quota = None, quota
            measured = (quota.get("reading") or {}).get("account")
            try:
                project_lock = state_lock(state_path) if state_path.is_file() else nullcontext()
                with project_lock, shared_quota.transaction(workspace) if not probe else nullcontext() as sharing:
                    new_reasons, own_unit_id, fresh_quota = evaluate_seat(
                        workspace, thresholds, seat, quota,
                        codex_args, launch=True, probe=probe, unit=unit, unit_size=unit_size, sharing=sharing,
                    )
                    # Read the login last: it can change while this process waits for the lock.
                    login = _auth_json_account_id(seat["path"])
                    if not probe and login and measured and login != measured:
                        new_reasons = ["the Codex login changed after the quota read"]
                    if not new_reasons and not login:
                        # No account name can mean another credential store or a sign-out since the first check.
                        logged_in, login_reason = check_login_status(seat, codex_bin)
                        new_reasons = [] if logged_in else [login_reason]
                    if not new_reasons and own_unit_id is not None:
                        _mark_unit_started(workspace, own_unit_id)
            except (PoolError, OSError, ValueError, RecursionError) as err:
                new_reasons = [f"could not claim unit '{own_unit_id}' ({err})" if own_unit_id is not None
                               else f"quota state unreadable ({err})"]
            if new_reasons:
                seat["reasons"].extend(new_reasons)
                continue

            five_show = _format_quota_pct(fresh_quota["five_hour_pct"])
            wk_show = _format_quota_pct(fresh_quota["weekly_pct"])
            print(
                f"codex_pool: {seat['name']} (5h {five_show}, weekly {wk_show})",
                file=sys.stderr,
                flush=True,
            )

            env = {**os.environ, "CODEX_HOME": seat["path"]}
            child = None
            prev_handlers = {}
            early_signals = []  # Received while the worker starts. It gets them right after.

            def _forward_signal(signum, _frame):
                if child is None:
                    early_signals.append(signum)
                elif child.poll() is None:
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
                with TemporaryDirectory() if probe else nullcontext(None) as cwd:
                    resolved_bin = _resolve_codex_bin(codex_bin)
                    if probe and os.path.dirname(resolved_bin):
                        resolved_bin = os.path.abspath(resolved_bin)
                    try:
                        child = subprocess.Popen(
                            [resolved_bin, *codex_args], env=env, cwd=cwd,
                            stdin=subprocess.DEVNULL if probe else None,
                        )
                    except OSError as err:
                        print(f"codex_pool: {codex_bin}: {err}", file=sys.stderr)
                        if own_unit_id is not None:
                            try:
                                _update_unit(workspace, own_unit_id, lambda snapshot: snapshot.pop("started_at", None))
                            except (PoolError, OSError, ValueError, RecursionError) as state_err:
                                print(f"codex_pool: warning: unit '{own_unit_id}' stays marked as started "
                                      f"({state_err}).", file=sys.stderr)
                        return 127 if isinstance(err, FileNotFoundError) else 126
                    for signum in early_signals:
                        _forward_signal(signum, None)
                    worker_err = _record_worker(seat["path"], record, child.pid)
                    if worker_err:
                        print(f"codex_pool: warning: could not record the worker PID ({worker_err}).", file=sys.stderr)

                    while True:
                        try:
                            rc = child.wait(timeout=60)  # Without a limit a signal can wait until the worker ends.
                            break
                        except subprocess.TimeoutExpired:
                            pass
                        except KeyboardInterrupt:
                            _forward_signal(signal.SIGINT, None)
                    if own_unit_id is not None:
                        _mark_unit_finished(workspace, own_unit_id)
                    exit_code = (128 + abs(rc)) if rc < 0 else rc
            finally:
                for sig, handler in prev_handlers.items():
                    try:
                        signal.signal(sig, handler)
                    except (ValueError, OSError):
                        pass

            try:
                record_post_run_quota(seat, workspace, read_quota_override=read_quota_override)
                if probe and exit_code == 0:
                    # Only after the writer has settled which account this seat belongs to.
                    reading = read_home_quota(seat, read_quota_override=read_quota_override).get("reading") or {}
                    if _auth_json_account_id(seat["path"]) != login:
                        raise PoolError("the Codex login changed during the probe")
                    _confirm_recovery(workspace, _account_key(seat), reading.get("account"))
            except (PoolError, OSError, subprocess.TimeoutExpired) as err:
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


def resolve_config_path(workspace):
    """Return the seat list that applies without --config."""
    return Path(os.environ.get("CODEX_POOL_CONFIG") or Path(workspace) / DEFAULT_CONFIG_REL)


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
    p_select.add_argument("--json", dest="as_json", action="store_true", help="Output JSON with the resolver account key.")

    p_probe = sub.add_parser("probe", parents=[common], help="Measure unknown quota with one fixed read-only request.")
    p_probe.add_argument("--home", required=True, metavar="NAME", help="Configured home to measure.")

    p_run = sub.add_parser("run", parents=[common], help="Run codex under a PID-locked eligible home.")
    p_run.add_argument("--home", default=None, metavar="NAME", help="Pin execution to a specific home name.")
    p_run.add_argument("--unit", default=None, metavar="ID", help="Use a specific pending unit.")
    p_run.add_argument("--unit-size", default=None, metavar="SIZE", help="Estimate burn for xs, s, m, l, or xl.")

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
        parser.error("A subcommand is required: status, select, probe, or run.")

    if args.command == "run":
        if not has_sep or not codex_args:
            parser.error("`run` requires `-- <codex args...>` with at least one argument.")
        try:
            if args.unit is not None:
                args.unit = _validate_unit_id(args.unit)
            if args.unit_size is not None:
                args.unit_size = _validate_unit_size(args.unit_size)
        except ValueError as err:
            parser.error(str(err))
    elif has_sep:
        parser.error("`--` is only valid with the `run` subcommand.")
    home_name = getattr(args, "home", None)
    if home_name is not None and not home_name.strip():
        parser.error("--home cannot be empty.")
    probe = args.command == "probe"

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
    config_path = Path(raw_config) if raw_config is not None else resolve_config_path(workspace)

    try:
        cfg = load_config(config_path)
    except PoolError as err:
        print(f"codex_pool: {err}", file=sys.stderr)
        return 1

    homes = cfg["homes"]
    thresholds = cfg["thresholds"]

    if home_name is not None:
        homes = [h for h in homes if h["name"] == home_name]
        if not homes:
            return _no_eligible_seat([{"name": home_name, "reasons": ["not in config"]}])
    elif args.command == "select" and args.tier is not None:
        homes = [h for h in homes if h["tier"] == args.tier]

    statuses = [inspect_home(h, codex_bin, today, thresholds, workspace, probe=probe) for h in homes]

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

    # run or probe
    if eligible:
        exit_code = run_with_candidates(
            eligible, thresholds, codex_bin, codex_args, workspace,
            probe=probe, unit=getattr(args, "unit", None), unit_size=getattr(args, "unit_size", None),
        )
        if exit_code is not None:
            return exit_code
    return _no_eligible_seat(statuses, as_json=False)


if __name__ == "__main__":
    sys.exit(main())
