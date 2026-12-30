"""Read or draft the project verification recipe."""

import argparse
import json
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from catalogs import _configure_stdio, write_atomic
from markdown_blocks import TEXT, classify_lines
from state_lock import state_lock


PROFILE = Path(".orchestration/project-profile.md")
TITLE = "Verification recipe"
TITLES = (TITLE.casefold(), "Doğrulama tarifi".casefold())
HEADING = re.compile(r"^ {0,3}(#{1,2})[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
COMPOSE = ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")


def _read(path):
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def _section(contents):
    lines = contents.lstrip("\ufeff").splitlines()
    headings = ((index, HEADING.match(lines[index]))
                for index, (kind, _) in enumerate(classify_lines(lines)) if kind == TEXT)
    for index, heading in headings:
        if heading and heading[1] == "##" and heading[2].casefold() in TITLES:
            end = next((stop for stop, match in headings if match), len(lines))
            return "\n".join(lines[index:end]).strip()
    return ""


def text(ws):
    """Return the recipe section, including its heading, or an empty string."""
    return _section(_read(Path(ws) / PROFILE))


def _commands(names, prefix):
    choices = (("dev", "start", "run"), ("test:e2e", "test:integration", "smoke", "test", "check", "verify"))
    return tuple(next((prefix + name for name in group if name in names), "") for group in choices)


def _draft(ws):
    try:
        package = json.loads(_read(ws / "package.json").lstrip("\ufeff"))
    except ValueError:
        package = {}
    scripts = package.get("scripts") if isinstance(package, dict) else None
    items = scripts.items() if isinstance(scripts, dict) else ()
    names = {name for name, cmd in items if isinstance(cmd, str) and cmd.strip()}
    manager = package.get("packageManager") if isinstance(package, dict) else None
    manager = manager.partition("@")[0] if isinstance(manager, str) else ""
    if manager not in ("npm", "pnpm", "yarn", "bun"):
        locks = (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lock", "bun"), ("bun.lockb", "bun"))
        manager = next((tool for lock, tool in locks if (ws / lock).is_file()), "npm")
    start, use = _commands(names, manager + " run ")
    if not (start and use):
        makefile = next((ws / name for name in ("GNUmakefile", "makefile", "Makefile") if (ws / name).is_file()), None)
        if makefile is not None:
            targets = re.findall(r"^([\w-]+)[ \t]*:(?!=)", _read(makefile), re.MULTILINE)
            make_start, make_use = _commands(targets, "make ")
            start, use = start or make_start, use or make_use

    cleanup = "Stop anything you started and remove test data you created."
    if any((ws / name).is_file() for name in COMPOSE):
        start = "docker compose up -d"
        cleanup = "Run `docker compose down` for services you started. Remove test data you created."

    if not use:
        pyproject = _read(ws / "pyproject.toml")
        if (any((ws / name).is_file() for name in ("pytest.ini", ".pytest.ini"))
                or re.search(r"\[tool\.pytest[.\]]|['\"]pytest(?:[<>=~!;\[ '\"])", pyproject)):
            use = "python -m pytest"
        else:
            checks = (("pyproject.toml", "python -m unittest discover"), ("Cargo.toml", "cargo test"),
                      ("go.mod", "go test ./..."))
            use = next((cmd for name, cmd in checks if (ws / name).is_file()), "")

    start = f"Run `{start}`." if start else "Set up a local test fixture if needed."
    exercise = "Try the changed flow and a failure case."
    use = f"Run `{use}`. {exercise}" if use else exercise
    return (f"## {TITLE}\n\n"
            f"Start: {start} (guess)\n"
            f"Use: {use} (guess)\n"
            "Evidence: Record the inputs and observed results, including the failure case. (guess)\n"
            f"Clean up: {cleanup} (guess)")


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Read or draft a project verification recipe.")
    parser.add_argument("--workspace", type=Path, default=Path("."), help="Project root (default: .).")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("show", help="Print the saved recipe.")
    draft = commands.add_parser("draft", help="Suggest a recipe.")
    draft.add_argument("--write", action="store_true", help="Save the draft.")
    args = parser.parse_args(argv)
    try:
        if args.command == "show":
            print(text(args.workspace) or "No verification recipe.")
            return 0
        draft = _draft(args.workspace)
        if args.write:
            profile = args.workspace / PROFILE
            with state_lock(profile):
                contents = _read(profile)
                if _section(contents):
                    raise ValueError("The profile already has a verification recipe.")
                if contents and not contents.endswith("\n\n"):
                    contents += "\n" if contents.endswith("\n") else "\n\n"
                updated = contents + draft + "\n"
                if not _section(updated):
                    raise ValueError("The profile ends inside a code block.")
                crlf = profile.exists() and b"\r\n" in profile.read_bytes()
                write_atomic(profile, updated, newline="\r\n" if crlf else "\n")
        print(draft)
    except (OSError, ValueError, TimeoutError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
