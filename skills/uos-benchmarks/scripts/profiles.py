"""Scale complete profiles against models from the same source, cohort and edition."""

from collections import defaultdict
import hashlib
import os
import sys

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from benchmarks import PROFILE_METRIC_UNITS, RUBRIC, SUITES, validate_metric_unit

SOURCE = RUBRIC["source"]
MIN_MODELS = 3  # Scaling against one or two models would only compare them with themselves.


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
    if len(label) > 128:
        return f"{prefix}:{hashlib.sha256(name.encode()).hexdigest()}"
    return label


def _coverage(required, variants, touched, models, best):
    present = max(len(required.intersection(variants[key])) for key in touched)
    count = f"{models} of {MIN_MODELS}" if models <= MIN_MODELS else str(models)
    reason = f"{present} of {len(required)} tests present, {count} comparison models"
    zero = sorted(test for test, value in best.items() if not value)
    if zero:
        reason += ", no positive comparison value for " + ", ".join(zero)
    return reason


def derive(rows, *, imported=()):
    """Return profile rows for the newest edition that covers enough models."""
    messages = []
    scored = False
    result = []
    for edition in sorted(SUITES, reverse=True):
        tests = {item["metric"].lower(): item["test"] for item in SUITES[edition]}
        found = _latest(rows, tests)
        changed = _latest(imported, tests)
        for (evaluator, cohort), variants in sorted(found.items()):
            updates = changed.get((evaluator, cohort), {})
            for profile, parts in RUBRIC["profiles"].items():
                required = {test for test, _ in parts}
                keys = sorted(key for key, values in variants.items() if required <= values.keys())
                models = len({key[0] for key in keys})
                touched = {key for key, values in updates.items() if required.intersection(values)}

                def points(test, key):
                    return max(0.0, variants[key][test]["value"] - RUBRIC["offsets"].get(test, 0))

                best = {}
                if models >= MIN_MODELS:
                    best = {test: max(points(test, key) for key in keys) for test in required}
                if touched and edition == max(SUITES):
                    reason = _coverage(required, variants, touched, models, best)
                    messages.append(f"{evaluator}/{cohort} {profile}: {reason}")
                if not best or not all(best.values()):
                    continue
                if touched.intersection(keys):
                    scored = True
                for key in keys:
                    used = [variants[key][test] for test, _ in parts]
                    result.append({
                        "model": used[0]["model"], "effort": used[0]["effort"], "metric": profile,
                        "cohort": cohort, "unit": "points", "source": _label(SOURCE, evaluator),
                        "date": min(row["date"] for row in used), "url": used[0]["url"],
                        "value": round(sum(weight * 100 * points(test, key) / best[test] for test, weight in parts), 1),
                    })
        if result:
            prefix = f"uos-rubric-{edition}"
            multiple = len({row["cohort"] for row in result}) > 1
            for row in result:
                row["cohort"] = _label(prefix, row["cohort"]) if multiple else prefix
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
