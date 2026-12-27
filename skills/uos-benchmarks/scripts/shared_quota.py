#!/usr/bin/env python3
"""Share quota reservations between projects on this computer.

Take the project state lock first, then enter transaction(workspace). No shared
operation takes a project lock, so two projects cannot wait on each other.
Reconcile against the locked pending IDs, add others() to local totals, then
reserve before writing the project snapshot. Each change is saved immediately.
An error must stop dispatch. Only a missing file means sharing is off.
"""

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
from tempfile import NamedTemporaryFile
from threading import local

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import accounts
from catalogs import _configure_stdio
import resolve_lanes
from state_lock import state_lock


FINISHED_TTL = timedelta(hours=6)
ALIAS = accounts.ALIAS
PROJECT = re.compile(r"[0-9a-f]{16}")
NOTICE = "Other computers and the provider's web page are not visible."
_local = local()


def _path():
    override = os.environ.get("ORCHESTRATION_SHARED_QUOTA")
    if override:
        return Path(override).expanduser()
    root = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(root).expanduser() / "uos" / "shared-quota.json"


def _pool(pool):
    pool = pool.lower()
    if accounts.named(pool):
        return pool
    if pool.startswith(("codex:", "codex-")) and resolve_lanes.CODEX_SEAT_ID.fullmatch(pool[6:]):
        return "codex:" + pool[6:]
    return resolve_lanes._parse_pool_id(pool, "pool")


def _account(data, project, pool, workspace):
    pool = _pool(pool)
    if pool in accounts.POOLS:
        selected = accounts.selections(accounts.load(workspace))
        if pool in selected:
            return selected[pool]
    alias = data["aliases"].get(project, {}).get(pool)
    return f"{pool}:{alias}" if alias else pool


def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _reservation_id(project, unit_id):
    return project + ":" + _digest(resolve_lanes._validate_unit_id(unit_id))


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate shared quota key.")
    return result


def _validate(data):
    if data.keys() != {"version", "salt", "aliases", "reservations"}:
        raise ValueError("Invalid shared quota fields.")
    if type(data["version"]) is not int or data["version"] != 1:
        raise ValueError("Unsupported shared quota version.")
    if not re.fullmatch(r"[0-9a-f]{32}", data["salt"]):
        raise ValueError("Invalid shared quota salt.")
    for project, aliases in data["aliases"].items():
        if not PROJECT.fullmatch(project):
            raise ValueError("Invalid project key.")
        for pool, alias in aliases.items():
            if _pool(pool) != pool or ":" in pool or not ALIAS.fullmatch(alias):
                raise ValueError("Invalid account alias.")
    for rid, item in data["reservations"].items():
        if item.keys() != {"account", "project", "five_hour_pct", "weekly_pct", "created", "expires", "status"}:
            raise ValueError("Invalid reservation fields.")
        if not re.fullmatch(r"[0-9a-f]{16}:[0-9a-f]{64}", rid) or rid[:16] != item["project"]:
            raise ValueError("Invalid reservation ID.")
        pool, sep, alias = item["account"].partition(":")
        seat = pool == "codex" and alias == alias.lower() and resolve_lanes.CODEX_SEAT_ID.fullmatch(alias)
        if _pool(pool) != pool or (sep and not seat and not ALIAS.fullmatch(alias)):
            raise ValueError("Invalid reservation account.")
        for field in ("five_hour_pct", "weekly_pct"):
            resolve_lanes._validate_pct_value(item[field], field)
        created = datetime.fromisoformat(item["created"])
        expires = datetime.fromisoformat(item["expires"])
        if created.tzinfo is None or expires.tzinfo is None or item["status"] not in ("reserved", "started", "finished"):
            raise ValueError("Invalid reservation time or status.")
        if item["status"] == "finished":
            valid = created <= expires - FINISHED_TTL < created + resolve_lanes.PENDING_TTL
        else:
            valid = expires == created + resolve_lanes.PENDING_TTL
        if not valid:
            raise ValueError("Invalid reservation expiry.")


def _exists(path):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(mode) or (os.name != "nt" and stat.S_IMODE(mode) != 0o600):
        raise ValueError("Shared quota requires a regular file with mode 0600.")
    return True


@contextmanager
def _store(workspace=None, *, create=False):
    if hasattr(_local, "store"):
        if workspace is not None and Path(workspace).resolve() != _local.workspace:
            raise ValueError("Shared quota transaction belongs to a different project.")
        yield _local.store
        return
    path = _path()
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Shared quota cannot use a symlink.")
    if not create and not _exists(path):
        yield path, None, None
        return
    if create:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt" and stat.S_IMODE(path.parent.stat().st_mode) != 0o700:
        raise ValueError("Shared quota needs a private directory with mode 0700.")
    with state_lock(path):
        data = project = None
        if _exists(path):
            try:
                fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                with os.fdopen(fd, encoding="utf-8") as handle:
                    data = json.load(handle, object_pairs_hook=_unique)
                _validate(data)
            except (AttributeError, TypeError, RecursionError, OverflowError) as error:
                raise ValueError("Invalid shared quota file.") from error
            if workspace is not None:
                project = _digest(str(Path(workspace).resolve()) + data["salt"])[:16]
        yield path, data, project


def _save(path, data):
    _validate(data)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            json.dump(data, handle, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
            handle.close()
            os.chmod(temp, 0o600)
            if path.is_symlink():
                raise ValueError("Shared quota cannot use a symlink.")
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def is_enabled():
    with _store() as (_, data, _):
        return data is not None


@contextmanager
def transaction(workspace):
    """Keep the shared lock across checks, reservations and the local write."""
    if hasattr(_local, "store"):
        raise ValueError("Shared quota transactions cannot nest.")
    with _store(workspace) as store:
        _local.workspace = Path(workspace).resolve()
        _local.store = store
        try:
            yield store[1] is not None
        finally:
            del _local.store
            del _local.workspace


def _prune(records, now):
    for rid, item in list(records.items()):
        if datetime.fromisoformat(item["expires"]) <= now:
            del records[rid]


def others(workspace, pool, now, *, source_time=None):
    """Return five_hour and weekly percentages and units outside this project."""
    totals = {"five_hour": 0.0, "weekly": 0.0, "units": 0}
    with _store(workspace) as (path, data, project):
        if data is None:
            return totals
        account = _account(data, project, pool, workspace)
        records = data["reservations"]
        count = len(records)
        now = resolve_lanes._evaluation_time(now)
        source = resolve_lanes._evaluation_time(source_time) if source_time is not None else None
        _prune(records, now)
        if len(records) != count:
            _save(path, data)
        for item in records.values():
            if item["account"] != account or item["project"] == project:
                continue
            # Only this caller's reading covers the finished unit. Other projects may be behind.
            if item["status"] == "finished" and source is not None:
                finished = datetime.fromisoformat(item["expires"]) - FINISHED_TTL
                if finished < source <= now:
                    continue
            totals["five_hour"] += item["five_hour_pct"]
            totals["weekly"] += item["weekly_pct"]
            totals["units"] += 1
    totals["five_hour"] = round(totals["five_hour"], 4)
    totals["weekly"] = round(totals["weekly"], 4)
    return totals


def reserve(workspace, pool, unit_id, five_hour_pct, weekly_pct, now=None):
    """Save a unit's margin-adjusted amounts once and return its reservation ID."""
    with _store(workspace) as (path, data, project):
        if data is None:
            return None
        now = resolve_lanes._evaluation_time(now)
        rid = _reservation_id(project, unit_id)
        amounts = {
            "account": _account(data, project, pool, workspace),
            "five_hour_pct": resolve_lanes._validate_pct_value(five_hour_pct, "five_hour_pct"),
            "weekly_pct": resolve_lanes._validate_pct_value(weekly_pct, "weekly_pct"),
        }
        records = data["reservations"]
        _prune(records, now)
        if rid in records:
            if any(records[rid][key] != value for key, value in amounts.items()):
                raise ValueError("Conflicting shared reservation.")
            return rid
        records[rid] = {
            **amounts, "project": project, "status": "reserved",
            "created": now.isoformat(), "expires": (now + resolve_lanes.PENDING_TTL).isoformat(),
        }
        _save(path, data)
        return rid


def update(workspace, unit_id, status, now=None):
    """Mark a unit started or finished. Pass its completion time as now."""
    with _store(workspace) as (path, data, project):
        if data is None:
            return
        item = data["reservations"].get(_reservation_id(project, unit_id))
        if item is None or item["status"] == status:
            return
        now = resolve_lanes._evaluation_time(now)
        if status not in ("started", "finished") or item["status"] == "finished":
            raise ValueError("Invalid reservation status change.")
        if not datetime.fromisoformat(item["created"]) <= now < datetime.fromisoformat(item["expires"]):
            raise ValueError("Reservation is not active at this time.")
        item["status"] = status
        if status == "finished":
            item["expires"] = (now + FINISHED_TTL).isoformat()
        _save(path, data)


def release(workspace, unit_id):
    """Release a cancelled unit."""
    with _store(workspace) as (path, data, project):
        if data is not None and data["reservations"].pop(_reservation_id(project, unit_id), None):
            _save(path, data)


def reconcile(workspace, own_pending_ids):
    """Remove reservations left by a failed local write before dispatch."""
    with _store(workspace) as (path, data, project):
        if data is None:
            return
        keep = {_reservation_id(project, uid) for uid in own_pending_ids}
        records = data["reservations"]
        count = len(records)
        for rid, item in list(records.items()):
            if item["project"] == project and item["status"] == "reserved" and rid not in keep:
                del records[rid]
        if len(records) != count:
            _save(path, data)


def _status(data, now):
    accounts = {}
    if data is not None:
        for item in data["reservations"].values():
            if datetime.fromisoformat(item["expires"]) <= now:
                continue
            account = accounts.setdefault(item["account"], {"five_hour_pct": 0, "weekly_pct": 0, "projects": {}})
            account["five_hour_pct"] += item["five_hour_pct"]
            account["weekly_pct"] += item["weekly_pct"]
            project = account["projects"].setdefault(item["project"], {"units": 0, "age_seconds": 0})
            project["units"] += 1
            age = now - datetime.fromisoformat(item["created"])
            project["age_seconds"] = max(project["age_seconds"], int(age.total_seconds()))
    for account in accounts.values():
        account["five_hour_pct"] = round(account["five_hour_pct"], 4)
        account["weekly_pct"] = round(account["weekly_pct"], 4)
    return {"enabled": data is not None, "accounts": accounts, "notice": NOTICE}


def _print_status(report, output_format):
    if output_format == "json":
        print(json.dumps(report, indent=2, sort_keys=True))
        return
    print("Shared quota is enabled." if report["enabled"] else "Shared quota is disabled.")
    for key, account in sorted(report["accounts"].items()):
        print(f"{key} reserved {account['five_hour_pct']:g}% over five hours and {account['weekly_pct']:g}% weekly.")
        for project, counts in sorted(account["projects"].items()):
            unit = "unit" if counts["units"] == 1 else "units"
            print(f"  {project}  {counts['units']} {unit}, oldest {counts['age_seconds']}s")
    print(NOTICE)


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Share quota reservations on this computer.")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("enable", help="Create the private quota file.")
    commands.add_parser("disable", help="Archive the quota file.")
    mapping = commands.add_parser("map", help="Use a different login for this project.")
    mapping.add_argument("--workspace", type=Path, required=True)
    mapping.add_argument("--pool", required=True)
    mapping.add_argument("--account", required=True)
    status = commands.add_parser("status", help="Show active reservations.")
    status.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    workspace = getattr(args, "workspace", None)
    try:
        with _store(workspace, create=args.action == "enable") as (path, data, project):
            if args.action == "enable":
                if data is None:
                    _save(path, {"version": 1, "salt": secrets.token_hex(16), "aliases": {}, "reservations": {}})
                print("Shared quota is enabled.")
            elif args.action == "disable":
                if data is not None:
                    path.rename(path.with_name(f"{path.name}.{secrets.token_hex(8)}.disabled"))
                print("Shared quota is disabled.")
            elif args.action == "map":
                if data is None:
                    raise ValueError("Enable shared quota first.")
                if not args.workspace.is_dir():
                    raise ValueError("Workspace directory does not exist.")
                if not ALIAS.fullmatch(args.account):
                    raise ValueError("Use 1 to 32 lowercase letters, digits or hyphens for the account.")
                pool = _pool(args.pool)
                if accounts.named(pool):
                    raise ValueError("A named account already has its own key.")
                if ":" in pool:
                    raise ValueError("A named Codex account already has its own key.")
                data["aliases"].setdefault(project, {})[pool] = args.account
                _save(path, data)
                print("Account alias saved.")
            else:
                _print_status(_status(data, datetime.now(timezone.utc)), args.format)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Shared quota failed: {error}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
