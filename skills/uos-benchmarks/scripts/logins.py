#!/usr/bin/env python3
"""Find the Claude, Codex and Gemini logins of this computer. Add them to a project with --add."""

import argparse
import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import accounts
from catalogs import _configure_stdio
import codex_pool
import live_quota
import read_quota
from state_lock import state_lock


POOLS = ("claude", "codex", "gemini")
BUSINESS = re.compile(r"team|business|enterprise|edu", re.I)


def read_json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def codex_plan(folder):
    """The plan and the identity in a Codex login. The tokens themselves are not kept."""
    try:
        claims = read_json(folder / "auth.json")["tokens"]["id_token"].split(".")[1]
        auth = json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))["https://api.openai.com/auth"]
        return str(auth.get("chatgpt_plan_type")), (auth["chatgpt_user_id"], auth["chatgpt_account_id"])
    except (ValueError, LookupError, TypeError, AttributeError):
        return "", None


def signed_in(pool, folder):
    if pool == "codex":
        return folder.is_dir() and not codex_pool.is_signed_out({"path": str(folder)})
    if pool == "gemini":
        return (folder / ".gemini").is_dir()
    return (folder / ".credentials.json").is_file() or bool(read_json(folder / ".claude.json").get("oauthAccount"))


def default_login(pool, home):
    """The folder of the ordinary login, or None if there is none."""
    if pool == "gemini":
        folder = read_quota._resolve_antigravity_daemon_dir()
        return folder if read_quota.find_agy() or folder.is_dir() else None
    variable, name = ("CODEX_HOME", ".codex") if pool == "codex" else ("CLAUDE_CONFIG_DIR", ".claude")
    folder = Path(os.environ.get(variable) or home / name)
    known = signed_in(pool, folder) or (pool != "codex" and not os.environ.get(variable) and signed_in(pool, home))
    return folder if known else None


def find(*, aliases=None):
    """Every login: its pool, its name, and its folder unless it is the ordinary one."""
    home, found = Path.home(), []
    for pool in POOLS:
        first = default_login(pool, home)
        rows = [("main", first, None)] if first else []
        folders = sorted(home.glob(f".{pool}-*")) if pool != "gemini" or os.name != "nt" else []
        if pool == "codex":
            folders.insert(0, home / ".codex")  # CODEX_HOME can name another one.
        rows += [(re.sub(r"[^a-z0-9]+", "-", path.name.lower()).strip("-").partition("-")[2][:28] or "home", path, path)
                 for path in folders if signed_in(pool, path)]
        seen, names = set(), set()
        for name, folder, own in rows:
            plan, identity = codex_plan(folder) if pool == "codex" else ("", None)
            marks = {folder.resolve(), identity} - {None}
            if marks & seen:
                continue
            seen |= marks
            base, number = name, 1
            while name in names:
                number += 1
                name = f"{base}-{number}"
            names.add(name)
            if aliases is not None:
                # Existing --skip commands can still use the old repeated suffix.
                old = f"{pool}:{base}"
                while old in aliases:
                    old += "-2"
                aliases[old] = f"{pool}:{name}"
            found.append({"pool": pool, "name": name, "folder": str(folder), "own": bool(own),
                          "tier": "business" if BUSINESS.search(plan) else "personal"})
    return found


def key_of(login):
    if not login["own"]:
        return login["pool"]
    return login["pool"] + ("-" if login["pool"] == "codex" else ":") + login["name"]


def name_of(login):
    return live_quota.login_name(login["pool"], login["folder"] if login["pool"] == "codex" or login["own"] else None)


def read_paced(login, now=False):
    """The quota of one login, asked no more often than its provider allows. `now` means that the user asks for it."""
    codex = login["pool"] == "codex"

    def ask(live=True):
        if codex and live:
            live_quota.ask_codex(login["folder"])
        return measure(login, datetime.now(timezone.utc))

    reading = live_quota.paced(name_of(login), ask, (lambda: ask(False)) if codex else None, lambda: name_of(login), now=now)
    return as_entry(login, reading) if reading else {}


def read(login, now):
    """The quota of one login, as provider-state.json would hold it. Nothing is written, no model is asked."""
    return as_entry(login, measure(login, now))


def as_entry(login, reading):
    key = key_of(login)
    return read_quota.apply_reading({}, {**reading, "provider": key, "warnings": list(reading.get("warnings") or ())})[key]


def measure(login, now):
    folder, key = Path(login["folder"]), key_of(login)
    if login["pool"] == "codex":
        reading = read_quota.read_codex(folder, now, explicit_codex_home=True, pool=key)
    elif login["pool"] == "claude":
        reading = read_quota._read_claude_account(folder if login["own"] else None, now)
    elif login["own"]:
        reading = read_quota.read_antigravity_usage(folder, now)
    else:
        reading = read_quota.read_gemini_login(now)
    return reading


def short(folder):
    try:
        return "~/" + Path(folder).relative_to(Path.home()).as_posix()
    except ValueError:
        return folder


def add(workspace, logins):
    """List several logins of one provider in the project. An existing list stays as it is."""
    from resolve_lanes import WORKSPACE_STATE, _write_json_atomic, normalize_state_key

    added = []
    state_path = Path(workspace) / WORKSPACE_STATE
    for pool in POOLS:
        rows = [login for login in logins if login["pool"] == pool]
        if len(rows) < 2 and not any(login["own"] for login in rows):
            continue  # The ordinary login needs no list.
        if pool == "codex":
            path = codex_pool.resolve_config_path(workspace)
            if path.exists() or path.is_symlink():
                continue
            homes = [{"name": row["name"], "path": short(row["folder"]), "tier": row["tier"], "expires": None}
                     for row in rows]
            with state_lock(state_path):
                state = read_quota.load_state(state_path) if state_path.exists() else {}
                if state.get("_pending"):
                    raise ValueError("Finish the open units first. Then add the Codex logins.")
                _write_json_atomic(path, {"thresholds": {"five_hour": 90, "weekly": 90}, "homes": homes})
                old_keys = [key for key in state if normalize_state_key(key) == "codex"]
                if old_keys:  # They would count as a limit shared by all accounts, and nothing would refresh them.
                    old = state.get("codex", state[old_keys[0]])
                    for key in old_keys:
                        del state[key]
                    if old is not None and not rows[0]["own"]:
                        state.setdefault("codex-" + rows[0]["name"], old)
                    _write_json_atomic(state_path, state)
        else:
            rows = rows[:accounts.MAX_ACCOUNTS]
            entries = [{"name": row["name"], **({"home": short(row["folder"])} if row["own"] else {})} for row in rows]
            if accounts.load_all(workspace).get(pool):
                continue
            accounts._change(workspace, pool, lambda old: old or entries)
        added += [f"{pool}:{row['name']}" for row in rows]
    if added and not state_path.exists():
        with state_lock(state_path):
            if not state_path.exists():
                _write_json_atomic(state_path, {})  # Readings are saved only in an existing file.
    return added


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path("."))
    parser.add_argument("--add", action="store_true",
                        help="List them in the project, so that the manager can use them.")
    parser.add_argument("--skip", action="append", default=[], metavar="POOL:NAME", help="Leave this login out.")
    args = parser.parse_args(argv)
    aliases = {}
    names = {f"{login['pool']}:{login['name']}": login for login in find(aliases=aliases)}
    skip = {key if key in names else aliases.get(key, key) for key in args.skip}
    unknown = skip - names.keys()
    if unknown:
        parser.error("Unknown login: " + ", ".join(sorted(unknown)))
    if args.add:
        if not args.workspace.is_dir():
            parser.error("--workspace must be a directory")
        try:
            added = add(args.workspace, [login for name, login in names.items() if name not in skip])
        except (OSError, ValueError, RuntimeError) as error:
            parser.exit(1, f"Logins failed: {error}\n")
        print("Added: " + (", ".join(added) or "nothing. The project needs no list or already has one."))
        print("When the setup is done, tell the user in one sentence, in their language, that /uos-panel ($uos-panel in Codex) "
              "opens the panel and that it shows the next step there.")
        return 0
    now = datetime.now(timezone.utc)
    for name, login in names.items():
        try:
            entry = read(login, now)
            counters = (("5h", "five_hour_pct"), ("week", "weekly_pct"))
            quota = " ".join(f"{word} {entry[key]:g}%" for word, key in counters if entry.get(key) is not None)
        except (OSError, ValueError, LookupError, TypeError, read_quota.QuotaError):
            quota = ""
        print(f"{name}  {short(login['folder'])}  {quota or 'no reading'}")
    if not names:
        print("No Claude, Codex or Gemini login found.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
