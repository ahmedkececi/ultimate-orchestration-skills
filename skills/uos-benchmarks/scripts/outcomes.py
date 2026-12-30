#!/usr/bin/env python3
"""Record how delegated units turned out here, so real results count beside public benchmarks.

  outcomes.py --workspace . record --unit u12 --role coding --model claude-opus-5-6 --effort medium --result pass
  outcomes.py --workspace . report [--format json]

`pass` means the manager accepted the work. `corrected` marks a correction round. `fail` means a rejection for the work itself.
Do not record environment failures such as a quota limit or a wrong path.
"""

import argparse
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
from statistics import median
import sys

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from catalogs import _configure_stdio, IDENTIFIER, safe_output, valid_date, workspace_path, write_atomic
from state_lock import state_lock

OUTCOMES_FILE = Path(".orchestration/lane-outcomes.json")
# Versions up to 4.8.0 reject unknown fields in the file above. A project can meet both versions.
DETAILS_FILE = Path(".orchestration/lane-outcome-details.json")
DETAILS = ("pool", "corrected")
ROLES = ("coding", "reasoning", "accuracy", "knowledge", "review")
SIZES = ("xs", "s", "m", "l", "xl")
FIELDS = {"unit", "model", "effort", "result", "date"}
OPTIONAL = {"recorded_at", "role", "size", "seconds", "quota_pct", "environment", "pool", "corrected"}
MIN_UNITS = 8  # Fewer units say too little about a lane.
WEAK_RATE = 0.7
RECENT = 40  # Older units may describe an earlier model version or earlier briefs.


def _recorded_at(row):
    if "recorded_at" not in row:
        return datetime.fromisoformat(row["date"]).replace(tzinfo=timezone.utc)
    stamp = datetime.fromisoformat(row["recorded_at"].replace("Z", "+00:00"))
    if stamp.utcoffset() != timedelta(0) or stamp.date().isoformat() != row["date"]:
        raise ValueError("recorded_at must be a UTC time on the recorded date")
    return stamp


def _check_measurements(row):
    for field in ("seconds", "quota_pct"):
        value = row.get(field)
        if value is not None and (type(value) not in (int, float) or not 0 <= value < math.inf
                                  or (field == "quota_pct" and value > 100)):
            raise ValueError(f"Invalid {field}.")


def _details(workspace):
    try:
        found = json.loads((Path(workspace) / DETAILS_FILE).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return {}  # Without them a result counts for every pool, as before.
    return {unit: row for unit, row in found.items() if isinstance(row, dict)} if isinstance(found, dict) else {}


def save_outcomes(workspace, rows):
    """Called under the lock of the main file."""
    details = {row["unit"]: {key: row[key] for key in DETAILS if key in row} for row in rows}
    write_atomic(safe_output(workspace, DETAILS_FILE),
                 json.dumps({unit: row for unit, row in details.items() if row}, indent=1) + "\n")
    write_atomic(safe_output(workspace, OUTCOMES_FILE),
                 json.dumps([{key: value for key, value in row.items() if key not in DETAILS} for row in rows],
                            indent=1) + "\n")


def load_outcomes(workspace):
    path = Path(workspace) / OUTCOMES_FILE
    if not path.is_file():
        return []
    try:
        rows = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(rows, list):
            raise ValueError("expected an array")
        details = _details(workspace)
        for row in rows:
            if (not isinstance(row, dict) or not FIELDS <= row.keys() <= FIELDS | OPTIONAL
                    or not all(isinstance(row[k], str) for k in FIELDS)
                    or row.get("role", "unknown") not in (*ROLES, "unknown")
                    or row.get("size", "unknown") not in (*SIZES, "unknown")
                    or not isinstance(row.get("environment", False), bool)
                    or not isinstance(row.get("corrected", False), bool)
                    or ("pool" in row and (not isinstance(row["pool"], str) or not IDENTIFIER.fullmatch(row["pool"])))
                    or row["result"] not in ("pass", "fail", "environment") or not valid_date(row["date"])
                    or not isinstance(row.get("recorded_at", ""), str)):
                raise ValueError("a row is incomplete")
            found = details.get(row["unit"], {})
            if isinstance(found.get("pool"), str) and IDENTIFIER.fullmatch(found["pool"]):
                row.setdefault("pool", found["pool"])
            if isinstance(found.get("corrected"), bool):
                row.setdefault("corrected", found["corrected"])
            row.setdefault("role", "unknown")
            _check_measurements(row)
            if "recorded_at" in row:
                _recorded_at(row)
    except (ValueError, RecursionError) as error:
        raise ValueError(f"Invalid {OUTCOMES_FILE}: {error}") from error
    return rows


def _bounds(passed, total, z=1.96):
    """Wilson interval for the first-delivery acceptance rate."""
    rate, spread = passed / total, z * z / total
    centre = (rate + spread / 2) / (1 + spread)
    half = z * math.sqrt(rate * (1 - rate) / total + spread / (4 * total)) / (1 + spread)
    return max(0.0, centre - half), min(1.0, centre + half)


def by_class(rows, canonical=str, warnings=None):
    units = {}
    conflicts = set()
    for row in sorted(rows, key=lambda r: (_recorded_at(r), r["unit"], json.dumps(r, sort_keys=True))):
        if row.get("environment") or row["result"] == "environment":
            continue
        unit = row["unit"]
        key = (row.get("role", "unknown"), canonical(row["model"]).lower(),
               row["effort"].lower(), row.get("size", "unknown"))
        first_key, first = units.setdefault(unit, (key, row))
        if (first_key != key or first["result"] != row["result"]
                or any(k in first and k in row and first[k] != row[k] for k in ("pool", "corrected"))):
            conflicts.add(unit)
    for unit in sorted(conflicts):
        message = f"Ignored conflicting outcomes for unit '{unit}'."
        if warnings is None:
            print(f"Warning: {message}", file=sys.stderr)
        else:
            warnings.append(message)
    classes = {}
    for unit, (key, row) in units.items():
        if unit not in conflicts:
            classes.setdefault(key, []).append(row)
    return classes


def summarize(rows, canonical=str, warnings=None):
    return verdicts(by_class(rows, canonical, warnings))


def per_pool(rows):
    """Poolless history still applies to every pool. Keep it as the fallback for an unseen pool."""
    old = [row for row in rows if "pool" not in row]
    if old:
        yield (), old
    for pool in sorted({row["pool"] for row in rows if "pool" in row}):
        yield (pool,), [row for row in rows if row.get("pool", pool) == pool]


def for_pool(table, key, pool):
    return table.get((*key, pool), table.get(key))


def _passes(rows):
    accepted = sum(row["result"] == "pass" for row in rows)
    corrected = sum(row["result"] == "pass" and row.get("corrected", False) for row in rows)
    return accepted - corrected, accepted - 0.1 * corrected


def verdicts(classes):
    """Use the latest units across all sizes for each lane and role."""
    lanes = {}
    for (role, model, effort, _), rows in classes.items():
        lanes.setdefault((role, model, effort), []).extend(rows)
    summary = {}
    for key, rows in lanes.items():
        rows.sort(key=lambda row: (_recorded_at(row), row["unit"]))
        for suffix, group in per_pool(rows):
            recent = group[-RECENT:]
            total = len(recent)
            passed, credit = _passes(recent)
            low, high = _bounds(credit, total, z=1.645)
            verdict = ("too few" if total < MIN_UNITS else "weak" if high < WEAK_RATE
                       else "proven" if low >= WEAK_RATE else "mixed")
            summary[key + suffix] = {"passed": passed, "total": total, "verdict": verdict}
    return summary


def class_stats(rows):
    recent = rows[-RECENT:]
    accepted = [row for row in recent if row["result"] == "pass"]
    total = len(recent)
    passed, credit = _passes(recent)
    low, high = _bounds(passed, total)

    def measured(field):
        values = [row[field] for row in accepted if row.get(field) is not None]
        return median(values) if values else None

    return {
        "units": total, "passed": passed, "acceptance": passed / total,
        "wilson_low": low, "wilson_high": high, "ranking_low": _bounds(credit, total)[0],
        "median_seconds": measured("seconds"), "median_quota_pct": measured("quota_pct"),
        "first_date": recent[0]["date"], "last_date": recent[-1]["date"],
        "status": "not enough data" if total < MIN_UNITS else "enough data",
    }


def report(workspace, rows):
    from resolve_lanes import canonical_model_id, resolve_from_paths

    classes = by_class(rows, canonical_model_id)
    lanes, ranking = [], []
    comparisons = {}
    for (role, model, effort, size), results in sorted(classes.items()):
        for suffix, group in per_pool(results):
            stats = class_stats(group)
            if suffix or len(group) == len(results):
                lanes.append({"role": role, "size": size, "model": model, "effort": effort,
                              **({"pool": suffix[0]} if suffix else {}), **stats})
            if role not in ("unknown", "review") and size != "unknown" and stats["units"] >= MIN_UNITS:
                comparisons.setdefault((role, size), {})[(model, effort) + suffix] = stats["ranking_low"]
    for (role, size), bounds in comparisons.items():
        if len(bounds) < 2:
            continue
        try:
            result = resolve_from_paths(workspace=workspace, role=role, unit_size=size, difficulty="easy")
        except (OSError, ValueError) as error:
            ranking.append(f"{role} {size} · Cannot preview easy ranking. {error}")
            continue
        if not result["easy_learning"] or result["easy_floor"] is None:
            setting = "easy_learning" if not result["easy_learning"] else "The easy floor"
            return {"lanes": lanes, "ranking": [f"No change to the easy ranking. {setting} is off."]}
        for item in result["ranked"]:
            if "rank_before_learning" in item:
                model, effort = canonical_model_id(item["model"]).lower(), item["effort"].lower()
                ranking.append(f"{role} {size} · {model}:{effort} ({item['pool']}) would move from "
                               f"{item['rank_before_learning']} to {item['rank']} · "
                               f"weighted 95% Wilson lower bound {for_pool(bounds, (model, effort), item['pool']):.1%}")
    if not ranking:
        ranking.append("No change to the easy ranking.")
    ranking.append(f"Learning needs at least {MIN_UNITS} units per lane with the same known role and size. "
                   "Among lanes that meet the floor and share a headroom band, a higher weighted 95% Wilson lower bound "
                   "comes before speed.")
    return {"lanes": lanes, "ranking": ranking}


def _print_report(result):
    if not result["lanes"]:
        print("No outcomes recorded yet.")
    for lane in result["lanes"]:
        pool = f" ({lane['pool']})" if "pool" in lane else ""
        print(f"{lane['role']} {lane['size']} · {lane['model']}:{lane['effort']}{pool} · "
              f"{lane['first_date']} to {lane['last_date']} · first delivery accepted "
              f"{lane['passed']}/{lane['units']} units ({lane['acceptance']:.1%}, "
              f"95% Wilson {lane['wilson_low']:.1%} to {lane['wilson_high']:.1%}) · {lane['status']}")
        values = [f"{lane[key]:g}{unit}" for key, unit in (("median_seconds", " s"), ("median_quota_pct", "% quota"))
                  if lane[key] is not None]
        if values:
            print("  Median per accepted unit · " + " · ".join(values))
    for line in result["ranking"]:
        print(line)


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workspace", type=Path, default=Path("."))
    actions = parser.add_subparsers(dest="action", required=True)
    record = actions.add_parser("record")
    for name in ("unit", "model", "effort"):
        record.add_argument(f"--{name}", required=True)
    record.add_argument("--role", required=True, choices=ROLES)
    record.add_argument("--result", required=True, choices=("pass", "fail"))
    record.add_argument("--size", "--unit-size", choices=SIZES)
    record.add_argument("--pool")
    record.add_argument("--corrected", action="store_true", default=None)
    for flag in ("--seconds", "--quota-pct"):
        record.add_argument(flag, type=float)
    actions.add_parser("report").add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    try:
        workspace = workspace_path(args.workspace)
        if args.action == "record":
            row = {name: getattr(args, name) for name in ("unit", "role", "model", "effort", "result")}
            if args.pool is not None:
                from resolve_lanes import normalize_pool

                row["pool"] = normalize_pool(args.pool)
            if not all(IDENTIFIER.fullmatch(value) for value in row.values()):
                raise ValueError("Use a plain ID for the unit, model, effort and pool.")
            for name in ("size", "seconds", "quota_pct", "corrected"):
                if (value := getattr(args, name)) is not None:
                    row[name] = value
            _check_measurements(row)
            path = safe_output(workspace, OUTCOMES_FILE)
            with state_lock(path):
                rows = load_outcomes(workspace)
                if any(old["unit"] == row["unit"] for old in rows):
                    raise ValueError(f"Unit {row['unit']} is already recorded. Only its first delivery counts.")
                now = datetime.now(timezone.utc)
                rows.append({**row, "date": now.date().isoformat(), "recorded_at": now.isoformat()})
                save_outcomes(workspace, rows)
        rows = load_outcomes(workspace)
        if args.action == "report":
            result = report(workspace, rows)
            if args.format == "json":
                print(json.dumps(result, indent=2))
            else:
                _print_report(result)
            return 0
        from resolve_lanes import canonical_model_id

        summary = summarize(rows, canonical_model_id)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Outcomes failed: {error}\n")
    for (role, model, effort, *pool), item in sorted(summary.items()):
        label = f" ({pool[0]})" if pool else ""
        ratio = f"{item['passed']}/{item['total']}"
        print(f"{role} · {model}:{effort}{label} · first delivery accepted {ratio} · {item['verdict']}")
    if not summary:
        print("No outcomes recorded yet.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
