"""Validate benchmark checklists and render coverage by test edition."""

from collections import defaultdict
import os
from pathlib import Path
import statistics
import sys

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from catalogs import fields, https_urls, identifier, read_json, rows, valid_date


REFERENCES = Path(__file__).resolve().parents[1] / "references"
RUBRIC = read_json(REFERENCES / "profile-rubric.json")
SUITES = {edition: read_json(REFERENCES / filename) for edition, filename in RUBRIC["editions"].items()}
SUITE = SUITES[max(SUITES)]
UNITS = {test["metric"]: test["unit"] for test in SUITE}
CHECKLISTS = []
METRIC_UNITS = {}
for suite in SUITES.values():
    CHECKLISTS.append([test["metric"] for test in suite])
    CHECKLISTS.append([test.get("legacy", test["metric"]) for test in suite])
    for test in suite:
        METRIC_UNITS[test["metric"]] = test["unit"]
        if "legacy" in test:
            METRIC_UNITS[test["legacy"]] = test["unit"]
SUITE_BY_LOWER = {metric.lower(): metric for metric in METRIC_UNITS}
PROFILE_METRIC_UNITS = dict.fromkeys(
    ("coding", "reasoning", "accuracy", "knowledge", "knowledge-work", "knowledge_work", "review"), "points")
PROFILE_METRIC_UNITS.update(dict.fromkeys(
    ("seconds-per-task", "s-per-task", "latency-seconds", "estimated-seconds-per-task"), "seconds"))
UNIT_SUFFIXES = {"percent": "%", "elo": " Elo", "points": " pts", "seconds": " s", "usd": " USD", "tokens": " tok"}


def validate_metric_unit(metric, unit, *, strict_profiles=True):
    low = metric.lower()
    expected = METRIC_UNITS.get(SUITE_BY_LOWER.get(low))
    if expected and unit != expected:
        raise ValueError(f"{metric} must use the {expected} unit.")
    if strict_profiles:
        expected_profile = PROFILE_METRIC_UNITS.get(low)
        if expected_profile and unit != expected_profile:
            raise ValueError(f"{metric} must use the {expected_profile} unit.")


def normalize_check(row, *, stored=False):
    fields(row, "model effort date checked sources", "Benchmark check")
    identifier(row["model"], "benchmark model ID")
    identifier(row["effort"], "benchmark effort")
    if not valid_date(row["date"]):
        raise ValueError("Each benchmark check needs an ISO date.")
    checked = rows(row["checked"], "Checked metric IDs")
    if rows(row["sources"], "Benchmark sources"):
        https_urls(row["sources"], "Benchmark sources")
    if not all(isinstance(item, str) for item in checked):
        raise ValueError("Use metric IDs from benchmark-suite.json.")
    for metrics in CHECKLISTS if stored else [list(UNITS)]:
        if len(checked) == len(metrics) and set(checked) == set(metrics):
            return {**row, "checked": list(metrics)}
    raise ValueError("Each benchmark check must account for every metric in benchmark-suite.json.")


def require_coverage(data, eligible):
    eligible_ci = {model.lower(): model for model in eligible}
    covered = {(row["model"].lower(), row["effort"].lower()) for row in data["benchmark_checks"]}
    covered_models = {model for model, _ in covered}
    if covered_models - eligible_ci.keys():
        raise ValueError("Benchmark checks include a model outside the verified refresh scope.")
    missing = [eligible_ci[m] for m in sorted(eligible_ci.keys() - covered_models)]
    if missing:
        raise ValueError("Missing benchmark checklist for: " + ", ".join(missing))
    for row in data["measurements"]:
        variant = (row["model"].lower(), row["effort"].lower())
        if variant not in covered:
            raise ValueError(f"Missing benchmark checklist for {row['model']} at {row['effort']} effort.")
        validate_metric_unit(row["metric"], row["unit"])


def _pick_label(values, preferred_lower):
    return preferred_lower if not values or preferred_lower in values else min(values)


def price_text(row):
    if "unavailable" in row:
        return row["unavailable"]
    return f'{row["input"]:.10g} / {row["output"]:.10g}'


def price_cell(row):
    return f'{price_text(row)} · {row["date"]} · <{row["url"]}>' if "input" in row else "-"


def table_header(title, columns, *, numeric=(), description=None):
    lines = ["", f"### {title}", ""]
    if description:
        lines.extend([description, ""])
    lines.append("| " + " | ".join(columns) + " |")
    lines.append("| " + " | ".join("---:" if key in numeric else "---" for key in columns) + " |")
    return lines


def matrix(data, grouped, prices=None):
    model_labels = {row["model"].lower(): row["model"] for row in data["models"]}
    checks = {}
    variant_labels = {}
    for row in data["benchmark_checks"]:
        key = (row["model"].lower(), row["effort"].lower())
        checks[key] = row
        variant_labels[key] = (model_labels.get(key[0], row["model"]), row["effort"])

    merged_groups = defaultdict(list)
    for (model, effort, metric, cohort, unit), observations in grouped.items():
        ci_key = (model.lower(), effort.lower(), metric.lower(), cohort.lower(), unit)
        merged_groups[ci_key].extend(observations)

    cells = defaultdict(lambda: defaultdict(list))
    for (model_k, effort_k, metric_k, cohort_k, unit), observations in sorted(merged_groups.items()):
        key = (model_k, effort_k)
        if key not in variant_labels:
            disp_model = model_labels.get(model_k) or _pick_label({obs["model"] for obs in observations}, model_k)
            disp_effort = _pick_label({obs["effort"] for obs in observations}, effort_k)
            variant_labels[key] = (disp_model, disp_effort)
        canonical_metric = SUITE_BY_LOWER.get(metric_k)
        if canonical_metric is None or METRIC_UNITS[canonical_metric] != unit:
            continue
        average = statistics.fmean(row["value"] for row in observations)
        suffix = UNIT_SUFFIXES.get(unit, f" {unit}")
        disp_cohort = _pick_label({obs["cohort"] for obs in observations}, cohort_k)
        cells[key][canonical_metric].append(f"{average:.10g}{suffix} (`{disp_cohort}`)")

    represented = {model for model, _ in variant_labels}
    for row in data["models"]:
        model_k = row["model"].lower()
        if model_k not in represented:
            variant_labels[model_k, "unspecified"] = (row["model"], "unspecified")
    if not variant_labels:
        return []

    older = {metric for scores in cells.values() for metric in scores if metric not in UNITS}
    columns = {}
    for test in SUITE:
        if test.get("legacy") in older:
            columns[test["legacy"]] = test["legacy"]
        columns[test["metric"]] = test["column"]
    for metric in sorted(older - columns.keys()):
        columns[metric] = metric
    header = ["Model", "Effort", "Checked on", *columns.values(), "API input / output (USD per million tokens)"]
    lines = table_header("Benchmark coverage by model and effort", header,
                         description="A dash (-) marks a missing result for this test edition and effort. "
                         "Cohorts stay separate. The observations below show the sources and dates.")
    for key, (disp_model, disp_effort) in sorted(variant_labels.items()):
        check = checks.get(key)
        date = check["date"] if check else "-"
        if check and check["checked"] != list(UNITS):
            date += " (older checklist)"
        values = ["<br>".join(cells[key][metric]) or "-" for metric in columns]
        values.append(price_cell((prices or {}).get(key[0], {})))
        lines.append("| " + " | ".join([f"`{disp_model}`", disp_effort, date, *values]) + " |")
    if checks:
        lines.extend(["", "Benchmark sources checked in the latest lookup for each variant:"])
        for key, check in sorted(checks.items()):
            disp_model, disp_effort = variant_labels[key]
            sources = ", ".join(f"<{url}>" for url in check["sources"]) or "-"
            lines.append(f"- `{disp_model}` (`{disp_effort}`): {sources}")
    return lines
