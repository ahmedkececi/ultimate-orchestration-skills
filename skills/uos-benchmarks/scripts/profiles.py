"""Derive the workload profiles from raw test results with one fixed rubric.

Every model is scaled against the best result in the same test edition, so the scores of one edition compare
directly. A model gets a profile only when all of its tests were run. Nothing is filled in or carried over.
"""

import json
from pathlib import Path

RUBRIC = json.loads((Path(__file__).resolve().parents[1] / "references/profile-rubric.json").read_text(encoding="utf-8"))
SOURCE = RUBRIC["source"]
MIN_MODELS = 3  # Scaling against one or two models would only compare them with themselves.


def _latest(rows, tests):
    """Return {test: {(evaluator, model, effort): row}} with the latest row of each."""
    names = {metric: test for test, metric in tests.items()}
    found = {test: {} for test in tests}
    for row in rows:
        test = names.get(row["metric"].lower())
        if test is None:
            continue
        key = (row["source"].lower(), row["model"].lower(), row["effort"].lower())
        old = found[test].get(key)
        if old is None or row["date"] > old["date"]:
            found[test][key] = row
    return found


def derive(rows):
    """Return profile rows for the newest edition that covers enough models."""
    for edition in sorted(RUBRIC["editions"], reverse=True):
        found = _latest(rows, RUBRIC["editions"][edition])
        result = []
        for profile, parts in RUBRIC["profiles"].items():
            complete = set.intersection(*(set(found[test]) for test, _ in parts))
            for evaluator in sorted({key[0] for key in complete}):
                keys = sorted(key for key in complete if key[0] == evaluator)
                if len({key[1] for key in keys}) < MIN_MODELS:
                    continue
                def points(test, key):
                    return max(0.0, found[test][key]["value"] - RUBRIC["offsets"].get(test, 0))
                best = {test: max(points(test, key) for key in keys) for test, _ in parts}
                if not all(best.values()):
                    continue
                for key in keys:
                    used = [found[test][key] for test, _ in parts]
                    result.append({
                        "model": used[0]["model"], "effort": used[0]["effort"], "metric": profile,
                        "cohort": f"uos-rubric-{edition}", "unit": "points", "source": f"{SOURCE}:{evaluator}",
                        "date": min(row["date"] for row in used), "url": used[0]["url"],
                        "value": round(sum(weight * 100 * points(test, key) / best[test] for test, weight in parts), 1),
                    })
        if result:
            return result
    return []


def with_profiles(data):
    """Replace every derived row by one computed from the current raw results."""
    raw = [row for row in data["measurements"] if not row["source"].lower().startswith(f"{SOURCE}:")]
    return {**data, "measurements": sorted(
        raw + derive(raw), key=lambda row: tuple(row[k].lower() for k in ("model", "effort", "metric", "cohort", "unit", "source")))}
