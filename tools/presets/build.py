"""Build the five installable coordinator presets from Markdown blocks."""

import argparse
from pathlib import Path
import re
import sys


SOURCE = Path(__file__).resolve().parent
ROOT = SOURCE.parents[1]
PRESETS = ("opus", "fable", "sol", "astra", "neon")
FILES = (
    "SKILL.md",
    "workflow-templates.md",
    "references/cli-lanes-and-ledger.md",
    "references/delegation-and-verification.md",
    "references/quota-and-failover.md",
)
NOTICE = "<!-- Generated from tools/presets/ -->\n"
BLOCK = re.compile(r"^<!-- (block|field): ([\w -]+) -->\n", re.MULTILINE)


def read_blocks(path, preset):
    """A block without a list of presets applies to all five."""
    parts = BLOCK.split(path.read_text(encoding="utf-8"))
    fields = {}
    text = [parts[0]]
    for kind, header, body in zip(parts[1::3], parts[2::3], parts[3::3]):
        name, *names = header.split()
        if not set(names).issubset(PRESETS):
            raise ValueError(f"{path}: unknown preset in {header}")
        if names and preset not in names:
            continue
        if kind == "field":
            if name in fields:
                raise ValueError(f"{path}: duplicate field {name} for {preset}")
            fields[name] = body.strip("\n")
        else:
            text.append(body)
    return fields, "".join(text)


def outputs():
    for preset in PRESETS:
        fields, extra = read_blocks(SOURCE / f"{preset}.md", preset)
        if extra.strip():
            raise ValueError(f"{preset}.md should contain only fields")
        fields["preset"] = preset
        fields["notice"] = NOTICE.rstrip()
        fields["others"] = ", ".join(f"`uos-{p}`" for p in PRESETS if p != preset)
        for name in FILES:
            source = SOURCE / ("common.md" if name == "SKILL.md" else name)
            shared, template = read_blocks(source, preset)
            values = shared | fields
            text = re.sub(r"\{\{(\w+)\}\}", lambda match: values[match[1]], template)
            if name != "SKILL.md":
                text = NOTICE + text
            yield ROOT / "skills" / f"uos-{preset}" / name, text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="report stale files without writing")
    args = parser.parse_args()
    stale = False
    for path, text in outputs():
        if path.is_file() and path.read_text(encoding="utf-8") == text:
            continue
        if args.check:
            print(f"Out of date: {path.relative_to(ROOT)}", file=sys.stderr)
            stale = True
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode("utf-8"))
    return int(stale)


if __name__ == "__main__":
    sys.exit(main())
