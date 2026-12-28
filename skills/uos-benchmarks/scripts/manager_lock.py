"""Single-manager claim/lock helper for .orchestration/manager-lock.json (zero dependencies)."""

import argparse
from datetime import datetime, timedelta, timezone
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from state_lock import serialized_write  # noqa: E402
from resolve_lanes import (  # noqa: E402
    format_iso_precise,
    format_iso_utc,
    parse_iso_utc,
)


WORKSPACE_LOCK = Path(".orchestration/manager-lock.json")
CLAIMS_DIR = Path(".orchestration/manager-claims")
CLAIM_FILE_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,80}\.claim")
MAX_CLAIM_FILE_BYTES = 256
LOCK_VERSION = 1
DEFAULT_TTL_MINUTES = 30
MAX_WHO_LEN = 128
TOKEN_BYTES = 8

DESCRIPTION = """Guard a workspace against concurrent orchestration managers.

Stores a local, git-ignored manager claim in <workspace>/.orchestration/manager-lock.json.
At session start run:
  python3 -I .../manager_lock.py status
  python3 -I .../manager_lock.py claim --who <label>

`claim` creates a random per-session token and saves it in a private file under
.orchestration/manager-claims/ (a directory that git-ignores itself). It prints only the
path (`claim file: <path>`; `claim_file` in JSON), never the token. Pass
`--claim-file <path>` to `heartbeat` (when updating the checkpoint), to `release` (at
handoff or session end), and to `claim` when renewing. `--token <hex>` still works for
claims made by an earlier version; `claim --show-token` prints the token on request.

`--who` is a human-readable label (main loop + short session hint) shown in `status`
and refusal messages; `--who` alone never counts as the same holder. A `claim` while
a fresh claim exists is refused with exit code 2 unless the caller passes its own
claim file (renewal) or `--force` (only with explicit operator approval). `heartbeat`
and `release` require the matching claim file (exit code 2 otherwise; `release --force`
is allowed with operator approval). An expired claim can be taken by anyone without a
claim file. A new session (even of the same model) must never use another session's file;
if `claim` is refused, stop and ask the operator.
"""


class LockError(Exception):
    """Operational or validation error while accessing the manager lock."""


def lock_path_for(workspace="."):
    return Path(workspace) / WORKSPACE_LOCK


def _validate_who(who):
    if not isinstance(who, str):
        raise LockError("--who must be a non-empty single-line string.")
    cleaned = who.strip()
    if (
        not cleaned
        or len(cleaned) > MAX_WHO_LEN
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned)
    ):
        raise LockError(f"--who must be a non-empty single-line string (<= {MAX_WHO_LEN} chars).")
    return cleaned


def _validate_ttl(ttl_minutes):
    if type(ttl_minutes) is not int or ttl_minutes < 1:
        raise LockError(f"--ttl-minutes must be a positive integer (got {ttl_minutes!r}).")
    _expiry(datetime.now(timezone.utc), ttl_minutes)
    return ttl_minutes


def _expiry(heartbeat_dt, ttl_minutes):
    try:
        return heartbeat_dt + timedelta(minutes=ttl_minutes)
    except OverflowError as err:
        raise LockError(f"Manager lock TTL is too large: {ttl_minutes} minutes.") from err


def _generate_token(exclude=None):
    token = secrets.token_hex(TOKEN_BYTES)
    while exclude is not None and token == exclude:
        token = secrets.token_hex(TOKEN_BYTES)
    return token


def _tokens_match(provided, stored):
    if not isinstance(provided, str) or not isinstance(stored, str):
        return False
    p = provided.strip()
    s = stored.strip()
    if not p or not s:
        return False
    # compare_digest accepts only ASCII strings, so compare the bytes.
    return hmac.compare_digest(p.encode("utf-8", "surrogatepass"), s.encode("utf-8", "surrogatepass"))


def _resolve_now(now=None):
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, str):
        return parse_iso_utc(now, "--now")
    if isinstance(now, datetime):
        return now.astimezone(timezone.utc) if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    raise LockError(f"Invalid now timestamp: {now!r}")


def _check_workspace(workspace):
    ws = Path(workspace)
    if not ws.exists() or not ws.is_dir():
        raise LockError(f"Workspace directory does not exist: {ws}")
    return ws


def _check_no_symlink(lock_path):
    if lock_path.is_symlink() or lock_path.parent.is_symlink():
        raise LockError(f"Refusing to access manager lock through symlink: {lock_path}")


def _write_json_atomic(path, payload):
    from shared_quota import write_file

    _check_no_symlink(path)
    write_file(path, payload)  # The private store sets mode 0600 before replacing the file.


def _load_lock(lock_path):
    _check_no_symlink(lock_path)
    if not lock_path.exists():
        return None
    if lock_path.is_dir():
        raise LockError(f"Manager lock path is a directory: {lock_path}")
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, RecursionError) as err:
        raise LockError(f"Invalid JSON in {lock_path}: {err}") from err
    if not isinstance(data, dict):
        raise LockError(f"Manager lock file must contain a JSON object: {lock_path}")

    holder = data.get("holder")
    if not isinstance(holder, str) or not holder.strip():
        raise LockError(f"Manager lock is missing a valid 'holder': {lock_path}")
    ttl = data.get("ttl_minutes", DEFAULT_TTL_MINUTES)
    if type(ttl) is not int or ttl < 1:
        raise LockError(f"Manager lock has invalid 'ttl_minutes': {ttl!r}")

    raw_token = data.get("token")
    if raw_token is not None:
        if not isinstance(raw_token, str) or not raw_token.strip():
            raise LockError(f"Manager lock has invalid 'token': {lock_path}")
        stored_token = raw_token.strip()
    else:
        stored_token = None

    claim_file = data.get("claim_file")
    if claim_file is not None and (
        not isinstance(claim_file, str) or not CLAIM_FILE_RE.fullmatch(claim_file)
    ):
        raise LockError(f"Manager lock has invalid 'claim_file': {lock_path}")

    claimed_raw = data.get("claimed_at")
    heartbeat_raw = data.get("heartbeat_at") or claimed_raw
    if not heartbeat_raw:
        raise LockError(f"Manager lock is missing 'heartbeat_at'/'claimed_at': {lock_path}")
    heartbeat_dt = parse_iso_utc(heartbeat_raw, "heartbeat_at")
    claimed_dt = parse_iso_utc(claimed_raw, "claimed_at") if claimed_raw else heartbeat_dt
    expires_dt = _expiry(heartbeat_dt, ttl)

    return {
        "version": data.get("version", LOCK_VERSION),
        "holder": holder.strip(),
        "claimed_at": format_iso_precise(claimed_dt),
        "heartbeat_at": format_iso_precise(heartbeat_dt),
        "ttl_minutes": ttl,
        "expires_at": format_iso_precise(expires_dt),
        "_token": stored_token,
        "_claim_file": claim_file,
        "_heartbeat_dt": heartbeat_dt,
        "_expires_dt": expires_dt,
    }


def _evaluate_lock(loaded, now_dt):
    if loaded is None:
        return {
            "state": "unlocked",
            "active": False,
            "expired": False,
            "age_minutes": None,
            "remaining_minutes": None,
            "lock": None,
        }
    hb_dt = loaded["_heartbeat_dt"]
    exp_dt = loaded["_expires_dt"]
    age_seconds = max(0.0, (now_dt - hb_dt).total_seconds())
    rem_seconds = (exp_dt - now_dt).total_seconds()
    expired = now_dt >= exp_dt
    age_minutes = round(age_seconds / 60.0, 1)
    remaining_minutes = round(max(0.0, rem_seconds) / 60.0, 1)
    public_lock = {k: v for k, v in loaded.items() if not k.startswith("_")}
    return {
        "state": "expired" if expired else "active",
        "active": not expired,
        "expired": expired,
        "age_minutes": age_minutes,
        "remaining_minutes": remaining_minutes,
        "lock": public_lock,
    }


def _build_payload(holder, claimed_dt, heartbeat_dt, ttl_minutes, token, claim_file=None):
    expires_dt = _expiry(heartbeat_dt, ttl_minutes)
    payload = {
        "version": LOCK_VERSION,
        "holder": holder,
        "token": token,
        "claimed_at": format_iso_precise(claimed_dt),
        "heartbeat_at": format_iso_precise(heartbeat_dt),
        "ttl_minutes": ttl_minutes,
        "expires_at": format_iso_precise(expires_dt),
    }
    if claim_file is not None:
        payload["claim_file"] = claim_file
    return payload


def _claims_dir(workspace):
    directory = Path(workspace) / CLAIMS_DIR
    if directory.is_symlink() or directory.parent.is_symlink():
        raise LockError(f"Refusing to access manager claims through symlink: {directory}")
    return directory


def _write_claim_file(workspace, who, now_dt, token):
    """Save the token in a new owner-only file and return its name."""
    directory = _claims_dir(workspace)
    directory.mkdir(parents=True, exist_ok=True)
    ignore = directory / ".gitignore"
    if not ignore.exists() and not ignore.is_symlink():
        ignore.write_text("*\n", encoding="utf-8")
    slug = re.sub(r"[^a-z0-9]+", "-", who.lower()).strip("-")[:40].strip("-") or "manager"
    # The random part keeps an old session's path from naming a later session's claim.
    base = f"{slug}-{now_dt.strftime('%Y%m%dt%H%M%Sz')}-{secrets.token_hex(4)}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    for attempt in range(1, 100):
        name = f"{base}.claim" if attempt == 1 else f"{base}-{attempt}.claim"
        try:
            fd = os.open(str(directory / name), flags, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(fd, "w", encoding="ascii") as handle:
            handle.write(token + "\n")
        return name
    raise LockError(f"Could not create a new claim file in {directory}")


def _remove_claim_file(workspace, name):
    """Remove a claim file named by the lock; the lock itself is already settled."""
    if name is None:
        return
    try:
        (_claims_dir(workspace) / name).unlink()
    except (LockError, OSError):
        pass


def read_claim_file(path):
    """Return the token saved by `claim`, or None when the file no longer exists."""
    path = Path(path)
    if path.is_symlink() or path.parent.is_symlink():
        raise LockError(f"Refusing to read claim file through symlink: {path}")
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_CLAIM_FILE_BYTES:
        raise LockError(f"Not a manager claim file: {path}")
    token = path.read_bytes().decode("utf-8", "replace").strip()
    if not token:
        raise LockError(f"Manager claim file is empty: {path}")
    return token


def get_status(workspace=".", *, now=None):
    """Inspect the workspace manager lock without modifying it."""
    _check_workspace(workspace)
    now_dt = _resolve_now(now)
    path = lock_path_for(workspace)
    loaded = _load_lock(path)
    info = _evaluate_lock(loaded, now_dt)
    return {
        "action": "status",
        "ok": True,
        "lock_path": str(path),
        "evaluated_at": format_iso_utc(now_dt),
        **info,
    }


def _manager_target(workspace=".", **kwargs):
    _check_workspace(workspace)
    path = lock_path_for(workspace)
    _check_no_symlink(path)
    return path


@serialized_write(_manager_target)
def claim_lock(
    workspace=".",
    *,
    who,
    ttl_minutes=DEFAULT_TTL_MINUTES,
    token=None,
    force=False,
    now=None,
    save_claim=False,
):
    """Acquire or renew the workspace manager lock. Returns (exit_code, result_dict).

    With save_claim, the token is also saved in a claim file and the result names it.
    """
    clean_who = _validate_who(who)
    ttl = _validate_ttl(ttl_minutes)
    now_dt = _resolve_now(now)
    path = lock_path_for(workspace)
    loaded = _load_lock(path)
    info = _evaluate_lock(loaded, now_dt)

    stored_token = loaded.get("_token") if loaded is not None else None
    token_matches = loaded is not None and _tokens_match(token, stored_token)

    if info["active"] and not token_matches and not force:
        holder = info["lock"]["holder"]
        age = info["age_minutes"]
        holder_ttl = info["lock"]["ttl_minutes"]
        expires = info["lock"]["expires_at"]
        has_token = isinstance(token, str) and bool(token.strip())
        reason = (
            "provided claim file or --token does not match active claim"
            if has_token
            else "matching --claim-file required to renew (--who alone does not match)"
        )
        message = (
            f"manager_lock: claim refused — held by '{holder}' "
            f"(age {age:.1f} min, TTL {holder_ttl} min, expires {expires}); {reason}. "
            "Stop and ask the operator; pass --force only with explicit operator approval."
        )
        return 2, {
            "action": "claim",
            "ok": False,
            "refused": True,
            "lock_path": str(path),
            "evaluated_at": format_iso_utc(now_dt),
            "message": message,
            **info,
        }

    renewed = False
    forced = False
    taken_over_from = None

    if info["active"] and token_matches and not force:
        renewed = True
        claimed_dt = parse_iso_utc(loaded["claimed_at"], "claimed_at")
        claim_token = stored_token
    else:
        claimed_dt = now_dt
        claim_token = _generate_token(exclude=stored_token)
        if loaded is not None:
            taken_over_from = loaded["holder"]
            forced = bool(force and info["active"])

    old_file = loaded["_claim_file"] if loaded is not None else None
    claim_file = old_file if renewed else None
    if save_claim and (claim_file is None or not (_claims_dir(workspace) / claim_file).is_file()):
        claim_file = _write_claim_file(workspace, clean_who, now_dt, claim_token)
    payload = _build_payload(clean_who, claimed_dt, now_dt, ttl, claim_token, claim_file)
    try:
        _write_json_atomic(path, payload)
    except (ValueError, OSError) as err:
        if claim_file != old_file:
            _remove_claim_file(workspace, claim_file)
        if isinstance(err, OSError):
            raise
        raise LockError(str(err)) from err
    if old_file != claim_file:
        _remove_claim_file(workspace, old_file)

    return 0, {
        "action": "claim",
        "ok": True,
        "refused": False,
        "renewed": renewed,
        "forced": forced,
        "taken_over_from": taken_over_from,
        "token": claim_token,
        "claim_file": str(_claims_dir(workspace) / claim_file) if claim_file else None,
        "lock_path": str(path),
        "evaluated_at": format_iso_utc(now_dt),
        "state": "active",
        "active": True,
        "expired": False,
        "age_minutes": 0.0,
        "remaining_minutes": float(ttl),
        "lock": payload,
    }


@serialized_write(_manager_target)
def heartbeat_lock(workspace=".", *, who=None, token=None, ttl_minutes=None, now=None):
    """Refresh heartbeat_at on a lock whose stored token matches `--token`. Returns (exit_code, result_dict)."""
    clean_who = _validate_who(who) if who is not None else None
    ttl_override = _validate_ttl(ttl_minutes) if ttl_minutes is not None else None
    now_dt = _resolve_now(now)
    path = lock_path_for(workspace)
    loaded = _load_lock(path)
    if loaded is None:
        label = clean_who or "<label>"
        raise LockError(f"No manager claim exists at {path}; run `claim --who {label}` first.")

    info = _evaluate_lock(loaded, now_dt)
    stored_token = loaded.get("_token")
    if not _tokens_match(token, stored_token):
        holder = info["lock"]["holder"]
        age = info["age_minutes"]
        holder_ttl = info["lock"]["ttl_minutes"]
        has_token = isinstance(token, str) and bool(token.strip())
        reason = "provided claim file or --token does not match" if has_token else "missing or removed claim file"
        message = (
            f"manager_lock: heartbeat refused — {reason}; lock is held by '{holder}' "
            f"(age {age:.1f} min, TTL {holder_ttl} min)."
        )
        return 2, {
            "action": "heartbeat",
            "ok": False,
            "refused": True,
            "lock_path": str(path),
            "evaluated_at": format_iso_utc(now_dt),
            "message": message,
            **info,
        }

    eff_holder = clean_who if clean_who is not None else loaded["holder"]
    eff_ttl = ttl_override if ttl_override is not None else loaded["ttl_minutes"]
    claimed_dt = parse_iso_utc(loaded["claimed_at"], "claimed_at")
    payload = _build_payload(eff_holder, claimed_dt, now_dt, eff_ttl, stored_token, loaded["_claim_file"])
    try:
        _write_json_atomic(path, payload)
    except ValueError as err:
        raise LockError(str(err)) from err

    return 0, {
        "action": "heartbeat",
        "ok": True,
        "refused": False,
        "token": stored_token,
        "lock_path": str(path),
        "evaluated_at": format_iso_utc(now_dt),
        "state": "active",
        "active": True,
        "expired": False,
        "age_minutes": 0.0,
        "remaining_minutes": float(eff_ttl),
        "lock": payload,
    }


@serialized_write(_manager_target)
def release_lock(workspace=".", *, who=None, token=None, force=False, now=None):
    """Release the manager lock if `--token` matches or `--force` is passed. Returns (exit_code, result_dict)."""
    if who is not None:
        _validate_who(who)
    now_dt = _resolve_now(now)
    path = lock_path_for(workspace)
    loaded = _load_lock(path)
    if loaded is None:
        return 0, {
            "action": "release",
            "ok": True,
            "refused": False,
            "released": False,
            "lock_path": str(path),
            "evaluated_at": format_iso_utc(now_dt),
            "state": "unlocked",
            "active": False,
            "expired": False,
            "lock": None,
        }

    info = _evaluate_lock(loaded, now_dt)
    token_matches = _tokens_match(token, loaded.get("_token"))
    if not token_matches and not force:
        holder = info["lock"]["holder"]
        age = info["age_minutes"]
        holder_ttl = info["lock"]["ttl_minutes"]
        has_token = isinstance(token, str) and bool(token.strip())
        reason = "provided claim file or --token does not match" if has_token else "missing or removed claim file"
        message = (
            f"manager_lock: release refused — {reason}; held by '{holder}' "
            f"(age {age:.1f} min, TTL {holder_ttl} min). "
            "Pass --force only with explicit operator approval."
        )
        return 2, {
            "action": "release",
            "ok": False,
            "refused": True,
            "released": False,
            "lock_path": str(path),
            "evaluated_at": format_iso_utc(now_dt),
            "message": message,
            **info,
        }

    _check_no_symlink(path)
    path.unlink(missing_ok=True)
    _remove_claim_file(workspace, loaded["_claim_file"])
    return 0, {
        "action": "release",
        "ok": True,
        "refused": False,
        "released": True,
        "forced": bool(force and not token_matches),
        "released_holder": info["lock"]["holder"],
        "lock_path": str(path),
        "evaluated_at": format_iso_utc(now_dt),
        "state": "unlocked",
        "active": False,
        "expired": False,
        "lock": None,
    }


def render_text(result):
    action = result["action"]
    if action == "status":
        if result["state"] == "unlocked":
            return f"manager_lock: unlocked ({result['lock_path']})"
        lock = result["lock"]
        state_word = "active" if result["active"] else "expired"
        tail = (
            f"expires {lock['expires_at']}"
            if result["active"]
            else f"expired at {lock['expires_at']}"
        )
        return (
            f"manager_lock: {state_word} · holder '{lock['holder']}' · "
            f"age {result['age_minutes']:.1f} min / TTL {lock['ttl_minutes']} min ({tail})"
        )
    if not result["ok"]:
        return result["message"]
    if action == "claim":
        lock = result["lock"]
        extra = ""
        if result.get("renewed"):
            extra = " · renewed"
        elif result.get("taken_over_from"):
            how = "forced takeover" if result.get("forced") else "expired claim replaced"
            extra = f" · {how} from '{result['taken_over_from']}'"
        text = (
            f"manager_lock: claimed by '{lock['holder']}' · "
            f"TTL {lock['ttl_minutes']} min (expires {lock['expires_at']}){extra}"
        )
        if result.get("claim_file"):
            text += f"\nclaim file: {result['claim_file']}"
        if result.get("token"):
            text += f"\ntoken: {result['token']}"
        return text
    if action == "heartbeat":
        lock = result["lock"]
        return (
            f"manager_lock: heartbeat updated for '{lock['holder']}' · "
            f"TTL {lock['ttl_minutes']} min (expires {lock['expires_at']})"
        )
    if action == "release":
        if not result.get("released"):
            return f"manager_lock: already unlocked ({result['lock_path']})"
        return f"manager_lock: released claim for '{result['released_holder']}'"
    return f"manager_lock: {action} ok"


def _without_token(result):
    """Copy a result for display, leaving the session token out."""
    public = {key: value for key, value in result.items() if key != "token"}
    if isinstance(public.get("lock"), dict):
        public["lock"] = {key: value for key, value in public["lock"].items() if key != "token"}
    return public


def _parse_positive_int(raw):
    try:
        val = int(raw)
    except ValueError as err:
        raise argparse.ArgumentTypeError(f"invalid integer: {raw!r}") from err
    if val < 1:
        raise argparse.ArgumentTypeError("value must be >= 1")
    return val


def _add_owner_arguments(parser, claim_file_help):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--claim-file", default=None, help=claim_file_help)
    group.add_argument("--token", default=None, help="Session token, for claims made by an earlier version.")


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--workspace", default=".", help="Workspace root directory (default: .).")
    common.add_argument("--now", default=None, help="Override current UTC time (ISO-8601); for tests.")
    common.add_argument("--format", choices=("text", "json"), default="text", help="Output format (default: text).")

    parser = argparse.ArgumentParser(
        description=DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_claim = subparsers.add_parser("claim", parents=[common], help="Claim or renew manager ownership of the workspace.")
    p_claim.add_argument(
        "--who",
        required=True,
        help="Human-readable manager label (main loop + short session hint, e.g. opus, opus-s1, sol).",
    )
    _add_owner_arguments(p_claim, "Claim file printed by this session's earlier `claim`, to renew it (omit for a new session).")
    p_claim.add_argument(
        "--show-token",
        action="store_true",
        help="Also print the session token (off by default; the claim file is enough).",
    )
    p_claim.add_argument(
        "--ttl-minutes",
        type=_parse_positive_int,
        default=DEFAULT_TTL_MINUTES,
        help=f"Lock TTL in minutes (default: {DEFAULT_TTL_MINUTES}).",
    )
    p_claim.add_argument(
        "--force",
        action="store_true",
        help="Take over an active claim with a new session token (use only when operator approves).",
    )

    p_hb = subparsers.add_parser("heartbeat", parents=[common], help="Refresh heartbeat on an existing claim.")
    p_hb.add_argument(
        "--who",
        default=None,
        help="Optional human-readable manager label.",
    )
    _add_owner_arguments(p_hb, "Claim file printed by `claim` (must match the lock; exit 2 otherwise).")
    p_hb.add_argument(
        "--ttl-minutes",
        type=_parse_positive_int,
        default=None,
        help="Optional new TTL in minutes (default: preserve existing TTL).",
    )

    p_rel = subparsers.add_parser("release", parents=[common], help="Release the manager claim at handoff/end.")
    p_rel.add_argument(
        "--who",
        default=None,
        help="Optional human-readable manager label.",
    )
    _add_owner_arguments(p_rel, "Claim file printed by `claim` (required unless `--force` with operator approval).")
    p_rel.add_argument(
        "--force",
        action="store_true",
        help="Release an active claim without a matching token (use only when operator approves).",
    )

    subparsers.add_parser("status", parents=[common], help="Inspect the current manager claim status.")
    return parser


def _configure_stdio():
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv=None):
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        now_dt = parse_iso_utc(args.now, "--now") if args.now else None
    except ValueError as err:
        parser.error(str(err))

    try:
        token = getattr(args, "token", None)
        if getattr(args, "claim_file", None):
            token = read_claim_file(args.claim_file)
        if args.command == "status":
            code, result = 0, get_status(args.workspace, now=now_dt)
        elif args.command == "claim":
            code, result = claim_lock(
                args.workspace,
                who=args.who,
                ttl_minutes=args.ttl_minutes,
                token=token,
                force=args.force,
                now=now_dt,
                save_claim=True,
            )
        elif args.command == "heartbeat":
            code, result = heartbeat_lock(
                args.workspace,
                who=args.who,
                token=token,
                ttl_minutes=args.ttl_minutes,
                now=now_dt,
            )
        elif args.command == "release":
            code, result = release_lock(
                args.workspace,
                who=args.who,
                token=token,
                force=args.force,
                now=now_dt,
            )
        else:
            parser.error(f"Unknown command: {args.command}")
    except (LockError, ValueError, OSError) as err:
        print(f"manager_lock: {err}", file=sys.stderr)
        return 1

    if not getattr(args, "show_token", False):
        result = _without_token(result)
    if args.format == "json":
        print(json.dumps(result, indent=2, ensure_ascii=True))
        if code != 0 and result.get("message"):
            print(result["message"], file=sys.stderr)
    else:
        stream = sys.stdout if code == 0 else sys.stderr
        print(render_text(result), file=stream)
    return code


if __name__ == "__main__":
    sys.exit(main())
