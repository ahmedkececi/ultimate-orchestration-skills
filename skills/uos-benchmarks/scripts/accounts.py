#!/usr/bin/env python3
"""Choose one Claude or Gemini login for this project."""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from catalogs import _configure_stdio
from state_lock import state_lock


CONFIG = Path(".orchestration/accounts.json")
POOLS = ("claude", "gemini")
ALIAS = re.compile(r"[a-z0-9-]{1,32}")


def named(key):
    pool, _, name = key.partition(":")
    return pool in POOLS and bool(ALIAS.fullmatch(name))


def _validate(entries):
    if not isinstance(entries, dict):
        raise ValueError("Expected an accounts object.")
    for pool, entry in entries.items():
        if pool not in POOLS or not isinstance(entry, dict) or entry.keys() - {"name", "home"}:
            raise ValueError("Invalid account entry.")
        if not isinstance(entry.get("name"), str) or not ALIAS.fullmatch(entry["name"]):
            raise ValueError("Use 1 to 32 lowercase letters, digits or hyphens for the alias.")
        if "home" in entry:
            if pool != "claude":
                raise ValueError("Antigravity supports a name only.")
            home = entry["home"]
            if not isinstance(home, str) or not home.strip() or not home.isprintable():
                raise ValueError("Invalid Claude configuration folder.")
    return entries


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate accounts key.")
    return result


def load(workspace):
    path = Path(workspace) / CONFIG
    if path.is_symlink() or (path.parent.is_symlink() and path.exists()):
        raise ValueError("Refusing a symlinked accounts file.")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict) or data.keys() != {"version", "accounts"}:
        raise ValueError("Invalid accounts file.")
    if type(data["version"]) is not int or data["version"] != 1:
        raise ValueError("Unsupported accounts version.")
    return _validate(data["accounts"])


def selections(entries):
    return {pool: pool + ":" + entry["name"] for pool, entry in entries.items()}


def claude_home(workspace, entries):
    home = entries.get("claude", {}).get("home")
    if home:
        try:
            return (Path(workspace) / Path(home).expanduser()).absolute()
        except RuntimeError as error:
            raise ValueError("Cannot expand the Claude configuration folder.") from error
    return None


def _check(workspace, entries, pool):
    import read_quota

    env = os.environ.copy()
    if pool == "claude":
        home = claude_home(workspace, entries)
        if home:
            env["CLAUDE_CONFIG_DIR"] = str(home)
        folder = home or read_quota._resolve_claude_credentials_path().parent
        command = ["claude", "auth", "status", "--json"]
    else:
        folder = read_quota._resolve_antigravity_daemon_dir()
        command = ["agy", "usage", "--json"]
    command[0] = shutil.which(command[0]) or command[0]
    try:
        result = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=15)
        login = "yes" if result.returncode == 0 else "no"
    except (OSError, subprocess.SubprocessError):
        login = "unknown"
    return f"folder={'yes' if folder.is_dir() else 'no'} login={login}"


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path("."))
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("list", "set", "unset", "env", "check"):
        command = commands.add_parser(action)
        command.add_argument("--workspace", type=Path, default=argparse.SUPPRESS)
        if action in ("set", "unset", "env"):
            command.add_argument("--pool", required=True, choices=POOLS)
        if action == "set":
            command.add_argument("--name", required=True)
            command.add_argument("--home")
    args = parser.parse_args(argv)
    ws = args.workspace
    try:
        if not ws.is_dir():
            raise ValueError("Workspace directory does not exist.")
        if args.action in ("set", "unset"):
            from resolve_lanes import WORKSPACE_STATE, _write_json_atomic

            with state_lock(ws / WORKSPACE_STATE):
                entries = load(ws)
                if args.action == "set":
                    entry = {"name": args.name}
                    if args.home is not None:
                        entry["home"] = args.home
                    entries[args.pool] = entry
                elif entries.pop(args.pool, None) is None:
                    return 0
                _write_json_atomic(ws / CONFIG, {"version": 1, "accounts": _validate(entries)})
        elif args.action == "env":
            entries = load(ws)
            home = claude_home(ws, entries) if args.pool == "claude" else None
            if home:
                print("CLAUDE_CONFIG_DIR=" + shlex.quote(str(home)))
        else:
            entries = load(ws)
            for pool, key in sorted(selections(entries).items()):
                if args.action == "check":
                    print(key, _check(ws, entries, pool))
                else:
                    print(key)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Accounts failed: {error}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
