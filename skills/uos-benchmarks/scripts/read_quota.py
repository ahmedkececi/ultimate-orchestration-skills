"""Read subscription quota from Codex logs/CodexBar, Claude OAuth/caches, Antigravity RPC, or manual input."""

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import accounts
from state_lock import state_lock  # noqa: E402
from resolve_lanes import (  # noqa: E402
    CALIBRATION_KEY,
    CODEX_SEAT_ID,
    LANE_ID,
    PENDING_KEY,
    POOL_ID,
    QUOTA_PERIODS,
    RESERVED_STATE_KEYS,
    WORKSPACE_STATE,
    _write_json_atomic,
    _expired_pending,
    _quota_observation,
    account_scope,
    format_iso_precise,
    normalize_pool,
    normalize_state_key,
    parse_iso_utc,
    parse_pending,
    preserve_window_metadata,
)


SOURCES = ("codex", "claude", "antigravity", "all", "manual")
FIVE_HOUR_MINUTES = 300
WEEKLY_MINUTES = 10080
NOTE_PREFIX = "codex log "
CLAUDE_NOTE_PREFIX = "claude "
ANTIGRAVITY_NOTE_PREFIX = "antigravity rpc"
NOTE_SEPARATOR = " · "
MAX_FILES_TRIED = 100
MAX_RECORDS_COMPARED = 40
MAX_NOTE_LEN = 240

CLAUDE_USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
CLAUDE_ALLOWED_HOST = "api.anthropic.com"
CLAUDE_HTTP_TIMEOUT = 5
CLAUDE_MAX_AGE_MIN = 45
CLAUDE_KEYCHAIN_SERVICE = "Claude Code-credentials"
CLAUDE_KEYCHAIN_TIMEOUT = 20  # Leaves time to answer the macOS access prompt.
SWIFT_REF_EPOCH = 978307200  # 2001-01-01T00:00:00Z (macOS Core Data / Swift Date reference)

ANTIGRAVITY_RPC_PATH = "/exa.language_server_pb.LanguageServerService/GetUserStatus"
ANTIGRAVITY_HTTP_TIMEOUT = 5
AGY_USAGE_TIMEOUT = 30
CLAUDE_RENEW_TIMEOUT = 60
_HUB_FILE_RE = re.compile(r"^hub_.*\.json$")
_ANTIGRAVITY_POOL_FIELDS = ("poolId", "pool", "quotaPool", "quotaGroup", "quotaBucket", "bucketId")
QUOTA_WINDOWS = ("five_hour", "weekly")
_UNKNOWN_PCT = object()

DESCRIPTION = """Read subscription quota from Codex session logs/CodexBar, Claude OAuth/local caches,
Antigravity local RPC, all three at once (`--source all`), or record a manual pool reading.

Codex writes a `token_count` `event_msg` with `rate_limits` after each turn. The newest dated event
whose limit_id is "codex" (or omitted/null) gives the five-hour window (window_minutes 300) and the
weekly window (10080). Percentages only change when Codex is used, so the reading is current even
when the log event is old; it is reported with `source_time` (the log event) and `observed_at`
(now, the reading time).

Caveat: ChatGPT web usage draws on the same weekly pool but is not written to the Codex log,
so the weekly figure can lag behind the real one. Treat the weekly number as a lower bound.

Claude (`--source claude`) queries Anthropic's OAuth usage endpoint first (HTTPS only, no redirects,
tokens never logged), falling back to --claude-observation, ~/.claude.json cachedUsageUtilization,
and CodexBar local caches.

Antigravity (`--source antigravity`) queries the local Antigravity language server GetUserStatus RPC
over 127.0.0.1 and strips all user PII, CSRF tokens, and ports from output.

Manual mode (`--source manual --provider <pool> --five-hour PCT --weekly PCT --write`) writes
the validated reading for that pool into provider-state.json. Omit a window to keep its existing
measurement, or pass `unknown` to clear its percentage.
"""


class QuotaError(Exception):
    """A reading could not be produced or stored."""

    def __init__(self, message, *, kind="error"):
        super().__init__(message)
        self.kind = kind


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse HTTP redirects so OAuth/CSRF headers are never forwarded to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _configure_stdio():
    """Ensure UTF-8 stdout/stderr on Windows consoles without failing on custom streams."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        val = float(value)
    except OverflowError:
        return None
    return val if math.isfinite(val) else None


def _epoch_to_iso(value):
    num = _finite_number(value)
    if num is None:
        return None
    try:
        return format_iso_precise(datetime.fromtimestamp(num, tz=timezone.utc))
    except (OverflowError, OSError, ValueError):
        return None


def _pct(value):
    num = _finite_number(value)
    if num is None or num < 0.0 or num > 100.0:
        return None
    out = round(num, 2)
    return 0.0 if out == 0.0 else out


def _reset_warning(window, reset):
    return f"{window} window reset at {reset}; percentage is unknown until refreshed."


def _parse_iso_optional(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return parse_iso_utc(value)
    except ValueError:
        return None


def _parse_timestamp_or_epoch(value):
    num = _finite_number(value)
    if num is not None:
        try:
            return datetime.fromtimestamp(num, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    return _parse_iso_optional(value)


def _scrub_secret(text, secret):
    if not secret:
        return str(text)
    return str(text).replace(secret, "[REDACTED]")


def is_pid_alive(pid):
    """Cross-platform check whether a process ID is currently alive."""
    if type(pid) is not int or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return kernel32.GetLastError() == 5
            try:
                code = ctypes.c_ulong()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return code.value == 259  # STILL_ACTIVE
                return False
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _window_fields(rate_limits):
    """Map windows by window_minutes (never by position) to the 5h and weekly slots."""
    out = {FIVE_HOUR_MINUTES: None, WEEKLY_MINUTES: None}
    for value in rate_limits.values():
        if not isinstance(value, dict):
            continue
        minutes = _finite_number(value.get("window_minutes"))
        if minutes is None:
            continue
        key = int(minutes)
        if key in out and out[key] is None:
            out[key] = value
    return out[FIVE_HOUR_MINUTES], out[WEEKLY_MINUTES]


def _extract_account_id(obj):
    if not isinstance(obj, dict):
        return None
    for key in ("account_id", "accountId", "account"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _auth_json_account_id(codex_home):
    auth_path = Path(codex_home) / "auth.json"
    try:
        if auth_path.is_symlink() or not auth_path.is_file():
            return None
        data = json.loads(auth_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    acct = _extract_account_id(data)
    if acct:
        return acct
    tokens = data.get("tokens")
    if isinstance(tokens, dict):
        return _extract_account_id(tokens)
    return None


def _scan_codex_log(path, *, target_account=None, home_account=None):
    """Return the latest dated labelled and eligible unlabelled quota records in path.

    Requires event['type'] == 'event_msg', payload['type'] == 'token_count',
    rate_limits dict with limit_id in (None, 'codex'), and a valid ISO timestamp.
    """
    session_account = None
    recorded_best = None  # (source_dt, line_idx, limits, recorded_account)
    unlabelled_best = None
    skipped_undated = 0
    recorded_accounts = set()
    unmatched_account = False
    malformed_quota = False

    with open(path, "r", encoding="utf-8-sig", errors="replace") as handle:
        for line_idx, line in enumerate(handle):
            if '"rate_limits"' not in line and '"session_meta"' not in line:
                continue
            try:
                event = json.loads(line)
            except (json.JSONDecodeError, RecursionError):
                malformed_quota |= '"rate_limits"' in line
                continue
            if not isinstance(event, dict):
                continue
            ev_type = event.get("type")
            payload = event.get("payload")
            if ev_type == "session_meta" and isinstance(payload, dict):
                acct = _extract_account_id(payload) or _extract_account_id(event)
                if acct:
                    session_account = acct
                    recorded_accounts.add(acct)
                continue
            if ev_type != "event_msg" or not isinstance(payload, dict):
                continue
            if payload.get("type") != "token_count":
                continue
            limits = payload.get("rate_limits")
            if not isinstance(limits, dict):
                continue
            if limits.get("limit_id") not in (None, "codex"):
                continue

            recorded_account = (
                _extract_account_id(limits)
                or _extract_account_id(payload)
                or _extract_account_id(event)
                or session_account
            )
            if recorded_account is not None:
                recorded_accounts.add(recorded_account)
            if target_account is not None and (recorded_account or home_account) != target_account:
                unmatched_account = True
                continue

            raw_ts = event.get("timestamp")
            try:
                source_dt = parse_iso_utc(raw_ts, "timestamp")
            except ValueError:
                skipped_undated += 1
                continue

            candidate = (source_dt, line_idx, limits, recorded_account)
            if recorded_account is None:
                if unlabelled_best is None or candidate[:2] > unlabelled_best[:2]:
                    unlabelled_best = candidate
            elif recorded_best is None or candidate[:2] > recorded_best[:2]:
                recorded_best = candidate

    return recorded_best, unlabelled_best, skipped_undated, recorded_accounts, unmatched_account, malformed_quota


def _session_logs(codex_home):
    sessions = Path(codex_home) / "sessions"
    if not sessions.is_dir():
        kind = "error" if sessions.exists() else "quota_unavailable"
        raise QuotaError(f"No Codex sessions directory at {sessions}.", kind=kind)
    logs = []

    def raise_walk_error(err):
        raise err

    for root, _dirs, files in os.walk(sessions, onerror=raise_walk_error):
        for name in files:
            if name.endswith(".jsonl"):
                full = Path(root) / name
                try:
                    if full.is_symlink() or not full.is_file():
                        continue
                    logs.append((full.stat().st_mtime, str(full)))
                except FileNotFoundError:
                    continue
    if not logs:
        raise QuotaError(f"No *.jsonl session logs under {sessions}.", kind="quota_unavailable")
    logs.sort(reverse=True)
    return logs


def _codexbar_codex_paths():
    candidates = []
    if os.environ.get("APPDATA"):
        candidates.append(os.path.join(os.environ["APPDATA"], "CodexBar", "codex-accounts", "snapshots.json"))
    if os.environ.get("LOCALAPPDATA"):
        candidates.append(os.path.join(os.environ["LOCALAPPDATA"], "CodexBar", "codex-accounts", "snapshots.json"))
    xdg_config = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    xdg_cache = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    candidates.extend([
        os.path.expanduser("~/Library/Application Support/CodexBar/codex-account-snapshots.json"),
        os.path.expanduser("~/Library/Application Support/CodexBar/codex-accounts/snapshots.json"),
        os.path.join(xdg_config, "CodexBar", "codex-accounts", "snapshots.json"),
        os.path.join(xdg_cache, "CodexBar", "codex-accounts", "snapshots.json"),
    ])
    return candidates


def _codexbar_claude_paths():
    candidates = []
    if os.environ.get("APPDATA"):
        candidates.extend([
            os.path.join(os.environ["APPDATA"], "CodexBar", "claude-accounts", "snapshots.json"),
            os.path.join(os.environ["APPDATA"], "CodexBar", "snapshots.json"),
        ])
    if os.environ.get("LOCALAPPDATA"):
        candidates.append(os.path.join(os.environ["LOCALAPPDATA"], "CodexBar", "snapshots.json"))
    xdg_config = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    xdg_cache = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    candidates.extend([
        os.path.expanduser("~/Library/Application Support/CodexBar/claude-account-snapshots.json"),
        os.path.expanduser("~/Library/Application Support/CodexBar/claude-accounts/snapshots.json"),
        os.path.expanduser("~/Library/Application Support/CodexBar/snapshots.json"),
        os.path.expanduser("~/Library/Application Support/CodexBar/usage-cache.json"),
        os.path.join(xdg_config, "CodexBar", "claude-accounts", "snapshots.json"),
        os.path.join(xdg_config, "CodexBar", "snapshots.json"),
        os.path.join(xdg_cache, "CodexBar", "snapshots.json"),
    ])
    return candidates


def _parse_codexbar_timestamp(value, *, swift=False):
    if swift:
        num = _finite_number(value)
        if num is None:
            return None
        try:
            return datetime.fromtimestamp(num + SWIFT_REF_EPOCH, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    return _parse_timestamp_or_epoch(value)


def _read_codexbar_codex(cache_paths, now, *, account=None, explicit_cache=False, shared=False):
    """Read Codex quota from a CodexBar snapshot cache, enforcing account isolation."""
    found_any_file = False
    for raw_path in cache_paths:
        path = Path(raw_path)
        try:
            if path.is_symlink() or not path.is_file():
                continue
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, RecursionError):
            if explicit_cache:
                raise QuotaError(f"Could not read CodexBar cache at {path}.")
            continue
        found_any_file = True
        if not isinstance(payload, dict):
            if explicit_cache:
                raise QuotaError(f"Invalid CodexBar cache format in {path}.")
            continue

        def is_codex(record):
            # A shared cache labels each record; another provider's numbers are not Codex quota.
            if not isinstance(record, dict):
                return True
            if isinstance(record.get("provider"), str):
                return normalize_pool(record["provider"]) == "codex"
            return not (shared and _is_claude_cache(path))

        swift = isinstance(payload.get("records"), list) and payload.get("version") == 1
        if swift:
            records = {
                r["id"]: r
                for r in payload["records"]
                if isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"].strip() and is_codex(r)
            }
        else:
            raw_snaps = payload.get("snapshots")
            records = raw_snaps if isinstance(raw_snaps, dict) else None

        if isinstance(records, dict):
            records = {key: record for key, record in records.items() if is_codex(record)}
        if not isinstance(records, dict) or not records:
            if explicit_cache:
                raise QuotaError(f"CodexBar cache at {path} contains no account snapshots.")
            continue

        if account is None and len(records) > 1:
            ids = ", ".join(sorted(records))
            raise QuotaError(
                f"Multiple CodexBar accounts found ({ids}); specify --codex-account <id>.",
                kind="multiple_accounts",
            )

        if account is not None:
            if account not in records:
                raise QuotaError(
                    f"CodexBar account {account!r} not found in {path}; unscoped session fallback disabled.",
                    kind="account_not_found",
                )
            selected_id = account
            record = records[account]
        else:
            selected_id, record = next(iter(records.items()))

        if not isinstance(record, dict):
            raise QuotaError(f"Invalid CodexBar snapshot record for account {selected_id!r} in {path}.")
        if record.get("limitReached"):
            raise QuotaError(
                f"CodexBar account {selected_id!r} reports limitReached sentinel (not a measured percentage); "
                "refusing to borrow another account's windows.",
                kind="sentinel",
            )
        if record.get("error"):
            raise QuotaError(
                f"CodexBar fetch failed for account {selected_id!r}; current quota is unknown.",
                kind="codexbar_error",
            )

        source = record.get("snapshot") if swift else record
        if not isinstance(source, dict):
            raise QuotaError(f"Missing snapshot object for account {selected_id!r} in {path}.")

        stamp_dt = _parse_codexbar_timestamp(source.get("updatedAt"), swift=swift)
        warnings = []
        stale = False
        age_minutes = None
        if stamp_dt is None:
            stale = True
            warnings.append("CodexBar snapshot timestamp missing/invalid -- current quota freshness is unknown.")
        else:
            age_sec = (now - stamp_dt).total_seconds()
            age_minutes = round(age_sec / 60.0, 1)
            if age_sec < 0 or age_sec > CLAUDE_MAX_AGE_MIN * 60:
                stale = True
                warnings.append(
                    f"CodexBar snapshot timestamp is stale/invalid ({age_minutes} min old) -- verify live usage."
                )

        windows = {"five_hour": {"pct": None, "resets_at": None, "expired": False},
                   "weekly": {"pct": None, "resets_at": None, "expired": False}}
        slot_keys = (
            ("primary", "five_hour"),
            ("secondary", "weekly"),
        ) if swift else (
            ("primaryWindow", "five_hour"),
            ("secondaryWindow", "weekly"),
        )
        raw_any_valid = False
        for src_key, default_slot in slot_keys:
            w = source.get(src_key)
            if not isinstance(w, dict):
                continue
            slot = _codexbar_slot(w, default_slot, warnings)
            if slot is None:
                continue
            pct = _pct(w.get("usedPercent"))
            if pct is not None:
                raw_any_valid = True
            reset_dt = _parse_codexbar_timestamp(w.get("resetsAt" if swift else "resetAt"), swift=swift)
            reset_iso = format_iso_precise(reset_dt) if reset_dt is not None else None
            expired = bool(reset_dt is not None and reset_dt <= now)
            if expired:
                warnings.append(_reset_warning(slot, reset_iso))
                pct = None
            windows[slot] = {"pct": pct, "resets_at": reset_iso, "expired": expired}

        if not raw_any_valid:
            raise QuotaError(
                f"CodexBar snapshot for account {selected_id!r} in {path} has no readable quota percentages.",
                kind="empty_measurement",
            )

        future = [w["resets_at"] for w in windows.values() if w["resets_at"] and not w["expired"]]
        return {
            "source": "codex",
            "origin": "codexbar_cache",
            "provider": "codex",
            "account": selected_id,
            "plan": None if swift else (source.get("plan") if isinstance(source.get("plan"), str) else None),
            "five_hour_pct": windows["five_hour"]["pct"],
            "weekly_pct": windows["weekly"]["pct"],
            "five_hour_resets_at": windows["five_hour"]["resets_at"],
            "weekly_resets_at": windows["weekly"]["resets_at"],
            "resets_at": min(future) if future else None,
            "source_time": format_iso_precise(stamp_dt) if stamp_dt is not None else None,
            "observed_at": format_iso_precise(now),
            "age_minutes": age_minutes,
            "stale": stale,
            "cache_file": str(path),
            "warnings": warnings,
        }

    if explicit_cache and not found_any_file:
        raise QuotaError(f"CodexBar cache not found at {cache_paths[0]}.")
    return None


def _require_signed_in_account(codex_home, reading):
    login = _auth_json_account_id(codex_home)
    if reading["account"] != login:
        raise QuotaError(
            f"The CodexBar snapshot belongs to {reading['account']!r}, which is not confirmed as the "
            f"signed-in Codex account; specify --codex-account {reading['account']} to use it.",
            kind="account_not_found",
        )


def read_codex(
    codex_home,
    now,
    *,
    account=None,
    codexbar_cache=None,
    explicit_codex_home=False,
    pool=None,
    codexbar_shared=False,
):
    """Read Codex quota from a dated session event or a CodexBar snapshot."""
    if account is not None:
        if not isinstance(account, str) or not account.strip() or any(ord(c) < 32 or ord(c) == 127 for c in account):
            raise QuotaError(f"Invalid --codex-account value: {account!r}.")
        account = account.strip()

    home_account = _auth_json_account_id(codex_home) if explicit_codex_home else None
    if home_account:
        if pool is not None and account is not None and account != home_account:
            raise QuotaError("The selected Codex account does not match the target home's account.")
        account = account or home_account

    if codexbar_cache is not None:
        reading = _read_codexbar_codex([codexbar_cache], now, account=account, explicit_cache=True,
                                        shared=codexbar_shared)
        if account is None:
            _require_signed_in_account(codex_home, reading)
        reading["provider"] = pool or "codex"
        return reading

    if account is not None and not explicit_codex_home:
        cached = _read_codexbar_codex(_codexbar_codex_paths(), now, account=account, explicit_cache=False)
        if cached is not None:
            cached["provider"] = pool or "codex"
            return cached

    sessions = Path(codex_home) / "sessions"
    if not sessions.is_dir():
        if not explicit_codex_home and account is None:
            cached = _read_codexbar_codex(_codexbar_codex_paths(), now, account=None, explicit_cache=False)
            if cached is not None:
                _require_signed_in_account(codex_home, cached)
                return cached
        kind = "error" if sessions.exists() else "quota_unavailable"
        raise QuotaError(f"No Codex sessions directory at {sessions}.", kind=kind)

    if not explicit_codex_home:
        home_account = _auth_json_account_id(codex_home)
    resolved_target = account or home_account
    best_verified = None  # ((source_dt, mtime), limits, path, recorded_account)
    best_unlabelled = None
    compared = 0
    total_skipped_undated = 0
    all_recorded_accounts = set()
    unreadable_log = None
    unmatched_account = False
    malformed_quota = False

    for mtime, path in _session_logs(codex_home)[:MAX_FILES_TRIED]:
        try:
            recorded, unlabelled, skipped_undated, recorded_accounts, unmatched, malformed = _scan_codex_log(
                path, target_account=resolved_target, home_account=home_account
            )
        except FileNotFoundError:
            continue
        except OSError as err:
            unreadable_log = err
            continue
        total_skipped_undated += skipped_undated
        all_recorded_accounts.update(recorded_accounts)
        unmatched_account |= unmatched
        malformed_quota |= malformed
        if recorded is not None:
            source_dt, _line_idx, limits, recorded_account = recorded
            rank = (source_dt, mtime)
            if best_verified is None or rank > best_verified[0]:
                best_verified = (rank, limits, path, recorded_account)
            compared += 1
        if unlabelled is not None:
            source_dt, _line_idx, limits, _recorded_account = unlabelled
            rank = (source_dt, mtime)
            if best_unlabelled is None or rank > best_unlabelled[0]:
                best_unlabelled = (rank, limits, path, None)
        if compared >= MAX_RECORDS_COMPARED:
            break

    if account is None and len(all_recorded_accounts) > 1:
        ids = ", ".join(sorted(all_recorded_accounts))
        raise QuotaError(
            f"Multiple Codex accounts detected in session logs ({ids}); specify --codex-account <id>.",
            kind="multiple_accounts",
        )

    fallback_refused = best_unlabelled is not None and bool(all_recorded_accounts - {resolved_target})
    best_record = best_verified or (None if fallback_refused else best_unlabelled)
    if best_record is None:
        if unreadable_log is not None and not fallback_refused:
            raise QuotaError(f"Could not read Codex session log: {unreadable_log}", kind="unreadable_log")
        if total_skipped_undated > 0 and not fallback_refused:
            raise QuotaError(
                f"No Codex rate_limits record with a valid timestamp found under {sessions} "
                f"(skipped {total_skipped_undated} undated/invalid event(s); refusing file mtime fallback).",
                kind="invalid_timestamp",
            )
        if unmatched_account or fallback_refused:
            if resolved_target is None:
                raise QuotaError(
                    f"Unscoped session fallback refused under {sessions}; specify --codex-account <id>.",
                    kind="account_not_found",
                )
            raise QuotaError(
                f"No Codex rate_limits record matched --codex-account {resolved_target!r} under {sessions}; "
                "unscoped session fallback refused.",
                kind="account_not_found",
            )
        if malformed_quota:
            raise QuotaError(
                f"Could not read Codex quota under {sessions}: malformed rate_limits record.",
                kind="invalid_measurement",
            )
        raise QuotaError(
            f"No Codex rate_limits record (limit_id 'codex') found under {sessions}.",
            kind="quota_unavailable",
        )

    (source_dt, _mtime), limits, path, recorded_account = best_record
    source_time = format_iso_precise(source_dt)
    five, weekly = _window_fields(limits)
    windows = {}
    raw_valid = False
    for key, window, minutes in (("five_hour", five, FIVE_HOUR_MINUTES), ("weekly", weekly, WEEKLY_MINUTES)):
        pct = _pct(window.get("used_percent")) if window else None
        if pct is not None:
            raw_valid = True
        resets = _epoch_to_iso(window.get("resets_at")) if window else None
        # Without a reset time, a counter cannot outlive its own window length.
        ends = parse_iso_utc(resets) if resets else source_dt + timedelta(minutes=minutes)
        expired = window is not None and ends <= now
        windows[key] = {"pct": pct, "resets_at": resets, "expired": expired}

    if not raw_valid:
        raise QuotaError(
            f"Latest Codex rate_limits measurement at {source_time} in {path} has empty or unreadable quota windows; "
            "refusing to resurrect older logs.",
            kind="empty_measurement",
        )

    future = [w["resets_at"] for w in windows.values() if w["resets_at"] and not w["expired"]]
    stale = source_dt > now
    warnings = []
    if stale:
        warnings.append(f"Codex session log source_time is in the future ({source_time}).")
    if total_skipped_undated > 0:
        warnings.append(
            f"Skipped {total_skipped_undated} Codex rate_limits event(s) with missing or invalid timestamp."
        )
    for key, w in windows.items():
        if w["expired"]:
            warnings.append(_reset_warning(key, w["resets_at"]) if w["resets_at"] else
                            f"{key} window has no reset time and its period ended after the last log event. "
                            "Its percentage is unknown until Codex is used again.")
            w["pct"] = None

    return {
        "source": "codex",
        "origin": "session_log",
        "provider": pool or "codex",
        "account": recorded_account or resolved_target,
        "account_inferred": recorded_account is None and resolved_target is not None,
        "five_hour_pct": windows["five_hour"]["pct"],
        "weekly_pct": windows["weekly"]["pct"],
        "five_hour_resets_at": windows["five_hour"]["resets_at"],
        "weekly_resets_at": windows["weekly"]["resets_at"],
        "resets_at": min(future) if future else None,
        "source_time": source_time,
        "observed_at": format_iso_precise(now),
        "stale": stale,
        "log_file": path,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Claude quota (live OAuth API + observation + ~/.claude.json + CodexBar)
# ---------------------------------------------------------------------------

def _resolve_claude_credentials_path(override=None):
    if override is not None:
        return Path(override)
    cfg_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    if cfg_dir:
        return Path(cfg_dir) / ".credentials.json"
    return Path.home() / ".claude" / ".credentials.json"


def _parse_claude_oauth_block(text):
    data = json.loads(text)
    oauth = data.get("claudeAiOauth") if isinstance(data, dict) else None
    return oauth if isinstance(oauth, dict) else {}


def _read_claude_oauth_block(credentials_path):
    try:
        path = Path(credentials_path)
        if path.is_symlink() or not path.is_file():
            return {}
        return _parse_claude_oauth_block(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return {}


def _read_claude_keychain_block(service=CLAUDE_KEYCHAIN_SERVICE):
    """Read the login that Claude Code keeps in the macOS Keychain instead of a file.

    Output is parsed in memory only; neither the secret nor the tool's stderr is reported.
    """
    try:
        result = subprocess.run(
            ["/usr/bin/security", "find-generic-password", "-s", service, "-w"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=CLAUDE_KEYCHAIN_TIMEOUT, check=False,
        )
        return _parse_claude_oauth_block(result.stdout.decode("utf-8")) if result.returncode == 0 else {}
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        return {}


def _claude_token_and_plan(credentials_path, now, *, keychain_service=None):
    oauth = _read_claude_oauth_block(credentials_path)
    if not oauth and keychain_service:
        oauth = _read_claude_keychain_block(keychain_service)
    plan = oauth.get("subscriptionType")
    plan = plan.strip() if isinstance(plan, str) and plan.strip() else None
    expires_at = _finite_number(oauth.get("expiresAt"))
    if expires_at is not None and (expires_at / 1000.0) < now.timestamp():
        return None, plan, "OAuth token expired: run `claude auth login`"
    token = oauth.get("accessToken")
    if not isinstance(token, str) or not token.strip():
        return None, plan, "OAuth token missing: run `claude auth login`"
    return token.strip(), plan, None


def _fetch_claude_live(token, *, timeout=CLAUDE_HTTP_TIMEOUT, http_opener=None):
    """Fetch live Claude usage from api.anthropic.com over HTTPS with NoRedirect.

    Returns (payload_dict_or_None, error_kind_or_None, error_reason_or_None).
    NEVER embeds or logs the token.
    """
    parsed = urllib.parse.urlparse(CLAUDE_USAGE_URL)
    if parsed.scheme != "https" or parsed.hostname != CLAUDE_ALLOWED_HOST:
        return None, "invalid_url", "refused non-Anthropic or non-HTTPS usage URL"

    eff_timeout = min(float(timeout), float(CLAUDE_HTTP_TIMEOUT))
    try:
        version = (Path(__file__).resolve().parents[1] / "VERSION").read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError):
        version = ""
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        version = "2.0"
    request = urllib.request.Request(
        CLAUDE_USAGE_URL,
        headers={
            "Authorization": f"Bearer {token}",
            "anthropic-beta": "oauth-2025-04-20",
            "User-Agent": f"ultimate-orchestration-skills/{version}",
        },
        method="GET",
    )
    opener = http_opener if http_opener is not None else urllib.request.build_opener(NoRedirect())
    try:
        with opener.open(request, timeout=eff_timeout) as response:
            status = getattr(response, "status", 200)
            if status != 200:
                return None, "http_error", f"usage endpoint returned HTTP {status}"
            raw = response.read()
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", errors="replace")
            data = json.loads(raw)
            if not isinstance(data, dict):
                return None, "invalid_response", "usage endpoint returned non-object JSON"
            return data, None, None
    except urllib.error.HTTPError as exc:
        code = getattr(exc, "code", None)
        try:
            exc.close()
        except Exception:
            pass
        if code in (301, 302, 303, 307, 308):
            return None, "redirect_blocked", f"usage endpoint redirected (HTTP {code}); refused to forward credentials"
        if code in (401, 403):
            return None, "auth_error", f"OAuth token rejected (HTTP {code}): run `claude auth login`"
        if code == 429:
            return (
                None,
                "rate_limited",
                "usage endpoint returned HTTP 429 (rate_limited) -- this is an endpoint rate limit, "
                "NOT 100% quota utilization; run /usage interactively or retry later",
            )
        return None, "http_error", f"usage endpoint returned HTTP {code}"
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        return None, "network_error", _scrub_secret(
            f"network unreachable ({type(exc).__name__})", token
        )
    except (ValueError, UnicodeError, RecursionError):
        return None, "invalid_response", "usage endpoint did not return valid JSON"


def _parse_claude_utilization(utilization, now):
    """Parse five_hour, seven_day, and dynamic extra windows from Claude utilization dict."""
    if not isinstance(utilization, dict):
        return None
    warnings = []
    core = {
        "five_hour": {"pct": None, "resets_at": None, "expired": False},
        "weekly": {"pct": None, "resets_at": None, "expired": False},
    }
    extra_windows = {}
    saw_any_window = False

    def parse_window(label, raw_win):
        nonlocal saw_any_window
        if not isinstance(raw_win, dict) or raw_win.get("utilization") is None:
            return None
        pct = _pct(raw_win.get("utilization"))
        if pct is None:
            return None
        saw_any_window = True
        reset_dt = _parse_timestamp_or_epoch(raw_win.get("resets_at"))
        reset_iso = format_iso_precise(reset_dt) if reset_dt is not None else None
        expired = bool(reset_dt is not None and reset_dt <= now)
        if expired:
            warnings.append(_reset_warning(label, reset_iso))
            pct = None
        return {"pct": pct, "resets_at": reset_iso, "expired": expired}

    five = parse_window("five_hour", utilization.get("five_hour"))
    if five is not None:
        core["five_hour"] = five
    seven = parse_window("weekly", utilization.get("seven_day"))
    if seven is not None:
        core["weekly"] = seven

    for key, val in utilization.items():
        if key in ("five_hour", "seven_day"):
            continue
        parsed = parse_window(key, val)
        if parsed is not None:
            extra_windows[key] = parsed

    if not saw_any_window:
        return None

    future_core = [w["resets_at"] for w in core.values() if w["resets_at"] and not w["expired"]]
    future_extra = [w["resets_at"] for w in extra_windows.values() if w["resets_at"] and not w["expired"]]
    future = future_core or future_extra
    return {
        "five_hour_pct": core["five_hour"]["pct"],
        "weekly_pct": core["weekly"]["pct"],
        "five_hour_resets_at": core["five_hour"]["resets_at"],
        "weekly_resets_at": core["weekly"]["resets_at"],
        "resets_at": min(future) if future else None,
        "extra_windows": extra_windows,
        "warnings": warnings,
    }


def _read_claude_observation(raw_observation, now):
    """Parse --claude-observation JSON string or file path. Rejects all-zero observations."""
    if not raw_observation:
        return None, None
    text = str(raw_observation).strip()
    if not text:
        return None, "claude observation is empty"
    try:
        if text.startswith("{"):
            payload = json.loads(text)
            origin_ref = "inline"
        else:
            path = Path(text)
            if path.is_symlink() or not path.is_file():
                return None, f"claude observation file not found: {path}"
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
            origin_ref = str(path)
    except (OSError, ValueError, RecursionError) as err:
        return None, f"claude observation unreadable ({err})"

    if not isinstance(payload, dict):
        return None, "claude observation must be a JSON object"

    ts_dt = None
    if "epoch" in payload:
        ts_dt = _parse_timestamp_or_epoch(payload.get("epoch"))
    elif "observed_at" in payload:
        ts_dt = _parse_iso_optional(payload.get("observed_at"))
    elif "timestamp" in payload:
        ts_dt = _parse_iso_optional(payload.get("timestamp"))
    if ts_dt is None:
        return None, "claude observation missing valid epoch/observed_at timestamp"

    age_sec = (now - ts_dt).total_seconds()
    if age_sec < 0 or age_sec > CLAUDE_MAX_AGE_MIN * 60:
        return None, "claude observation timestamp is stale or in the future"

    def _extract_obs_pct(keys):
        for k in keys:
            if k not in payload:
                continue
            v = payload[k]
            if isinstance(v, dict):
                v = v.get("utilization")
            p = _pct(v)
            if p is not None:
                return p
            return None
        return None

    five_pct = _extract_obs_pct(("five", "five_hour_pct", "five_hour"))
    seven_pct = _extract_obs_pct(("seven", "seven_day_pct", "weekly_pct", "weekly", "seven_day"))
    if five_pct is None or seven_pct is None:
        return None, "claude observation requires both 5-hour and 7-day percentages (0-100)"

    warnings = []
    extra_windows = {}
    known_obs_keys = {
        "epoch", "observed_at", "timestamp", "five", "seven", "five_hour", "seven_day",
        "five_hour_pct", "seven_day_pct", "weekly", "weekly_pct", "five_reset", "seven_reset",
        "five_hour_resets_at", "weekly_resets_at", "seven_day_resets_at", "plan",
    }
    extra_pcts = []
    for k, v in payload.items():
        if k in known_obs_keys:
            continue
        if isinstance(v, dict) and v.get("utilization") is not None:
            p = _pct(v.get("utilization"))
            if p is not None:
                rdt = _parse_timestamp_or_epoch(v.get("resets_at"))
                riso = format_iso_precise(rdt) if rdt is not None else None
                exp = bool(rdt is not None and rdt <= now)
                extra_pcts.append(p)
                extra_windows[k] = {"pct": None if exp else p, "resets_at": riso, "expired": exp}
                if exp:
                    warnings.append(_reset_warning(k, riso))

    # ALL-ZERO REJECTION: an upstream 429 sampler often writes 0/0.
    if max([five_pct, seven_pct, *extra_pcts]) <= 0.0:
        return None, (
            "claude observation rejected: all-zero utilization is treated as unreadable "
            "(possible upstream HTTP 429), not 0% usage"
        )

    def _extract_obs_reset(keys, nested_keys):
        nested = [payload[k].get("resets_at") for k in nested_keys if isinstance(payload.get(k), dict)]
        parsed = [_parse_timestamp_or_epoch(value) for value in (*(payload.get(k) for k in keys), *nested)]
        return next((value for value in parsed if value is not None), None)

    five_reset_dt = _extract_obs_reset(("five_reset", "five_hour_resets_at"), ("five", "five_hour_pct", "five_hour"))
    seven_reset_dt = _extract_obs_reset(
        ("seven_reset", "weekly_resets_at", "seven_day_resets_at"),
        ("seven", "seven_day_pct", "weekly_pct", "weekly", "seven_day"),
    )
    five_reset_iso = format_iso_precise(five_reset_dt) if five_reset_dt is not None else None
    seven_reset_iso = format_iso_precise(seven_reset_dt) if seven_reset_dt is not None else None
    five_exp = bool(five_reset_dt is not None and five_reset_dt <= now)
    seven_exp = bool(seven_reset_dt is not None and seven_reset_dt <= now)
    if five_exp:
        warnings.append(_reset_warning("five_hour", five_reset_iso))
        five_pct = None
    if seven_exp:
        warnings.append(_reset_warning("weekly", seven_reset_iso))
        seven_pct = None

    future = []
    if five_reset_iso and not five_exp:
        future.append(five_reset_iso)
    if seven_reset_iso and not seven_exp:
        future.append(seven_reset_iso)
    if not future:
        future = [w["resets_at"] for w in extra_windows.values() if w["resets_at"] and not w["expired"]]

    return (
        {
            "five_hour_pct": five_pct,
            "weekly_pct": seven_pct,
            "five_hour_resets_at": five_reset_iso,
            "weekly_resets_at": seven_reset_iso,
            "resets_at": min(future) if future else None,
            "extra_windows": extra_windows,
            "source_time": format_iso_precise(ts_dt),
            "age_minutes": round(age_sec / 60.0, 1),
            "stale": False,
            "observation_source": origin_ref,
            "warnings": warnings,
        },
        None,
    )


def _read_claude_json_cache(claude_json_path, now):
    """Fallback 2: read cachedUsageUtilization from ~/.claude.json."""
    path = Path(claude_json_path) if claude_json_path is not None else (Path.home() / ".claude.json")
    try:
        if path.is_symlink() or not path.is_file():
            return None, f"Claude cache not found at {path}"
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError) as err:
        return None, f"could not read {path}: {err}"

    cached = data.get("cachedUsageUtilization") if isinstance(data, dict) else None
    if not isinstance(cached, dict) or not cached:
        return None, f"no cachedUsageUtilization in {path}"

    parsed = _parse_claude_utilization(cached.get("utilization"), now)
    if parsed is None:
        return None, f"cachedUsageUtilization in {path} has no readable windows"

    warnings = list(parsed["warnings"])
    fetched_ms = _finite_number(cached.get("fetchedAtMs"))
    source_dt = None
    age_minutes = None
    stale = False
    if fetched_ms is not None:
        try:
            source_dt = datetime.fromtimestamp(fetched_ms / 1000.0, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            source_dt = None
    if source_dt is None:
        stale = True
        warnings.append("Claude cache timestamp missing/invalid -- current quota freshness is unknown.")
    else:
        age_sec = (now - source_dt).total_seconds()
        age_minutes = round(age_sec / 60.0, 1)
        if age_sec < 0 or age_sec > CLAUDE_MAX_AGE_MIN * 60:
            stale = True
            warnings.append(
                f"Claude cache is stale ({age_minutes} min old) -- run /usage in Claude Code to refresh."
            )

    return (
        {
            **parsed,
            "source_time": format_iso_precise(source_dt) if source_dt is not None else None,
            "age_minutes": age_minutes,
            "stale": stale,
            "cache_file": str(path),
            "warnings": warnings,
        },
        None,
    )


def _codexbar_slot(window, default_slot, warnings):
    """Map a CodexBar window by its declared duration. Position counts only without one."""
    mins = _finite_number(window.get("windowMinutes"))
    if mins is None:
        seconds = _finite_number(window.get("limitWindowSeconds"))
        mins = seconds / 60.0 if seconds is not None else None
    if mins is None:
        return default_slot
    slot = {FIVE_HOUR_MINUTES: "five_hour", WEEKLY_MINUTES: "weekly"}.get(int(round(mins)))
    if slot is None:
        warnings.append(f"Ignored a CodexBar {mins:g}-minute window; it is neither five-hour nor weekly.")
    return slot


def _parse_codexbar_claude_record(record, now, *, swift=False):
    if not isinstance(record, dict):
        return None, "invalid CodexBar Claude record"
    if record.get("limitReached"):
        return None, "CodexBar Claude record reports limitReached sentinel (not a measured percentage)"
    if record.get("error"):
        return None, "CodexBar Claude record reports fetch error"

    source = record.get("snapshot") if swift and isinstance(record.get("snapshot"), dict) else record
    if not isinstance(source, dict):
        return None, "missing CodexBar Claude snapshot body"

    # Direct Claude utilization format (e.g. {"five_hour": {"utilization": ...}, "seven_day": ...})
    if isinstance(source.get("five_hour"), dict) or isinstance(source.get("seven_day"), dict):
        parsed = _parse_claude_utilization(source, now)
        if parsed is None:
            return None, "CodexBar Claude snapshot has no readable utilization windows"
        stamp_dt = _parse_codexbar_timestamp(
            source.get("updatedAt", source.get("fetchedAt")), swift=swift
        )
        if stamp_dt is None and _finite_number(source.get("fetchedAtMs")) is not None:
            try:
                stamp_dt = datetime.fromtimestamp(_finite_number(source.get("fetchedAtMs")) / 1000.0, tz=timezone.utc)
            except (OverflowError, OSError, ValueError):
                stamp_dt = None
        warnings = list(parsed["warnings"])
        stale = False
        age_minutes = None
        if stamp_dt is None:
            stale = True
            warnings.append("CodexBar Claude cache timestamp missing/invalid.")
        else:
            age_sec = (now - stamp_dt).total_seconds()
            age_minutes = round(age_sec / 60.0, 1)
            if age_sec < 0 or age_sec > CLAUDE_MAX_AGE_MIN * 60:
                stale = True
                warnings.append(f"CodexBar Claude cache is stale ({age_minutes} min old).")
        return (
            {
                **parsed,
                "plan": source.get("plan") if isinstance(source.get("plan"), str) else None,
                "source_time": format_iso_precise(stamp_dt) if stamp_dt is not None else None,
                "age_minutes": age_minutes,
                "stale": stale,
                "warnings": warnings,
            },
            None,
        )

    # CodexBar window format (primary/secondary or primaryWindow/secondaryWindow + optional extra windows)
    stamp_dt = _parse_codexbar_timestamp(source.get("updatedAt"), swift=swift)
    warnings = []
    stale = False
    age_minutes = None
    if stamp_dt is None:
        stale = True
        warnings.append("CodexBar Claude cache timestamp missing/invalid.")
    else:
        age_sec = (now - stamp_dt).total_seconds()
        age_minutes = round(age_sec / 60.0, 1)
        if age_sec < 0 or age_sec > CLAUDE_MAX_AGE_MIN * 60:
            stale = True
            warnings.append(f"CodexBar Claude cache is stale ({age_minutes} min old).")

    core = {
        "five_hour": {"pct": None, "resets_at": None, "expired": False},
        "weekly": {"pct": None, "resets_at": None, "expired": False},
    }
    extra_windows = {}
    saw_any = False

    def ingest_cb_window(name, w, *, is_swift_win=False):
        nonlocal saw_any
        if not isinstance(w, dict):
            return None
        pct = _pct(w.get("usedPercent", w.get("utilization")))
        if pct is None:
            return None
        saw_any = True
        reset_dt = _parse_codexbar_timestamp(
            w.get("resetsAt", w.get("resetAt", w.get("resets_at"))), swift=is_swift_win
        )
        reset_iso = format_iso_precise(reset_dt) if reset_dt is not None else None
        expired = bool(reset_dt is not None and reset_dt <= now)
        if expired:
            warnings.append(_reset_warning(name, reset_iso))
            pct = None
        return {"pct": pct, "resets_at": reset_iso, "expired": expired}

    primary_key = "primary" if swift else "primaryWindow"
    secondary_key = "secondary" if swift else "secondaryWindow"
    if primary_key not in source and "primary" in source:
        primary_key = "primary"
    if secondary_key not in source and "secondary" in source:
        secondary_key = "secondary"

    for key, default_slot in ((primary_key, "five_hour"), (secondary_key, "weekly")):
        window = source.get(key)
        slot = _codexbar_slot(window, default_slot, warnings) if isinstance(window, dict) else None
        parsed_window = ingest_cb_window(slot, window, is_swift_win=swift) if slot is not None else None
        if parsed_window is not None:
            core[slot] = parsed_window

    extra_container = source.get("extraWindows") or source.get("extra_windows")
    if isinstance(extra_container, dict):
        for ek, ev in extra_container.items():
            parsed_e = ingest_cb_window(ek, ev, is_swift_win=swift)
            if parsed_e is not None:
                extra_windows[ek] = parsed_e
    for ek in ("seven_day_sonnet", "seven_day_opus", "opus", "sonnet", "tertiary"):
        if ek in source and ek not in extra_windows:
            parsed_e = ingest_cb_window(ek, source.get(ek), is_swift_win=swift)
            if parsed_e is not None:
                extra_windows[ek] = parsed_e

    if not saw_any:
        return None, "CodexBar Claude cache has no readable windows"

    future = [w["resets_at"] for w in core.values() if w["resets_at"] and not w["expired"]]
    if not future:
        future = [w["resets_at"] for w in extra_windows.values() if w["resets_at"] and not w["expired"]]

    return (
        {
            "five_hour_pct": core["five_hour"]["pct"],
            "weekly_pct": core["weekly"]["pct"],
            "five_hour_resets_at": core["five_hour"]["resets_at"],
            "weekly_resets_at": core["weekly"]["resets_at"],
            "resets_at": min(future) if future else None,
            "extra_windows": extra_windows,
            "plan": source.get("plan") if isinstance(source.get("plan"), str) else None,
            "source_time": format_iso_precise(stamp_dt) if stamp_dt is not None else None,
            "age_minutes": age_minutes,
            "stale": stale,
            "warnings": warnings,
        },
        None,
    )


def _is_claude_cache(path):
    """True when the cache's own file or folder name says that it holds Claude data."""
    return any("claude" in part.lower() for part in Path(path).parts[-2:])


def _read_codexbar_claude(codexbar_cache_path, now, *, shared=False):
    """Fallback 3: read Claude usage from CodexBar local cache.

    An unlabelled record in a named cache counts as Claude, except in an all-provider read
    (shared), where the same file also answers for Codex.
    """
    assume_claude = codexbar_cache_path is not None and not shared
    paths = [codexbar_cache_path] if codexbar_cache_path is not None else _codexbar_claude_paths()
    last_reason = "no CodexBar Claude cache found"
    for raw_path in paths:
        path = Path(raw_path)
        try:
            if path.is_symlink() or not path.is_file():
                continue
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, RecursionError) as err:
            last_reason = f"could not read CodexBar cache {path}: {err}"
            continue
        if not isinstance(payload, dict):
            last_reason = f"invalid CodexBar cache JSON in {path}"
            continue

        # Form 1: provider-keyed {"claude": {...}} or {"providers": {"claude": {...}}}
        providers = payload.get("providers") if isinstance(payload.get("providers"), dict) else payload
        if isinstance(providers.get("claude"), dict):
            parsed, err = _parse_codexbar_claude_record(providers["claude"], now, swift=False)
            if parsed is not None:
                parsed["cache_file"] = str(path)
                return parsed, None
            last_reason = err or last_reason
            continue

        # Form 2: macOS Swift {"version": 1, "records": [...]}
        if isinstance(payload.get("records"), list) and payload.get("version") == 1:
            claude_recs = [
                r for r in payload["records"]
                if isinstance(r, dict)
                and (
                    str(r.get("provider", "")).lower() == "claude"
                    or (r.get("provider") is None and (assume_claude or _is_claude_cache(path)))
                )
            ]
            if len(claude_recs) == 1:
                parsed, err = _parse_codexbar_claude_record(claude_recs[0], now, swift=True)
                if parsed is not None:
                    parsed["cache_file"] = str(path)
                    return parsed, None
                last_reason = err or last_reason
            elif len(claude_recs) > 1:
                last_reason = f"multiple CodexBar Claude accounts in {path}"
            continue

        # Form 3: Windows/Linux {"snapshots": {...}}
        if isinstance(payload.get("snapshots"), dict):
            claude_snaps = [
                rec for rec in payload["snapshots"].values()
                if isinstance(rec, dict)
                and (
                    str(rec.get("provider", "")).lower() == "claude"
                    or (rec.get("provider") is None and (assume_claude or _is_claude_cache(path)))
                )
            ]
            if len(claude_snaps) == 1:
                parsed, err = _parse_codexbar_claude_record(claude_snaps[0], now, swift=False)
                if parsed is not None:
                    parsed["cache_file"] = str(path)
                    return parsed, None
                last_reason = err or last_reason
            elif len(claude_snaps) > 1:
                last_reason = f"multiple CodexBar Claude snapshots in {path}"
            continue

        # Form 4: direct record object when path explicitly provided
        if codexbar_cache_path is not None:
            label = payload.get("provider")
            if (str(label).lower() != "claude") if label is not None else not (assume_claude or _is_claude_cache(path)):
                last_reason = f"CodexBar cache {path} does not hold a Claude record"
                continue
            parsed, err = _parse_codexbar_claude_record(payload, now, swift=False)
            if parsed is not None:
                parsed["cache_file"] = str(path)
                return parsed, None
            last_reason = err or last_reason

    return None, last_reason


def read_claude(
    now,
    *,
    named_account=False,
    credentials_path=None,
    observation=None,
    claude_json_path=None,
    codexbar_cache_path=None,
    codexbar_shared=False,
    http_opener=None,
    timeout=CLAUDE_HTTP_TIMEOUT,
):
    """Read Claude quota: live OAuth API -> observation -> ~/.claude.json -> CodexBar cache."""
    cred_path = _resolve_claude_credentials_path(credentials_path)
    explicit_path = credentials_path is not None or bool(os.environ.get("CLAUDE_CONFIG_DIR"))
    # An explicit path or CLAUDE_CONFIG_DIR selects one login, so never replace it with the default one.
    service = None
    if sys.platform == "darwin":
        if not explicit_path:
            service = CLAUDE_KEYCHAIN_SERVICE
        elif named_account:  # Claude Code adds a digest of the folder to the name of its Keychain item.
            digest = hashlib.sha256(str(cred_path.parent).encode("utf-8")).hexdigest()
            service = f"{CLAUDE_KEYCHAIN_SERVICE}-{digest[:8]}"
    token, plan, token_err = _claude_token_and_plan(cred_path, now, keychain_service=service)
    live_error_kind = None
    live_reason = token_err

    if token is not None:
        live_data, live_error_kind, live_reason = _fetch_claude_live(
            token, timeout=timeout, http_opener=http_opener
        )
        if live_data is not None:
            parsed = _parse_claude_utilization(live_data, now)
            if parsed is not None:
                now_iso = format_iso_precise(now)
                return {
                    "source": "claude",
                    "origin": "oauth_api",
                    "provider": "claude",
                    "plan": plan,
                    "five_hour_pct": parsed["five_hour_pct"],
                    "weekly_pct": parsed["weekly_pct"],
                    "five_hour_resets_at": parsed["five_hour_resets_at"],
                    "weekly_resets_at": parsed["weekly_resets_at"],
                    "resets_at": parsed["resets_at"],
                    "extra_windows": parsed["extra_windows"],
                    "source_time": now_iso,
                    "observed_at": now_iso,
                    "age_minutes": 0.0,
                    "stale": False,
                    "warnings": parsed["warnings"],
                }
            live_error_kind = "empty_response"
            live_reason = "usage endpoint returned no readable quota windows"
    else:
        live_error_kind = "auth_missing"

    fallback_notes = []
    if live_reason:
        fallback_notes.append(f"live OAuth fetch failed ({live_reason})")

    # Fallback 1: --claude-observation
    if observation is not None:
        obs_parsed, obs_err = _read_claude_observation(observation, now)
        if obs_parsed is not None:
            warnings = [
                f"{live_reason or 'live OAuth unavailable'}; using --claude-observation fallback.",
                *obs_parsed["warnings"],
            ]
            return {
                "source": "claude",
                "origin": "observation",
                "provider": "claude",
                "plan": plan,
                "five_hour_pct": obs_parsed["five_hour_pct"],
                "weekly_pct": obs_parsed["weekly_pct"],
                "five_hour_resets_at": obs_parsed["five_hour_resets_at"],
                "weekly_resets_at": obs_parsed["weekly_resets_at"],
                "resets_at": obs_parsed["resets_at"],
                "extra_windows": obs_parsed["extra_windows"],
                "source_time": obs_parsed["source_time"],
                "observed_at": format_iso_precise(now),
                "age_minutes": obs_parsed["age_minutes"],
                "stale": obs_parsed["stale"],
                "warnings": warnings,
            }
        if obs_err:
            fallback_notes.append(obs_err)

    # Fallback 2: ~/.claude.json cachedUsageUtilization
    if explicit_path and claude_json_path is None:
        claude_json_path = cred_path.parent / ".claude.json"
    cache_parsed, cache_err = _read_claude_json_cache(claude_json_path, now)
    if cache_parsed is not None:
        cache_label = "account cache" if explicit_path or named_account else "~/.claude.json cachedUsageUtilization"
        warnings = [
            f"{live_reason or 'live OAuth unavailable'}; using {cache_label} fallback.",
            *([n for n in fallback_notes[1:]] if len(fallback_notes) > 1 else []),
            *cache_parsed["warnings"],
        ]
        return {
            "source": "claude",
            "origin": "claude_json_cache",
            "provider": "claude",
            "plan": plan,
            "five_hour_pct": cache_parsed["five_hour_pct"],
            "weekly_pct": cache_parsed["weekly_pct"],
            "five_hour_resets_at": cache_parsed["five_hour_resets_at"],
            "weekly_resets_at": cache_parsed["weekly_resets_at"],
            "resets_at": cache_parsed["resets_at"],
            "extra_windows": cache_parsed["extra_windows"],
            "source_time": cache_parsed["source_time"],
            "observed_at": format_iso_precise(now),
            "age_minutes": cache_parsed["age_minutes"],
            "stale": cache_parsed["stale"],
            "cache_file": cache_parsed["cache_file"],
            "warnings": warnings,
        }
    if cache_err:
        fallback_notes.append(cache_err)

    # Use an explicitly supplied CodexBar cache for a selected login.
    if (named_account or explicit_path) and codexbar_cache_path is None:
        raise QuotaError("Could not read Claude quota: " + "; ".join(fallback_notes), kind=live_error_kind)

    # Fallback 3: CodexBar local cache
    cb_parsed, cb_err = _read_codexbar_claude(codexbar_cache_path, now, shared=codexbar_shared)
    if cb_parsed is not None:
        warnings = [
            f"{live_reason or 'live OAuth unavailable'}; using CodexBar local cache fallback.",
            *([n for n in fallback_notes[1:]] if len(fallback_notes) > 1 else []),
            *cb_parsed["warnings"],
        ]
        return {
            "source": "claude",
            "origin": "codexbar_cache",
            "provider": "claude",
            "plan": cb_parsed.get("plan") or plan,
            "five_hour_pct": cb_parsed["five_hour_pct"],
            "weekly_pct": cb_parsed["weekly_pct"],
            "five_hour_resets_at": cb_parsed["five_hour_resets_at"],
            "weekly_resets_at": cb_parsed["weekly_resets_at"],
            "resets_at": cb_parsed["resets_at"],
            "extra_windows": cb_parsed["extra_windows"],
            "source_time": cb_parsed["source_time"],
            "observed_at": format_iso_precise(now),
            "age_minutes": cb_parsed["age_minutes"],
            "stale": cb_parsed["stale"],
            "cache_file": cb_parsed["cache_file"],
            "warnings": warnings,
        }
    if cb_err:
        fallback_notes.append(cb_err)

    raise QuotaError(
        "Could not read Claude quota: " + "; ".join(fallback_notes),
        kind=live_error_kind or "unavailable",
    )


# ---------------------------------------------------------------------------
# Antigravity local RPC quota (GetUserStatus on 127.0.0.1)
# ---------------------------------------------------------------------------

def _resolve_antigravity_daemon_dir(override=None):
    if override is not None:
        return Path(override)
    env_dir = os.environ.get("GEMINI_DAEMON_DIR")
    if env_dir:
        return Path(env_dir)
    return Path.home() / ".gemini" / "antigravity" / "daemon"


def find_antigravity_hub(daemon_dir, *, is_alive=None):
    """Locate the best hub_*.json (prefer live PID, then newest mtime).

    Returned dict holds httpPort/csrfToken and MUST stay internal to this module.
    """
    check_alive = is_alive if is_alive is not None else is_pid_alive
    root = Path(daemon_dir)
    if not root.is_dir():
        return None
    candidates = []
    try:
        entries = list(root.iterdir())
    except OSError:
        return None

    for entry in entries:
        if not _HUB_FILE_RE.match(entry.name):
            continue
        try:
            if entry.is_symlink() or not entry.is_file():
                continue
            data = json.loads(entry.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                continue
            port = data.get("httpPort")
            csrf = data.get("csrfToken")
            if type(port) is not int or port < 1 or port > 65535:
                continue
            if not isinstance(csrf, str) or not csrf.strip():
                continue
            pid = data.get("pid")
            live = bool(type(pid) is int and pid > 0 and check_alive(pid))
            mtime = entry.stat().st_mtime
            candidates.append((live, mtime, {"httpPort": port, "csrfToken": csrf, "pid": pid}))
        except (OSError, ValueError, RecursionError):
            continue

    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return candidates[0][2]


def fetch_antigravity_status(hub, *, timeout=ANTIGRAVITY_HTTP_TIMEOUT, http_opener=None):
    """POST GetUserStatus to local Antigravity language server without leaking port or CSRF."""
    port = hub["httpPort"]
    csrf = hub["csrfToken"]
    url = f"http://127.0.0.1:{port}{ANTIGRAVITY_RPC_PATH}"
    request = urllib.request.Request(
        url,
        data=b"{}",
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-codeium-csrf-token": csrf,
        },
        method="POST",
    )
    opener = (
        http_opener
        if http_opener is not None
        else urllib.request.build_opener(NoRedirect(), urllib.request.ProxyHandler({}))
    )
    try:
        with opener.open(request, timeout=float(timeout)) as response:
            status = getattr(response, "status", 200)
            if status != 200:
                raise QuotaError(
                    f"Antigravity quota RPC rejected (HTTP {status}). Restart Antigravity and try again.",
                    kind="rpc_rejected",
                )
            raw = response.read()
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", errors="replace")
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise QuotaError("Antigravity RPC response is not a JSON object.", kind="invalid_response")
            return data
    except QuotaError:
        raise
    except urllib.error.HTTPError as exc:
        code = getattr(exc, "code", "unknown")
        try:
            exc.close()
        except Exception:
            pass
        raise QuotaError(
            f"Antigravity quota RPC rejected (HTTP {code}). Restart Antigravity and try again.",
            kind="rpc_rejected",
        ) from None
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError):
        raise QuotaError(
            "Could not reach local Antigravity language server. Antigravity may be closed or restarting.",
            kind="rpc_unreachable",
        ) from None
    except (ValueError, UnicodeError, RecursionError):
        raise QuotaError(
            "Antigravity RPC response could not be parsed as JSON.",
            kind="invalid_response",
        ) from None


def _normalize_antigravity_pool_id(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value.lower() if POOL_ID.fullmatch(value) else None


def _antigravity_model_pool(cfg, quota_info, model_id, pool_map):
    for fields in (quota_info, cfg):
        for key in _ANTIGRAVITY_POOL_FIELDS:
            pool_id = _normalize_antigravity_pool_id(fields.get(key))
            if pool_id is not None:
                return pool_id

    pool_id = _normalize_antigravity_pool_id(pool_map.get(model_id))
    if pool_id is not None:
        return pool_id
    model_key = model_id.strip().lower()
    if model_key.startswith(("gemini-", "hydrogen-")):
        return "gemini"
    if model_key.startswith("claude-"):
        return "claude-agy"
    # Keep one printable bucket per model outside the provider pool ID namespace.
    return "unmapped:" + urllib.parse.quote(model_id, safe="", errors="surrogatepass")


def extract_antigravity_pools(status, *, pool_map=None):
    """Extract quota summaries, preferring pool IDs from quotaInfo and then the model config.

    pool_map optionally maps exact model IDs to pool IDs when the provider gives no valid ID.
    """
    user_status = status.get("userStatus") if isinstance(status, dict) else None
    cascade = user_status.get("cascadeModelConfigData") if isinstance(user_status, dict) else None
    cfgs = cascade.get("clientModelConfigs") if isinstance(cascade, dict) else None
    if not isinstance(cfgs, list):
        raise QuotaError("Antigravity response does not contain model quota configs.", kind="invalid_response")

    by_pool = {}
    if pool_map is None:
        pool_map = {}
    for cfg in cfgs:
        if not isinstance(cfg, dict):
            continue
        model_id = cfg.get("modelId")
        quota_info = cfg.get("quotaInfo")
        if not isinstance(model_id, str) or not model_id.strip() or not isinstance(quota_info, dict):
            continue
        rf = _finite_number(quota_info.get("remainingFraction"))
        if rf is None or rf < 0.0 or rf > 1.0:
            continue
        rt_dt = _parse_iso_optional(quota_info.get("resetTime"))
        rt_iso = format_iso_precise(rt_dt) if rt_dt is not None else None
        pool_name = _antigravity_model_pool(cfg, quota_info, model_id, pool_map)
        entry = by_pool.get(pool_name)
        if entry is None:
            entry = {
                "pool": pool_name,
                "models": [],
                "remaining_fraction": rf,
                "used_pct": round((1.0 - rf) * 100.0, 1),
                "reset_time": rt_iso,
            }
            by_pool[pool_name] = entry
        entry["models"].append(model_id)
        if rf < entry["remaining_fraction"]:
            entry["remaining_fraction"] = rf
            entry["used_pct"] = round((1.0 - rf) * 100.0, 1)
            entry["reset_time"] = rt_iso

    if not by_pool:
        raise QuotaError("Antigravity response contained no readable pool quotas.", kind="empty_response")

    return [by_pool[k] for k in sorted(by_pool)]


def read_antigravity(
    daemon_dir, now, *, is_alive=None, http_opener=None, timeout=ANTIGRAVITY_HTTP_TIMEOUT, pool_map=None,
):
    """Read local Antigravity quota, with optional model-to-pool mappings for unreported pool IDs."""
    hub = find_antigravity_hub(daemon_dir, is_alive=is_alive)
    if hub is None:
        raise QuotaError(
            "Antigravity appears closed or unavailable (no hub file found). Start Antigravity and try again.",
            kind="unavailable",
        )
    status = fetch_antigravity_status(hub, timeout=timeout, http_opener=http_opener)
    pools = extract_antigravity_pools(status, pool_map=pool_map)
    warnings = []
    for pool in pools:
        reset = _parse_iso_optional(pool["reset_time"])
        if reset is not None and reset <= now:
            pool.update(used_pct=None, remaining_fraction=None)
            label = "five_hour" if pool["pool"] == "gemini" else f"{pool['pool']} five_hour"
            warnings.append(_reset_warning(label, pool["reset_time"]))
    gemini_pool = next((p for p in pools if p["pool"] == "gemini"), None)
    now_iso = format_iso_precise(now)

    five_hour_pct = gemini_pool["used_pct"] if gemini_pool is not None else None
    five_hour_resets_at = gemini_pool["reset_time"] if gemini_pool is not None else None
    return {
        "source": "antigravity",
        "origin": "local_rpc",
        "provider": "gemini",
        "five_hour_pct": five_hour_pct,
        "weekly_pct": None,
        "five_hour_resets_at": five_hour_resets_at,
        "weekly_resets_at": None,
        "resets_at": five_hour_resets_at if five_hour_pct is not None else None,
        "source_time": now_iso,
        "observed_at": now_iso,
        "pools": pools,
        "supported_windows": ["five_hour"],
        "warnings": warnings,
    }


def find_agy():
    """The client, also when a hook or an app started us without the PATH of the user's shell."""
    return shutil.which("agy") or shutil.which("agy", path=str(Path.home() / ".local" / "bin"))


def read_antigravity_usage(home, now):
    """Read the quota of the login in a separate home folder. The client asks no model for this."""
    command = [find_agy() or "agy", "usage", "--json"]
    try:
        result = subprocess.run(command, env={**os.environ, "HOME": str(home)}, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=AGY_USAGE_TIMEOUT)
        result.check_returncode()
        groups = json.loads(result.stdout.decode("utf-8"))["command"]["data"]["groups"]
        buckets = {bucket["id"]: bucket for group in groups for bucket in group["buckets"]}
        windows = {}
        warnings = []
        resets = []
        for window, name in (("five_hour", "gemini-5h"), ("weekly", "gemini-weekly")):
            bucket = buckets[name]
            left = _finite_number(bucket["remaining_fraction"])
            if left is None or not 0 <= left <= 1:
                raise ValueError("invalid remaining fraction")
            reset = None if bucket.get("disabled") else _parse_iso_optional(bucket.get("reset_time"))
            pct = round((1 - left) * 100, 1)
            reset_iso = format_iso_precise(reset) if reset is not None else None
            if reset is not None:
                if reset <= now:
                    warnings.append(_reset_warning(window, reset_iso))
                    pct = None
                else:
                    resets.append(reset)
            windows[window] = pct, reset_iso
    except (OSError, ValueError, LookupError, TypeError, AttributeError, RecursionError,
            subprocess.SubprocessError) as err:
        raise QuotaError("Could not read this Gemini login. Run `agy login` with its folder as HOME.",
                         kind="unavailable") from err
    now_iso = format_iso_precise(now)
    five_pct, five_reset = windows["five_hour"]
    return {
        "source": "antigravity",
        "origin": "agy_usage",
        "provider": "gemini",
        **{f"{window}_pct": pct for window, (pct, _) in windows.items()},
        **{f"{window}_resets_at": reset for window, (_, reset) in windows.items()},
        "resets_at": format_iso_precise(min(resets)) if resets else None,
        "source_time": now_iso,
        "observed_at": now_iso,
        "pools": [{"pool": "gemini", "models": [], "used_pct": five_pct,
                   "remaining_fraction": round(1 - five_pct / 100, 3) if five_pct is not None else None,
                   "reset_time": five_reset}],
        "supported_windows": ["five_hour", "weekly"],
        "warnings": warnings,
    }


def read_gemini_login(now, daemon_dir=None):
    """Read the login in use. The client knows both quotas and needs no app. The app knows the five-hour one."""
    folder = _resolve_antigravity_daemon_dir(daemon_dir)
    if daemon_dir is not None or os.environ.get("GEMINI_DAEMON_DIR"):
        return read_antigravity(folder, now)
    client = find_agy()
    if client:
        try:
            return read_antigravity_usage(Path.home(), now)
        except QuotaError:
            pass
    try:
        return read_antigravity(folder, now)
    except QuotaError as err:
        advice = "Run `agy login`" if client else "Install the `agy` client and run `agy login`"
        raise QuotaError(f"Could not read the Gemini quota. {advice}, or start Antigravity.", kind=err.kind) from err


def _renew_claude_login(home):
    """An access token lasts hours. Claude Code renews it when it shows /usage, which asks no model."""
    command = [shutil.which("claude") or "claude", "-p", "/usage", "--no-session-persistence"]
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(home)} if home else None
    try:
        subprocess.run(command, env=env, cwd=home or Path.home(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=CLAUDE_RENEW_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        pass  # The next reading tells what is wrong.


def _read_claude_account(home, now):
    options = {"named_account": True, "credentials_path": home / ".credentials.json" if home else None}
    try:
        reading = read_claude(now, **options)
        if reading["origin"] == "oauth_api":
            return reading
    except QuotaError as err:
        if err.kind != "auth_missing":
            raise
    _renew_claude_login(home)
    return read_claude(now, **options)


def read_account(workspace, key, now):
    """Read one listed account, also when another one is in use."""
    entry = accounts.find(workspace, key)
    if entry is None:
        raise QuotaError(f"Unknown account {key}.", kind="unavailable")
    home = accounts.home_of(workspace, entry)
    if key.startswith("claude:"):
        reading = _read_claude_account(home, now)
    elif home:
        reading = read_antigravity_usage(home, now)
    else:
        reading = read_gemini_login(now)
    return {**reading, "provider": key}


# ---------------------------------------------------------------------------
# Manual reading
# ---------------------------------------------------------------------------

def _validate_manual_pct(value, field_name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise QuotaError(f"{field_name} must be a finite number between 0 and 100 (got {value!r}).")
    val = float(value)
    if not math.isfinite(val) or val < 0.0 or val > 100.0:
        raise QuotaError(f"{field_name} must be between 0 and 100 (got {value!r}).")
    out = round(val, 2)
    return 0.0 if out == 0.0 else out


def _validate_manual_provider(raw):
    if not isinstance(raw, str) or not raw.strip():
        raise QuotaError("--provider must be a non-empty pool or model identifier.")
    text = raw.strip()
    if text.startswith("_") or any(ord(ch) < 32 or ord(ch) == 127 or ch == "|" for ch in text):
        raise QuotaError(f"Invalid --provider identifier: {raw!r}.")
    key = normalize_state_key(text)
    if not key or key == "unknown" or key.startswith("_") or not (LANE_ID.fullmatch(key) or POOL_ID.fullmatch(key)):
        raise QuotaError(f"Invalid --provider identifier: {raw!r}.")
    return key


def _validate_manual_note(note):
    if note is None:
        return None
    if not isinstance(note, str):
        raise QuotaError("--note must be a string.")
    cleaned = note.strip()
    if len(cleaned) > MAX_NOTE_LEN or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise QuotaError(f"--note must be a single-line string (<= {MAX_NOTE_LEN} chars).")
    return cleaned or None


def read_manual(
    provider,
    *,
    five_hour=None,
    weekly=None,
    five_hour_resets=None,
    weekly_resets=None,
    note=None,
    now,
):
    """Validate and construct a manual quota reading for any pool."""
    pool_key = _validate_manual_provider(provider)
    if five_hour is None and weekly is None:
        raise QuotaError("Manual reading requires at least one of --five-hour or --weekly.")

    five_pct = _validate_manual_pct(five_hour, "--five-hour") if five_hour not in (None, _UNKNOWN_PCT) else None
    week_pct = _validate_manual_pct(weekly, "--weekly") if weekly not in (None, _UNKNOWN_PCT) else None
    clean_note = _validate_manual_note(note)

    warnings = []
    five_r = None
    week_r = None
    future = []
    if five_hour_resets is not None:
        dt = parse_iso_utc(five_hour_resets, "--five-hour-resets")
        five_r = format_iso_precise(dt)
        if dt > now:
            future.append(five_r)
        else:
            five_pct = None
            warnings.append(_reset_warning("five_hour", five_r))
    if weekly_resets is not None:
        dt = parse_iso_utc(weekly_resets, "--weekly-resets")
        week_r = format_iso_precise(dt)
        if dt > now:
            future.append(week_r)
        else:
            week_pct = None
            warnings.append(_reset_warning("weekly", week_r))

    now_iso = format_iso_precise(now)
    return {
        "source": "manual",
        "provider": pool_key,
        "five_hour_pct": five_pct,
        "weekly_pct": week_pct,
        "five_hour_resets_at": five_r,
        "weekly_resets_at": week_r,
        "resets_at": min(future) if future else None,
        "source_time": now_iso,
        "observed_at": now_iso,
        "updated_windows": [window for window, pct in zip(QUOTA_WINDOWS, (five_hour, weekly)) if pct is not None],
        "note": clean_note,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Rendering and state application
# ---------------------------------------------------------------------------

def render_text(reading):
    def part(label, pct, resets):
        pct_text = f"{pct:g}%" if pct is not None else "unknown"
        return f"{label} {pct_text}" + (f" (resets {resets})" if resets else "")

    source = reading["source"]
    if source == "manual":
        note_part = f" · note {reading['note']}" if reading.get("note") else ""
        pieces = [
            part(label, reading[f"{window}_pct"], reading[f"{window}_resets_at"])
            for window, label in (("five_hour", "5h"), ("weekly", "weekly"))
            if window in reading["updated_windows"]
        ]
        pieces.append(f"observed {reading['observed_at']}{note_part}")
        return f"{reading['provider']} (manual): " + " · ".join(pieces)

    if source == "claude":
        origin = reading.get("origin", "oauth_api")
        plan_part = f", {reading['plan']}" if reading.get("plan") else ""
        pieces = [
            part("5h", reading["five_hour_pct"], reading["five_hour_resets_at"]),
            part("weekly", reading["weekly_pct"], reading["weekly_resets_at"]),
        ]
        for extra_name, extra in (reading.get("extra_windows") or {}).items():
            pieces.append(part(extra_name, extra.get("pct"), extra.get("resets_at")))
        pieces.append(f"observed {reading['observed_at']}")
        return f"{reading.get('provider', 'claude')} ({origin}{plan_part}): " + " · ".join(pieces)

    if source == "antigravity":
        pool_parts = []
        for p in reading.get("pools") or []:
            reset_str = f" (resets {p['reset_time']})" if p.get("reset_time") else ""
            if p["used_pct"] is None:
                pool_parts.append(f"{p['pool']} unknown{reset_str}")
            else:
                rem_pct = p["remaining_fraction"] * 100.0
                pool_parts.append(
                    f"{p['pool']} {p['used_pct']:g}% used ({rem_pct:.1f}% left{reset_str}, {len(p['models'])} models)"
                )
        provider = reading.get("provider", "gemini")
        label = "antigravity" if provider == "gemini" else provider
        return f"{label}: " + " · ".join(pool_parts) + f" · observed {reading['observed_at']}"

    origin = reading.get("origin")
    if origin == "codexbar_cache":
        acct = f" [{reading['account']}]" if reading.get("account") else ""
        stamp = reading.get("source_time") or "unknown"
        return (
            f"codex (codexbar{acct}): "
            f"{part('5h', reading['five_hour_pct'], reading['five_hour_resets_at'])} · "
            f"{part('weekly', reading['weekly_pct'], reading['weekly_resets_at'])} · "
            f"snapshot {stamp} · observed {reading['observed_at']}"
        )

    return (
        f"{reading['source']}: "
        f"{part('5h', reading['five_hour_pct'], reading['five_hour_resets_at'])} · "
        f"{part('weekly', reading['weekly_pct'], reading['weekly_resets_at'])} · "
        f"log {reading['source_time']} · observed {reading['observed_at']}"
    )


def render_all_text(summary):
    lines = []
    for name in ("codex", "claude", "antigravity"):
        item = summary["sources"][name]
        if item["ok"]:
            lines.append(render_text(item["reading"]))
        else:
            lines.append(f"{name}: unavailable ({item['error']})")
    return "\n".join(lines)


def _merge_note_fragment(existing, prefix, fragment):
    fragments = []
    if isinstance(existing, str):
        fragments = [f.strip() for f in existing.split(NOTE_SEPARATOR) if f.strip()]
    fragments = [f for f in fragments if not f.startswith(prefix)]
    fragments.append(fragment)
    return NOTE_SEPARATOR.join(fragments)


def merge_note(existing, source_time):
    """Replace an earlier 'codex log ...' fragment, keep other fragments, join with ' · '."""
    return _merge_note_fragment(existing, NOTE_PREFIX, f"{NOTE_PREFIX}{source_time}")


def state_path_for(workspace):
    return Path(workspace) / WORKSPACE_STATE


def load_state(path):
    """Read an existing provider-state.json; refuse symlinks, missing files, and non-objects."""
    if path.is_symlink() or path.parent.is_symlink():
        raise QuotaError(f"Refusing to read or write provider state through symlink: {path}")
    if not path.exists():
        raise QuotaError(
            f"{path} does not exist; not creating it. Create the workspace state first "
            f"(first-run bootstrap), then run with --write again."
        )
    if path.is_dir():
        raise QuotaError(f"Provider state path is a directory: {path}")
    try:
        state = json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, RecursionError) as err:
        raise QuotaError(f"Invalid JSON in {path}: {err}") from err
    if not isinstance(state, dict):
        raise QuotaError("provider-state.json must contain a JSON object keyed by pool name.")
    return state


def _find_or_create_pool_entry(state, target_pool):
    key = next(
        (
            k
            for k, v in state.items()
            if k not in RESERVED_STATE_KEYS
            and isinstance(k, str)
            and isinstance(v, dict)
            and normalize_state_key(k) == target_pool
        ),
        None,
    )
    if key is None:
        key = target_pool
        state[key] = {"status": "up"}
    return key, state[key]


def _switch_codex_account(state, pool, entry, reading):
    """Keep calibration and active reservations bound to the identity that earned them."""
    old, new = entry.get("account"), reading.get("account")
    if not old or old == new:
        return False
    if not new or reading.get("account_inferred"):
        # The current login cannot establish who produced an older, unlabelled log.
        raise QuotaError(f"Cannot verify the Codex account change for {pool}. Use an account-specific reading.")
    now = _parse_iso_optional(reading.get("observed_at")) or datetime.now(timezone.utc)
    if any((snap["pool"] == pool or pool in snap.get("reservations", {})) and not _expired_pending(snap, now)
           for snap in parse_pending(state).values()):
        raise QuotaError(
            f"Codex account changed for {pool} with outstanding reservations. "
            "Finish the prior account's units or use a separate pool key."
        )
    # An expired unit can still hold a sample that waits for its removal. It belongs to the former account.
    if isinstance(state.get(PENDING_KEY), dict):
        _mark_unverified_codex_pending(state[PENDING_KEY], pool)

    # Only the key being rebound loses its former account's learned rates.
    calibration = state.get(CALIBRATION_KEY)
    if isinstance(calibration, dict):
        for section in ("pools", "lanes"):
            rates = calibration.get(section)
            if isinstance(rates, dict):
                for key in list(rates):
                    if normalize_state_key(key.split("/", 1)[0]) == pool:
                        del rates[key]
    reading.setdefault("warnings", []).append(f"Codex account changed for {pool}. Starting fresh quota estimates.")
    return True


def _precedes_account_binding(entry, reading):
    """True when another account's reading was taken before the entry was last written."""
    old, new = entry.get("account"), reading.get("account")
    if not old or not new or old == new:
        return False
    stored = _parse_iso_optional(entry.get("observed_at"))
    read = _parse_iso_optional(reading.get("observed_at"))
    return stored is not None and read is not None and read < stored


def _keep_window(entry, reading, window):
    """Compare measurement times under the state lock, independently for each counter."""
    if f"{window}_pct" not in entry:
        return False
    previous = entry[f"{window}_pct"]
    observed = entry.get(f"{window}_observed_at", entry.get("observed_at"))
    fallback = observed if f"{window}_observed_at" in entry else entry.get("source_time", observed)
    old = _parse_iso_optional(entry.get(f"{window}_source_time", fallback))
    old_read = _parse_iso_optional(observed)
    if old is None or (old_read and old > old_read):
        return False

    stale = entry.get(f"{window}_source_stale", entry.get("source_stale"))
    read = _parse_iso_optional(reading.get("observed_at"))
    new = _parse_iso_optional(reading.get("source_time", reading["observed_at"]))
    if new is None:
        return not stale
    if new < old:
        return True
    if read is not None and new > read and previous is not None:
        return True  # A time in the future proves nothing, so it cannot replace a dated counter.
    if stale:
        return False
    if new > old or previous is None:
        return False
    if read is not None and old_read is not None and read < old_read:
        return True  # An earlier read of the same measurement finished later.
    # Tied counters can be reread, including an explicit clear or an expired period.
    current = reading[f"{window}_pct"]
    if current is None:
        return False
    return isinstance(previous, (int, float)) and current < previous


def _mark_unverified_codex_pending(pending, target_pool):
    """Invalidate overlap baselines shared with work dispatched before account binding."""
    target_key = normalize_state_key(target_pool)
    groups = []
    unverified_ids = set()
    for snap in pending.values():
        if not isinstance(snap, dict):
            continue
        pool = snap.get("pool")
        reservations = snap.get("reservations")
        matches = (isinstance(pool, str) and normalize_state_key(pool) == target_key) or (
            isinstance(reservations, dict)
            and any(isinstance(key, str) and normalize_state_key(key) == target_key for key in reservations)
        )
        if matches:
            snap["account_unverified"] = True
        overlaps = snap.get("window_overlaps")
        window_groups = list(overlaps.values()) if isinstance(overlaps, dict) else []
        window_groups.append(snap.get("overlap"))
        for group in window_groups:
            if not isinstance(group, dict):
                continue
            group_id = group.get("id")
            if matches:
                group["unverified"] = True
                if isinstance(group_id, str):
                    unverified_ids.add(group_id)
            if isinstance(group_id, str):
                groups.append((group_id, group))
    for group_id, group in groups:
        if group_id in unverified_ids:
            group["unverified"] = True


def _belongs_to_earlier_period(entry, window, reading):
    """True when the stored percentage was measured before the period that a new reset time ends."""
    now = parse_iso_utc(reading["observed_at"])
    period = QUOTA_PERIODS[window]
    old_reset = _parse_iso_optional(entry.get(f"{window}_resets_at"))
    if old_reset and old_reset <= now:
        return True
    measured = _parse_iso_optional(_quota_observation(entry, window)["source_time"])
    new_reset = _parse_iso_optional(reading[f"{window}_resets_at"])
    if measured is None:
        return False
    # Without a stored reset time, the period ends at the latest one full period after the measurement.
    return (not old_reset and measured + period <= now) or (new_reset is not None and measured < new_reset - period)


def apply_reading(state, reading):
    """Update the target pool's quota and reconcile Codex account attribution."""
    source = reading.get("source")
    target_pool = reading.get("provider") or "codex"
    updated_windows = QUOTA_WINDOWS
    if source == "antigravity":
        pools = reading.get("pools") or []
        if not any(p.get("pool") == "gemini" for p in pools):
            raise QuotaError("Antigravity response has no gemini pool; provider-state.json not updated.")
        updated_windows = tuple(reading.get("supported_windows", ("five_hour",)))
    elif source == "manual":
        updated_windows = reading["updated_windows"]

    _key, entry = _find_or_create_pool_entry(state, target_pool)
    prior_account = entry.get("account")
    if source == "codex" and _precedes_account_binding(entry, reading):
        reading["ignored_windows"] = sorted(updated_windows)
        reading["write_skipped"] = True
        reading.setdefault("warnings", []).append(
            f"{target_pool}: kept the quota of the account measured later than this reading."
        )
        return state
    switched = source == "codex" and _switch_codex_account(state, target_pool, entry, reading)
    ignored = set() if switched else {window for window in updated_windows if _keep_window(entry, reading, window)}
    if ignored and source == "codex" and reading.get("account") and not prior_account:
        raise QuotaError(f"Cannot attribute the prior {target_pool} quota to this account. Refresh its counters.")
    if ignored:
        reading["ignored_windows"] = sorted(ignored)
        reading.setdefault("warnings", []).append(
            f"{target_pool}: kept existing {', '.join(sorted(ignored))} quota over older or conflicting data."
        )
        updated_windows = tuple(window for window in updated_windows if window not in ignored)
        if not updated_windows:
            reading["write_skipped"] = True
            return state
    metadata = {
        "observed_at": reading["observed_at"],
        "source_time": reading.get("source_time"),
        "source_stale": bool(reading.get("stale")),
        "origin": reading.get("origin") or source,
    }
    now = _parse_iso_optional(reading["observed_at"])
    for window in QUOTA_WINDOWS:
        pct_key = f"{window}_pct"
        reset_key = f"{window}_resets_at"
        if window in updated_windows:
            stored_reset = _parse_iso_optional(entry.get(reset_key, entry.get("resets_at")))
            entry[pct_key] = reading[pct_key]
            if source != "manual" or reading[reset_key] is not None or not (stored_reset and now and stored_reset > now):
                entry[reset_key] = reading[reset_key]
            elif reset_key not in entry:
                entry[reset_key] = entry["resets_at"]
            for field, value in metadata.items():
                entry[f"{window}_{field}"] = value
        elif pct_key in entry:
            # The legacy flat fields describe the last read. Snapshot them before
            # refreshing them so an untouched window keeps its own provenance.
            preserve_window_metadata(entry, window)
        if (window not in updated_windows and window not in ignored
                and source == "manual" and reading.get(reset_key) is not None):
            if entry.get(pct_key) is not None and _belongs_to_earlier_period(entry, window, reading):
                # The stored percentage belongs to the period that ended. A new reset time cannot renew it.
                reading.setdefault("warnings", []).append(
                    f"{target_pool}: {reset_key} not updated, because {pct_key} has not been measured since the last reset."
                )
                continue
            entry[reset_key] = reading[reset_key]

    supported_windows = entry.get("supported_windows")
    if source == "antigravity":
        entry["supported_windows"] = list(updated_windows)
    elif source == "manual" and target_pool.partition(":")[0] == "gemini":
        if not isinstance(supported_windows, list):
            note = entry.get("note")
            if isinstance(note, str) and ANTIGRAVITY_NOTE_PREFIX in note:
                supported_windows = ["five_hour"]
        if isinstance(supported_windows, list):
            entry["supported_windows"] = [
                window for window in QUOTA_WINDOWS if window in supported_windows or window in updated_windows
            ]

    entry["resets_at"] = reading["resets_at"]
    if source == "manual" or ignored:
        observed = parse_iso_utc(reading["observed_at"])
        supported = entry.get("supported_windows", QUOTA_WINDOWS)
        if not isinstance(supported, list):
            supported = QUOTA_WINDOWS
        reset_times = [
            reset for window in supported
            if (reset := _parse_iso_optional(entry.get(f"{window}_resets_at"))) is not None
            and reset > observed
        ]
        entry["resets_at"] = format_iso_precise(min(reset_times)) if reset_times else None
    stored_read = _parse_iso_optional(entry.get("observed_at"))
    if not (stored_read and now and stored_read > now):
        # The entry's own time is its latest read. A delayed partial write must not move it back.
        entry.update(metadata)
    if source == "codex":
        new_account = reading.get("account")
        if new_account is not None:
            entry["account"] = new_account
            pending = state.get("_pending")
            if new_account and not prior_account and isinstance(pending, dict):
                _mark_unverified_codex_pending(pending, target_pool)
        else:
            entry.pop("account", None)
        if reading.get("origin") == "codexbar_cache":
            stamp = reading.get("source_time") or reading["observed_at"]
            entry["note"] = _merge_note_fragment(entry.get("note"), "codexbar ", f"codexbar {stamp}")
        else:
            entry["note"] = merge_note(entry.get("note"), reading["source_time"])
    elif source == "claude":
        origin = reading.get("origin") or "oauth_api"
        stamp = reading.get("source_time") or reading["observed_at"]
        extra_bits = [
            f"{k} {v['pct']:g}%"
            for k, v in (reading.get("extra_windows") or {}).items()
            if v.get("pct") is not None
        ]
        extra_suffix = f" ({', '.join(extra_bits)})" if extra_bits else ""
        entry["note"] = _merge_note_fragment(
            entry.get("note"),
            CLAUDE_NOTE_PREFIX,
            f"{CLAUDE_NOTE_PREFIX}{origin} {stamp}{extra_suffix}",
        )
    elif source == "antigravity":
        entry["note"] = _merge_note_fragment(
            entry.get("note"),
            ANTIGRAVITY_NOTE_PREFIX,
            f"{ANTIGRAVITY_NOTE_PREFIX} " + ("(weekly unread; single window GetUserStatus)"
                                          if updated_windows == ("five_hour",) else "(agy usage)"),
        )
    elif reading.get("note") is not None:
        entry["note"] = reading["note"]
    return state


def read_all(
    now,
    *,
    codex_home,
    selected=None,
    explicit_codex_home=False,
    codex_account=None,
    codex_pool=None,
    claude_credentials=None,
    claude_observation=None,
    claude_json=None,
    codexbar_cache=None,
    antigravity_daemon_dir=None,
    antigravity_home=None,
):
    """Run codex, claude, and antigravity independently without one failure crashing others."""
    sources = {}
    warnings = []

    def run_one(name, fn):
        try:
            reading = fn()
            if selected and reading["provider"] in selected:
                reading["provider"] = selected[reading["provider"]]
            sources[name] = {"ok": True, "reading": reading}
            for w in reading.get("warnings") or []:
                warnings.append(f"[{name}] {w}")
        except (QuotaError, ValueError, OSError) as err:
            sources[name] = {
                "ok": False,
                "error_kind": getattr(err, "kind", "error"),
                "error": str(err),
            }

    run_one(
        "codex",
        lambda: read_codex(
            codex_home,
            now,
            account=codex_account,
            codexbar_cache=codexbar_cache if (codexbar_cache is not None and not explicit_codex_home) else None,
            explicit_codex_home=explicit_codex_home,
            pool=codex_pool,
            codexbar_shared=True,
        ),
    )
    run_one(
        "claude",
        lambda: read_claude(
            now,
            named_account=bool(selected and "claude" in selected),
            credentials_path=claude_credentials,
            observation=claude_observation,
            claude_json_path=claude_json,
            codexbar_cache_path=codexbar_cache,
            codexbar_shared=True,
        ),
    )
    run_one(
        "antigravity",
        lambda: (read_antigravity_usage(antigravity_home, now)
                 if antigravity_home and antigravity_daemon_dir is None
                 else read_gemini_login(now, antigravity_daemon_dir)),
    )

    return {
        "source": "all",
        "observed_at": format_iso_precise(now),
        "sources": sources,
        "written_pools": [],
        "warnings": warnings,
    }


def _parse_pct_arg(raw):
    if raw.strip().lower() == "unknown":
        return _UNKNOWN_PCT
    try:
        val = float(raw)
    except ValueError as err:
        raise argparse.ArgumentTypeError(f"invalid percentage: {raw!r}") from err
    if not math.isfinite(val) or val < 0.0 or val > 100.0:
        raise argparse.ArgumentTypeError(f"percentage must be between 0 and 100 (got {raw!r})")
    return val


def build_parser():
    parser = argparse.ArgumentParser(
        description=DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--source", choices=SOURCES, default="codex", help="Quota source (default: codex).")
    parser.add_argument(
        "--codex-home",
        default=None,
        help="Codex home directory holding sessions/ (default: $CODEX_HOME or ~/.codex; codex/all).",
    )
    parser.add_argument(
        "--codex-account",
        default=None,
        metavar="ID",
        help="Select a Codex account ID. Defaults to the account in an explicitly selected Codex home when known (codex/all).",
    )
    parser.add_argument(
        "--codex-pool",
        default=None,
        metavar="POOL",
        help="Target a named codex-<seat> pool with --codex-home or --codex-account (codex/all).",
    )
    parser.add_argument(
        "--claude-credentials",
        default=None,
        metavar="PATH",
        help="Override path to Claude OAuth credentials JSON (default: $CLAUDE_CONFIG_DIR/.credentials.json or ~/.claude/.credentials.json).",
    )
    parser.add_argument(
        "--claude-observation",
        default=None,
        metavar="JSON_OR_PATH",
        help="Optional Claude usage observation as JSON string or file path (fallback ahead of ~/.claude.json).",
    )
    parser.add_argument(
        "--claude-json",
        default=None,
        metavar="PATH",
        help="Override path to ~/.claude.json cachedUsageUtilization fallback.",
    )
    parser.add_argument(
        "--codexbar-cache",
        default=None,
        metavar="PATH",
        help="Override path to CodexBar snapshot cache JSON (codex/claude/all).",
    )
    parser.add_argument(
        "--antigravity-daemon-dir",
        default=None,
        metavar="DIR",
        help="Override Antigravity daemon directory containing hub_*.json (default: $GEMINI_DAEMON_DIR or ~/.gemini/antigravity/daemon).",
    )
    parser.add_argument(
        "--provider",
        default=None,
        help="Target pool or model key for --source manual (e.g. claude, gemini, deepseek, codex).",
    )
    parser.add_argument(
        "--five-hour",
        type=_parse_pct_arg,
        default=None,
        metavar="PCT|unknown",
        help="Five-hour usage from 0 to 100, or unknown to clear it. Omit to keep it (manual).",
    )
    parser.add_argument(
        "--weekly",
        type=_parse_pct_arg,
        default=None,
        metavar="PCT|unknown",
        help="Weekly usage from 0 to 100, or unknown to clear it. Omit to keep it (manual).",
    )
    parser.add_argument(
        "--five-hour-resets",
        default=None,
        metavar="ISO",
        help="Optional five-hour reset timestamp in ISO-8601 UTC (--source manual).",
    )
    parser.add_argument(
        "--weekly-resets",
        default=None,
        metavar="ISO",
        help="Optional weekly reset timestamp in ISO-8601 UTC (--source manual).",
    )
    parser.add_argument(
        "--note",
        default=None,
        metavar="TEXT",
        help="Optional single-line note to store with the reading (--source manual).",
    )
    parser.add_argument("--format", choices=("text", "json"), default="text", help="Output format (default: text).")
    parser.add_argument(
        "--write",
        action="store_true",
        help="Update the pool's quota measurements and their source metadata in "
        "<workspace>/.orchestration/provider-state.json. The file must already exist.",
    )
    parser.add_argument("--workspace", default=".", help="Workspace root for --write (default: .).")
    parser.add_argument("--now", default=None, help="Override the reading time (ISO 8601 UTC); for tests.")
    return parser


def share_codex(workspace, state, now):
    import shared_quota

    try:
        shared_quota.share_readings(workspace, state, now)
    except (OSError, ValueError):
        print("Warning: could not share the Codex reading.", file=sys.stderr)


def main(argv=None):
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        now = parse_iso_utc(args.now, "--now") if args.now else datetime.now(timezone.utc)
    except ValueError as err:
        parser.error(str(err))

    manual_flags_used = any(
        val is not None
        for val in (
            args.provider,
            args.five_hour,
            args.weekly,
            args.five_hour_resets,
            args.weekly_resets,
            args.note,
        )
    )
    codex_flags_used = any(val is not None for val in (args.codex_home, args.codex_account, args.codex_pool))
    claude_flags_used = any(
        val is not None
        for val in (args.claude_credentials, args.claude_observation, args.claude_json)
    )
    agy_flags_used = args.antigravity_daemon_dir is not None

    if args.source == "manual":
        if codex_flags_used or claude_flags_used or agy_flags_used or args.codexbar_cache is not None:
            parser.error("Source-specific flags (--codex-*, --claude-*, --codexbar-cache, --antigravity-*) cannot be used with --source manual.")
        if not args.provider:
            parser.error("--provider is required with --source manual.")
        if args.five_hour is None and args.weekly is None:
            parser.error("--source manual requires at least one of --five-hour or --weekly.")
    else:
        if manual_flags_used:
            parser.error(
                "--provider, --five-hour, --weekly, --five-hour-resets, --weekly-resets, "
                "and --note require --source manual."
            )
        if args.source == "codex" and (claude_flags_used or agy_flags_used):
            parser.error("--claude-* and --antigravity-* flags cannot be used with --source codex.")
        if args.source == "claude" and (codex_flags_used or agy_flags_used):
            parser.error("--codex-* and --antigravity-* flags cannot be used with --source claude.")
        if args.source == "antigravity" and (codex_flags_used or claude_flags_used or args.codexbar_cache is not None):
            parser.error("--codex-*, --claude-*, and --codexbar-cache flags cannot be used with --source antigravity.")

    codex_home = args.codex_home or os.environ.get("CODEX_HOME") or str(Path.home() / ".codex")
    explicit_codex_home = args.codex_home is not None or bool(os.environ.get("CODEX_HOME"))
    if args.codex_pool is not None:
        args.codex_pool = args.codex_pool.lower()
        if not args.codex_pool.startswith("codex-") or not CODEX_SEAT_ID.fullmatch(args.codex_pool[len("codex-"):]):
            parser.error("--codex-pool must be a codex-<seat> pool ID.")
        if not explicit_codex_home and args.codex_account is None:
            parser.error("--codex-pool requires --codex-home, CODEX_HOME, or --codex-account.")

    try:
        entries = accounts.load(args.workspace) if args.source != "codex" else {}
        selected = accounts.selections(entries)
        if args.claude_credentials is None and "claude" in selected and args.source in ("all", "claude"):
            home = accounts.home_of(args.workspace, entries["claude"])
            if home:
                args.claude_credentials = home / ".credentials.json"
        agy_home = accounts.home_of(args.workspace, entries.get("gemini", {}))
        path = None
        if args.write:
            path = state_path_for(args.workspace)
            load_state(path)  # Validate before collecting, then reload under the mutex.

        if args.source == "all":
            summary = read_all(
                now,
                selected=selected,
                codex_home=codex_home,
                explicit_codex_home=explicit_codex_home,
                codex_account=args.codex_account,
                codex_pool=args.codex_pool,
                claude_credentials=args.claude_credentials,
                claude_observation=args.claude_observation,
                claude_json=args.claude_json,
                codexbar_cache=args.codexbar_cache,
                antigravity_daemon_dir=args.antigravity_daemon_dir,
                antigravity_home=agy_home,
            )
            any_ok = any(item["ok"] for item in summary["sources"].values())
            write_errors = []
            if args.write and any_ok:
                with state_lock(path):
                    state = load_state(path)
                    written = []
                    for name in ("codex", "claude", "antigravity"):
                        item = summary["sources"][name]
                        if not item["ok"]:
                            continue
                        reading = item["reading"]
                        count = len(reading.setdefault("warnings", []))
                        try:
                            apply_reading(state, reading)
                        except QuotaError as err:
                            item.update(ok=False, write_ok=False, error=str(err), error_kind=err.kind)
                            summary["warnings"].append(f"[{name}] {err}")
                            write_errors.append((name, err))
                        else:
                            item["write_ok"] = True
                            summary["warnings"].extend(f"[{name}] {w}" for w in reading["warnings"][count:])
                            if not reading.get("write_skipped"):
                                written.append(reading.get("provider", name))
                    if written:
                        _write_json_atomic(path, state)
                        summary["written_pools"] = written
                        share_codex(args.workspace, state, now)

            if args.format == "json":
                print(json.dumps(summary, indent=2, ensure_ascii=True))
            else:
                print(render_all_text(summary))
            for warning in summary["warnings"]:
                print(f"read_quota: warning: {warning}", file=sys.stderr)
            if args.write and summary["written_pools"]:
                print(
                    f"read_quota: updated {path} ({', '.join(summary['written_pools'])})",
                    file=sys.stderr,
                )
            if args.write and write_errors:
                names = ", ".join(name for name, _err in write_errors)
                print(f"read_quota: write failed for {names}.", file=sys.stderr)
                return 1
            if not any_ok:
                print("read_quota: all quota sources failed.", file=sys.stderr)
                return 1
            return 0

        if args.source == "manual":
            reading = read_manual(
                args.provider,
                five_hour=args.five_hour,
                weekly=args.weekly,
                five_hour_resets=args.five_hour_resets,
                weekly_resets=args.weekly_resets,
                note=args.note,
                now=now,
            )
        elif args.source == "claude":
            reading = read_claude(
                now,
                named_account="claude" in selected,
                credentials_path=args.claude_credentials,
                observation=args.claude_observation,
                claude_json_path=args.claude_json,
                codexbar_cache_path=args.codexbar_cache,
            )
        elif args.source == "antigravity":
            reading = (read_antigravity_usage(agy_home, now) if agy_home and args.antigravity_daemon_dir is None
                       else read_gemini_login(now, args.antigravity_daemon_dir))
        else:
            reading = read_codex(
                codex_home,
                now,
                account=args.codex_account,
                codexbar_cache=args.codexbar_cache,
                explicit_codex_home=explicit_codex_home,
                pool=args.codex_pool,
            )

        if selected:
            reading["provider"] = account_scope(reading["provider"], selected)
        if args.write:
            with state_lock(path):
                state = apply_reading(load_state(path), reading)
                if not reading.get("write_skipped"):
                    _write_json_atomic(path, state)
                    if args.source == "codex":
                        share_codex(args.workspace, state, now)
    except (QuotaError, ValueError, OSError) as err:
        if args.source == "codex" and args.format == "json":
            print(json.dumps({"error_kind": getattr(err, "kind", "error"), "error": str(err)}))
        print(f"read_quota: {err}", file=sys.stderr)
        return 1

    if args.format == "json":
        print(json.dumps(reading, indent=2, ensure_ascii=True))
    else:
        print(render_text(reading))
    for warning in reading["warnings"]:
        print(f"read_quota: warning: {warning}", file=sys.stderr)
    if args.write and not reading.get("write_skipped"):
        print(f"read_quota: updated {path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
