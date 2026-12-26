#!/usr/bin/env python3
"""Protect a quota pool: the resolver then prefers the other pools while they can do the work.

  protect.py --workspace . on claude [--hours 5]
  protect.py --workspace . off [claude]
  protect.py --workspace . status
"""

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from catalogs import safe_output, workspace_path, write_atomic
from state_lock import state_lock

PROTECTED_FILE = Path(".orchestration/protected-pools.json")
MAX_HOURS = 24 * 7


def _load(path):
    """Return {pool: ISO end time or None}."""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("expected an object")
        for pool, until in data.items():
            if until is not None and datetime.fromisoformat(until).tzinfo is None:
                raise ValueError(f"{pool} needs a time with a timezone")
    except (ValueError, TypeError, RecursionError) as error:
        raise ValueError(f"Invalid {PROTECTED_FILE}: {error}") from error
    return data


def _active(data, now):
    return {pool: until for pool, until in data.items() if until is None or datetime.fromisoformat(until) > now}


def read_protected(workspace, now):
    """Return the pools that are protected at this time."""
    return frozenset(_active(_load(Path(workspace) / PROTECTED_FILE), now))


def main(argv=None):
    from resolve_lanes import _parse_pool_id  # It imports this module.

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("action", choices=("on", "off", "status"))
    parser.add_argument("pools", nargs="*", help="claude, chatgpt (or codex), gemini, deepseek or a configured pool.")
    parser.add_argument("--hours", type=float, help="End the protection after this many hours.")
    args = parser.parse_args(argv)
    if args.action == "on" and not args.pools:
        parser.error("Name the pool to protect.")
    if args.action == "status" and args.pools:
        parser.error("status takes no pool.")
    if args.hours is not None and (args.action != "on" or not 0 < args.hours <= MAX_HOURS):
        parser.error(f"--hours goes with `on` and must be above 0 and at most {MAX_HOURS}.")
    try:
        workspace = workspace_path(args.workspace)
        path = safe_output(workspace, PROTECTED_FILE)
        pools = [_parse_pool_id(pool, "pool") for pool in args.pools]
        now = datetime.now(timezone.utc)
        if args.action == "status":
            data = _active(_load(path), now)
        else:
            with state_lock(path):
                data = _active(_load(path), now)
                if args.action == "on":
                    until = (now + timedelta(hours=args.hours)).isoformat(timespec="seconds") if args.hours else None
                    data.update(dict.fromkeys(pools, until))
                else:
                    data = {pool: until for pool, until in data.items() if pools and pool not in pools}
                write_atomic(path, json.dumps(data, indent=2, sort_keys=True) + "\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"Protect failed: {error}\n")
    if not data:
        print("No pool is protected. Lanes are chosen by score and headroom.")
    for pool, until in sorted(data.items()):
        print(f"Protected: {pool} ({'until ' + until if until else 'until you turn it off'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
