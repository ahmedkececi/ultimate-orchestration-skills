"""Merge sourced model observations into one workspace Markdown file."""

import argparse
from collections import defaultdict
from contextlib import redirect_stderr
from datetime import date, datetime, timedelta, timezone
from io import StringIO
import json
import math
import os
from pathlib import Path
import re
from shutil import copyfile
import statistics
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from benchmarks import SUITE_BY_LOWER, matrix, normalize_check, require_coverage, validate_metric_unit
from catalogs import (
    IDENTIFIER, PROVIDER_ALIASES, SLUG, SOURCE_STATES, fields, identifier,
    official_url, read_json, registry, rows as require_list, safe_output, valid_date,
    valid_url, validate_provider, verify_scan, workspace_path, write_atomic,
)
from outcomes import OUTCOMES_FILE
from pool_limits import LIMITS_FILE
from profiles import with_profiles
from state_lock import state_lock


SKILL = Path(__file__).resolve().parents[1]
BASELINE = SKILL / "references" / "model-measurements.md"
DESTINATION = Path(".orchestration/model-measurements.md")
DELIMITER = "\n<!-- workspace-measurements:v1 -->\n"
STATE_START = "\n<!-- observations:start -->\n```json\n"
STATE_END = "\n```\n<!-- observations:end -->"
OBSERVATIONS_MARKER_RE = re.compile(r"<!--\s*observations:(?:start|end)\s*-->")
OBSERVATIONS_START_RE = re.compile(r"<!--\s*observations:start\s*-->")
OBSERVATIONS_END_RE = re.compile(r"<!--\s*observations:end\s*-->")
AUDIT_SOURCE_STATES = SOURCE_STATES | {"unchecked"}
UNITS = {"points", "percent", "elo", "seconds", "usd", "tokens"}
KEYS = {
    "models": ("model",),
    "benchmark_checks": ("model", "effort"),
    "measurements": ("model", "effort", "metric", "cohort", "unit", "source"),
}


def _row_key(group, row):
    return tuple(row[field].lower() for field in KEYS[group])


def normalize(payload, *, strict_units=False, stored=True):
    """Read workspace observations by default. New imports need the current checklist."""
    if not isinstance(payload, dict) or payload.keys() - KEYS.keys():
        raise ValueError("Expected a JSON object with models, measurements and/or benchmark_checks arrays.")
    data = {}
    latest = (date.today() + timedelta(days=1)).isoformat()
    for group, key_fields in KEYS.items():
        rows = payload.get(group, [])
        if not isinstance(rows, list):
            raise ValueError(f"{group} must be an array.")
        if group == "benchmark_checks":
            data[group] = [normalize_check(row, stored=stored) for row in rows]
            keys = {_row_key(group, row) for row in data[group]}
            if len(keys) != len(rows):
                raise ValueError("Duplicate benchmark check for the same model and effort.")
            continue
        entries = []
        seen_keys = set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError(f"Each {group} row must be an object.")
            extra = ("provider", "released", "url") if group == "models" else ("date", "value", "url")
            required = set(key_fields + extra)
            optional = {"family"} if group == "models" else set()
            if not required <= row.keys() <= required | optional:
                raise ValueError(f"In {group}, expected fields {', '.join(sorted(required))}.")
            identifiers = ("model", "provider") if group == "models" else key_fields
            if not all(isinstance(row[key], str) and IDENTIFIER.fullmatch(row[key]) for key in identifiers):
                raise ValueError(f"Invalid identifier in {group}: {row.get('model')!r}.")
            if not valid_url(row["url"]):
                raise ValueError("Each row requires an HTTPS source URL without credentials.")
            key = _row_key(group, row)
            if key in seen_keys:
                raise ValueError(f"Duplicate {group} entry for {row['model']!r}.")
            seen_keys.add(key)
            if group == "models":
                if row["released"] is not None and not valid_date(row["released"]):
                    raise ValueError("released must be an ISO date or null.")
                if "family" in row:
                    family = row["family"]
                    if not isinstance(family, str) or not SLUG.fullmatch(family) or family.lower() == "unknown":
                        raise ValueError("Model family must be a family ID such as claude or openai.")
            else:
                validate_metric_unit(row["metric"], row["unit"], strict_profiles=strict_units)
                if not valid_date(row["date"]) or row["unit"] not in UNITS:
                    raise ValueError("Each measurement needs an ISO date and a supported unit.")
                if row["date"] > latest:
                    raise ValueError(f"Measurement date {row['date']} is more than one day in the future.")
                value = row["value"]
                if type(value) not in (int, float):
                    raise ValueError("Measurements must be finite, nonnegative numbers.")
                try:
                    finite = math.isfinite(value)
                except OverflowError:
                    finite = False
                if not finite or value < 0:
                    raise ValueError("Measurements must be finite, nonnegative numbers.")
                if row["unit"] == "percent" and value > 100:
                    raise ValueError("A percentage must be between 0 and 100.")
                if isinstance(value, float) and value == 0.0:
                    row = {**row, "value": 0.0}
            entries.append(row)
        data[group] = entries
    return data


def canonical_provider(raw):
    """Map every spelling the resolver accepts for a provider to its catalog ID."""
    from resolve_lanes import normalize_pool  # resolve_lanes imports this module.

    pool = normalize_pool(raw)
    return PROVIDER_ALIASES.get(pool, pool)


def merge(previous, incoming, *, older=False):
    """Add incoming rows to previous ones. With older, they only fill in what is missing about a known model."""
    merged = {}
    for group in KEYS:
        rows = {}
        for row in previous[group] + incoming[group]:
            key = _row_key(group, row)
            old = rows.get(key)
            if group in ("measurements", "benchmark_checks") and old and row["date"] < old["date"]:
                continue
            if group == "models" and old and canonical_provider(row["provider"]) != canonical_provider(old["provider"]):
                raise ValueError(f"Conflicting providers for {row['model']}. Use qualified model IDs.")
            if group == "models" and old and older:
                row = {**row, **{field: value for field, value in old.items() if value is not None}}
            if group == "models" and old and row["released"] is None:
                row = {**row, "released": old["released"]}
            if group == "models" and old and "family" in old and "family" not in row:
                row = {**row, "family": old["family"]}
            rows[key] = row
        merged[group] = [row for _, row in sorted(rows.items())]
    return merged


def drop_low_effort(data):
    """Leave out `low` rows. No default lane uses them and they clutter the comparison."""
    return {group: rows if group == "models" else [row for row in rows if row["effort"].lower() != "low"]
            for group, rows in data.items()}


def source_link(row):
    return f'<{row["url"]}>'


def display(value):
    return format(value, ".10g")


def render(baseline, data, audit):
    lines = [
        "## Live workspace measurements",
        "",
        "Averages use each reported source once per exact model, effort, metric, "
        "unit and cohort. Compare rows only on a shared cohort and matched evidence. "
        "Missing values remain unknown.",
        "",
        "### Model releases",
        "",
        "| Exact model ID | Provider | Release date | Source |",
        "| --- | --- | --- | --- |",
    ]
    for row in data["models"]:
        lines.append(
            f'| `{row["model"]}` | {row["provider"]} | '
            f'{row["released"] or "Unknown"} | {source_link(row)} |'
        )

    model_labels = {row["model"].lower(): row["model"] for row in data["models"]}
    grouped = defaultdict(list)
    for row in data["measurements"]:
        key = tuple(row[k].lower() for k in ("model", "effort", "metric", "cohort", "unit"))
        grouped[key].append(row)
    lines.extend(matrix(data, grouped))
    if data["measurements"]:
        lines += [
            "",
            "### Scores and profile averages",
            "",
            "| Model | Effort | Metric | Cohort | Unit | Mean | n | Range | Latest |",
            "| --- | --- | --- | --- | --- | ---: | ---: | --- | --- |",
        ]
        for (model_k, effort_k, metric_k, cohort_k, unit), rows in sorted(grouped.items()):
            models_seen = {row["model"] for row in rows}
            efforts_seen = {row["effort"] for row in rows}
            metrics_seen = {row["metric"] for row in rows}
            cohorts_seen = {row["cohort"] for row in rows}
            disp_model = model_labels.get(model_k) or (model_k if model_k in models_seen else min(models_seen))
            disp_effort = effort_k if effort_k in efforts_seen else min(efforts_seen)
            disp_metric = SUITE_BY_LOWER.get(metric_k) or (metric_k if metric_k in metrics_seen else min(metrics_seen))
            disp_cohort = cohort_k if cohort_k in cohorts_seen else min(cohorts_seen)
            values = [row["value"] for row in rows]
            latest = max(row["date"] for row in rows)
            lines.append(
                f"| `{disp_model}` | {disp_effort} | {disp_metric} | {disp_cohort} | {unit} | "
                f"{display(statistics.fmean(values))} | {len(values)} | "
                f"{display(min(values))}–{display(max(values))} | {latest} |"
            )
        lines += [
            "",
            "### Source observations",
            "",
            "| Model | Effort | Metric | Cohort | Value | Unit | Date | Source |",
            "| --- | --- | --- | --- | ---: | --- | --- | --- |",
        ]
        for row in data["measurements"]:
            lines.append(
                f'| `{row["model"]}` | {row["effort"]} | {row["metric"]} | {row["cohort"]} | '
                f'{display(row["value"])} | {row["unit"]} | {row["date"]} | '
                f'{row["source"]} {source_link(row)} |'
            )
    state_data = data.copy()
    if audit is not None:
        lines.extend(render_audit(audit))
        state_data["catalog_audit"] = audit
    state = json.dumps(state_data, indent=2, sort_keys=True, ensure_ascii=True, allow_nan=False)
    return baseline.rstrip() + "\n" + DELIMITER + "\n".join(lines) + "\n" + STATE_START + state + STATE_END + "\n"


def validate_audit(audit):
    if not isinstance(audit, dict):
        raise ValueError("catalog_audit must be a JSON object.")
    required = {"checked_on", "complete", "missing_providers", "providers"}
    allowed = required | {"selected_models"}
    if not (required <= audit.keys() <= allowed):
        raise ValueError("catalog_audit has missing or unexpected fields.")
    if not valid_date(audit["checked_on"]):
        raise ValueError("catalog_audit.checked_on must be an ISO date.")
    if type(audit["complete"]) is not bool:
        raise ValueError("catalog_audit.complete must be a boolean.")
    missing_providers = require_list(audit["missing_providers"], "catalog_audit.missing_providers")
    if len({identifier(pid, "missing provider ID", SLUG) for pid in missing_providers}) != len(missing_providers):
        raise ValueError("catalog_audit.missing_providers contains duplicate entries.")
    if "selected_models" in audit:
        selected = require_list(audit["selected_models"], "catalog_audit.selected_models")
        if len({identifier(model, "selected model ID") for model in selected}) != len(selected):
            raise ValueError("catalog_audit.selected_models contains duplicate entries.")
    seen_providers = set()
    for row in require_list(audit["providers"], "catalog_audit.providers"):
        fields(
            row,
            "id complete sources anchors missing_anchors unresolved newer_releases",
            "catalog_audit provider",
        )
        pid = identifier(row["id"], "catalog_audit provider ID", SLUG)
        if pid in seen_providers:
            raise ValueError(f"Duplicate provider in catalog_audit: {pid}.")
        seen_providers.add(pid)
        if type(row["complete"]) is not bool:
            raise ValueError(f"catalog_audit provider {pid} complete must be a boolean.")
        if type(row["newer_releases"]) is not int or row["newer_releases"] < 0:
            raise ValueError(f"catalog_audit provider {pid} newer_releases must be a non-negative integer.")
        sources = row["sources"]
        if not isinstance(sources, dict):
            raise ValueError(f"catalog_audit provider {pid} sources must be an object.")
        for url, state in sources.items():
            if not valid_url(url) or not isinstance(state, str) or state not in AUDIT_SOURCE_STATES:
                raise ValueError(f"Invalid source audit entry for {pid}.")
        seen_anchor_families = set()
        for anchor in require_list(row["anchors"], f"catalog_audit provider {pid} anchors"):
            fields(anchor, "family model released url", "catalog_audit anchor")
            family = identifier(anchor["family"], "catalog_audit anchor family", SLUG)
            if family in seen_anchor_families:
                raise ValueError(f"Duplicate anchor family in catalog_audit for {pid}: {family}.")
            seen_anchor_families.add(family)
            identifier(anchor["model"], "catalog_audit anchor model ID")
            if not valid_date(anchor["released"]) or not valid_url(anchor["url"]):
                raise ValueError(f"Invalid anchor date or URL in catalog_audit for {pid}.")
        missing_anchors = require_list(row["missing_anchors"], f"catalog_audit provider {pid} missing_anchors")
        if len({identifier(name, "catalog_audit missing anchor model ID") for name in missing_anchors}) != len(missing_anchors):
            raise ValueError(f"Duplicate missing_anchors entry in catalog_audit for {pid}.")
        unresolved = require_list(row["unresolved"], f"catalog_audit provider {pid} unresolved")
        if len({identifier(name, "catalog_audit unresolved model ID") for name in unresolved}) != len(unresolved):
            raise ValueError(f"Duplicate unresolved entry in catalog_audit for {pid}.")
    return audit


def read_previous(path):
    """Return the file's archive, observations and audit.

    The archive stays as it was: a profile kept from an earlier release can still authorize its models.
    The resolver adds reference models that a newer release bundles.
    """
    if not path.exists():
        return BASELINE.read_text(encoding="utf-8-sig"), normalize({}), None
    baseline, separator, generated = path.read_text(encoding="utf-8-sig").partition(DELIMITER)
    if (
        not separator
        or OBSERVATIONS_MARKER_RE.search(baseline)
        or len(OBSERVATIONS_START_RE.findall(generated)) != 1
        or len(OBSERVATIONS_END_RE.findall(generated)) != 1
        or generated.count(STATE_START) != 1
        or not generated.rstrip().endswith(STATE_END)
    ):
        raise ValueError(f"{path} is not a recognized generated snapshot. Move or repair it before refreshing.")
    state = generated.split(STATE_START, 1)[1].rsplit(STATE_END, 1)[0]
    stored = json.loads(state)
    if not isinstance(stored, dict):
        raise ValueError(f"{path} state block must contain a JSON object.")
    audit = stored.pop("catalog_audit", None)
    if audit is not None:
        audit = validate_audit(audit)
    return baseline, normalize(stored), audit


def render_audit(audit):
    validate_audit(audit)
    status = "complete against registered sources" if audit["complete"] else "incomplete"
    lines = ["", "### Latest catalog check", "", f'{audit["checked_on"]} · Coverage {status}.']
    if "selected_models" in audit:
        choices = ", ".join(f"`{model}`" for model in audit["selected_models"]) or "none"
        lines.append(f"Selected for this refresh: {choices}.")
    if audit["missing_providers"]:
        lines.append("Unchecked providers: " + ", ".join(audit["missing_providers"]) + ".")
    lines.append("")
    for row in audit["providers"]:
        state = "complete" if row["complete"] else "incomplete"
        lines.append(f'- **{row["id"]}** · {state}. Newer releases verified: {row["newer_releases"]}.')
        for url, source_state in row["sources"].items():
            lines.append(f"  - {source_state} · <{url}>")
        for anchor in row["anchors"]:
            lines.append(f'  - Reference `{anchor["model"]}` · {anchor["released"]} · {source_link(anchor)}')
        if row["missing_anchors"]:
            names = ", ".join(row["missing_anchors"])
            lines.append(f"  - Missing dates for skill reference models: {names}.")
        if row["unresolved"]:
            names = ", ".join(row["unresolved"])
            lines.append(f"  - Unresolved model IDs or release order: {names}.")
    return lines


def catalog_selection(args, providers, incoming):
    if incoming["models"]:
        raise ValueError("In catalog mode, model records come from the verified report.")
    result = verify_scan(read_json(args.catalog_report), providers)
    discovered = {row["model"]: row for row in result["models"]}
    selected = unique_choices(args.select)
    if discovered and not selected:
        raise ValueError("No model selected. Show the verified model list and wait for the user's choice.")
    if selected - discovered.keys():
        raise ValueError("Selections are not in the verified catalog report: " + ", ".join(sorted(selected - discovered.keys())))
    incoming["models"] = [row for model, row in discovered.items() if model in selected]
    audit = result["audit"]
    audit["selected_models"] = sorted(selected)
    return audit


def unique_choices(values):
    choices = set(values or ())
    if values and len({value.lower() for value in values}) != len(values):
        raise ValueError("The same model ID was selected more than once.")
    return choices


def validate_named_selection(args, providers, local, incoming):
    chosen = unique_choices(args.model)
    supplied = {row["model"] for row in incoming["models"]}
    if len(incoming["models"]) != len(chosen) or chosen != supplied:
        raise ValueError("Supply one documented release record for every selected exact model ID, and no extra model records.")

    entry = None
    if args.provider_entry:
        draft = validate_provider(read_json(args.provider_entry))
        local_by_id = {item["id"]: item for item in local}
        if draft["id"] in providers or draft["id"] in PROVIDER_ALIASES:
            registered = local_by_id.get(draft["id"])
            if registered is None:
                raise ValueError(f"{draft['id']} is a built-in provider; do not pass --provider-entry.")
            if registered != draft:
                raise ValueError(f"Provider entry for {draft['id']} does not match the registered provider.")
            entry = registered
        elif not args.preview:
            raise ValueError("Register the chosen provider before writing its measurements.")
        else:
            entry = draft
    elif len(chosen) != 1:
        raise ValueError("A named refresh accepts one model. Use a provider entry for multiple models from that provider.")

    for model in incoming["models"]:
        provider_key = model["provider"].lower()
        if entry is not None and entry["id"] != provider_key:
            raise ValueError(f"{model['model']} is not in the chosen provider scope.")
        provider = entry or providers.get(canonical_provider(provider_key))
        if provider and not official_url(model["url"], provider):
            raise ValueError(f"{model['model']} needs a release or model page from its provider.")


def scoped_input(args, workspace, incoming):
    if not (args.catalog_report or args.model):
        return None
    providers, local = registry(workspace)
    if args.catalog_report:
        audit = catalog_selection(args, providers, incoming)
    else:
        validate_named_selection(args, providers, local, incoming)
        audit = None
    eligible = {row["model"] for row in incoming["models"]}
    eligible_ci = {model.lower() for model in eligible}
    if any(row["model"].lower() not in eligible_ci for row in incoming["measurements"]):
        raise ValueError("Measurements include a model outside the verified refresh scope.")
    require_coverage(incoming, eligible)
    return audit


def lane_name(row):
    return f"{row['model']}:{row['effort']}@{row['pool']}" if row else "none"


def reference_changes(before, after):
    def values(row):
        role = before["role"]
        profiles = ("accuracy", "reasoning", "knowledge") if role == "review" else (role,)
        return {**{key: row["profiles"][key] for key in profiles},
                "s/task": row["latency_s"], "timing": row["latency_kind"]}

    def cell(value):
        if value is None:
            return "missing"
        return value if isinstance(value, str) else display(value)

    old = {lane_name(row): values(row) for row in before["ranked"]}
    new = {lane_name(row): values(row) for row in after["ranked"]}
    for name in sorted(old.keys() | new.keys()):
        if name not in old or name not in new:
            yield f"{name} {'added' if name in new else 'removed'}"
            continue
        for field, a in old[name].items():
            b = new[name][field]
            if a != b:
                yield f"{name} {field} {cell(a)} -> {cell(b)}"


def routing_effects(workspace, rendered, *, preview, reference):
    from resolve_lanes import ROLES, dispatch_ok, resolve_from_paths

    def decision(report):
        ranked = report["ranked"]
        scored = sum(row["score"] is not None for row in ranked)
        starts = sum(dispatch_ok(row, authorized=not report["advisory"]) for row in ranked)
        return lane_name(report["recommended"]), scored, starts

    proposed = workspace / "proposed.md"
    proposed.write_text(rendered, encoding="utf-8")
    now = datetime.now(timezone.utc)
    # Compare against the last known quota even after the live dispatch cutoff.
    stale_minutes = timedelta.max // timedelta(minutes=1)
    lines = []
    loss = False
    for role in ROLES:
        for restricted in (False, True):
            options = dict(workspace=workspace, role=role, restricted_data=restricted, now=now,
                           unit_size="m", stale_minutes=stale_minutes)
            before = resolve_from_paths(**options)
            after = resolve_from_paths(**options, measurements_path=proposed)

            old, new = decision(before), decision(after)
            if old == new and not preview:
                continue
            line = (f"{role} (restricted {'on' if restricted else 'off'}) recommended {old[0]} -> {new[0]}, "
                    f"scored {old[1]} -> {new[1]}, startable {old[2]} -> {new[2]} (medium unit)")
            if (old[1] and not new[1]) or (old[2] and not new[2]):
                loss = True
                if after["score_basis"] == "workspace":
                    line += (f". In cohort {after['score_cohort']}, workspace scores exist for "
                             f"{new[1]} of {len(after['ranked'])} lanes")
                elif not new[1]:
                    line += ". No comparable cohort or reference scores remain"
                else:
                    line += ". No scored lane can start a medium unit"
            lines.append(line)
            if reference and old != new:
                lines.extend(f"  {change}" for change in reference_changes(before, after))
    return lines, loss


def prepare_import(baseline, previous, prior_audit, incoming, audit):
    older = (audit is not None and prior_audit is not None
             and audit["checked_on"] < prior_audit["checked_on"])
    merged = merge(previous, incoming, older=older)
    data = drop_low_effort(merged)
    dropped = sum(len(merged[group]) - len(data[group]) for group in KEYS)
    if dropped:
        print(f"Left out {dropped} low-effort rows.", file=sys.stderr)
    data = with_profiles(data, incoming=incoming["measurements"])
    if older:
        print(f"Kept the newer catalog check of {prior_audit['checked_on']}.", file=sys.stderr)
        audit = prior_audit
    summary = f"{len(data['models'])} releases, {len(data['measurements'])} observations."
    if audit is not None:
        state = "complete against registered sources" if audit["complete"] else "incomplete"
        summary += f" Catalog coverage: {state}. See the Latest catalog check section for details."
    return render(baseline, data, audit if audit is not None else prior_audit), summary


def refresh_workspace(args, workspace, output, incoming, audit):
    from resolve_lanes import WORKSPACE_PROFILE, WORKSPACE_STATE

    reference = args.compare_reference or args.use_installed_reference
    readonly = args.preview or (reference and not args.use_installed_reference)
    while True:
        with TemporaryDirectory() as folder:
            snapshot = Path(folder)
            (snapshot / DESTINATION).parent.mkdir()
            for path in (WORKSPACE_PROFILE, WORKSPACE_STATE, LIMITS_FILE, OUTCOMES_FILE, DESTINATION):
                if (workspace / path).is_file():
                    copyfile(workspace / path, snapshot / path)
            saved = snapshot / DESTINATION
            baseline, previous, prior_audit = read_previous(saved)
            original = saved.read_bytes() if saved.exists() else None
            notices = StringIO()
            if reference:
                installed = BASELINE.read_text(encoding="utf-8-sig").rstrip()
                if baseline.rstrip() == installed:
                    print("No routing changes. The project already uses the installed reference.")
                    return
                generated = saved.read_text(encoding="utf-8-sig").partition(DELIMITER)[2]
                rendered = installed + "\n" + DELIMITER + generated
            else:
                with redirect_stderr(notices):
                    rendered, summary = prepare_import(baseline, previous, prior_audit, incoming, audit)
            lines, loss = routing_effects(snapshot, rendered, preview=args.preview, reference=reference)

        messages = notices.getvalue().splitlines()
        warning = "Use --accept-loss to save anyway."
        if readonly:
            print(notices.getvalue(), end="", file=sys.stderr)
            print("\n".join(lines) or "No routing changes.")
            if loss:
                print(warning, file=sys.stderr)
            if args.preview and not reference:
                print("\n" + rendered, end="")
            return
        if loss and not args.accept_loss:
            if messages:
                print(" ".join(messages), file=sys.stderr)
            print("\n".join(lines), file=sys.stderr)
            print(f"Nothing saved. {warning}", file=sys.stderr)
            sys.exit(3)
        with state_lock(output):
            # Another import may have finished while the resolver ran. Recheck its merged result.
            if (output.read_bytes() if output.exists() else None) != original:
                continue
            if messages:
                print(" ".join(messages), file=sys.stderr)
            if lines:
                print("\n".join(lines), flush=True)
            if reference:
                with NamedTemporaryFile(dir=output.parent, prefix=output.name + ".", suffix=".bak", delete=False) as backup:
                    backup.write(original)
                summary = f"Installed reference saved. Backup: {backup.name}"
            write_atomic(output, rendered)
            print(f"{output}: {summary}")
            return


def _configure_stdio():
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main():
    _configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True, help="Explicit project root.")
    parser.add_argument("--input", help="Observation JSON file or - for stdin.")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--model", action="append", help="Import this exact model ID. Repeat with --provider-entry.")
    scope.add_argument("--catalog-report", help="Import chosen models from this verified catalog report.")
    parser.add_argument("--select", action="append", help="Exact model ID chosen from --catalog-report. Repeat for each choice.")
    parser.add_argument("--provider-entry", help="Provider registration JSON for a provider-scoped --model import.")
    parser.add_argument("--preview", action="store_true", help="Show routing and the merged document without writing.")
    parser.add_argument("--accept-loss", action="store_true", help="Save even if a role loses all scores or starts.")
    parser.add_argument("--compare-reference", action="store_true", help="Show routing with the installed reference.")
    parser.add_argument("--use-installed-reference", action="store_true", help="Back up and replace the project reference.")
    args = parser.parse_args()
    if (args.compare_reference or args.use_installed_reference) and (args.input or args.model or args.catalog_report):
        parser.error("Run reference commands separately from score imports.")
    if args.select and not args.catalog_report:
        parser.error("--select requires --catalog-report.")
    if args.provider_entry and not args.model:
        parser.error("--provider-entry requires one or more --model choices.")
    if args.provider_entry and args.provider_entry == (args.input or "-"):
        parser.error("Use separate inputs for the provider entry and the observations.")
    if args.input == args.catalog_report == "-":
        parser.error("Only one of --input and --catalog-report can use stdin.")
    try:
        workspace = workspace_path(args.workspace)
        output = safe_output(workspace, DESTINATION)
        if args.compare_reference or args.use_installed_reference:
            return refresh_workspace(args, workspace, output, None, None)
        if args.catalog_report and args.input is None:
            incoming = normalize({})
        else:
            incoming = normalize(read_json(args.input or "-"), strict_units=True, stored=False)
        audit = scoped_input(args, workspace, incoming)
        if audit is None and not any(incoming.values()):
            raise ValueError("No verified release or measurement rows to import.")
        refresh_workspace(args, workspace, output, incoming, audit)
    except (ValueError, OSError, TypeError, KeyError, OverflowError, RecursionError) as error:
        parser.exit(1, f"Refresh failed: {error}\n")


if __name__ == "__main__":
    main()
