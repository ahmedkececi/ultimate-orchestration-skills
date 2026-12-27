#!/usr/bin/env python3
"""Choose the Claude and Gemini logins of this project."""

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
HOME_VARIABLES = {"claude": "CLAUDE_CONFIG_DIR", "gemini": "HOME"}
MAX_ACCOUNTS = 5
ALIAS = re.compile(r"[a-z0-9-]{1,32}")


def named(key):
    pool, _, name = key.partition(":")
    return pool in POOLS and bool(ALIAS.fullmatch(name))


def _validate(entries, spares):
    if not isinstance(entries, dict) or not isinstance(spares, dict) or spares.keys() - entries.keys():
        raise ValueError("Expected an accounts object.")
    for pool, active in entries.items():
        others = spares.get(pool, [])
        if pool not in POOLS or not isinstance(others, list):
            raise ValueError("Invalid account entry.")
        for entry in [active, *others]:
            if not isinstance(entry, dict) or entry.keys() - {"name", "home"}:
                raise ValueError("Invalid account entry.")
            if not isinstance(entry.get("name"), str) or not ALIAS.fullmatch(entry["name"]):
                raise ValueError("Use 1 to 32 lowercase letters, digits or hyphens for the alias.")
            home = entry.get("home", "x")
            if not isinstance(home, str) or not home.strip() or not home.isprintable():
                raise ValueError("Invalid login folder.")
        if len(others) >= MAX_ACCOUNTS:
            raise ValueError(f"Use at most {MAX_ACCOUNTS} {pool} accounts.")
        for field in ("name", "home"):  # Only one account can use the default login folder.
            if len({entry.get(field) for entry in [active, *others]}) <= len(others):
                raise ValueError(f"Each {pool} account needs its own {field}.")


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate accounts key.")
    return result


def _read(workspace):
    path = Path(workspace) / CONFIG
    if path.is_symlink() or (path.parent.is_symlink() and path.exists()):
        raise ValueError("Refusing a symlinked accounts file.")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)
    except FileNotFoundError:
        return {}, {}
    if not isinstance(data, dict) or data.keys() - {"spares"} != {"version", "accounts"}:
        raise ValueError("Invalid accounts file.")
    if type(data["version"]) is not int or data["version"] != 1:
        raise ValueError("Unsupported accounts version.")
    spares = data.get("spares", {})
    _validate(data["accounts"], spares)
    return data["accounts"], spares


def load(workspace):
    """The account each pool uses now."""
    return _read(workspace)[0]


def load_all(workspace):
    """Every account of each pool, the one in use first."""
    entries, spares = _read(workspace)
    return {pool: [entry, *spares.get(pool, [])] for pool, entry in entries.items()}


def find(workspace, key):
    pool, _, name = key.partition(":")
    return next((entry for entry in load_all(workspace).get(pool, []) if entry["name"] == name), None)


def selections(entries):
    return {pool: pool + ":" + entry["name"] for pool, entry in entries.items()}


def home_of(workspace, entry):
    home = entry.get("home")
    if home:
        try:
            return (Path(workspace) / Path(home).expanduser()).absolute()
        except RuntimeError as error:
            raise ValueError("Cannot expand the login folder.") from error
    return None


def login_env(workspace, pool, entry):
    """What a client needs in its environment to use this login."""
    home = home_of(workspace, entry)
    return {HOME_VARIABLES[pool]: str(home)} if home else {}


def _save(workspace, everyone):
    from resolve_lanes import _write_json_atomic

    entries = {pool: rows[0] for pool, rows in everyone.items() if rows}
    spares = {pool: rows[1:] for pool, rows in everyone.items() if rows[1:]}
    _validate(entries, spares)
    data = {"version": 1, "accounts": entries}
    if spares:
        data["spares"] = spares
    _write_json_atomic(Path(workspace) / CONFIG, data)


def _change(workspace, pool, edit):
    from resolve_lanes import WORKSPACE_STATE

    with state_lock(Path(workspace) / WORKSPACE_STATE):
        everyone = load_all(workspace)
        rows = edit(everyone.get(pool, []))
        if rows != everyone.get(pool, []):
            _save(workspace, {**everyone, pool: rows})


def switch(workspace, pool, name):
    """Use another listed account. The accounts after it stay next in line."""
    def edit(rows):
        at = next((i for i, row in enumerate(rows) if row["name"] == name), None)
        if at is None:
            raise ValueError(f"Unknown {pool} account.")
        return rows[at:] + rows[:at]

    _change(workspace, pool, edit)


def _remove(rows, name):
    if name is not None and all(row["name"] != name for row in rows):
        raise ValueError("Unknown account.")
    return [row for row in rows if name is not None and row["name"] != name]


def _check(workspace, pool, entry):
    import read_quota

    home = home_of(workspace, entry)
    if pool == "claude":
        folder = home or read_quota._resolve_claude_credentials_path().parent
        command = ["claude", "auth", "status", "--json"]
    else:
        folder = home or read_quota._resolve_antigravity_daemon_dir()
        command = ["agy", "usage", "--json"]
    command[0] = shutil.which(command[0]) or command[0]
    try:
        result = subprocess.run(command, env={**os.environ, **login_env(workspace, pool, entry)},
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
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
    for action in ("list", "check", "set", "add", "switch", "unset", "env"):
        command = commands.add_parser(action)
        command.add_argument("--workspace", type=Path, default=argparse.SUPPRESS)
        if action not in ("list", "check"):
            command.add_argument("--pool", required=True, choices=POOLS)
            command.add_argument("--name", required=action in ("set", "add", "switch"))
        if action in ("set", "add"):
            command.add_argument("--home")
    args = parser.parse_args(argv)
    ws = args.workspace
    try:
        if not ws.is_dir():
            raise ValueError("Workspace directory does not exist.")
        if args.action in ("set", "add"):
            entry = {"name": args.name}
            if args.home is not None:
                if args.pool == "gemini" and os.name == "nt":
                    raise ValueError("Antigravity keeps one login for each Windows user. Use a name only.")
                entry["home"] = args.home
            _change(ws, args.pool, lambda rows: [entry, *rows[1:]] if args.action == "set" else [*rows, entry])
        elif args.action == "switch":
            switch(ws, args.pool, args.name)
        elif args.action == "unset":
            _change(ws, args.pool, lambda rows: _remove(rows, args.name))
        elif args.action == "env":
            rows = load_all(ws).get(args.pool, [])
            entry = next((row for row in rows if args.name in (None, row["name"])), None)
            if entry is None and args.name is not None:
                raise ValueError("Unknown account.")
            for name, value in login_env(ws, args.pool, entry or {}).items():
                print(name + "=" + shlex.quote(value))
        else:
            for pool, rows in sorted(load_all(ws).items()):
                for entry in rows:
                    note = "" if entry is rows[0] else " spare"
                    if args.action == "check":
                        note = " " + _check(ws, pool, entry) + note
                    print(f"{pool}:{entry['name']}{note}")
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Accounts failed: {error}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
