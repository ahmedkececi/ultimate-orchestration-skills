"""Multi-seat Codex CODEX_HOME pool manager: status, select, and PID-locked run."""

import argparse
from contextlib import nullcontext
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

from state_lock import file_mutex as _file_mutex  # noqa: E402
from read_quota import is_pid_alive  # noqa: E402
from resolve_lanes import (  # noqa: E402
    CODEX_SEAT_ID,
    DEFAULT_STALE_MINUTES,
    FIVE_HOUR_MOVE_PCT,
    WEEKLY_MOVE_PCT,
    WORKSPACE_STATE,
    _expired_pending,
    _finished_units,
    _is_unconfigured_placeholder,
    _validate_unit_id,
    _validate_unit_size,
    _write_json_atomic,
    canonical_model_id,
    estimate_burn,
    format_iso_utc,
    normalize_state_key,
    parse_calibration,
    parse_iso_utc,
    parse_pending,
    parse_provider_state,
    state_lock,
)


TIERS = ("business", "personal")
DEFAULT_CONFIG_REL = Path(".orchestration/codex-pool.json")
BUSY_FILENAME = ".orchestration-busy.json"
MUTEX_FILENAME = ".orchestration-busy.lock"
STATE_MUTEX_FILENAME = ".provider-state.lock"
EXIT_NO_SEAT = 5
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


def _read_busy_record(busy_path):
    """Read busy JSON file; returns (exists, record_or_None). Unlinks corrupt files."""
    try:
        return True, json.loads(busy_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False, None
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
        return {
            "provider_account": data.get("account"),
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


def home_quota_reasons(thresholds, quota, *, probe):
    reasons = quota_reasons(thresholds, quota, allow_unknown=probe)
    has_measurement = not quota["quota_stale"] and None not in (quota["five_hour_pct"], quota["weekly_pct"])
    if probe and not reasons and has_measurement:
        reasons.append("quota already measured")
    return reasons


def shared_quota_reasons(workspace, thresholds, *, probe=False, home_key=None, home_account=None):
    """Evaluate a configured shared Codex quota separately from home quota."""
    path = Path(workspace) / WORKSPACE_STATE
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("expected a JSON object")
        if home_key is not None and not probe:
            for key, entry in raw.items():
                if normalize_state_key(key) != home_key:
                    continue
                if not isinstance(entry, dict):
                    raise ValueError(f"invalid state for {home_key}")
                if entry.get("account") and entry["account"] != home_account:
                    return [f"{home_key} account changed or unverified. Refresh quota and repeat the gate."]
        entries = {key: entry for key, entry in raw.items() if normalize_state_key(key) == "codex"}
        if not entries:
            return []
        states, _ = parse_provider_state(entries, datetime.now(timezone.utc), DEFAULT_STALE_MINUTES)
    except FileNotFoundError:
        return []
    except (OSError, ValueError, RecursionError) as err:
        return [f"shared codex quota unreadable ({err})"]

    state = states["codex"]
    if state["status"] == "down":
        return [f"shared codex quota: {reason}" for reason in state["reasons"]]
    reasons = quota_reasons(thresholds, {
        "five_hour_pct": state["five_hour_usable_pct"],
        "weekly_pct": state["weekly_usable_pct"],
        "quota_stale": state["stale"],
        "supported_windows": state["supported_windows"],
    }, allow_unknown=probe)
    return [f"shared codex quota: {reason}" for reason in reasons]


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
        return False, "not logged in"
    return True, None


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


def _model_quota_state(raw, model, home_key, now):
    """Return a model's own quota entry, which can be tighter than its account and pool."""
    key = normalize_state_key(model)
    if key in ("codex", home_key):
        return None
    entries = {name: entry for name, entry in raw.items() if normalize_state_key(name) == key}
    if not entries:
        return None
    state = parse_provider_state(entries, now, DEFAULT_STALE_MINUTES)[0][key]
    return None if _is_unconfigured_placeholder(state) else state


def _model_quota_reasons(thresholds, state, model):
    if state is None:
        return []
    reasons = state["reasons"] if state["status"] == "down" else quota_reasons(thresholds, {
        "five_hour_pct": state["five_hour_usable_pct"],
        "weekly_pct": state["weekly_usable_pct"],
        "quota_stale": state["stale"],
        "supported_windows": state["supported_windows"],
    })
    return [f"model '{model}' quota: {reason}" for reason in reasons]


def projected_quota_reasons(workspace, thresholds, seat, fresh_quota, codex_args, *,
                            unit=None, unit_size=None, now=None):
    """Check the next unit's burn against fresh quota and other active reservations."""
    path = Path(workspace) / WORKSPACE_STATE
    eval_now = now if now is not None else datetime.now(timezone.utc)
    home_key = _account_key(seat)
    try:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            if unit is not None:
                return [f"pending unit '{unit}' not found (no provider-state.json)"], None
            if unit_size is None:
                return [], None
            raw = {}
        if not isinstance(raw, dict):
            raise ValueError("expected a JSON object")
        pending = {
            uid: snapshot for uid, snapshot in parse_pending(raw).items()
            if not _expired_pending(snapshot, eval_now)
        }
        calibration = parse_calibration(raw)
        shared_entries = {
            key: entry for key, entry in raw.items() if normalize_state_key(key) == "codex"
        }
        shared_states, _ = parse_provider_state(shared_entries, eval_now, DEFAULT_STALE_MINUTES)
    except (OSError, ValueError, OverflowError, RecursionError) as err:
        return [f"projected quota state unreadable ({err})"], None

    arg_model, arg_effort = _parse_codex_model_effort(codex_args)
    arg_model_id = canonical_model_id(arg_model).lower() if arg_model is not None else None

    def matches_args(snapshot):
        return (
            (arg_model_id is None or canonical_model_id(snapshot["model"]).lower() == arg_model_id)
            and (arg_effort is None or snapshot["effort"] == arg_effort)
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
            if snapshot.get("finished_at") is None
            and (snapshot["pool"] == home_key or home_key in snapshot.get("reservations", {}))
            and matches_args(snapshot)
            and (unit_size is None or snapshot["unit_size"] == unit_size)
        )

        def created_order(uid):
            created = pending[uid].get("created_at")
            return (parse_iso_utc(created) if created is not None else datetime.min.replace(tzinfo=timezone.utc), uid)

        own_unit_id = max(matching, key=created_order, default=None)

    if own_unit_id is not None:
        own = pending[own_unit_id]
        own_pool, own_model, own_effort = own["pool"], own["model"], own["effort"]
        own_size = own["unit_size"]
        safety_margin = own.get("request", {}).get("safety_margin")
    else:
        if unit_size is None:
            try:
                state = _model_quota_state(raw, arg_model, home_key, eval_now) if arg_model is not None else None
            except (ValueError, OverflowError) as err:
                return [f"projected quota state unreadable ({err})"], None
            return _model_quota_reasons(thresholds, state, arg_model), None
        if arg_model is None or arg_effort is None:
            return ["--unit-size requires Codex model (-m) and reasoning effort (-c model_reasoning_effort=...)"], None
        own_pool, own_model, own_effort, own_size = home_key, arg_model, arg_effort, unit_size
        safety_margin = None

    try:
        model_state = _model_quota_state(raw, own_model, home_key, eval_now)
        model_reasons = _model_quota_reasons(thresholds, model_state, own_model)
        if model_reasons:
            return model_reasons, None
        home_estimate = estimate_burn(
            own_pool, own_model, own_effort, own_size, calibration=calibration, safety_margin=safety_margin,
        )
        scopes = [(home_key, "", fresh_quota, home_estimate)]
        if home_key != "codex" and "codex" in shared_states:
            shared_estimate = estimate_burn(
                "codex", own_model, own_effort, own_size, calibration=calibration, safety_margin=safety_margin,
            )
            shared = shared_states["codex"]
            scopes.append(("codex", "shared codex ", {
                "five_hour_pct": shared["five_hour_usable_pct"],
                "weekly_pct": shared["weekly_usable_pct"],
                "supported_windows": shared["supported_windows"],
            }, shared_estimate))
        if model_state is not None:
            scopes.append((model_state["scope"], f"model '{own_model}' ", {
                "five_hour_pct": model_state["five_hour_usable_pct"],
                "weekly_pct": model_state["weekly_usable_pct"],
                "supported_windows": model_state["supported_windows"],
            }, home_estimate))
    except ValueError as err:
        return [f"projected quota state unreadable ({err})"], None

    # Keep the stored balances of peer units and charge the launching unit its full estimate once.
    peer_reservations = [
        snapshot.get("reservations", {}) for uid, snapshot in pending.items() if uid != own_unit_id
    ]
    reasons = []
    for window, label, move_pct in QUOTA_LIMITS:
        pct_field = f"{window}_pct"
        threshold = min(thresholds[window], move_pct)
        for scope, prefix, quota, estimate in scopes:
            if window not in quota.get("supported_windows", ("five_hour", "weekly")):
                continue
            percentage = quota.get(pct_field)
            if percentage is None:
                continue
            cost = round(estimate[pct_field] * estimate["safety_margin"], 4)
            outstanding = sum(
                reservations.get(scope, {}).get(window, {}).get("remaining", 0)
                for reservations in peer_reservations
            )
            projected = round(percentage + outstanding + cost, 4)
            if projected >= threshold:
                reasons.append(f"{prefix}projected {label} at/above threshold ({projected:g}% >= {threshold:g}%)")
    return reasons, own_unit_id


def _mark_unit_finished(workspace, unit_id):
    """Best-effort completion marker for the next quota observation."""
    path = Path(workspace) / WORKSPACE_STATE
    finished_at = format_iso_utc(datetime.now(timezone.utc))
    try:
        with state_lock(path):
            raw = json.loads(path.read_text(encoding="utf-8"))
            pending = raw.get("_pending") if isinstance(raw, dict) else None
            if not isinstance(pending, dict):
                return
            stored_id = next((uid for uid in reversed(pending) if uid.strip() == unit_id), None)
            snapshot = pending.get(stored_id)
            if isinstance(snapshot, dict) and snapshot.get("finished_at") is None:
                snapshot["finished_at"] = finished_at
                _write_json_atomic(path, raw)
    except (OSError, ValueError, RecursionError):
        pass


def inspect_home(home, codex_bin, today, thresholds, *, read_quota_override=None, is_alive=None, probe=False):
    logged_in, login_reason = check_login_status(home, codex_bin)
    busy, lock_err = check_busy(home["path"], is_alive=is_alive)
    expired = home["expires"] is not None and home["expires"] < today
    quota = read_home_quota(home, read_quota_override=read_quota_override)
    quota.pop("provider_account", None)  # Only the local seat alias belongs in status/select output.

    reasons = []
    if login_reason:
        reasons.append(login_reason)
    if expired:
        reasons.append("expired")
    if busy:
        reasons.append("busy")
    elif lock_err:
        reasons.append(f"lock check failed ({lock_err})")
    reasons.extend(home_quota_reasons(thresholds, quota, probe=probe))

    return {
        **home,
        "account": _account_key(home),
        "logged_in": logged_in,
        "busy": busy,
        "expired": expired,
        **quota,
        "reasons": reasons,
    }


def sort_candidates(seats):
    """Prioritize business over personal, then lowest measured max(5h, weekly), then name."""
    def key(seat):
        tier_rank = 0 if seat["tier"] == "business" else 1
        five, weekly = seat["five_hour_pct"], seat["weekly_pct"]
        usage = max(five, weekly) if five is not None and weekly is not None else math.inf
        return (tier_rank, usage, seat["name"].lower(), seat["name"])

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
            fresh_quota = read_home_quota(seat, read_quota_override=read_quota_override)
            new_reasons = home_quota_reasons(thresholds, fresh_quota, probe=probe)
            new_reasons.extend(shared_quota_reasons(
                workspace, thresholds, probe=probe, home_key=_account_key(seat),
                home_account=fresh_quota.get("provider_account"),
            ))
            own_unit_id = None
            if not probe and not new_reasons:
                new_reasons, own_unit_id = projected_quota_reasons(
                    workspace, thresholds, seat, fresh_quota, codex_args, unit=unit, unit_size=unit_size,
                )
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
                with TemporaryDirectory() if probe else nullcontext(None) as cwd:
                    resolved_bin = _resolve_codex_bin(codex_bin)
                    if probe and os.path.dirname(resolved_bin):
                        resolved_bin = os.path.abspath(resolved_bin)
                    try:
                        child = subprocess.Popen(
                            [resolved_bin, *codex_args], env=env, cwd=cwd,
                            stdin=subprocess.DEVNULL if probe else None,
                        )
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

    if home_name is not None:
        homes = [h for h in homes if h["name"] == home_name]
        if not homes:
            return _no_eligible_seat([{"name": home_name, "reasons": ["not in config"]}])
    elif args.command == "select" and args.tier is not None:
        homes = [h for h in homes if h["tier"] == args.tier]

    shared_reasons = shared_quota_reasons(workspace, thresholds, probe=probe)
    statuses = [inspect_home(h, codex_bin, today, thresholds, probe=probe) for h in homes]
    for seat in statuses:
        seat["reasons"].extend(shared_reasons)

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
