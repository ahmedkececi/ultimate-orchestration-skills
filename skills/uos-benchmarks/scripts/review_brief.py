"""Build a brief for independent review or read the reviewer's answer."""

import argparse
import json
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from catalogs import _configure_stdio
from markdown_blocks import TEXT, classify_lines
import recipe as project_recipe


FIELDS = ("SCOPE", "QUALITY", "BLOCKERS", "NOTES", "CHECKED", "NOT CHECKED")
VERDICTS = FIELDS[:2]
LABEL = re.compile(r"^[ \t]*(\*\*|__)?(" + "|".join(FIELDS) + r")(\1)?[ \t]*:[ \t]*(.*)$", re.IGNORECASE)
VERDICT = re.compile(r"(\*\*|__)?(pass|fail)(?(1)\1)", re.IGNORECASE)


def _excerpt(value, limit):
    raw = value.strip().encode("utf-8")
    if len(raw) > limit:
        return raw[:limit - 3].decode("utf-8", errors="ignore") + "..."
    return value.strip()


def build(ws, task, base, files, *, round=1, earlier="", recipe=""):
    """Return the review instructions and the context for this round."""
    scope = "Compare the work with the task and base. Was everything requested done? Was any unrequested work done?"
    if round == 2:
        scope = ("Review only the fixes from the earlier review and what they touch. "
                 "Were all requested fixes made? Did any change go beyond them?")
    if isinstance(files, str):
        files = [path.strip() for path in files.split(",") if path.strip()]
    sections = [
        f"Independent review\nWorkspace: {_excerpt(str(ws), 320)}\nBase: {_excerpt(str(base), 180)}",
        f"1. Scope\n{scope} Say if the task itself misunderstands what the user wanted.",
        "2. Quality\nLook for defects, edge cases and weakened tests. "
        "Do not accept evidence that covers only the easy path. "
        "Call a finding a BLOCKER only if you reproduced or traced it with a concrete input and a file and line. "
        "Name the defect class and where else it occurs so one fix covers all affected places.",
    ]
    if round == 2 and earlier.strip():
        sections.append(f"Earlier review\n{_excerpt(earlier, 500)}")
    if recipe.strip():
        sections.append(_excerpt(recipe, 500))
    if task:
        sections.append(f"Task\n{task.strip()}")
    if files:
        sections.append("Files in scope\n" + "\n".join(str(path) for path in files))
    sections.append("Use these fields. List what you checked and what you could not check.\n" + "\n".join(
        f"{name}:" + (" pass|fail" if name in VERDICTS else "") for name in FIELDS))
    return "\n\n".join(sections)


def parse(text):
    """Return the answer fields using their printed names as keys."""
    fields = {name: [] for name in FIELDS}
    block = None
    lines = text.lstrip("\ufeff").splitlines()
    for line, (kind, _) in zip(lines, classify_lines(lines)):
        label = LABEL.match(line) if kind == TEXT else None
        if label:
            opened, name, closed, value = label.groups()
            value = value.strip()
            if opened and not closed:
                if value.startswith(opened):
                    value = value[len(opened):].lstrip()
                elif value.endswith(opened):
                    value = value[:-len(opened)].rstrip()
            block = [value]
            fields[name.upper()].append(block)
        elif block is not None:
            block.append(line)

    result = {name: "\n\n".join("\n".join(block).strip() for block in blocks).strip() for name, blocks in fields.items()}
    for name in VERDICTS:
        verdict = VERDICT.fullmatch(result[name]) if len(fields[name]) == 1 else None
        result[name] = verdict[2].lower() if verdict else "unclear"
    return result


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Build an independent review brief or parse a review answer.")
    parser.add_argument("--base", metavar="REF", help="Base revision for the review.")
    parser.add_argument("--task", type=Path, metavar="FILE", help="Read the task from this file.")
    parser.add_argument("--round", type=int, choices=(1, 2), help="Review round (default: 1).")
    parser.add_argument("--earlier", type=Path, metavar="FILE", help="Read the earlier answer for round 2.")
    parser.add_argument("--parse", type=Path, metavar="FILE", help="Read the answer and print JSON.")
    args = parser.parse_args(argv)
    if args.parse:
        if any((args.base, args.task, args.round, args.earlier)):
            parser.error("Use --parse on its own.")
    elif not (args.base and args.task):
        parser.error("Use --base and --task to build a brief.")
    elif args.earlier and args.round != 2:
        parser.error("Use --earlier with --round 2.")
    try:
        if args.parse:
            result = parse(args.parse.read_text(encoding="utf-8-sig"))
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0 if all(result[name] == "pass" for name in VERDICTS) else 1
        ws = Path.cwd()
        task = args.task.read_text(encoding="utf-8-sig")
        earlier = args.earlier.read_text(encoding="utf-8-sig") if args.earlier else ""
        print(build(ws, task, args.base, (), round=args.round or 1, earlier=earlier, recipe=project_recipe.text(ws)))
    except (OSError, UnicodeError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
