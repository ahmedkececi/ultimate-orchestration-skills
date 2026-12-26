#!/usr/bin/env python3
"""Record how delegated units turned out here, so real results count beside public benchmarks.

  outcomes.py --workspace . record --unit u12 --role coding --model claude-opus-5-6 --effort medium --result pass
  outcomes.py --workspace . report

`pass` means the manager accepted the first delivery. `fail` means a rejection for the work itself.
Do not record environment failures such as a quota limit or a wrong path.
"""

import argparse
from datetime import date
import json
import math
import os
from pathlib import Path
import sys

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from catalogs import IDENTIFIER, safe_output, valid_date, workspace_path, write_atomic
from state_lock import state_lock

OUTCOMES_FILE = Path(".orchestration/lane-outcomes.json")
ROLES = ("coding", "reasoning", "accuracy", "knowledge", "review")
FIELDS = {"unit", "role", "model", "effort", "result", "date"}
MIN_UNITS = 8  # Fewer units say too little about a lane.
WEAK_RATE = 0.7
RECENT = 40  # Older units may describe an earlier model version or earlier briefs.


def load_outcomes(workspace):
    path = Path(workspace) / OUTCOMES_FILE
    if not path.is_file():
        return []
    try:
        rows = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(rows, list):
            raise ValueError("expected an array")
        for row in rows:
            if (not isinstance(row, dict) or row.keys() != FIELDS or not all(isinstance(v, str) for v in row.values())
                    or row["role"] not in ROLES or row["result"] not in ("pass", "fail") or not valid_date(row["date"])):
                raise ValueError("a row is incomplete")
    except (ValueError, RecursionError) as error:
        raise ValueError(f"Invalid {OUTCOMES_FILE}: {error}") from error
    return rows


def _bounds(passed, total, z=1.645):
    """Wilson 90% interval: honest about small samples."""
    rate, spread = passed / total, z * z / total
    centre = (rate + spread / 2) / (1 + spread)
    half = z * math.sqrt(rate * (1 - rate) / total + spread / (4 * total)) / (1 + spread)
    return centre - half, centre + half


def summarize(rows, canonical=str):
    """Return {(role, model, effort): {passed, total, verdict}} from the most recent units."""
    lanes = {}
    for row in rows:
        lanes.setdefault((row["role"], canonical(row["model"]).lower(), row["effort"].lower()), []).append(row["result"])
    summary = {}
    for key, results in lanes.items():
        recent = results[-RECENT:]
        passed, total = recent.count("pass"), len(recent)
        low, high = _bounds(passed, total)
        verdict = "too few" if total < MIN_UNITS else "weak" if high < WEAK_RATE else "proven" if low >= WEAK_RATE else "mixed"
        summary[key] = {"passed": passed, "total": total, "verdict": verdict}
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workspace", type=Path, required=True)
    actions = parser.add_subparsers(dest="action", required=True)
    record = actions.add_parser("record")
    for name in ("unit", "model", "effort"):
        record.add_argument(f"--{name}", required=True)
    record.add_argument("--role", required=True, choices=ROLES)
    record.add_argument("--result", required=True, choices=("pass", "fail"))
    actions.add_parser("report")
    args = parser.parse_args(argv)
    try:
        workspace = workspace_path(args.workspace)
        if args.action == "record":
            row = {name: getattr(args, name) for name in ("unit", "role", "model", "effort", "result")}
            if not all(IDENTIFIER.fullmatch(value) for value in row.values()):
                raise ValueError("Use a plain ID for the unit, model and effort.")
            path = safe_output(workspace, OUTCOMES_FILE)
            with state_lock(path):
                rows = load_outcomes(workspace)
                if any(old["unit"].lower() == row["unit"].lower() for old in rows):
                    raise ValueError(f"Unit {row['unit']} is already recorded. Only its first delivery counts.")
                rows.append({**row, "date": date.today().isoformat()})
                write_atomic(path, json.dumps(rows, indent=1) + "\n")
        summary = summarize(load_outcomes(workspace))
    except (OSError, ValueError) as error:
        parser.exit(1, f"Outcomes failed: {error}\n")
    for (role, model, effort), item in sorted(summary.items()):
        print(f"{role} · {model}:{effort} · first delivery accepted {item['passed']}/{item['total']} · {item['verdict']}")
    if not summary:
        print("No outcomes recorded yet.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
