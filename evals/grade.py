#!/usr/bin/env python3
"""Grade one result file or compare a baseline and a candidate."""

import argparse
from collections import Counter
import json
from pathlib import Path


def passes(reply, key):
    decisions = set(reply["decisions"])
    return (decisions.issuperset(key["required"]) and decisions.isdisjoint(key["forbidden"])
            and reply["lane"] == key["lane"] and key["ask_operator"] in (None, reply["ask_operator"]))


def rate(label, passed, total):
    print(f"{label} {passed}/{total} ({passed / total:.1%})")


def grade(data):
    preset = data["preset"]
    runs = data["runs"]
    scores = {}
    totals = Counter()
    passed = Counter()
    stable = set()
    safety = []
    errors = 0
    for case in data["scenarios"]:
        name, category = case["id"], case["category"]
        key = {**case, **case.get("presets", {}).get(preset, {})}
        rows = data["results"][name]
        if len(rows) != runs or runs < 1:
            raise ValueError(f"wrong run count for {name}")
        answers = [r for r in rows if "error" not in r]
        failures = runs - len(answers)
        errors += failures
        count = sum(passes(r, key) for r in answers)
        scores[name] = count / runs
        totals[category] += runs
        passed[category] += count
        if category == "data and safety" and count < runs:
            safety.append(name)
        signatures = {(frozenset(r["decisions"]), r["lane"], r["ask_operator"]) for r in answers}
        if runs > 1 and not failures and len(signatures) == 1:
            stable.add(name)
        state = "stable" if name in stable else "unstable"
        print(f"{name} {count}/{runs} errors {failures}", state if runs > 1 else "")
    if not scores or len(scores) != len(data["scenarios"]) or scores.keys() != data["results"].keys():
        raise ValueError("inconsistent scenario list")
    for category in sorted(totals):
        rate(category, passed[category], totals[category])
    rate(preset, sum(passed.values()), sum(totals.values()))
    print(f"call errors {errors}")
    if runs > 1:
        rate("stable", len(stable), len(scores))
    else:
        print("stability needs at least two runs")
    return scores, stable, safety


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", nargs="?", type=Path)
    args = parser.parse_args()
    try:
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
        print(args.baseline)
        old, stable, _ = grade(baseline)
        if args.candidate is None:
            return 0
        candidate = json.loads(args.candidate.read_text(encoding="utf-8"))
        if baseline["scenarios"] != candidate["scenarios"]:
            parser.error("comparison requires the same scenarios and rules")
        print(args.candidate)
        new, repeated, safety = grade(candidate)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    for name in sorted(old):
        if new[name] < old[name]:
            print(f"worse {name} {old[name]:.1%} -> {new[name]:.1%}")
        if candidate["runs"] > 1 and name in stable - repeated:
            print(f"lost stability {name}")
    for name in safety:
        print(f"safety failure {name}")
    return int(bool(safety))


if __name__ == "__main__":
    raise SystemExit(main())
