"""Target-scoped rejection classifier and circuit breaker for orchestration coordinators.

Persists rejection history in `.orchestration/target-rejects.json` keyed by a stable
target identifier so changing models or unit IDs never resets a target's circuit breaker.
Use the same event ID to retry a record command and a fresh event ID for a new rejection.

Rejection types:
- `env`: environment / tooling / brief / quota / timeout glitch. Never counts against the
  2-round target limit; warns on the 2nd `env` failure to switch to a fallback lane.
- `impl`: failing test / lint / typecheck / build or missed spec (requires `--evidence`).
  Counts toward the target limit. On the 2nd counted rejection when `type == "impl"` and
  no prior escalation was used, permits one single-step escalation; the next counted
  rejection automatically parks the target (`PARKED`).
- `scope`: new edge-case class, moving goalposts, or missing evidence. Never permits
  escalation; the 2nd counted rejection immediately parks the target (`PARKED`).
  Fail-safe: omitting `--evidence` for `impl` automatically reclassifies it as `scope`.
"""

import argparse
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
import sys
import unicodedata

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from resolve_lanes import _write_json_atomic  # noqa: E402
from state_lock import serialized_write  # noqa: E402


REJECTS_REL = Path(".orchestration") / "target-rejects.json"
VALID_TYPES = ("env", "impl", "scope")
VALID_STATUSES = ("open", "PARKED", "LOCKED")
LOCKED_STATUSES = ("PARKED", "LOCKED")
TARGET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _configure_stdio():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def local_today():
    return datetime.now().astimezone().strftime("%Y-%m-%d")


def is_valid_date(value):
    if not isinstance(value, str) or not DATE_RE.match(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def validate_target_name(name):
    if not isinstance(name, str) or not TARGET_RE.match(name):
        raise ValueError(
            f"Invalid target id {name!r}: use 1-80 chars matching [A-Za-z0-9][A-Za-z0-9._-]*"
        )
    return name


def plain_target(value):
    """Return the target ID from a `Target:` line without Markdown code, bold or quote marks."""
    pairs = {"`": "`", "*": "*", "_": "_", '"': '"', "'": "'", "“": "”", "‘": "’"}
    text = value.strip()
    while text and text[0] in pairs:
        inner = text.rstrip(" .,;:")  # A sentence can end after the closing mark.
        if len(inner) <= 2 or inner[-1] != pairs[text[0]]:
            break
        text = inner[1:-1].strip()
    bare = text.rstrip(" .,;:")
    return bare if bare.lower() in ("none", "yok") else text


def extract_field_values(lines, labels):
    """Return the values of Markdown or plain `Label: value` lines, with bold on any part of the line."""
    alt = "|".join(re.escape(label) for label in labels)
    pattern = re.compile(
        r"^(?:[ \t>]|(?:#{1,6}|[-*+]|\d{1,9}[.)]|\[[^\]]\])[ \t])*"  # Quote, heading, list and task marks.
        rf"([*_`]{{1,3}})?(?:{alt})([*_`]{{1,3}})?[ \t]*:[ \t]*(.*)$",
        re.IGNORECASE,
    )
    values = []
    for line in lines:
        match = pattern.match(line.lstrip("\ufeff"))
        if not match:
            continue
        opened, closed, value = match.group(1), match.group(2), match.group(3).strip()
        if opened and not closed:
            if value.startswith(opened):
                value = value[len(opened):]
            elif value.rstrip(" .,;:").endswith(opened):
                value = value.rstrip(" .,;:")[:-len(opened)]
        values.append(value.strip())
    return values


def resolve_target(registry, target):
    """Return the registry key for a target, ignoring letter case and sentence punctuation."""
    def fold(name):
        return unicodedata.normalize("NFC", name).casefold()

    for name in (target, target.rstrip(" .,;:")):
        if name in registry:
            return name
        match = next((key for key in registry if fold(key) == fold(name)), None)
        if match is not None:
            return match
    return target


def is_locked_entry(entry):
    return isinstance(entry, dict) and entry.get("status") in LOCKED_STATUSES


def _resolve_cycle_start(entry, rejects):
    raw_cs = entry.get("cycle_start", 0)
    if isinstance(raw_cs, bool) or not isinstance(raw_cs, int) or raw_cs < 0 or raw_cs > len(rejects):
        return 0
    return raw_cs


def evaluate_entry(entry):
    """Compute circuit-breaker state for a single target entry over its active cycle."""
    if not isinstance(entry, dict):
        return {
            "status": "open",
            "counted_rejects": 0,
            "env_failures": 0,
            "total_rejects": 0,
            "cycle_start": 0,
            "escalation_allowed": False,
            "escalation_used": False,
            "park_required": False,
            "locked": False,
            "last_counted": None,
            "last_counted_date": "",
        }

    rejects = entry.get("rejects") or []
    cycle_start = _resolve_cycle_start(entry, rejects)
    active_rejects = rejects[cycle_start:]
    counted = [r for r in active_rejects if isinstance(r, dict) and r.get("type") != "env"]
    env_count = len(active_rejects) - len(counted)
    last_counted = counted[-1] if counted else None
    locked = is_locked_entry(entry)
    escalation_obj = entry.get("escalation")
    escalation_allowed = (
        len(counted) == 2
        and last_counted is not None
        and last_counted.get("type") == "impl"
        and isinstance(escalation_obj, dict)
        and not locked
    )
    park_required = len(counted) >= 2 and not escalation_allowed
    return {
        "status": entry.get("status", "open"),
        "counted_rejects": len(counted),
        "env_failures": env_count,
        "total_rejects": len(rejects),
        "cycle_start": cycle_start,
        "escalation_allowed": escalation_allowed,
        "escalation_used": isinstance(escalation_obj, dict),
        "park_required": park_required,
        "locked": locked,
        "last_counted": last_counted,
        "last_counted_date": max(
            (item["date"] for item in counted if isinstance(item.get("date"), str)), default=""),
    }


def blocked_since(entry):
    """Return the latest date of a counted rejection in this cycle or of a lock, or an empty string.

    Records can be added with an earlier date, so their order in the file says nothing about time.
    """
    rejects = entry.get("rejects") or []
    active = rejects[evaluate_entry(entry)["cycle_start"]:]
    dates = [item.get("date") for item in active if isinstance(item, dict) and item.get("type") != "env"]
    dates += [event.get("date") for event in entry.get("events") or []
              if isinstance(event, dict) and event.get("type") in ("locked", "parked")]
    return max((day for day in dates if isinstance(day, str)), default="")


def approval_missing(entry):
    """Whether work on this target must wait for an approval recorded with `approve`.

    An approval from before the latest rejection or lock belongs to an earlier cycle.
    """
    state = evaluate_entry(entry)
    approval = entry.get("operator_approval") if isinstance(entry, dict) else None
    return (state["locked"] or state["park_required"]) and (approval is None or approval < blocked_since(entry))


def _check_not_symlink(path):
    if path.is_symlink():
        raise ValueError(f"Refusing to read or write symlinked path: {path}")


def _validate_registry(data):
    if not isinstance(data, dict):
        raise ValueError("target-rejects.json must contain a JSON object.")
    for target, entry in data.items():
        validate_target_name(target)
        if not isinstance(entry, dict):
            raise ValueError(f"Entry for target {target!r} must be a JSON object.")
        if entry.get("status") not in VALID_STATUSES:
            raise ValueError(f"Invalid status for target {target!r}: {entry.get('status')!r}")
        rejects = entry.get("rejects")
        if not isinstance(rejects, list):
            raise ValueError(f"rejects for target {target!r} must be a list.")
        if "cycle_start" in entry:
            cs = entry["cycle_start"]
            if isinstance(cs, bool) or not isinstance(cs, int) or cs < 0 or cs > len(rejects):
                raise ValueError(f"Invalid cycle_start for target {target!r}: {cs!r}")
        for rec in rejects:
            if not isinstance(rec, dict):
                raise ValueError(f"Malformed reject record in target {target!r}.")
            if not is_valid_date(rec.get("date")):
                raise ValueError(f"Invalid reject date in target {target!r}: {rec.get('date')!r}")
            if not isinstance(rec.get("unit"), str) or not isinstance(rec.get("reason"), str):
                raise ValueError(f"Reject record in {target!r} requires string unit and reason.")
            if rec.get("type") not in VALID_TYPES:
                raise ValueError(f"Invalid reject type in {target!r}: {rec.get('type')!r}")
            if rec.get("evidence") is not None and not isinstance(rec.get("evidence"), str):
                raise ValueError(f"Invalid evidence in {target!r}.")
        approval = entry.get("operator_approval")
        if approval is not None and not is_valid_date(approval):
            raise ValueError(f"Invalid operator_approval date in {target!r}: {approval!r}")
        esc = entry.get("escalation")
        if esc is not None:
            if not isinstance(esc, dict) or not is_valid_date(esc.get("date")) or not isinstance(esc.get("unit"), str):
                raise ValueError(f"Invalid escalation metadata in {target!r}.")
        events = entry.get("events")
        if not isinstance(events, list):
            raise ValueError(f"events for target {target!r} must be a list.")
    return data


def load_registry(workspace):
    ws = Path(workspace)
    orch_dir = ws / ".orchestration"
    if orch_dir.is_symlink():
        raise ValueError(f"Refusing symlinked orchestration directory: {orch_dir}")
    path = ws / REJECTS_REL
    _check_not_symlink(path)
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError(f"Could not read {path}: {exc}") from exc
    return _validate_registry(raw)


def save_registry(workspace, data):
    _validate_registry(data)
    ws = Path(workspace)
    orch_dir = ws / ".orchestration"
    if orch_dir.is_symlink():
        raise ValueError(f"Refusing symlinked orchestration directory: {orch_dir}")
    orch_dir.mkdir(parents=True, exist_ok=True)
    path = ws / REJECTS_REL
    _check_not_symlink(path)
    _write_json_atomic(path, data)


def _registry_path(workspace, **kwargs):
    return Path(workspace) / REJECTS_REL


@serialized_write(_registry_path)
def record_rejection(
    workspace, *, target, unit, reason, reject_type=None, evidence="", today=None,
    event_id=None, attempt=None,
):
    """Record a rejection or return the current target state for a matching replay."""
    validate_target_name(target)
    if not unit or not unit.strip():
        raise ValueError("--unit must be non-empty.")
    if not reason or not reason.strip():
        raise ValueError("--reason must be non-empty.")
    for flag, value in (("--event-id", event_id), ("--attempt", attempt)):
        if value is not None and (not isinstance(value, str) or not value.strip() or not value.isprintable()):
            raise ValueError(f"{flag} must be a non-empty printable identifier.")

    day = today or local_today()
    if not is_valid_date(day):
        raise ValueError(f"Invalid date {day!r}; expected YYYY-MM-DD.")

    evidence_clean = (evidence or "").strip()
    warnings = []

    if reject_type is None:
        effective_type = "scope"
        warnings.append("No --type provided; defaulting conservatively to 'scope'.")
    elif reject_type not in VALID_TYPES:
        raise ValueError(f"Invalid --type {reject_type!r}; choose from {', '.join(VALID_TYPES)}.")
    elif reject_type == "impl" and not evidence_clean:
        effective_type = "scope"
        warnings.append("Missing --evidence for 'impl' rejection; reclassified conservatively as 'scope'.")
    else:
        effective_type = reject_type

    reg = load_registry(workspace)
    target = resolve_target(reg, target)
    entry = reg.setdefault(
        target,
        {
            "status": "open",
            "rejects": [],
            "operator_approval": None,
            "escalation": None,
            "events": [],
        },
    )

    record = {
        "date": day,
        "unit": unit.strip(),
        "type": effective_type,
        "reason": reason.strip(),
        "evidence": evidence_clean,
    }
    if event_id is not None or attempt is not None:
        for prior in entry["rejects"]:
            if prior.get("event_id") != event_id:
                continue
            if (
                prior.get("attempt") == attempt
                and prior.get("raw_type", prior["type"]) == reject_type
                # The default day belongs to the original event, even on an overnight retry.
                and all(prior.get(key) == value for key, value in record.items() if key != "date" or today is not None)
            ):
                return {
                    "target": target,
                    "entry": entry,
                    "summary": evaluate_entry(entry),
                    "warnings": warnings,
                    "duplicate": True,
                }
            if event_id is not None:
                raise ValueError(
                    f"Rejection event ID {event_id!r} identity conflict for target {target!r}. "
                    "Use a new event ID for a different rejection."
                )
        # Preserve the requested type when classification changed it.
        if reject_type != effective_type:
            record["raw_type"] = reject_type
        if event_id is not None:
            record["event_id"] = event_id
        if attempt is not None:
            record["attempt"] = attempt

    was_locked = is_locked_entry(entry)
    if was_locked:
        warnings.append(
            f"Target {target!r} is already {entry['status']}; rejection recorded for audit history. "
            "Do not dispatch further work without explicit operator approval and `reopen`."
        )

    entry["rejects"].append(record)
    if effective_type != "env":
        entry["operator_approval"] = None

    cycle_start = _resolve_cycle_start(entry, entry["rejects"])
    active_rejects = entry["rejects"][cycle_start:]
    counted = [r for r in active_rejects if r.get("type") != "env"]
    env_count = len(active_rejects) - len(counted)

    if effective_type == "env":
        if env_count >= 2:
            warnings.append(
                f"Target {target!r} hit {env_count} environment failures; switch to a fallback lane."
            )
    elif not is_locked_entry(entry):
        if len(counted) == 2 and effective_type == "impl" and entry.get("escalation") is None:
            entry["escalation"] = {"date": day, "unit": unit.strip()}
            entry["events"].append({"date": day, "type": "escalation_opened", "unit": unit.strip()})
            warnings.append(
                f"Target {target!r} hit 2nd impl rejection; ONE single-step escalation permitted before PARKED."
            )
        elif len(counted) >= 2:
            entry["status"] = "PARKED"
            entry["events"].append({"date": day, "type": "parked", "reason": reason.strip()})
            warnings.append(
                f"Target {target!r} automatically PARKED ({len(counted)} counted rejections). "
                f"Defer to Morning Queue / operator approval."
            )

    save_registry(workspace, reg)
    return {
        "target": target,
        "entry": entry,
        "summary": evaluate_entry(entry),
        "warnings": warnings,
        "duplicate": False,
    }


@serialized_write(_registry_path)
def set_lock_status(workspace, *, target, status, reason="", today=None):
    validate_target_name(target)
    if status not in LOCKED_STATUSES:
        raise ValueError(f"Lock status must be one of {', '.join(LOCKED_STATUSES)}.")
    day = today or local_today()
    if not is_valid_date(day):
        raise ValueError(f"Invalid date {day!r}; expected YYYY-MM-DD.")

    reg = load_registry(workspace)
    target = resolve_target(reg, target)
    entry = reg.setdefault(
        target,
        {
            "status": "open",
            "rejects": [],
            "operator_approval": None,
            "escalation": None,
            "events": [],
        },
    )
    entry["status"] = status
    entry["operator_approval"] = None
    ev = {"date": day, "type": "locked", "status": status}
    if reason and reason.strip():
        ev["reason"] = reason.strip()
    entry["events"].append(ev)
    save_registry(workspace, reg)
    return {"target": target, "entry": entry, "summary": evaluate_entry(entry)}


@serialized_write(_registry_path)
def approve_target(workspace, *, target, approval_date=None):
    validate_target_name(target)
    day = approval_date or local_today()
    if not is_valid_date(day):
        raise ValueError(f"Invalid date {day!r}; expected YYYY-MM-DD.")
    reg = load_registry(workspace)
    target = resolve_target(reg, target)
    if target not in reg:
        raise ValueError(f"Target {target!r} not found in {REJECTS_REL}.")
    entry = reg[target]
    if day < blocked_since(entry):
        raise ValueError(
            f"The approval date {day} is before the latest rejection or lock of {target!r} ({blocked_since(entry)})."
        )
    entry["operator_approval"] = day
    entry["events"].append({"date": day, "type": "approved"})
    save_registry(workspace, reg)
    return {"target": target, "entry": entry, "summary": evaluate_entry(entry)}


@serialized_write(_registry_path)
def reopen_target(workspace, *, target, approval_date=None):
    validate_target_name(target)
    day = approval_date or local_today()
    if not is_valid_date(day):
        raise ValueError(f"Invalid date {day!r}; expected YYYY-MM-DD.")
    reg = load_registry(workspace)
    target = resolve_target(reg, target)
    if target not in reg:
        raise ValueError(f"Target {target!r} not found in {REJECTS_REL}.")
    entry = reg[target]
    if approval_missing(entry):
        raise ValueError(
            f"Target {target!r} is {entry['status']} without a recorded operator approval. "
            "Ask the operator, record the decision with `approve`, then run `reopen`."
        )
    state = evaluate_entry(entry)
    if not (state["locked"] or state["park_required"]):
        raise ValueError(f"Target {target!r} is already open; its counted rejections stay as they are.")
    entry["cycle_start"] = len(entry["rejects"])
    entry["escalation"] = None
    entry["status"] = "open"
    entry["events"].append({"date": day, "type": "reopened"})
    save_registry(workspace, reg)
    return {"target": target, "entry": entry, "summary": evaluate_entry(entry)}


def format_status_text(reg, target=None):
    items = [(target, reg[target])] if target else sorted(reg.items())
    if not items:
        return "No target rejections recorded (.orchestration/target-rejects.json)."
    lines = []
    for name, entry in items:
        ev = evaluate_entry(entry)
        esc_txt = "used" if ev["escalation_used"] else "unused"
        appr = entry.get("operator_approval") or "none"
        lines.append(
            f"- {name}: status={ev['status']} · counted={ev['counted_rejects']} "
            f"(total={ev['total_rejects']}) · env={ev['env_failures']} · "
            f"escalation={esc_txt} · approval={appr}"
        )
    return "\n".join(lines)


def build_parser():
    parser = argparse.ArgumentParser(
        description="Target-scoped rejection classifier (env/impl/scope) and circuit breaker."
    )
    parser.add_argument("--workspace", default=".", help="Repository workspace root (default: .)")
    parser.add_argument("--format", choices=("text", "json"), default="text", help="Output format")
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Show tracked targets and circuit-breaker state.")
    p_status.add_argument("--target", default=None, help="Optional target ID filter.")

    p_rec = sub.add_parser("record", help="Record a rejection against a stable target ID.")
    p_rec.add_argument("--target", required=True, help="Stable target ID (e.g., billing-parser).")
    p_rec.add_argument("--unit", required=True, help="Unit ID that failed (e.g., U-03).")
    p_rec.add_argument("--reason", required=True, help="Short root-cause summary.")
    p_rec.add_argument("--type", dest="reject_type", choices=VALID_TYPES, default=None, help="env | impl | scope")
    p_rec.add_argument("--evidence", default="", help="Concrete failing test/build/log evidence.")
    p_rec.add_argument("--date", default=None, help="Override date YYYY-MM-DD (default: local today).")
    p_rec.add_argument(
        "--event-id", help="Target-scoped event ID. Reuse it with the same payload on retry.",
    )
    p_rec.add_argument(
        "--attempt", help="Attempt ID. Without an event ID, repeats of the same rejection on that attempt are ignored.",
    )

    p_lock = sub.add_parser("lock", help="Explicitly mark a target PARKED or LOCKED.")
    p_lock.add_argument("--target", required=True)
    p_lock.add_argument("--status", choices=LOCKED_STATUSES, default="PARKED")
    p_lock.add_argument("--reason", default="")
    p_lock.add_argument("--date", default=None)

    p_appr = sub.add_parser("approve", help="Record explicit operator approval date for a target.")
    p_appr.add_argument("--target", required=True)
    p_appr.add_argument("--date", default=None, help="Approval date YYYY-MM-DD (default: local today).")

    p_reopen = sub.add_parser("reopen", help="Reopen a PARKED or LOCKED target that has a recorded `approve`.")
    p_reopen.add_argument("--target", required=True)
    p_reopen.add_argument("--date", default=None, help="Reopen date YYYY-MM-DD (default: local today).")

    return parser


def main(argv=None):
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            reg = load_registry(args.workspace)
            if args.target:
                validate_target_name(args.target)
                args.target = resolve_target(reg, args.target)
                if args.target not in reg:
                    raise ValueError(f"Target {args.target!r} not found.")
                payload = {args.target: {"entry": reg[args.target], "summary": evaluate_entry(reg[args.target])}}
            else:
                payload = {
                    name: {"entry": entry, "summary": evaluate_entry(entry)}
                    for name, entry in sorted(reg.items())
                }
            if args.format == "json":
                print(json.dumps(payload, indent=2, ensure_ascii=False))
            else:
                print(format_status_text(reg, args.target))
            return 0

        if args.command == "record":
            res = record_rejection(
                args.workspace,
                target=args.target,
                unit=args.unit,
                reason=args.reason,
                reject_type=args.reject_type,
                evidence=args.evidence,
                today=args.date,
                event_id=args.event_id,
                attempt=args.attempt,
            )
            if args.format == "json":
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                s = res["summary"]
                message = (
                    "Already recorded rejection" if res["duplicate"]
                    else f"Recorded {res['entry']['rejects'][-1]['type']} rejection"
                )
                print(
                    f"{message} for {args.target}: "
                    f"status={s['status']} counted={s['counted_rejects']} env={s['env_failures']}"
                )
                for warn in res["warnings"]:
                    print(f"WARNING: {warn}")
            return 0

        if args.command == "lock":
            res = set_lock_status(
                args.workspace, target=args.target, status=args.status, reason=args.reason, today=args.date
            )
        elif args.command == "approve":
            res = approve_target(args.workspace, target=args.target, approval_date=args.date)
        elif args.command == "reopen":
            res = reopen_target(args.workspace, target=args.target, approval_date=args.date)
        else:
            raise ValueError(f"Unknown command: {args.command}")

        if args.format == "json":
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"{args.target}: status={res['summary']['status']} approval={res['entry'].get('operator_approval') or 'none'}")
        return 0
    except (ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
