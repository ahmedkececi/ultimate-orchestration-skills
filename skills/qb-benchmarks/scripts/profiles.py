"""Scale complete profiles against the fixed reference of their benchmark edition."""

from collections import defaultdict
import hashlib
import os
import sys

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from benchmarks import PROFILE_METRIC_UNITS, RUBRIC, SUITES, validate_metric_unit

SOURCE = RUBRIC["source"]
MIN_MODELS = 3  # One or two models give the resolver nothing to compare.


def _latest(rows, tests):
    """Keep the latest result per test and variant within each comparison group."""
    found = defaultdict(lambda: defaultdict(dict))
    for row in rows:
        test = tests.get(row["metric"].lower())
        if test is None:
            continue
        validate_metric_unit(row["metric"], row["unit"])
        group = (row["source"].lower(), row["cohort"].lower())
        key = (row["model"].lower(), row["effort"].lower())
        old = found[group][key].get(test)
        if old is None or row["date"] > old["date"]:
            found[group][key][test] = row
    return found


def _label(prefix, name):
    label = f"{prefix}:{name}"
    return label if len(label) <= 128 else f"{prefix}:{hashlib.sha256(name.encode()).hexdigest()}"


def _coverage(required, variants, touched, models, zero):
    present = max(len(required.intersection(variants[key])) for key in touched)
    count = f"{models} of {MIN_MODELS}" if models <= MIN_MODELS else str(models)
    reason = f"{present} of {len(required)} tests present, {count} comparison models"
    return reason + (", no positive comparison value for " + ", ".join(zero) if zero else "")


def derive(rows, *, imported=()):
    """Return profile rows for the newest edition that covers enough models."""
    messages = []
    scored = False
    result = []
    for edition in sorted(SUITES, reverse=True):
        tests = {item["metric"].lower(): item["test"] for item in SUITES[edition]}
        # The best values when Quebee adopted the edition. They stay, so a stronger new model gets more than 100 points
        # and takes none from the others.
        scale = {test: value - RUBRIC["offsets"].get(test, 0) for test, value in RUBRIC["references"][edition].items()}
        found = _latest(rows, tests)
        changed = _latest(imported, tests)
        for group, variants in sorted(found.items()):
            evaluator, cohort = group
            updates = changed.get(group, {})
            for profile, parts in RUBRIC["profiles"].items():
                required = {test for test, _ in parts}
                keys = sorted(key for key, values in variants.items() if required <= values.keys())
                models = len({key[0] for key in keys})
                touched = {key for key, values in updates.items() if required.intersection(values)}

                def points(test, key):
                    return max(0.0, variants[key][test]["value"] - RUBRIC["offsets"].get(test, 0))

                zero = sorted(test for test in required if keys and not any(points(test, key) for key in keys))
                if touched and edition == max(SUITES):
                    reason = _coverage(required, variants, touched, models, zero if models >= MIN_MODELS else ())
                    messages.append(f"{evaluator}/{cohort} {profile}: {reason}")
                if models < MIN_MODELS or zero:
                    continue
                scored = scored or not touched.isdisjoint(keys)
                for key in keys:
                    used = [variants[key][test] for test, _ in parts]
                    result.append({
                        "model": used[0]["model"], "effort": used[0]["effort"], "metric": profile,
                        "cohort": cohort, "unit": "points", "source": _label(SOURCE, evaluator),
                        "date": min(row["date"] for row in used), "url": used[0]["url"],
                        "value": round(sum(weight * 100 * points(test, key) / scale[test] for test, weight in parts), 1),
                    })
        if result:
            prefix = f"quebee-rubric-{edition}"
            for row in result:
                row["cohort"] = _label(prefix, row["cohort"])
            break
    if imported and not scored:
        for message in messages or ["No imported tests match the current profile rubric"]:
            print(f"{message} (routing unchanged)", file=sys.stderr)
    return result


def with_profiles(data, *, incoming=()):
    """Replace every derived row by one computed from the current raw results."""
    def key(row):
        return tuple(row[k].lower() for k in ("model", "effort", "metric", "cohort", "unit", "source"))

    raw = [row for row in data["measurements"] if not row["source"].lower().startswith(f"{SOURCE}:")]
    supplied = {key(row): row for row in incoming if PROFILE_METRIC_UNITS.get(row["metric"].lower()) != "points"}
    imported = [row for row in raw if supplied.get(key(row)) == row]
    return {**data, "measurements": sorted(raw + derive(raw, imported=imported), key=key)}
