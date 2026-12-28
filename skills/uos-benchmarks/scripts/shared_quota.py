#!/usr/bin/env python3
"""Share quota reservations between projects and linked computers.

Take the project state lock first, then enter transaction(workspace). No shared
operation takes a project lock, so two projects cannot wait on each other.
Reconcile against the locked pending IDs, add others() to local totals, then
reserve before writing the project snapshot. Each change is saved immediately.
A private store error must stop dispatch. Only a missing file means sharing is off.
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
from catalogs import _configure_stdio, fields, rows
import resolve_lanes
from state_lock import state_lock


FINISHED_TTL = timedelta(hours=6)
ALIAS = accounts.ALIAS
PROJECT = re.compile(r"[0-9a-f]{16}")
NOTICE = "Other computers and the provider's web page are not visible."
LATE = "A late sync can let two units start at once. Sharing reduces this risk but cannot prevent it."
OFFLINE = "Other computers are not visible now. Using only this computer's data."
MAX_BYTES = 1024 * 1024
SKEW = timedelta(minutes=5)
ID = re.compile(r"[0-9a-f]{32}")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}")
SNAPSHOT = re.compile(r"(quota|team)-([0-9a-f]{32})\.json")
INVALID = (ValueError, TypeError, AttributeError, KeyError, OverflowError, RuntimeError, OSError)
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
    if pool.startswith("codex:") and ALIAS.fullmatch(pool[6:]):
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
    if "link" in data:
        link = data["link"]
        fields(link, "folder id name readings", "Quota link")
        check_link(link)
        _check_readings(link["readings"], None)
    if data.keys() - {"link"} != {"version", "salt", "aliases", "reservations"}:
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
        _reservation(item)


def _reservation(item):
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


def check_link(link):
    if not Path(link["folder"]).is_absolute() or not ID.fullmatch(link["id"]) or not NAME.fullmatch(link["name"]):
        raise ValueError("Invalid shared folder, ID or name.")


def folder_files(folder, kind):
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("Use an existing folder without symlinks.")
    files = {}
    for path in folder.iterdir():
        match = SNAPSHOT.fullmatch(path.name)
        if match:
            if match[1] != kind:
                raise ValueError("Use separate folders for quota and team work.")
            files[match[2]] = path
    return files


def new_link(folder, name, kind, prior):
    folder = folder.expanduser()
    folder_files(folder, kind)
    folder = folder.resolve()
    if folder in _path().resolve().parents:
        raise ValueError("Keep the private quota file outside the shared folder.")
    if prior and prior["folder"] != str(folder):
        raise ValueError("Leave or unlink the previous folder first.")
    uid = prior["id"] if prior else secrets.token_hex(16)
    link = {"folder": str(folder), "id": uid, "name": name if name is not None else "pc-" + uid[:6]}
    check_link(link)
    return link


def snapshot_path(link, kind):
    folder = Path(link["folder"])
    if folder.is_symlink() or folder.resolve() != folder:
        raise ValueError("Invalid shared folder.")
    return folder / f"{kind}-{link['id']}.json"


def stamp(value, now=None):
    if not re.fullmatch(r"[0-9-]{10}T[0-9:]{8}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})", value):
        raise ValueError("Invalid time.")
    when = resolve_lanes.parse_iso_utc(value)
    if now and when - now > SKEW:
        raise ValueError("Time in the future.")
    return when


def read_snapshot(path, now):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
        raise ValueError("Invalid shared file.")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as stream:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (not hasattr(os, "O_NOFOLLOW") and not os.path.samestat(info, opened)):
            raise ValueError("Shared file changed.")
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Shared file too large.")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    stamp(data["time"], now)
    if not NAME.fullmatch(data["name"]):
        raise ValueError("Invalid name.")
    return data


def _check_readings(readings, now):
    for account, windows in readings.items():
        if account != "codex" and not (account.startswith("codex:") and _pool(account) == account):
            raise ValueError("Invalid Codex account.")
        if not windows or windows.keys() - set(resolve_lanes.QUOTA_WINDOWS):
            raise ValueError("Invalid Codex windows.")
        for item in windows.values():
            fields(item, "pct resets_at observed_at source_time", "Codex window")
            resolve_lanes._validate_pct_value(item["pct"], "pct")
            if not stamp(item["source_time"], now) <= stamp(item["observed_at"], now) < stamp(item["resets_at"]):
                raise ValueError("Invalid reading time.")


def _computer(path, uid, now):
    data = read_snapshot(path, now)
    fields(data, "version id name time reservations readings", "Computer")
    if type(data["version"]) is not int or data["version"] != 1 or data["id"] != uid:
        raise ValueError("Invalid computer.")
    for item in rows(data["reservations"], "Reservations"):
        fields(item, "account five_hour_pct weekly_pct created expires status", "Reservation")
        stamp(item["created"], now)
        expiry = stamp(item["expires"])
        _reservation(item)
        if item["status"] == "finished" and expiry - FINISHED_TTL - now > SKEW:
            raise ValueError("Finish in the future.")
    _check_readings(data["readings"], now)
    return data


def computers(data, now, *, include_self=False, quiet=False):
    if "link" not in data:
        return []
    if hasattr(_local, "computers"):
        return _local.computers
    link = data["link"]
    try:
        files = folder_files(snapshot_path(link, "quota").parent, "quota")
    except INVALID:
        if not quiet:
            print("Warning:", OFFLINE, file=sys.stderr)
        result = None
    else:
        result = []
        for uid, path in files.items():
            if not include_self and uid == link["id"]:
                continue
            try:
                result.append(_computer(path, uid, now))
            except INVALID as error:
                reason = "time in the future" if "in the future" in str(error) else "invalid file"
                if not quiet:
                    print(f"Warning: skipped {path.name} ({reason}).", file=sys.stderr)
    if hasattr(_local, "store"):
        _local.computers = result
    return result


def _windows(state):
    for key, entry in state.items():
        pool = resolve_lanes.normalize_state_key(key)
        if (pool == "codex" or resolve_lanes._is_codex_account(pool)) and isinstance(entry, dict):
            for window in resolve_lanes.QUOTA_WINDOWS:
                yield key, pool, entry, window


def _reading(entry, window, now):
    obs = resolve_lanes._quota_observation(entry, window)
    source = resolve_lanes._quota_time(obs["source_time"])
    read = resolve_lanes._quota_time(entry.get(window + "_observed_at", entry.get("observed_at")))
    reset = resolve_lanes._quota_time(obs["resets_at"])
    if (obs["pct"] is None or not source or not read or not reset or not source <= read <= now < reset
            or entry.get(window + "_source_stale", entry.get("source_stale"))):
        return None
    return {"pct": obs["pct"], "source_time": source.isoformat(), "observed_at": read.isoformat(),
            "resets_at": reset.isoformat()}


def share_readings(workspace, state, now, *, routing=False):
    with _store(workspace) as (path, data, project):
        if not data or "link" not in data or not isinstance(state, dict):
            return state
        readings = data["link"]["readings"]
        changed = False
        for _, pool, entry, window in _windows(state):
            item = _reading(entry, window, now)
            if not item:
                continue
            account = _account(data, project, pool, workspace)
            windows = readings.setdefault(account, {})
            old = windows.get(window)
            if old:
                if stamp(old["source_time"]) > stamp(item["source_time"]):
                    continue
                if not resolve_lanes._window_reset(old, item):
                    item["pct"] = max(item["pct"], old["pct"])
                if item == old:
                    continue
            windows[window] = item
            changed = True
        if changed:
            _save(path, data, now)
        if routing:
            return with_readings(workspace, state, now, data, project, computers(data, now) or [])


def with_readings(workspace, state, now, data, project, peers):
    """Overlay matching counters for routing only. Never write a peer's data back as local."""
    result = dict(state)
    for key, pool, entry, window in _windows(state):
        account = _account(data, project, pool, workspace)
        local = resolve_lanes._quota_observation(entry, window)
        source = resolve_lanes._quota_time(local["source_time"])
        reset = resolve_lanes._quota_time(local["resets_at"])
        if not source or not reset or reset <= now or source > now:
            continue
        own = data["link"]["readings"].get(account, {}).get(window)
        best = []
        if (own and source <= stamp(own["source_time"]) and stamp(own["observed_at"]) <= now < stamp(own["resets_at"])
                and own["pct"] > (local["pct"] or 0) and not resolve_lanes._window_reset(local, own)):
            best.append(own)
        for pc in peers:
            item = pc["readings"].get(account, {}).get(window)
            if (item and source < stamp(item["source_time"]) and stamp(item["observed_at"]) <= now
                    and now < stamp(item["resets_at"]) and not resolve_lanes._window_reset(local, item)):
                best.append(item)
        if best:
            newest = max(best, key=lambda item: stamp(item["source_time"]))
            updated = dict(result[key])
            updated[window + "_pct"] = max([local["pct"] or 0] + [item["pct"] for item in best])
            updated[window + "_source_time"] = newest["source_time"]
            observed = resolve_lanes._quota_time(entry.get(window + "_observed_at", entry.get("observed_at")))
            updated[window + "_observed_at"] = max(observed or source, stamp(newest["observed_at"])).isoformat()
            updated[window + "_source_stale"] = False
            result[key] = updated
    return result


def routing_state(workspace, state, now):
    return share_readings(workspace, state, now, routing=True)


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
            except (AttributeError, TypeError, ValueError, RecursionError, OverflowError) as error:
                raise ValueError("Invalid shared quota file.") from error
            if workspace is not None:
                project = _digest(str(Path(workspace).resolve()) + data["salt"])[:16]
        yield path, data, project


def _save(path, data, now=None):
    _validate(data)
    write_file(path, data)
    if "link" in data:
        _publish(data, now)


def write_file(path, data):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            json.dump(data, handle, indent=2, allow_nan=False)
            handle.write("\n")
            if handle.tell() > MAX_BYTES and SNAPSHOT.fullmatch(path.name):
                raise ValueError("Shared file too large.")
            handle.flush()
            os.fsync(handle.fileno())
            handle.close()
            os.chmod(temp, 0o644 if path.name.startswith("team-") else 0o600)  # Teammates read team files.
            if path.is_symlink():
                raise ValueError("Shared quota cannot use a symlink.")
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def _publish(data, now):
    link = data["link"]
    now = resolve_lanes._evaluation_time(now)
    active = [{k: v for k, v in row.items() if k != "project"} for row in data["reservations"].values()
              if datetime.fromisoformat(row["expires"]) > now]
    try:
        path = snapshot_path(link, "quota")
        folder_files(path.parent, "quota")
        write_file(path, {"version": 1, "id": link["id"], "name": link["name"], "time": now.isoformat(),
                          "reservations": active, "readings": link["readings"]})
    except INVALID:
        print("Warning: could not publish this computer's quota.", file=sys.stderr)


def _unlink(link):
    if link:
        try:
            snapshot_path(link, "quota").unlink(missing_ok=True)
        except INVALID:
            print("Warning: could not remove this computer's file.", file=sys.stderr)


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
            if hasattr(_local, "computers"):
                del _local.computers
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
            _save(path, data, now)
        remote = [item for pc in computers(data, now) or [] for item in pc["reservations"]
                  if datetime.fromisoformat(item["expires"]) > now]
        for item in [*records.values(), *remote]:
            if item["account"] != account or item.get("project") == project:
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
        _save(path, data, now)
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
        _save(path, data, now)


def release(workspace, unit_id, *, cancelled=False):
    """Keep finished work through local cleanup unless it was explicitly cancelled."""
    with _store(workspace) as (path, data, project):
        if data is None:
            return
        rid = _reservation_id(project, unit_id)
        item = data["reservations"].get(rid)
        if item and (cancelled or item["status"] != "finished"):
            del data["reservations"][rid]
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


def remote_records(peers):
    return {f"{pc['id']}:{i}": dict(item, project=pc["id"]) for pc in peers
            for i, item in enumerate(pc["reservations"])}


def _status(data, now):
    accounts = {}
    report = {"enabled": data is not None, "accounts": accounts, "notice": NOTICE}
    if data is not None:
        records = data["reservations"]
        if "link" in data:
            peers = computers(data, now, include_self=True)
            report["computers"] = [{"name": pc["name"], "id": pc["id"],
                                    "age_seconds": max(0, int((now - stamp(pc["time"])).total_seconds()))}
                                   for pc in peers or []]
            remote = [pc for pc in peers or [] if pc["id"] != data["link"]["id"]]
            records = {**records, **remote_records(remote)}
            visibility = OFFLINE if peers is None else f"Linked folder. Other computers visible: {len(remote)}."
            report["notice"] = f"{visibility} The provider's web page is not visible. {LATE}"
        for item in records.values():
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
    return report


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
    for pc in report.get("computers", []):
        print(f"{pc['name']} ({pc['id'][:8]})  file age {pc['age_seconds']}s")
    print(report["notice"])


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Share quota reservations across projects and computers.")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("enable", help="Create the private quota file.")
    commands.add_parser("disable", help="Archive the quota file.")
    link = commands.add_parser("link", help="Share quota through an existing synced folder.")
    link.add_argument("--folder", type=Path, required=True)
    link.add_argument("--name")
    commands.add_parser("unlink", help="Stop sharing across computers.")
    mapping = commands.add_parser("map", help="Use a different login for this project.")
    mapping.add_argument("--workspace", type=Path, required=True)
    mapping.add_argument("--pool", required=True)
    mapping.add_argument("--account", required=True)
    status = commands.add_parser("status", help="Show active reservations.")
    status.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    workspace = getattr(args, "workspace", None)
    try:
        create = args.action in ("enable", "link")
        if args.action == "link" and args.folder.expanduser().resolve() in _path().resolve().parents:
            raise ValueError("Keep the private quota file outside the shared folder.")
        with _store(workspace, create=create) as (path, data, project):
            if create and data is None:
                data = {"version": 1, "salt": secrets.token_hex(16), "aliases": {}, "reservations": {}}
            if args.action == "link":
                prior = data.get("link")
                link = new_link(args.folder, args.name, "quota", prior)
                data["link"] = dict(link, readings=prior["readings"] if prior else {})
                _save(path, data)
                print(f"Linked {link['name']}. {LATE}")
            elif args.action == "unlink":
                if data and "link" in data:
                    link = data.pop("link")
                    _save(path, data)
                    _unlink(link)
                print(NOTICE)
            elif args.action == "enable":
                if not path.exists():
                    _save(path, data)
                print("Shared quota is enabled.")
            elif args.action == "disable":
                if data is not None:
                    path.rename(path.with_name(f"{path.name}.{secrets.token_hex(8)}.disabled"))
                    _unlink(data.get("link"))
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
