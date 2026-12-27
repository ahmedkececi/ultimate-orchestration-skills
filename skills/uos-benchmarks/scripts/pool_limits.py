#!/usr/bin/env python3
"""Protect or close a quota pool for delegated work. The coordinator's own session is never affected.

  pool_limits.py --workspace . protect claude [--hours 5]   use the pool only when no other lane can do the work
  pool_limits.py --workspace . close claude [--hours 5]     send the pool no delegated work at all
  pool_limits.py --workspace . unprotect|open [claude]      end it for one pool, or for all
  pool_limits.py --workspace . status
"""

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from catalogs import _configure_stdio, safe_output, workspace_path, write_atomic
from state_lock import state_lock

LIMITS_FILE = Path(".orchestration/pool-limits.json")
MODES = {"protect": "protected", "close": "closed"}
ENDS = {"unprotect": "protect", "open": "close"}
MAX_HOURS = 24 * 7


def _load(path):
    """Return {pool: {"mode": protect|close, "until": ISO end time or None}}."""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("expected an object")
        for pool, entry in data.items():
            if not isinstance(entry, dict) or entry.keys() != {"mode", "until"} or entry["mode"] not in MODES:
                raise ValueError(f"{pool} needs a mode and an end time")
            if entry["until"] is not None and datetime.fromisoformat(entry["until"]).tzinfo is None:
                raise ValueError(f"{pool} needs a time with a timezone")
    except (ValueError, TypeError, RecursionError) as error:
        raise ValueError(f"Invalid {LIMITS_FILE}: {error}") from error
    return data


def _active(data, now):
    return {pool: entry for pool, entry in data.items()
            if entry["until"] is None or datetime.fromisoformat(entry["until"]) > now}


def read_limits(workspace, now):
    """Return {pool: mode} for the limits that apply at this time."""
    return {pool: entry["mode"] for pool, entry in _active(_load(Path(workspace) / LIMITS_FILE), now).items()}


def main(argv=None):
    _configure_stdio()
    from resolve_lanes import _parse_pool_id  # It imports this module.

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("action", choices=(*MODES, *ENDS, "status"))
    parser.add_argument("pools", nargs="*", help="claude, chatgpt (or codex), gemini, deepseek or a configured pool.")
    parser.add_argument("--hours", type=float, help="End the limit after this many hours.")
    args = parser.parse_args(argv)
    if args.action in MODES and not args.pools:
        parser.error(f"Name the pool to {args.action}.")
    if args.action == "status" and args.pools:
        parser.error("status takes no pool.")
    if args.hours is not None and (args.action not in MODES or not 0 < args.hours <= MAX_HOURS):
        parser.error(f"--hours goes with protect or close and must be above 0 and at most {MAX_HOURS}.")
    try:
        workspace = workspace_path(args.workspace)
        path = safe_output(workspace, LIMITS_FILE)
        pools = [_parse_pool_id(pool, "pool") for pool in args.pools]
        now = datetime.now(timezone.utc)
        if args.action == "status":
            data = _active(_load(path), now)
        else:
            with state_lock(path):
                data = _active(_load(path), now)
                if args.action in MODES:
                    if args.action == "protect":
                        for pool in pools:
                            if data.get(pool, {}).get("mode") == "close":
                                raise ValueError(f"Pool '{pool}' is closed. Run open {pool} first.")
                    until = (now + timedelta(hours=args.hours)).isoformat(timespec="seconds") if args.hours else None
                    data.update({pool: {"mode": args.action, "until": until} for pool in pools})
                else:
                    data = {pool: entry for pool, entry in data.items()
                            if entry["mode"] != ENDS[args.action] or (pools and pool not in pools)}
                write_atomic(path, json.dumps(data, indent=2, sort_keys=True) + "\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"Pool limit failed: {error}\n")
    if not data:
        print("No pool is protected or closed. Lanes are chosen by score and headroom.")
    for pool, entry in sorted(data.items()):
        print(f"{MODES[entry['mode']].capitalize()}: {'chatgpt' if pool == 'codex' else pool} "
              f"({'until ' + entry['until'] if entry['until'] else 'until you turn it off'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
