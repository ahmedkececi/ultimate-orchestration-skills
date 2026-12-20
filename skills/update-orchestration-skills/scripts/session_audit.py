"""One-command startup, context-budget, and 7-day health audit for orchestration workspaces.

Zero-dependency Python 3.9+ helper (`python3 -I -B`) combining:
1. Context budget check across `.orchestration/` and configured task/verification docs
   (unified thresholds; `--strict` exits 1 on budget violations).
2. Stale `_pending` quota entry inspection and optional safe pruning (`--prune-pending`).
3. Single-turn session snapshot: manager lock status, quota pool status, locked/parked
   targets from `.orchestration/target-rejects.json`, git working-tree summary, and a
   7-day `HEALTH-7D` product-change vs records-only signal.
"""

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import check_updates  # noqa: E402
import manager_lock  # noqa: E402
import reject_tracker  # noqa: E402
from resolve_lanes import WORKSPACE_STATE, parse_iso_utc  # noqa: E402


PROFILE_REL = Path(".orchestration") / "project-profile.md"
CHECKPOINT_REL = Path(".orchestration") / "orchestration-checkpoint.md"
LEDGER_REL = Path(".orchestration") / "orchestration-ledger.md"
DEFAULT_BACKLOG_REL = Path(".orchestration") / "backlog.md"

# Unified context budgets (bytes, optional max lines).
BUDGET_STARTUP_TOTAL_BYTES = 45 * 1024  # 45 KiB total startup read budget
BUDGET_CHECKPOINT = (8 * 1024, 80)
BUDGET_PROFILE = (24 * 1024, 160)
BUDGET_BACKLOG = (26 * 1024, 160)
BUDGET_VERIFICATION = (10 * 1024, 60)
BUDGET_LEDGER = (35 * 1024, None)
BUDGET_STATE = (20 * 1024, None)
MAX_LINE_CHARS = 300

PROFILE_ROW_RE = re.compile(r"^\|\s*([^|\n]+?)\s*\|\s*([^|\n]+?)\s*\|$", re.MULTILINE)
BACKTICK_PATH_RE = re.compile(r"`([^`\n]+)`")
SEC0_HEADING_RE = re.compile(r"^##\s+(?:§\s*)?0(?=[.:\s]|$)", re.MULTILINE)
ANY_H2_RE = re.compile(r"^##\s+", re.MULTILINE)


def _safe_rel_path(workspace, raw_path):
    """Validate a repo-relative path; return Path relative to workspace or None."""
    if not isinstance(raw_path, str):
        return None
    cleaned = raw_path.strip().strip("`\"'")
    if not cleaned or cleaned.lower() in ("none", "n/a", "-", "optional"):
        return None
    candidate = Path(cleaned)
    if candidate.is_absolute() or ".." in candidate.parts:
        return None
    ws_resolved = Path(workspace).resolve()
    full = (ws_resolved / candidate).resolve()
    try:
        rel = full.relative_to(ws_resolved)
    except ValueError:
        return None
    return rel


def discover_configured_docs(workspace):
    """Read Task backlog and Deferred verification queue paths from project-profile.md if configured."""
    backlog_rel = DEFAULT_BACKLOG_REL
    verify_rel = None
    profile_path = Path(workspace) / PROFILE_REL
    if not (profile_path.is_file() and not profile_path.is_symlink()):
        return backlog_rel, verify_rel

    try:
        text = profile_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return backlog_rel, verify_rel

    for label, value in PROFILE_ROW_RE.findall(text):
        low = label.strip().lower()
        candidates = BACKTICK_PATH_RE.findall(value)
        if not candidates:
            continue
        if "backlog" in low or "task tracker" in low:
            for cand in candidates:
                if cand.endswith(".md"):
                    rel = _safe_rel_path(workspace, cand)
                    if rel is not None:
                        backlog_rel = rel
                        break
        elif "verification queue" in low or "deferred verification" in low:
            for cand in candidates:
                if cand.endswith(".md"):
                    rel = _safe_rel_path(workspace, cand)
                    if rel is not None:
                        verify_rel = rel
                        break

    return backlog_rel, verify_rel


def _extract_section_zero(text):
    """Return the §0 section from a Markdown backlog, or the first ## section if present."""
    match = SEC0_HEADING_RE.search(text) or ANY_H2_RE.search(text)
    if not match:
        return text
    rest = text[match.start() :]
    next_h2 = re.search(r"^#{1,2}\s+", rest[3:], re.MULTILINE)
    if next_h2:
        return rest[: 3 + next_h2.start()]
    return rest


def _read_regular_file(path):
    if not path.exists() or path.is_symlink() or not path.is_file():
        return None
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    return raw


def check_context_budget(workspace, backlog_rel, verify_rel):
    """Evaluate file budgets, long checkpoint lines, and total startup read size."""
    ws = Path(workspace)
    over = []
    warnings = []
    files_info = {}

    specs = [
        (CHECKPOINT_REL, BUDGET_CHECKPOINT),
        (PROFILE_REL, BUDGET_PROFILE),
        (backlog_rel, BUDGET_BACKLOG),
        (LEDGER_REL, BUDGET_LEDGER),
        (Path(WORKSPACE_STATE), BUDGET_STATE),
    ]
    if verify_rel is not None and verify_rel != backlog_rel:
        specs.append((verify_rel, BUDGET_VERIFICATION))

    for rel, (max_bytes, max_lines) in specs:
        full = ws / rel
        raw = _read_regular_file(full)
        if raw is None:
            continue
        size = len(raw)
        text = raw.decode("utf-8", errors="replace")
        line_count = len(text.splitlines())
        rel_str = rel.as_posix()
        files_info[rel_str] = {"bytes": size, "lines": line_count}

        if size > max_bytes:
            over.append(f"{rel_str}: {size} B > {max_bytes} B budget")
        if max_lines is not None and line_count > max_lines:
            over.append(f"{rel_str}: {line_count} lines > {max_lines} line budget")

        if rel == CHECKPOINT_REL:
            long_lines = [
                idx + 1 for idx, ln in enumerate(text.splitlines()) if len(ln) > MAX_LINE_CHARS
            ]
            if long_lines:
                sample = ", ".join(str(n) for n in long_lines[:5])
                warnings.append(
                    f"{rel_str}: {len(long_lines)} line(s) exceed {MAX_LINE_CHARS} chars (lines: {sample})"
                )

    # Total startup read: CLAUDE.md / AGENTS.md + project-profile.md + checkpoint + backlog §0
    startup_parts = {}
    for instr in ("CLAUDE.md", "AGENTS.md"):
        raw = _read_regular_file(ws / instr)
        if raw is not None:
            startup_parts[instr] = len(raw)

    for rel in (PROFILE_REL, CHECKPOINT_REL):
        raw = _read_regular_file(ws / rel)
        if raw is not None:
            startup_parts[rel.as_posix()] = len(raw)

    backlog_raw = _read_regular_file(ws / backlog_rel)
    if backlog_raw is not None:
        sec0 = _extract_section_zero(backlog_raw.decode("utf-8", errors="replace"))
        startup_parts[f"{backlog_rel.as_posix()} (§0)"] = len(sec0.encode("utf-8"))

    startup_total = sum(startup_parts.values())
    if startup_total > BUDGET_STARTUP_TOTAL_BYTES:
        breakdown = ", ".join(f"{k}={v}B" for k, v in startup_parts.items())
        over.append(
            f"startup total: {startup_total} B > {BUDGET_STARTUP_TOTAL_BYTES} B ({breakdown})"
        )

    return {
        "over": over,
        "warnings": warnings,
        "startup_bytes": startup_total,
        "startup_budget_bytes": BUDGET_STARTUP_TOTAL_BYTES,
        "startup_parts": startup_parts,
        "files": files_info,
    }


def inspect_or_prune_pending(workspace, *, max_age_hours=48.0, prune=False, dry_run=False, now=None):
    """Inspect (and optionally prune) stale `_pending` entries in `.orchestration/provider-state.json`."""
    now = now or datetime.now(timezone.utc)
    state_path = Path(workspace) / WORKSPACE_STATE
    if not state_path.exists():
        return {"exists": False, "stale": [], "kept": [], "pruned": 0, "pools": {}}
    if state_path.is_symlink():
        return {"exists": True, "error": "provider-state.json is a symlink", "stale": [], "kept": [], "pruned": 0, "pools": {}}

    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, RecursionError) as exc:
        return {"exists": True, "error": str(exc), "stale": [], "kept": [], "pruned": 0, "pools": {}}
    if not isinstance(data, dict):
        return {"exists": True, "error": "provider-state.json must be a JSON object", "stale": [], "kept": [], "pruned": 0, "pools": {}}

    pools = {}
    for key, val in data.items():
        if key.startswith("_") or not isinstance(val, dict):
            continue
        pools[key] = {
            "status": val.get("status", "unknown"),
            "five_hour_pct": val.get("five_hour_pct"),
            "weekly_pct": val.get("weekly_pct"),
            "observed_at": val.get("observed_at"),
        }

    pending = data.get("_pending")
    stale = []
    kept = []
    cutoff = now - timedelta(hours=max_age_hours)
    if isinstance(pending, dict):
        for unit_id, entry in pending.items():
            raw_ts = entry.get("recorded_at") if isinstance(entry, dict) else None
            parsed_ts = parse_iso_utc(raw_ts) if isinstance(raw_ts, str) else None
            if parsed_ts is None or parsed_ts < cutoff:
                stale.append(unit_id)
            else:
                kept.append(unit_id)

    pruned_count = 0
    if prune and stale and not dry_run and isinstance(pending, dict):
        for unit_id in stale:
            pending.pop(unit_id, None)
        if not pending:
            data.pop("_pending", None)
        payload = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix=".provider-state.", suffix=".tmp", dir=str(state_path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp_name, state_path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        pruned_count = len(stale)

    return {
        "exists": True,
        "stale": sorted(stale),
        "kept": sorted(kept),
        "pruned": pruned_count,
        "dry_run": dry_run,
        "pools": pools,
    }


def _run_git(workspace, args, timeout=8):
    try:
        res = subprocess.run(
            ["git", *args],
            cwd=str(workspace),
            capture_output=True,
            text=True,
            timeout=timeout,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    return res.stdout


def inspect_git_status(workspace):
    out = _run_git(workspace, ["status", "--porcelain=v1", "-z", "-uall"])
    if out is None:
        return {"available": False}
    tracked = 0
    untracked = 0
    fields = out.split("\0")
    i = 0
    while i < len(fields) - 1:
        rec = fields[i]
        code = rec[:2]
        if code and ("R" in code or "C" in code):
            i += 1
        if code == "??":
            untracked += 1
        elif code:
            tracked += 1
        i += 1
    return {"available": True, "tracked_dirty": tracked, "untracked": untracked}


def _is_records_only_commit(paths, record_files):
    if not paths:
        return False
    for p in paths:
        norm = p.replace("\\", "/")
        if norm in record_files:
            continue
        if norm.startswith((".orchestration/", "docs/archive/")):
            continue
        return False
    return True


def compute_health_window(workspace, backlog_rel, verify_rel, rejects_reg, *, days=7, now=None):
    """Compute a generic 7-day product-vs-records health signal and reject/reopen counters."""
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    since_day = since.strftime("%Y-%m-%d")
    until_day = now.strftime("%Y-%m-%d")

    out = _run_git(
        workspace,
        [
            "log",
            "--no-color",
            "--no-show-signature",
            f"--since={since.strftime('%Y-%m-%dT%H:%M:%SZ')}",
            f"--until={now.strftime('%Y-%m-%dT%H:%M:%SZ')}",
            "--format=%x00%H%x00%s",
            "--name-only",
            "-z",
            "--diff-merges=first-parent",
            "--no-renames",
            "--",
        ],
    )

    record_files = {
        "CLAUDE.md",
        "AGENTS.md",
        backlog_rel.as_posix(),
    }
    if verify_rel is not None:
        record_files.add(verify_rel.as_posix())

    total_commits = 0
    records_only = 0
    if out:
        fields = out.split("\0")
        i = 0
        while i < len(fields) - 1:
            if fields[i] != "":
                i += 1
                continue
            if i + 2 >= len(fields):
                break
            # sha = fields[i + 1], subject = fields[i + 2]
            i += 3
            paths = []
            while i < len(fields) and fields[i] != "":
                cleaned = fields[i].lstrip("\n") if not paths else fields[i]
                if cleaned:
                    paths.append(cleaned)
                i += 1
            total_commits += 1
            if _is_records_only_commit(paths, record_files):
                records_only += 1

    product_commits = total_commits - records_only
    product_share = round((product_commits / total_commits) * 100.0, 1) if total_commits else 100.0

    targets_at_2 = 0
    reopened = 0
    for entry in rejects_reg.values():
        ev = reject_tracker.evaluate_entry(entry)
        last = ev["last_counted"]
        if ev["counted_rejects"] >= 2 and last and since_day <= last.get("date", "") <= until_day:
            appr = entry.get("operator_approval")
            if not (appr and last["date"] <= appr <= until_day):
                targets_at_2 += 1
        for event in entry.get("events") or []:
            if event.get("type") == "reopened" and since_day <= event.get("date", "") <= until_day:
                reopened += 1

    if targets_at_2 >= 1 or (total_commits >= 4 and product_share < 25.0):
        level = "RED"
    elif total_commits >= 4 and product_share < 40.0:
        level = "YELLOW"
    else:
        level = "GREEN"

    return {
        "days": days,
        "git_available": out is not None,
        "total_commits": total_commits,
        "product_commits": product_commits,
        "records_only_commits": records_only,
        "product_share_pct": product_share,
        "targets_at_2_rejects": targets_at_2,
        "reopened_targets": reopened,
        "level": level,
    }


def run_audit(
    workspace,
    *,
    max_age_hours=48.0,
    prune_pending=False,
    dry_run=False,
    health_days=7,
    check_update=True,
    autonomous=False,
    now=None,
):
    ws = Path(workspace).resolve()
    now = now or datetime.now(timezone.utc)
    backlog_rel, verify_rel = discover_configured_docs(ws)

    lock_report = None
    try:
        lock_report = manager_lock.get_status(ws, now=now)
    except manager_lock.LockError as exc:
        lock_report = {"state": "error", "error": str(exc), "lock": None}

    if not autonomous:
        cp_raw = _read_regular_file(ws / CHECKPOINT_REL)
        if cp_raw and b"AUTONOMOUS ACTIVE" in cp_raw:
            autonomous = True

    if check_update:
        update_report = check_updates.check_for_updates(ws, autonomous=autonomous, now=now)
    else:
        update_report = check_updates.check_for_updates(
            ws, cached_only=True, autonomous=autonomous, now=now
        )
    budget = check_context_budget(ws, backlog_rel, verify_rel)
    pending = inspect_or_prune_pending(
        ws, max_age_hours=max_age_hours, prune=prune_pending, dry_run=dry_run, now=now
    )
    if pending["stale"] and not (prune_pending and not dry_run):
        budget["warnings"].append(
            f"provider-state.json has {len(pending['stale'])} stale _pending entry(s) "
            f"(>{max_age_hours:g}h): {', '.join(pending['stale'])}"
        )

    try:
        rejects_reg = reject_tracker.load_registry(ws)
        rejects_error = None
    except ValueError as exc:
        rejects_reg = {}
        rejects_error = str(exc)
        budget["warnings"].append(f"target-rejects.json error: {exc}")

    locked_targets = sorted(
        f"{name}({entry['status']})"
        for name, entry in rejects_reg.items()
        if reject_tracker.is_locked_entry(entry)
    )
    git_info = inspect_git_status(ws)
    health = compute_health_window(ws, backlog_rel, verify_rel, rejects_reg, days=health_days, now=now)

    return {
        "workspace": str(ws),
        "configured_docs": {
            "backlog": backlog_rel.as_posix(),
            "verification_queue": verify_rel.as_posix() if verify_rel else None,
        },
        "lock": lock_report,
        "quota": pending,
        "targets": {
            "tracked": len(rejects_reg),
            "locked_or_parked": locked_targets,
            "error": rejects_error,
        },
        "git": git_info,
        "context_budget": budget,
        "health": health,
        "update": update_report,
    }


def format_text(report):
    lock = report["lock"]
    lock_line = f"Manager lock: {lock['state']}"
    if lock.get("lock"):
        who = lock["lock"].get("holder", "?")
        exp = lock["lock"].get("expires_at", "?")
        lock_line += f" (holder={who}, expires={exp})"

    pools = report["quota"].get("pools") or {}
    if pools:
        pool_parts = []
        for name, info in sorted(pools.items()):
            fh = "?" if info["five_hour_pct"] is None else f"{info['five_hour_pct']:g}%"
            wk = "?" if info["weekly_pct"] is None else f"{info['weekly_pct']:g}%"
            pool_parts.append(f"{name}={info['status']}(5h:{fh},wk:{wk})")
        quota_line = "Quota pools: " + " · ".join(pool_parts)
    else:
        quota_line = "Quota pools: none (.orchestration/provider-state.json missing or empty)"

    docs = report["configured_docs"]
    docs_line = f"Docs: backlog={docs['backlog']}" + (
        f" · verification_queue={docs['verification_queue']}" if docs["verification_queue"] else ""
    )

    git = report["git"]
    git_line = (
        f"Git: {git['tracked_dirty']} modified tracked, {git['untracked']} untracked"
        if git.get("available")
        else "Git: unavailable"
    )

    cb = report["context_budget"]
    budget_line = (
        f"Context budget: {len(cb['over'])} OVER, {len(cb['warnings'])} WARN · "
        f"startup={cb['startup_bytes']}B/{cb['startup_budget_bytes']}B"
    )

    targets = report["targets"]
    locked_txt = ", ".join(targets["locked_or_parked"]) if targets["locked_or_parked"] else "none"
    targets_line = f"Targets: {targets['tracked']} tracked · locked/parked={locked_txt}"

    h = report["health"]
    health_line = (
        f"HEALTH-{h['days']}D: product_share={h['product_share_pct']}% "
        f"({h['product_commits']}/{h['total_commits']} commits) · "
        f"records_only={h['records_only_commits']} · "
        f"2x_reject_targets={h['targets_at_2_rejects']} · "
        f"reopened={h['reopened_targets']} -> {h['level']}"
    )

    lines = [lock_line, quota_line, docs_line, git_line, budget_line, targets_line, health_line]
    upd = report.get("update") or {}
    if upd.get("notice"):
        lines.append(upd["notice"])
    elif upd.get("installed_version"):
        lines.append(
            f"Skills update: v{upd['installed_version']} ({upd.get('status', 'unknown')})"
        )
    for item in cb["over"]:
        lines.append(f"  [OVER] {item}")
    for item in cb["warnings"]:
        lines.append(f"  [WARN] {item}")
    if report["quota"]["pruned"]:
        lines.append(f"  [PRUNED] removed {report['quota']['pruned']} stale _pending entry(s)")
    return "\n".join(lines)


def build_parser():
    parser = argparse.ArgumentParser(
        description="One-command orchestration startup, context-budget, and 7-day health audit."
    )
    parser.add_argument("--workspace", default=".", help="Repository workspace root (default: .)")
    parser.add_argument("--strict", action="store_true", help="Exit 1 when any context budget is OVER.")
    parser.add_argument("--prune-pending", action="store_true", help="Remove stale _pending entries from provider-state.json.")
    parser.add_argument("--dry-run", action="store_true", help="Preview --prune-pending without modifying files.")
    parser.add_argument("--max-age-hours", type=float, default=48.0, help="Age threshold for stale _pending entries (default: 48).")
    parser.add_argument("--health-days", type=int, default=7, help="Lookback window in days for HEALTH signal (default: 7).")
    parser.add_argument("--no-update-check", action="store_true", help="Read cached update status only; do not query GitHub.")
    parser.add_argument("--autonomous", action="store_true", help="Format any update notice for autonomous Morning Queue deferral.")
    parser.add_argument("--format", choices=("text", "json"), default="text", help="Output format.")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.max_age_hours < 0 or args.health_days < 1:
        print("ERROR: --max-age-hours must be >= 0 and --health-days >= 1.", file=sys.stderr)
        return 2

    report = run_audit(
        args.workspace,
        max_age_hours=args.max_age_hours,
        prune_pending=args.prune_pending,
        dry_run=args.dry_run,
        health_days=args.health_days,
        check_update=not args.no_update_check,
        autonomous=args.autonomous,
    )
    if args.format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_text(report))

    if args.strict and report["context_budget"]["over"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
