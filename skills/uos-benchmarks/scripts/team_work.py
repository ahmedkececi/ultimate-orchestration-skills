#!/usr/bin/env python3
"""Show open paths in other copies of this project."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import receipt
import resolve_lanes
import shared_quota as shared
from catalogs import _configure_stdio, fields, rows, safe_output
from state_lock import state_lock


CONFIG = ".orchestration/team-work.json"


def _read(path, now):
    data = shared.read_snapshot(path, now)
    fields(data, "name time units", "Team file")
    for item in rows(data["units"], "Units"):
        fields(item, "owned start expires", "Unit")
        start = shared.stamp(item["start"], now)
        if shared.stamp(item["expires"]) != start + resolve_lanes.PENDING_TTL:
            raise ValueError("Invalid unit expiry.")
        for name in rows(item["owned"], "Owned paths"):
            if not name.isprintable() or len(name) > 4096 or receipt.owned_path(name) != name:
                raise ValueError("Invalid path.")
    return data


def _open_units(units, now):
    for item in units.values():
        if "result" in item:
            continue
        start = item.get("started_at", item["time"])
        expires = resolve_lanes.parse_iso_utc(start) + resolve_lanes.PENDING_TTL
        if expires > now:
            yield {"owned": item["owned"], "start": start, "expires": expires.isoformat()}


class Team:
    def __init__(self, ws):
        self.link = None
        self.warned = False
        try:
            path = safe_output(ws, CONFIG)
            link = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=shared._unique)
            fields(link, "folder id name", "Team settings")
            shared.check_link(link)
            self.link = link
        except FileNotFoundError:
            pass
        except shared.INVALID:
            self.warn("Cannot read team settings.")

    def warn(self, message):
        if not self.warned:
            print("Warning:", message, file=sys.stderr)
            self.warned = True

    def active(self, *, include_self=False):
        if not self.link:
            return
        now = datetime.now(timezone.utc)
        try:
            folder = shared.snapshot_path(self.link, "team").parent
            files = shared.folder_files(folder, "team")
        except shared.INVALID:
            self.warn("Cannot read the team folder. Other people are not visible now.")
            return
        for uid, path in files.items():
            if not include_self and uid == self.link["id"]:
                continue
            try:
                data = _read(path, now)
            except shared.INVALID:
                self.warn(f"Skipped invalid team file {path.name}.")
                continue
            for item in data["units"]:
                if shared.stamp(item["expires"]) > now:
                    yield json.dumps(data["name"]), item

    def check(self, owned):
        for who, item in self.active():
            for name in item["owned"]:
                if receipt.owns(name, owned) or any(receipt.owns(path, [name]) for path in owned):
                    raise ValueError(f"Ownership conflict with {who} on {json.dumps(name)} since {item['start']}. "
                                     "Use --despite-others to start anyway.")

    def publish(self, units):
        if not self.link:
            return
        try:
            path = shared.snapshot_path(self.link, "team")
            shared.folder_files(path.parent, "team")
            now = datetime.now(timezone.utc)
            shared.write_file(path, {"name": self.link["name"], "time": now.isoformat(),
                                     "units": list(_open_units(units, now))})
        except shared.INVALID:
            self.warn("Cannot publish open paths to the team folder.")


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path("."))
    commands = parser.add_subparsers(dest="action", required=True)
    join = commands.add_parser("join")
    join.add_argument("--folder", type=Path, required=True)
    join.add_argument("--name", required=True)
    commands.add_parser("leave")
    commands.add_parser("status")
    for command in commands.choices.values():
        command.add_argument("--workspace", type=Path, default=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    ws = args.workspace.resolve()
    try:
        if args.action == "status":
            team = Team(ws)
            if not team.link:
                print("Team sharing is off.")
            for who, item in team.active(include_self=True):
                print(f"{who} since {item['start']}  {json.dumps(item['owned'])}")
            return 0

        import unit

        path = safe_output(ws, CONFIG)
        log = safe_output(ws, unit.LOG)
        with state_lock(log):
            team = Team(ws)
            if args.action == "join":
                link = shared.new_link(args.folder, args.name, "team", team.link)
                with shared._store() as (_, data, _):
                    if data and data.get("link", {}).get("folder") == link["folder"]:
                        raise ValueError("Use separate folders for quota and team work.")
                if Path(link["folder"]) in path.parents:
                    raise ValueError("Keep the project outside the team folder.")
                units = unit.load_units(log)
                shared.write_file(path, link)
                team.link = link
                team.publish(units)
                print(f"Joined as {link['name']}. Add {CONFIG} to .gitignore.")
            else:
                path.unlink(missing_ok=True)
                if team.link:
                    try:
                        shared.snapshot_path(team.link, "team").unlink(missing_ok=True)
                    except shared.INVALID:
                        team.warn("Cannot remove the team file.")
                print("Team sharing is off.")
    except shared.INVALID as error:
        print(f"Team work failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
