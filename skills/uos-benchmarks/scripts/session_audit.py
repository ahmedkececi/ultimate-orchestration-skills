"""One-command startup, context-budget, and 7-day health audit for orchestration workspaces.

Zero-dependency Python 3.9+ helper (`python3 -I -B`) combining:
1. Context budget and structural integrity checks across `.orchestration/` and configured
   task/verification docs (`--strict` exits 1 on budget or structural violations).
2. Stale `_pending` quota entry inspection and safe backed-up pruning (`--prune-pending`).
3. Single-turn session snapshot: manager lock status, quota pool status, locked/parked
   targets from `.orchestration/target-rejects.json`, git working-tree & tracked-secret
   hygiene, local skill overrides, session stamp, and a 7-day `HEALTH-7D` signal.
4. Overnight single-target plan validation (`--autonomous-plan <file>`).
"""

import argparse
from datetime import date, datetime, timedelta, timezone
from graphlib import TopologicalSorter
import hashlib
import json
import math
import os
from pathlib import Path
import posixpath
import re
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import unquote

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import auto_update  # noqa: E402
import check_updates  # noqa: E402
import manager_lock  # noqa: E402
import notify  # noqa: E402
from markdown_blocks import FENCED, classify_lines, strip_fenced_code_blocks, without_examples  # noqa: E402
import plan as planner  # noqa: E402
import reject_tracker  # noqa: E402
from state_lock import state_lock  # noqa: E402
from resolve_lanes import (  # noqa: E402
    DEFAULT_STALE_MINUTES,
    FINISHED_UNITS_KEY,
    PENDING_KEY,
    PENDING_TTL,
    PROFILE_LANES_RE,
    PROFILE_MARKER,
    WORKSPACE_STATE,
    _optional_pct,
    _validate_unit_id,
    _is_codex_account,
    _write_json_atomic,
    format_iso_utc,
    parse_authorized_lanes,
    parse_iso_utc,
    parse_provider_state,
    record_unit_status,
    learn_deferred_samples,
    remove_overlap_peer,
    resolve_from_paths,
    validate_pending_timestamps,
)


PROFILE_REL = Path(".orchestration") / "project-profile.md"
CHECKPOINT_REL = Path(".orchestration") / "orchestration-checkpoint.md"
LEDGER_REL = Path(".orchestration") / "orchestration-ledger.md"
DEFAULT_BACKLOG_REL = Path(".orchestration") / "backlog.md"
SESSION_STAMP_REL = Path(".orchestration") / "session-stamp.json"
SCHEDULED_REL = Path(".orchestration") / "scheduled-check.json"
CLOSING_REL = Path(".orchestration") / "closing-times.json"
UNITS_MARKER = "<!-- orchestration-units:v1 -->"
PENDING_BACKUPS_REL = Path(".orchestration") / "pending-backups"
DEFAULT_PENDING_MAX_AGE_HOURS = PENDING_TTL.total_seconds() / 3600
SKILL_LOCAL_REL = Path(".orchestration") / "skill-local"

# Unified context budgets (bytes, optional max lines).
BUDGET_STARTUP_TOTAL_BYTES = 45 * 1024  # 45 KiB total startup read budget
BUDGET_CHECKPOINT = (8 * 1024, 80)
BUDGET_PROFILE = (24 * 1024, 160)
BUDGET_BACKLOG = (26 * 1024, 160)
BUDGET_VERIFICATION = (10 * 1024, 60)
BUDGET_LEDGER = (35 * 1024, None)
BUDGET_STATE = (20 * 1024, None)  # Quota entries only; scripts read the unit bookkeeping.
MAX_LINE_CHARS = 300
MAX_CLOSED_VERIFICATION_ITEMS = 5

PROFILE_ROW_RE = re.compile(r"^ {0,3}\|\s*([^|\n]+?)\s*\|\s*([^|\n]+?)\s*\|[ \t\r]*$", re.MULTILINE)
BACKTICK_PATH_RE = re.compile(r"`([^`\n]+)`")
SEC0_HEADING_RE = re.compile(r"^##\s+(?:§\s*)?0(?=[.:\s]|$)")
ANY_H2_RE = re.compile(r"^##\s+")
H1_OR_H2_RE = re.compile(r"^#{1,2}\s+")
AUTONOMOUS_ACTIVE_RE = re.compile(r"^\s*[-*]\s*\*\*AUTONOMOUS ACTIVE\*\*", re.MULTILINE)
ARCHIVE_LINK_RE = re.compile(r"\.orchestration/archive/[^\s`\"'<>()\[\]{}*?|,;:!#“”‘’…]+")
ARCHIVE_SPAN_RE = re.compile(r"[`<](\.orchestration/archive/[^`<>\n]+)[`>]")
PLAIN_DOC_PATH_RE = re.compile(r"[^\s`\"'*,;|()\[\]<>]+\.md(?![\w/-])")
CLOSED_ITEM_RE = re.compile(r"^[ \t]*-\s*\[[xX]\](?=[ \t\r\n]|$)", re.MULTILINE)
CHECKPOINT_DATE_LINE_RE = re.compile(
    r"^.*?\*\*(?:Last updated|Son güncelleme):?\*\*[ \t]*:?[ \t]*(.*)$",
    re.MULTILINE | re.IGNORECASE,
)
ISO_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\b")
GIT_SHA_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
SESSION_ID_RE = re.compile(r"[0-9a-f]{64}")

TRACKED_LOCAL_EXACT = frozenset(
    {
        ".claude/settings.local.json",
        WORKSPACE_STATE.as_posix(),
        ".orchestration/pool-limits.json",
        manager_lock.WORKSPACE_LOCK.as_posix(),
        ".orchestration/update-check.json",
        SESSION_STAMP_REL.as_posix(),
        SCHEDULED_REL.as_posix(),
        CLOSING_REL.as_posix(),
    }
)
TRACKED_LOCAL_PREFIXES = (
    PENDING_BACKUPS_REL.as_posix() + "/",
    manager_lock.CLAIMS_DIR.as_posix() + "/",
    ".orchestration/memory-audit/",
)
ALLOWED_ENV_SUFFIXES = (".example", ".sample", ".template", ".dist", ".schema")  # Same as the hook's.


def _configure_stdio():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _non_fenced_line_mask(lines):
    """Return a boolean list marking lines outside fenced code blocks."""
    return [kind != FENCED for kind, _ in classify_lines(lines)]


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


LOCAL_LINK_RE = re.compile(
    r"\[[^\]]*\]\(\s*(?:<([^<>\n]*)>|((?:[^\s()]|\([^\s()]*\))+))(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)")


PINNED_HOME_RE = re.compile(r"--home[= ]\s*[\"']?([\w.-]+)")
LINK_DEFINITION_RE = re.compile(r"^ {0,3}\[[^\]\n]+\]:[ \t]*(?:<([^<>\n]+)>|(\S+))", re.MULTILINE)


def _link_path(match, workspace):
    """Return a Markdown link's destination as a code span with a path from the workspace root."""
    path = unquote((match.group(1) or match.group(2) or "").split("#", 1)[0])
    if not path or re.match(r"[A-Za-z][\w+.-]*:", path):
        return " "
    # Markdown resolves a link from the file it is in. A path from the root is accepted when that finds nothing.
    from_profile = posixpath.normpath(posixpath.join(PROFILE_REL.parent.as_posix(), path))
    if path.startswith(("./", "../")) or (workspace / from_profile).exists():
        path = from_profile
    return f"`{path}`"


def _paths_in_cell(value, workspace="."):
    """Return the paths in a table cell, code spans and plain names alike.

    Paths inside parentheses are remarks, so they come last.
    """
    # A Markdown link names the file by its destination, not by its label.
    value = LOCAL_LINK_RE.sub(lambda match: _link_path(match, Path(workspace)), value)
    spans = [(match.start(), match.end(), match.group(1)) for match in BACKTICK_PATH_RE.finditer(value)]
    found = [(start, path) for start, _, path in spans]
    found.extend(
        (match.start(), match.group()) for match in PLAIN_DOC_PATH_RE.finditer(value)
        if not any(start <= match.start() < end for start, end, _ in spans)
    )
    return [
        path for _, path in sorted(
            found, key=lambda item: (value.count("(", 0, item[0]) > value.count(")", 0, item[0]), item[0])
        )
    ]


def discover_configured_docs(workspace, *, profile_text=None):
    """Read Task backlog and Deferred verification queue paths from project-profile.md if configured."""
    backlog_rel = DEFAULT_BACKLOG_REL
    verify_rel = None
    profile_path = Path(workspace) / PROFILE_REL
    text = profile_text
    if text is None:
        if not (profile_path.is_file() and not profile_path.is_symlink()):
            return backlog_rel, verify_rel
        try:
            text = profile_path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            return backlog_rel, verify_rel

    stripped_text = strip_fenced_code_blocks(text)
    for label, value in PROFILE_ROW_RE.findall(stripped_text):
        low = label.strip().lower()
        candidates = _paths_in_cell(value, workspace)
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
    """Return the §0 section from a Markdown backlog, ignoring headings inside fenced code blocks."""
    lines = text.splitlines(keepends=True)
    outside = _non_fenced_line_mask(lines)
    start_idx = None
    for idx, line in enumerate(lines):
        if outside[idx] and SEC0_HEADING_RE.match(line):
            start_idx = idx
            break
    if start_idx is None:
        for idx, line in enumerate(lines):
            if outside[idx] and ANY_H2_RE.match(line):
                start_idx = idx
                break
    if start_idx is None:
        return text
    end_idx = len(lines)
    for idx in range(start_idx + 1, len(lines)):
        if outside[idx] and H1_OR_H2_RE.match(lines[idx]):
            end_idx = idx
            break
    return "".join(lines[start_idx:end_idx])


def _read_regular_file(path):
    if not path.exists() or path.is_symlink() or not path.is_file():
        return None
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    return raw


def _archive_target_exists(workspace, target):
    """True when the target names an existing file, as written or percent-decoded as in a Markdown link."""
    paths = (_safe_rel_path(workspace, name) for name in (target, unquote(target)))
    return any(path is not None and (Path(workspace) / path).exists() for path in paths)


def _extract_archive_targets(text, workspace=".", folder=PROFILE_REL.parent):
    """Find links to `.orchestration/archive/...` outside fenced code blocks, in a document in folder."""
    cleaned = strip_fenced_code_blocks(text)
    targets = set()

    def take_link(match):
        # Markdown resolves a link from the file it is in.
        raw = next((part for part in match.groups() if part), "").split("#", 1)[0]
        if re.match(r"[A-Za-z][\w+.-]*:|/", raw):
            return match.group(0)
        path = posixpath.normpath(posixpath.join(Path(folder).as_posix(), raw))
        if not raw or raw.endswith("/") or not path.startswith(".orchestration/archive/"):
            return match.group(0)
        targets.add(path)
        return " "

    prose = BACKTICK_PATH_RE.sub(" ", cleaned)  # A link in a code span is an example.
    for pattern in (LOCAL_LINK_RE, LINK_DEFINITION_RE):
        for match in pattern.finditer(prose):
            if take_link(match) == " ":
                cleaned = cleaned.replace(match.group(0), " ")

    def take_existing_span(match):
        # A name with spaces is only recognizable as a whole when that file exists.
        return " " if _archive_target_exists(workspace, match.group(1).strip()) else match.group(0)

    cleaned = ARCHIVE_SPAN_RE.sub(take_existing_span, cleaned)
    for match in ARCHIVE_LINK_RE.finditer(cleaned):
        after = cleaned[match.end() : match.end() + 1]
        if after and after in "*{<[?":
            continue
        candidate = match.group(0).rstrip(".")
        if not candidate or candidate.endswith("/"):
            continue
        targets.add(candidate)
    return sorted(targets)


def _list_orchestration_md_files(workspace):
    orch_dir = Path(workspace) / ".orchestration"
    if not orch_dir.is_dir() or orch_dir.is_symlink():
        return []
    result = []
    try:
        for entry in sorted(orch_dir.iterdir(), key=lambda p: p.name):
            if entry.name.endswith(".md") and entry.is_file() and not entry.is_symlink():
                result.append(Path(".orchestration") / entry.name)
    except OSError:
        return []
    return result


def discover_skill_overrides(workspace):
    """Discover local skill override files in `.orchestration/skill-local/*.md`."""
    ws = Path(workspace)
    orch_dir = ws / ".orchestration"
    local_dir = ws / SKILL_LOCAL_REL
    if orch_dir.is_symlink() or local_dir.is_symlink() or not local_dir.is_dir():
        return []
    found = []
    try:
        for entry in sorted(local_dir.iterdir(), key=lambda p: p.name):
            if entry.name.endswith(".md") and entry.is_file() and not entry.is_symlink():
                found.append((SKILL_LOCAL_REL / entry.name).as_posix())
    except OSError:
        return []
    return found


def _check_checkpoint_header_date(workspace, cp_text, warnings):
    commit_out = _run_git(
        workspace,
        ["log", "-1", "--format=%cs", "--", CHECKPOINT_REL.as_posix()],
        timeout=4,
    )
    if not commit_out:
        return
    commit_str = commit_out.strip()
    try:
        commit_day = date.fromisoformat(commit_str)
    except ValueError:
        return

    cleaned = strip_fenced_code_blocks(cp_text)
    match = CHECKPOINT_DATE_LINE_RE.search(cleaned)
    if not match:
        return
    val = match.group(1).strip()
    iso_m = ISO_DATE_PREFIX_RE.match(val)
    if not iso_m:
        warnings.append(f"{CHECKPOINT_REL.as_posix()}: unreadable header date ({val!r})")
        return
    try:
        header_day = date.fromisoformat(iso_m.group(1))
    except ValueError:
        warnings.append(f"{CHECKPOINT_REL.as_posix()}: invalid header date ({iso_m.group(1)!r})")
        return

    if (commit_day - header_day).days > 1:
        warnings.append(
            f"{CHECKPOINT_REL.as_posix()}: stale header date "
            f"({header_day.isoformat()}, last git commit {commit_day.isoformat()})"
        )


def check_context_budget(workspace, backlog_rel, verify_rel):
    """Evaluate file budgets, structural invariants, archive links, and total startup read size."""
    ws = Path(workspace)
    over = []
    warnings = []
    files_info = {}
    doc_texts = {}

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
        text = raw.decode("utf-8-sig", errors="replace")
        budgeted = _quota_entry_bytes(raw) if rel == Path(WORKSPACE_STATE) else size
        line_count = len(text.splitlines())
        rel_str = rel.as_posix()
        files_info[rel_str] = {"bytes": size, "lines": line_count}
        if rel != Path(WORKSPACE_STATE):
            doc_texts[rel_str] = text

        if budgeted > max_bytes:
            over.append(f"{rel_str}: {budgeted} B > {max_bytes} B budget")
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
            _check_checkpoint_header_date(ws, text, warnings)

        if rel == PROFILE_REL:
            try:
                if parse_authorized_lanes(text) is None:
                    over.append(f"{rel_str}: missing {PROFILE_MARKER} authorized lane block")
            except ValueError as exc:
                over.append(f"{rel_str}: {exc}")

        if verify_rel is not None and rel == verify_rel:
            closed_count = len(CLOSED_ITEM_RE.findall(strip_fenced_code_blocks(text)))
            if closed_count > MAX_CLOSED_VERIFICATION_ITEMS:
                warnings.append(
                    f"{rel_str}: {closed_count} closed - [x] items (> {MAX_CLOSED_VERIFICATION_ITEMS}); "
                    "archive completed verification items."
                )

    # Check `.orchestration/archive/...` links across `.orchestration/*.md`, backlog, and verify queue.
    archive_scan_rels = list(_list_orchestration_md_files(ws))
    for extra in (backlog_rel, verify_rel):
        if extra is not None and extra not in archive_scan_rels:
            archive_scan_rels.append(extra)
    seen_rels = set()
    for rel in archive_scan_rels:
        rel_str = rel.as_posix()
        if rel_str in seen_rels:
            continue
        seen_rels.add(rel_str)
        text = doc_texts.get(rel_str)
        if text is None:
            raw = _read_regular_file(ws / rel)
            if raw is None:
                continue
            text = raw.decode("utf-8-sig", errors="replace")
        for target in _extract_archive_targets(text, ws, rel.parent):
            if not _archive_target_exists(ws, target):
                over.append(f"{rel_str}: missing archive target ({target})")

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
        sec0 = _extract_section_zero(backlog_raw.decode("utf-8-sig", errors="replace"))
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


def _quota_entry_bytes(raw):
    """Size of provider-state.json without the per-unit records that only the scripts read."""
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return len(raw)
    if not isinstance(data, dict) or not {PENDING_KEY, FINISHED_UNITS_KEY} & data.keys():
        return len(raw)
    data = {key: value for key, value in data.items() if key not in (PENDING_KEY, FINISHED_UNITS_KEY)}
    return len(json.dumps(data, indent=2).encode("utf-8")) + 1


def _launcher_reasons(workspace, homes, thresholds, model, effort, account, now, measured):
    """Return why codex_pool.py would refuse every usable seat for one more of the smallest units, or [].

    measured caches the current reading of each seat.
    """
    import codex_pool

    reasons = []
    for home in homes:
        if account is not None and codex_pool._account_key(home) != account:
            continue
        busy, lock_error = codex_pool.check_busy(home["path"], clean=False)
        if busy or lock_error:
            refused = ["busy" if busy else f"lock check failed ({lock_error})"]
        else:
            if home["path"] not in measured:
                measured[home["path"]] = codex_pool.read_home_quota(home)
            quota = measured[home["path"]]
            refused, _, _ = codex_pool.evaluate_seat(
                workspace, thresholds, home, quota, ["exec", "-m", model, "-c", f"model_reasoning_effort={effort}"],
                launch=True, unit_size="xs", additional=True,
                now=max(now, datetime.now(timezone.utc)) if quota.get("reading") else now,
            )
            if not refused and codex_pool.is_signed_out(home):
                refused = [codex_pool.NOT_LOGGED_IN]
        if not refused:
            return []
        reasons.extend(f"seat {home['name']}: {reason}" for reason in refused)
    return reasons


def check_lanes(workspace, now, measurements=None, *, scheduled=False):
    """Confirm that the resolver and the Codex launcher accept this workspace's configuration."""
    try:
        report = resolve_from_paths(workspace=workspace, now=now)
    except (ValueError, OSError, OverflowError) as exc:
        return {"error": str(exc), "unmeasured": []}
    if report["advisory"]:
        return {"error": f"{PROFILE_REL.as_posix()} declares no authorized lanes.", "unmeasured": []}
    lanes = parse_authorized_lanes((Path(workspace) / PROFILE_REL).read_text(encoding="utf-8-sig"))
    import codex_pool  # Lazy import: the commit guard loads this module on every commit.

    config = codex_pool.resolve_config_path(workspace)
    homes, thresholds = None, None
    seats = {name for name in measurements or {} if _is_codex_account(name)}
    if config.is_file():
        try:
            pool_config = codex_pool.load_config(config)
        except (codex_pool.PoolError, OSError, ValueError) as exc:
            return {"error": str(exc), "unmeasured": []}
        # A seat past its expiry date cannot launch, whatever its quota says.
        today = datetime.now().date().isoformat()
        homes = [home for home in pool_config["homes"] if home["expires"] is None or home["expires"] >= today]
        thresholds = pool_config["thresholds"]
        seats &= {codex_pool._account_key(home) for home in homes}
    unmeasured = [warning for warning in report["warnings"] if "has no measurements" in warning]
    error = None
    if len(unmeasured) == len(lanes):
        error = "The project profile authorizes no lane with measurements."
    else:
        # Ask the resolver itself, as for the smallest unit. A check of its parts can pass on
        # facts from different lanes.
        blocked, measured = [], {}
        for (model, effort, pool), lane in lanes.items():
            launcher = pool == "codex" and "codex_pool" in lane["runner"].lower()
            if launcher and homes is None:
                blocked.append(f"{model}:{effort} ({pool}): codex_pool.py has no seat list at {config}")
                continue
            lane_homes, lane_seats = homes, seats
            pinned = PINNED_HOME_RE.search(lane["runner"]) if launcher else None
            if pinned:
                lane_homes = [home for home in homes if home["name"] == pinned.group(1)]
                lane_seats = seats & {codex_pool._account_key(home) for home in lane_homes}
                if not lane_homes:
                    blocked.append(f"{model}:{effort} ({pool}): seat {pinned.group(1)} is not usable in {config}")
                    continue
            if launcher and not lane_homes:
                blocked.append(f"{model}:{effort} ({pool}): every seat in codex-pool.json has expired")
                continue
            gates = (
                (account, resolve_from_paths(
                    workspace=workspace, now=now, candidate=f"{model}:{effort}", candidate_pool=pool,
                    account=account, role=role, unit_size="xs",
                ))
                for role in lane["roles"]
                for account in (None, *(sorted(lane_seats) if pool == "codex" else ()))
            )
            reasons, unmeasured_pool = [], []
            for account, result in gates:
                gate = result["candidate"]
                refused = gate["reasons"]
                if scheduled:
                    # Only session startup needs fresh quota and a live launcher check.
                    if result["decision"]["reason_codes"] in (["ready"], ["stale"]):
                        break
                elif gate["dispatch_ok"]:
                    refused = _launcher_reasons(
                        workspace, lane_homes, thresholds, model, effort, account, now, measured) if launcher else []
                    if not refused:
                        break
                if account is None and launcher and not gate["dispatch_ok"]:
                    unmeasured_pool = refused  # The shared entry is optional, so a seat's own reason says more.
                else:
                    reasons = reasons or refused
            else:
                blocked.append(f"{model}:{effort} ({pool}): {'; '.join(reasons or unmeasured_pool) or 'not dispatchable'}")
                continue
            break
        else:
            error = "No authorized lane can take work now. " + " · ".join(blocked)
    return {"error": error, "unmeasured": unmeasured}


def _validate_max_age_hours(max_age_hours):
    if isinstance(max_age_hours, bool) or not isinstance(max_age_hours, (int, float)):
        raise ValueError(f"max_age_hours must be a finite number >= 0 (got {max_age_hours!r}).")
    val = float(max_age_hours)
    if not math.isfinite(val) or val < 0:
        raise ValueError(f"max_age_hours must be a finite number >= 0 (got {max_age_hours!r}).")
    try:
        delta = timedelta(hours=val)
    except OverflowError as exc:
        raise ValueError(f"max_age_hours is too large: {max_age_hours!r}") from exc
    return val, delta


def _write_pending_backup(workspace, original_bytes, now):
    """Write a 0o600 backup of provider-state.json before pruning stale _pending entries."""
    ws = Path(workspace)
    orch_dir = ws / ".orchestration"
    if orch_dir.is_symlink():
        raise ValueError(f"Refusing to write pending backup through symlink: {orch_dir}")
    backup_dir = ws / PENDING_BACKUPS_REL
    if backup_dir.is_symlink():
        raise ValueError(f"Refusing to write pending backup through symlink: {backup_dir}")
    backup_dir.mkdir(parents=True, exist_ok=True)
    if backup_dir.is_symlink():
        raise ValueError(f"Refusing to write pending backup through symlink: {backup_dir}")

    stamp = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    for seq in range(100):
        name = f"provider-state-{stamp}.json" if seq == 0 else f"provider-state-{stamp}-{seq}.json"
        backup_path = backup_dir / name
        if backup_path.is_symlink():
            raise ValueError(f"Refusing to overwrite symlinked backup path: {backup_path}")
        try:
            fd = os.open(str(backup_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            if backup_path.is_file() and not backup_path.is_symlink():
                try:
                    if backup_path.read_bytes() == original_bytes:
                        os.chmod(backup_path, 0o600)
                        return backup_path
                except OSError:
                    pass
            continue
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(original_bytes)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(backup_path, 0o600)
        except Exception:
            backup_path.unlink(missing_ok=True)
            raise
        return backup_path
    raise OSError(f"Could not allocate unique pending backup filename in {backup_dir}")


def inspect_or_prune_pending(workspace, *, max_age_hours=DEFAULT_PENDING_MAX_AGE_HOURS, prune=False, dry_run=False, now=None):
    """Inspect pending attempts and prune those whose creation age reaches the threshold."""
    _, age_delta = _validate_max_age_hours(max_age_hours)
    now = now or datetime.now(timezone.utc)
    state_path = Path(workspace) / WORKSPACE_STATE
    if prune and not dry_run and state_path.is_file() and not state_path.is_symlink():
        with state_lock(state_path):
            return _inspect_pending_file(workspace, state_path, now, age_delta, apply=True, dry_run=False)
    return _inspect_pending_file(workspace, state_path, now, age_delta, apply=False, dry_run=dry_run)


def _inspect_pending_file(workspace, state_path, now, age_delta, *, apply, dry_run):
    empty = {"stale": [], "kept": [], "unknown_age": [], "pruned": 0, "backup": None, "pools": {}, "pool_errors": []}
    if state_path.is_symlink():
        return {**empty, "exists": True, "error": "provider-state.json is a symlink"}
    if not state_path.exists():
        return {**empty, "exists": False}

    try:
        original_bytes = state_path.read_bytes()
        data = json.loads(original_bytes.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        return {**empty, "exists": True, "error": str(exc)}
    if not isinstance(data, dict):
        return {**empty, "exists": True, "error": "provider-state.json must be a JSON object"}

    pools = {}
    pool_errors = []
    for key, val in data.items():
        if key.startswith("_"):
            continue
        if not isinstance(val, dict):
            return {**empty, "exists": True, "error": f"Quota pool {key!r} must be a JSON object."}
        pool = {
            "status": val.get("status", "unknown"),
            "five_hour_pct": val.get("five_hour_pct"),
            "weekly_pct": val.get("weekly_pct"),
            "observed_at": val.get("observed_at"),
        }
        # Stale readings can be refreshed, malformed timestamps need repair.
        fields = ("observed_at", "source_time", "resets_at")
        timestamp_fields = [*fields, "down_until"]
        for window in ("five_hour", "weekly"):
            timestamp_fields.extend(f"{window}_{field}" for field in fields)
        for field in timestamp_fields:
            value = val.get(field)
            if value is None or (value == "" and (field.endswith("resets_at") or field == "down_until")):
                continue
            try:
                parse_iso_utc(value, f"{key}.{field}")
            except ValueError as exc:
                return {**empty, "exists": True, "error": str(exc)}
        invalid_fields = []
        for field in ("five_hour_pct", "weekly_pct"):
            try:
                _optional_pct(val, field)
            except ValueError as exc:
                # Keep the report JSON-safe (no NaN/Infinity) and render the raw value via repr.
                pool[field] = None
                invalid_fields.append(field)
                pool_errors.append(
                    {"pool": key, "field": field, "value": repr(val.get(field)), "error": str(exc)}
                )
        if invalid_fields:
            pool["invalid_fields"] = invalid_fields
        pools[key] = pool

    pending = data.get(PENDING_KEY)
    open_over_24h = 0
    stale = []
    kept = []
    unknown_age = []
    if isinstance(pending, dict):
        for unit_id, entry in pending.items():
            created_at = entry.get("created_at") if isinstance(entry, dict) else None
            try:
                age = now - parse_iso_utc(created_at, "created_at")
            except ValueError:
                age = None
            if age is not None and age > timedelta(hours=24) and not entry.get("finished_at"):
                open_over_24h += 1
            if age is None or age < timedelta(0):
                unknown_age.append(unit_id)
                kept.append(unit_id)
            elif age >= age_delta:
                stale.append(unit_id)
            else:
                kept.append(unit_id)
    pending_to_validate = pending
    if apply and stale and not pool_errors:
        pending_to_validate = {uid: pending[uid] for uid in kept}
    try:
        validate_pending_timestamps(pending_to_validate)
    except ValueError as exc:
        return {
            **empty,
            "exists": True,
            "pools": pools,
            "open_over_24h": open_over_24h,
            "stale": sorted(stale),
            "kept": sorted(kept),
            "unknown_age": sorted(unknown_age),
            "error": str(exc),
        }

    pruned_count = 0
    backup_rel = None
    validation_error = {}
    measurements = {}
    if not pool_errors:
        try:
            if apply and stale:
                data, warning = _prepare_pending_prune(data, pending, stale, kept, unknown_age, now)
                if warning is not None:
                    validation_error["error"] = warning
            if not validation_error:
                states, _ = parse_provider_state(data, now, DEFAULT_STALE_MINUTES)
                for name, state in states.items():
                    measurements[name] = {
                        "missing": [window for window in state["supported_windows"]
                                    if state[f"{window}_pct"] is None],
                        "stale": state["stale"],
                    }
        except ValueError as exc:
            validation_error["error"] = str(exc)
        else:
            if apply and stale:
                backup_path = _write_pending_backup(workspace, original_bytes, now)
                if state_path.is_symlink() or state_path.read_bytes() != original_bytes:
                    backup_path.unlink(missing_ok=True)
                    validation_error["error"] = "provider-state.json changed during pruning; run the audit again"
                else:
                    _write_json_atomic(state_path, data)
                    backup_rel = backup_path.relative_to(Path(workspace)).as_posix()
                    pruned_count = len(stale)

    return {
        "exists": True,
        "open_over_24h": open_over_24h,
        "stale": sorted(stale),
        "kept": sorted(kept),
        "unknown_age": sorted(unknown_age),
        "pruned": pruned_count,
        "dry_run": dry_run,
        "backup": backup_rel,
        "pools": pools,
        "pool_errors": pool_errors,
        "measurements": measurements,
        **validation_error,
    }


def _prepare_pending_prune(data, pending, stale, kept, unknown_age, now):
    candidate = {key: value for key, value in data.items() if key != PENDING_KEY}
    remaining = {uid: pending[uid] for uid in kept}
    if remaining:
        candidate[PENDING_KEY] = remaining

    warning = None
    try:
        parse_provider_state(candidate, now, DEFAULT_STALE_MINUTES)
    except ValueError as exc:
        # Older audit-only files can contain dated provider markers with no dispatch snapshot.
        # Preserve their pruning behavior while keeping the remaining markers invalid for readiness.
        dispatch_snapshot_keys = {"pool", "model", "effort", "unit_size"}
        if unknown_age or not all(
            isinstance(entry, dict)
            and dispatch_snapshot_keys.isdisjoint(entry)
            and (
                "provider" not in entry
                or (isinstance(entry["provider"], str) and entry["provider"].strip())
            )
            for entry in pending.values()
        ):
            raise
        parse_provider_state({key: value for key, value in candidate.items() if key != PENDING_KEY},
                             now, DEFAULT_STALE_MINUTES)
        warning = str(exc)

    # Stale peers leave one by one, as if each were cancelled. The last one releases a deferred sample.
    remaining = {uid: entry for uid, entry in pending.items() if uid in kept or uid in stale}
    for uid in stale:
        # As for a cancelled unit, a finished peer's sample may have waited for this one.
        learn_deferred_samples(candidate, remaining, remove_overlap_peer(remaining, uid), now)
        try:
            _validate_unit_id(uid)
        except ValueError:
            continue  # An invalid ID cannot be dispatched again.
        record_unit_status(candidate, uid, "expired")

    if remaining:
        candidate[PENDING_KEY] = remaining

    # Check serialization before creating the backup, including unused fields the resolver ignores.
    json.dumps(candidate, allow_nan=False)
    return candidate, warning


def _run_git(workspace, args, timeout=8):
    try:
        res = subprocess.run(
            ["git", *args],
            cwd=str(workspace),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="surrogateescape",
            timeout=timeout,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    return res.stdout


def _is_tracked_local_or_secret(rel_path):
    norm = rel_path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.lstrip("/")
    if norm in TRACKED_LOCAL_EXACT or norm.startswith(TRACKED_LOCAL_PREFIXES):
        return True
    if norm.startswith(".orchestration/autonomous-") and norm.endswith(".md"):
        if "/" not in norm[len(".orchestration/") :]:
            return True
    basename = norm.rsplit("/", 1)[-1].lower()
    if basename == ".env" or basename.startswith(".env."):
        if not any(basename.endswith(suffix) for suffix in ALLOWED_ENV_SUFFIXES):
            return True
    return False


def check_tracked_local_files(workspace):
    """Scan `git ls-files` for accidentally tracked local state or secret files."""
    out = _run_git(workspace, ["ls-files", "-z"])
    if out is None:
        return []
    flagged = [path for path in out.split("\0") if path and _is_tracked_local_or_secret(path)]
    return sorted(flagged)


def inspect_git_status(workspace):
    out = _run_git(workspace, ["status", "--porcelain=v1", "-z", "-uall"])
    if out is None:
        return {"available": False, "tracked_local_files": []}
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
    tracked_local = check_tracked_local_files(workspace)
    return {
        "available": True,
        "tracked_dirty": tracked,
        "untracked": untracked,
        "tracked_local_files": tracked_local,
    }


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
    try:
        since = now - timedelta(days=days)
    except OverflowError as exc:
        raise ValueError(f"--health-days is too large: {days}") from exc
    # reject_tracker.py records local calendar days.
    since_day = since.astimezone().strftime("%Y-%m-%d")
    until_day = now.astimezone().strftime("%Y-%m-%d")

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
    git_available = out is not None
    if not git_available:
        # `git log` fails in a repository with no commits yet; that is git available, zero commits.
        probe = _run_git(workspace, ["rev-parse", "--is-inside-work-tree"], timeout=4)
        git_available = probe is not None and probe.strip() == "true"
    # No commits in the window is "no sample", not "100% product work".
    product_share = round((product_commits / total_commits) * 100.0, 1) if total_commits else None
    if not git_available:
        sample_state = "no_git"
    elif out is None and _run_git(workspace, ["rev-parse", "--verify", "-q", "HEAD"], timeout=4) is not None:
        # Inside a work tree with commits, but `git log` itself failed (e.g. timeout).
        sample_state = "git_error"
    elif total_commits == 0:
        sample_state = "no_commits"
    else:
        sample_state = "measured"

    targets_at_2 = 0
    reopened = 0
    for entry in rejects_reg.values():
        ev = reject_tracker.evaluate_entry(entry)
        if ev["counted_rejects"] >= 2 and since_day <= ev["last_counted_date"] <= until_day:
            appr = entry.get("operator_approval")
            if not (appr and reject_tracker.blocked_since(entry) <= appr <= until_day):
                targets_at_2 += 1
        for event in entry.get("events") or []:
            if event.get("type") == "reopened" and since_day <= event.get("date", "") <= until_day:
                reopened += 1

    # Negative signals (2x rejects) stay RED even without git data.
    if targets_at_2 >= 1 or (total_commits >= 4 and product_share < 25.0):
        level = "RED"
    elif total_commits == 0:
        level = "UNKNOWN"
    elif total_commits >= 4 and product_share < 40.0:
        level = "YELLOW"
    else:
        level = "GREEN"

    return {
        "days": days,
        "git_available": git_available,
        "sample_state": sample_state,
        "total_commits": total_commits,
        "product_commits": product_commits,
        "records_only_commits": records_only,
        "product_share_pct": product_share,
        "targets_at_2_rejects": targets_at_2,
        "reopened_targets": reopened,
        "level": level,
    }


def read_session_stamp(workspace):
    """Read the commit boundary, accepting pre-identity session stamps."""
    path = Path(workspace) / SESSION_STAMP_REL
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError(f"Refusing symlinked session stamp: {path}")
    try:
        stamp = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None
    head = stamp.get("head") if isinstance(stamp, dict) else None
    if not isinstance(head, str) or not GIT_SHA_RE.fullmatch(head):
        raise ValueError(f"Invalid head SHA in session stamp: {path}")
    for field in ("stamped_at", "last_checked_at"):
        if field in stamp:
            parse_iso_utc(stamp[field], field)
    session_id = stamp.get("manager_session_id")
    if session_id is not None and (not isinstance(session_id, str) or not SESSION_ID_RE.fullmatch(session_id)):
        raise ValueError(f"Invalid manager session ID in session stamp: {path}")
    return stamp


def manager_session(workspace):
    """Identify a manager claim without recording its lock token in the stamp."""
    lock = manager_lock._load_lock(manager_lock.lock_path_for(workspace))
    if lock is None or lock["_token"] is None:
        return None, None
    return hashlib.sha256(lock["_token"].encode("utf-8")).hexdigest(), parse_iso_utc(lock["claimed_at"])


def write_session_stamp(workspace, now):
    """Keep the original commit boundary until a new manager claim is established."""
    ws = Path(workspace)
    stamp_path = ws / SESSION_STAMP_REL
    if not stamp_path.parent.is_dir() or stamp_path.parent.is_symlink():
        return {"status": "skipped", "reason": ".orchestration missing or symlink"}

    try:
        with state_lock(manager_lock.lock_path_for(ws)):
            previous = read_session_stamp(ws)
            session_id, claimed_at = manager_session(ws)
            new_session = previous is None
            if previous is not None and session_id is not None:
                previous_id = previous.get("manager_session_id")
                previous_start = previous.get("stamped_at")
                if previous_id is not None:
                    new_session = previous_id != session_id
                elif previous_start is not None:
                    # Preserve a legacy boundary unless it predates the new claim.
                    new_session = parse_iso_utc(previous_start) < claimed_at

            if new_session:
                head_out = _run_git(ws, ["rev-parse", "--verify", "HEAD"])
                if not head_out:
                    return {"status": "unavailable", "reason": "git HEAD unavailable"}
                head = head_out.strip()
                if not GIT_SHA_RE.fullmatch(head):
                    return {"status": "unavailable", "reason": "invalid git HEAD SHA"}
                payload = {"head": head, "stamped_at": format_iso_utc(now)}
            else:
                payload = previous

            if session_id is not None:
                payload["manager_session_id"] = session_id
            last_checked = payload.get("last_checked_at") or payload.get("stamped_at")
            latest = max(now, parse_iso_utc(last_checked)) if last_checked else now
            payload["last_checked_at"] = format_iso_utc(latest)
            _write_json_atomic(stamp_path, payload)
    except (manager_lock.LockError, OSError, ValueError, RecursionError) as exc:
        return {"status": "error", "error": str(exc)}
    return {
        "status": "written",
        "head": payload["head"],
        "stamped_at": payload.get("stamped_at"),
        "last_checked_at": payload["last_checked_at"],
    }


def _plan_units(text):
    text = without_examples(text, UNITS_MARKER)
    markers = list(re.finditer(r"^[ \t]*" + UNITS_MARKER + r"[ \t]*$", text, re.MULTILINE))
    if not markers:
        return None
    if len(markers) != 1:
        raise ValueError(f"Only one {UNITS_MARKER} marker is allowed.")
    match = PROFILE_LANES_RE.match(text[markers[0].end():].lstrip())
    if not match:
        raise ValueError(f"Place a fenced JSON object immediately after {UNITS_MARKER}.")
    data = json.loads(match.group(1), object_pairs_hook=planner.unique_keys)
    planner.validate(data)
    return data


def validate_autonomous_plan(workspace, plan_file):
    """Validate a single-target overnight autonomous plan against `.orchestration/target-rejects.json`."""
    ws = Path(workspace).resolve()
    raw_plan = Path(plan_file)
    if raw_plan.is_absolute():
        plan_path = raw_plan
    else:
        ws_candidate = ws / raw_plan
        plan_path = ws_candidate if ws_candidate.exists() else raw_plan

    if plan_path.is_symlink():
        return {"valid": False, "error": f"Refusing symlinked autonomous plan: {plan_path}"}
    if not plan_path.is_file():
        return {"valid": False, "error": f"Autonomous plan file not found: {plan_path}"}

    try:
        text = plan_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        return {"valid": False, "error": f"Could not read autonomous plan: {exc}"}

    lines = strip_fenced_code_blocks(text).splitlines()
    targets = reject_tracker.extract_field_values(lines, ("Target", "Hedef"))
    if len(targets) != 1 or not targets[0]:
        return {
            "valid": False,
            "error": "Autonomous plan requires exactly one non-empty `Target:` line outside fenced code blocks.",
        }

    try:
        units = _plan_units(text)
    except (ValueError, RecursionError, OverflowError) as exc:
        return {"valid": False, "error": f"Invalid plan units: {exc}"}
    target = reject_tracker.plain_target(targets[0])
    if target.lower() in ("none", "yok"):
        return {"valid": True, "target": target, "read_only": True, "units": units}

    try:
        reg = reject_tracker.load_registry(ws)
    except ValueError as exc:
        return {"valid": False, "target": target, "error": f"target-rejects.json error: {exc}"}

    target = reject_tracker.resolve_target(reg, target)
    try:
        reject_tracker.validate_target_name(target.rstrip(" .,;:"))
    except ValueError as exc:
        return {"valid": False, "target": target, "error": f"`Target:` cannot be checked. {exc}"}
    entry = reg.get(target)
    # The plan is written by the agent being checked, so only the recorded approval counts.
    if reject_tracker.approval_missing(entry):
        return {
            "valid": False,
            "target": target,
            "status": entry.get("status"),
            "error": (
                f"Autonomous plan target {target!r} is {entry.get('status')}: "
                "requires operator approval recorded with `reject_tracker.py approve`."
            ),
        }

    return {"valid": True, "target": target, "read_only": False, "units": units}


def _night_readiness(workspace, now, data, error, readiness, warnings, closing):
    reason = error or "the plan lists no units"
    first = {"id": None, "can_start": None, "lane": None, "reason": reason}
    complete = {"status": "unknown", "blocked": [], "waiting": [], "reason": reason}
    if data is None:
        return first, complete
    first["id"] = data["units"][0]["id"].strip()
    try:
        if not readiness["ready"]:
            raise ValueError(readiness["reason"])
        raw = json.loads((workspace / WORKSPACE_STATE).read_text(encoding="utf-8-sig"))
        result = planner.plan(data, raw, now, **planner.load_inputs(workspace, now))
    except (OSError, ValueError, RecursionError, OverflowError) as exc:
        first.update(can_start=False, reason=str(exc))
        complete["reason"] = str(exc)
        return first, complete

    # The planner lists available authors even when the required review cannot fit.
    row = result["units"][0]
    after = data["units"][0].get("after")
    if after:
        first.update(can_start=False, reason="Waiting for " + ", ".join(after) + ".")
    elif row["lanes"]:
        lane = row["lane"] if row["id"] in result["order"] else row["lanes"][0]["lane"]
        first.update(can_start=True, lane=lane, reason=None)
    else:
        first.update(can_start=False, reason=row["reason"])

    # The order covers current windows only. Reset estimates need fresh readings.
    pending = {r["id"]: r for r in result["units"] if r["id"] not in result["order"]}
    units = {u["id"].strip(): u for u in data["units"]}
    dependencies = {uid: pending.keys() & set(units[uid].get("after", ())) for uid in pending}
    waiting = set()
    complete.update(status="yes" if result["feasible"] else "unknown", reason=None)
    for uid in TopologicalSorter(dependencies).static_order():
        row = pending[uid]
        reason = row["reason"]
        if row["status"] == "after reset":
            if closing is None or parse_iso_utc(row["reset_at"]) < closing:
                waiting.add(uid)
            else:
                reason = f"Quota resets at {row['reset_at']}, at or after closing."
        elif dependencies[uid] and dependencies[uid] <= waiting:
            waiting.add(uid)
        if uid in waiting:
            complete["waiting"].append({"id": uid, "reason": reason, "reset_at": row["reset_at"]})
        else:
            if units[uid].get("required", planner.DEFAULTS["required"]):
                complete["status"] = "no"
            complete["blocked"].append({"id": uid, "reason": reason})
            warnings.append(f"Morning Queue: {uid}: {reason}")
    if complete["status"] == "unknown":
        complete["reason"] = "refresh quota after reset"
    return first, complete


def _check_minutes(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("Closing minutes must be a finite number >= 0.")
    return value


def _closing_times(path):
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Refusing symlinked closing times.")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return []
    if (not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1
            or not isinstance(data.get("minutes"), list)):
        raise ValueError("Expected version 1 and a list of minutes.")
    return [_check_minutes(value) for value in data["minutes"][-20:]]


def _closing_report(workspace, end, warnings):
    try:
        times = sorted(_closing_times(workspace / CLOSING_REL))
        assumed = len(times) < 5
        reserve = 20 if assumed else max(20, times[math.ceil(0.9 * len(times)) - 1] + 10)
        latest = end - timedelta(minutes=reserve)
    except (OSError, ValueError, RecursionError, OverflowError) as exc:
        warnings.append(f"{CLOSING_REL}: {exc}")
        assumed, reserve = True, 20
        latest = end - timedelta(minutes=reserve)
    return {"reserve_minutes": reserve, "assumed": assumed, "latest_start": format_iso_utc(latest)}


def run_audit(
    workspace,
    *,
    max_age_hours=DEFAULT_PENDING_MAX_AGE_HOURS,
    prune_pending=False,
    dry_run=False,
    health_days=7,
    check_update=True,
    autonomous=False,
    autonomous_plan=None,
    end_time=None,
    write_stamp=True,
    scheduled=False,
    now=None,
):
    ws = Path(workspace).resolve()
    update_now, now = now, now or datetime.now(timezone.utc)  # The update check reads the clock under its own lock.
    if end_time is not None:
        end_time = planner.timestamp(end_time, "--end-time")
    backlog_rel, verify_rel = discover_configured_docs(ws)

    lock_report = None
    try:
        lock_report = manager_lock.get_status(ws, now=now)
    except (manager_lock.LockError, ValueError, OSError) as exc:
        lock_report = {"state": "error", "error": str(exc), "lock": None}

    if not autonomous:
        cp_raw = _read_regular_file(ws / CHECKPOINT_REL)
        if cp_raw is not None:
            cp_text = cp_raw.decode("utf-8-sig", errors="replace")
            if AUTONOMOUS_ACTIVE_RE.search(strip_fenced_code_blocks(cp_text)):
                autonomous = True

    # A --dry-run preview must not fetch or write update-check.json; read the cache only.
    if check_update and not dry_run:
        update_report = check_updates.check_for_updates(ws, autonomous=autonomous, now=update_now)
        try:
            update_report["notice"] = auto_update.follow(update_report, ws)
        except Exception:  # The audit goes on with the plain notice.
            pass
    else:
        update_report = check_updates.check_for_updates(
            ws, cached_only=True, autonomous=autonomous, now=update_now
        )
    pending = inspect_or_prune_pending(
        ws, max_age_hours=max_age_hours, prune=prune_pending, dry_run=dry_run, now=now
    )
    budget = check_context_budget(ws, backlog_rel, verify_rel)
    budget["document_warnings"] = len(budget["warnings"])
    if pending.get("error"):
        readiness = {"ready": False, "status": "invalid", "reason": pending["error"]}
    elif pending.get("pool_errors"):
        reason = "Invalid quota field(s): " + "; ".join(
            f"{e['pool']}.{e['field']}={e['value']}" for e in pending["pool_errors"]
        )
        readiness = {"ready": False, "status": "invalid", "reason": reason}
    elif not pending["pools"]:
        reason = "provider-state.json has no quota pools." if pending["exists"] else "provider-state.json is missing."
        readiness = {"ready": False, "status": "setup_required", "reason": reason}
    elif all(m["missing"] for m in pending["measurements"].values()):
        readiness = {
            "ready": False, "status": "setup_required",
            "reason": "No quota pool has readings for all its supported windows.",
        }
    else:
        readiness = {"ready": True, "status": "ready", "reason": None}
    lanes = check_lanes(ws, now, pending.get("measurements"), scheduled=scheduled)
    budget["warnings"].extend(lanes["unmeasured"])
    if pending["stale"] and not (prune_pending and not dry_run):
        budget["warnings"].append(
            f"provider-state.json has {len(pending['stale'])} stale _pending entry(s) "
            f"(>={max_age_hours:g}h): {', '.join(pending['stale'])}"
        )
    if pending["unknown_age"]:
        budget["warnings"].append(
            "provider-state.json pending entries with unknown creation age: "
            + ", ".join(pending["unknown_age"])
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
    tracked_local = git_info.get("tracked_local_files") or []
    if tracked_local:
        quoted = " ".join(shlex.quote(path) for path in tracked_local)
        budget["warnings"].append(
            f"Tracked local/secret file(s) in git: {', '.join(tracked_local)} — "
            f"remediate with: git rm --cached {quoted}"
        )

    skill_overrides = discover_skill_overrides(ws)
    health = compute_health_window(ws, backlog_rel, verify_rel, rejects_reg, days=health_days, now=now)

    if write_stamp and not dry_run:
        stamp_report = write_session_stamp(ws, now)
    else:
        stamp_report = {"status": "skipped"}

    reason = (readiness["reason"] or lock_report.get("error") or lanes["error"] or rejects_error
              or next(iter(budget["over"]), None))
    environment = {"ready": reason is None, "reason": reason}
    night = {}
    closing = None
    if end_time is not None:
        night["closing"] = _closing_report(ws, end_time, budget["warnings"])
        closing = parse_iso_utc(night["closing"]["latest_start"])
    if autonomous_plan is not None:
        night["plan"] = validate_autonomous_plan(ws, autonomous_plan)
    if autonomous or autonomous_plan is not None:
        plan = night.get("plan", {})
        night["first_unit"], night["plan_complete"] = _night_readiness(
            ws, now, plan.pop("units", None), plan.get("error"), readiness, budget["warnings"], closing
        )

    report = {
        "workspace": str(ws),
        "environment": environment,
        **night,
        "configured_docs": {
            "backlog": backlog_rel.as_posix(),
            "verification_queue": verify_rel.as_posix() if verify_rel else None,
        },
        "lock": lock_report,
        "quota": pending,
        "readiness": readiness,
        "lanes": lanes,
        "targets": {
            "tracked": len(rejects_reg),
            "locked_or_parked": locked_targets,
            "error": rejects_error,
        },
        "git": git_info,
        "skill_overrides": skill_overrides,
        "session_stamp": stamp_report,
        "context_budget": budget,
        "health": health,
        "update": update_report,
    }
    path = ws / SCHEDULED_REL
    if write_stamp and not dry_run and path.is_file():
        try:
            with state_lock(path):
                last = _read_scheduled(path, _scheduled_counts(report))
                if last["unseen"]:
                    report["scheduled_check"] = last["problems"]
                    last["unseen"] = False
                    _write_json_atomic(path, last)
        except (OSError, ValueError, RecursionError):
            pass  # An optional notice must not block session startup.
    return report


def _scheduled_counts(report):
    budget, quota = report["context_budget"], report["quota"]
    return {
        "context errors": len(budget["over"]),
        "context warnings": budget["document_warnings"],
        "units open over 24h": quota.get("open_over_24h", 0),
        "stale reservations": len(quota["stale"]),
        "unknown ages": len(quota["unknown_age"]),
        "quota issues": int(not report["readiness"]["ready"]),
        "lane errors": int(bool(report["lanes"]["error"])),
        "unmeasured lanes": len(report["lanes"]["unmeasured"]),
        "manager lock errors": int(report["lock"]["state"] == "error"),
        "target errors": int(bool(report["targets"]["error"])),
        "locked or parked targets": len(report["targets"]["locked_or_parked"]),
        "tracked local files": len(report["git"]["tracked_local_files"]),
        "yellow health": int(report["health"]["level"] == "YELLOW"),
        "red health": int(report["health"]["level"] == "RED"),
    }


def _read_scheduled(path, counts):
    try:
        last = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {"problems": {}, "notified": {}, "unseen": False}
    if (not isinstance(last, dict) or not isinstance(last.get("problems"), dict)
            or not isinstance(last.get("notified"), dict) or type(last.get("unseen")) is not bool
            or any(k not in counts or type(n) is not int or n <= 0 for k, n in last["problems"].items())
            or not last["notified"].keys() <= last["problems"].keys()):
        raise ValueError("Invalid scheduled check.")
    for stamp in last["notified"].values():
        parse_iso_utc(stamp)
    return last


def _problem_text(counts):
    return ", ".join(f"{kind}: {count}" for kind, count in counts.items())


def _scheduled_audit(args, now):
    # The resolver prunes expired shared reservations even on advisory calls.
    import panel
    import shared_quota

    shared = panel.read_shared()
    with TemporaryDirectory() as folder:
        copy = Path(folder) / "shared-quota.json"
        if shared is not None:
            shared_quota._save(copy, shared)
        env = {"ORCHESTRATION_SHARED_QUOTA": str(copy),
               "GIT_ALLOW_PROTOCOL": "", "GIT_NO_LAZY_FETCH": "1"}
        previous = {key: os.environ.get(key) for key in env}
        try:
            os.environ.update(env)
            return run_audit(args.workspace, now=now, max_age_hours=args.max_age_hours, health_days=args.health_days,
                             dry_run=True, check_update=False, write_stamp=False, scheduled=True)
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def _scheduled_check(args):
    ws = Path(args.workspace).resolve()
    path = ws / SCHEDULED_REL
    if not ws.is_dir() or path.parent.is_symlink() or path.is_symlink():
        raise ValueError("Invalid scheduled check location.")
    now = datetime.now(timezone.utc)
    report = _scheduled_audit(args, now)
    if report["health"]["sample_state"] == "git_error":
        raise ValueError("Git history unavailable.")
    counts = _scheduled_counts(report)
    problems = {kind: n for kind, n in counts.items() if n}
    changes = problems
    if not args.dry_run:
        with state_lock(path):
            last = _read_scheduled(path, counts)
            old = last["problems"]
            notified = {k: t for k, t in last["notified"].items() if k in problems}
            changes = {k: n for k, n in counts.items() if bool(n) != (k in old)}
            if args.notify:
                cutoff = now.astimezone().date() - timedelta(days=7)
                for kind, count in problems.items():
                    if kind not in notified or parse_iso_utc(notified[kind]).astimezone().date() <= cutoff:
                        changes[kind] = count
                        notified[kind] = now.isoformat()
            unseen = bool(problems) and (last["unseen"] or bool(problems.keys() - old.keys()))
            _write_json_atomic(path, {"checked_at": now.isoformat(), "problems": problems,
                                      "notified": notified, "unseen": unseen})
            if args.notify and changes:
                notify.send("UOS", _problem_text(changes))
    if args.format == "json":
        print(json.dumps({"problems": problems}))
    elif changes:
        print(_problem_text(changes))
    if not args.dry_run and not args.no_update_check:
        auto_update.update_if_idle(ws)
    return 4 if problems else 0


def _night_lines(report):
    lines = [f"Environment: {report['environment']['reason'] or 'ready'}"]
    if "first_unit" in report:
        first = report["first_unit"]
        unit = first["id"] or "unknown"
        detail = f"can start on {first['lane']}" if first["can_start"] else first["reason"]
        lines.append(f"First unit: {unit}: {detail}")
        complete = report["plan_complete"]
        reason = ": " + complete["reason"] if complete["reason"] else ""
        lines.append(f"Plan complete: {complete['status']}{reason}")
        for item in complete["waiting"]:
            lines.append(f"  Waiting: {item['id']}: {item['reason']}")
    if "closing" in report:
        closing = report["closing"]
        source = "assumption" if closing["assumed"] else "measured"
        lines.append(f"Start closing by {closing['latest_start']} ({closing['reserve_minutes']:g} minutes, {source}).")
    return lines


def format_text(report):
    lock = report["lock"]
    lock_line = f"Manager lock: {lock['state']}"
    if lock.get("lock"):
        who = lock["lock"].get("holder", "?")
        exp = lock["lock"].get("expires_at", "?")
        lock_line += f" (holder={who}, expires={exp})"
    elif lock.get("error"):
        lock_line += f" ({lock['error']})"

    pools = report["quota"].get("pools") or {}
    if report["quota"].get("error"):
        quota_line = f"Quota state error: {report['quota']['error']}"
    elif pools:
        pool_parts = []
        for name, info in sorted(pools.items()):
            invalid = info.get("invalid_fields") or []

            def _pct(field):
                if field in invalid:
                    return "invalid"
                val = info.get(field)
                return "?" if val is None else f"{val:g}%"

            fh = _pct("five_hour_pct")
            wk = _pct("weekly_pct")
            pool_parts.append(f"{name}={info['status']}(5h:{fh},wk:{wk})")
        quota_line = "Quota pools: " + " · ".join(pool_parts)
        if report["readiness"]["status"] == "setup_required":
            quota_line += f" · Quota setup required: {report['readiness']['reason']}"
    else:
        quota_line = f"Quota setup required: {report['readiness']['reason']}"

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
    share = h.get("product_share_pct")
    sample = h.get("sample_state")
    share_txt = "n/a" if share is None else f"{share}%"
    if sample in ("no_git", "no_commits", "git_error"):
        share_txt += f" [{sample}]"
    health_line = (
        f"HEALTH-{h['days']}D: product_share={share_txt} "
        f"({h['product_commits']}/{h['total_commits']} commits) · "
        f"records_only={h['records_only_commits']} · "
        f"2x_reject_targets={h['targets_at_2_rejects']} · "
        f"reopened={h['reopened_targets']} -> {h['level']}"
    )

    lines = [lock_line, quota_line, docs_line, git_line, budget_line, targets_line, health_line]
    if report.get("scheduled_check"):
        lines.append("Scheduled check: " + _problem_text(report["scheduled_check"]))
    if "plan" in report:
        plan = report["plan"]
        if plan["valid"]:
            lines.append(f"Autonomous plan valid (target={plan['target']}).")
        else:
            lines.append(f"Autonomous plan error: {plan['error']}")
    lines.extend(_night_lines(report))
    overrides = report.get("skill_overrides") or []
    if overrides:
        lines.append("Skill overrides: " + ", ".join(overrides))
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
    for err in report["quota"].get("pool_errors") or []:
        lines.append(f"  [INVALID] quota pool {err['pool']} field {err['field']}: {err['error']}")
    if report["quota"]["pruned"]:
        bkp = report["quota"].get("backup")
        bkp_txt = f" (backup: {bkp})" if bkp else ""
        lines.append(f"  [PRUNED] removed {report['quota']['pruned']} stale _pending entry(s){bkp_txt}")
    return "\n".join(lines)


def build_parser():
    parser = argparse.ArgumentParser(
        description="One-command orchestration startup, context-budget, and 7-day health audit."
    )
    parser.add_argument("--workspace", default=".", help="Repository workspace root (default: .)")
    parser.add_argument("--scheduled", action="store_true",
                        help="Check offline without starting a session. Exit 4 if attention is needed.")
    parser.add_argument("--notify", action="store_true", help="Send local notifications with --scheduled.")
    parser.add_argument("--strict", action="store_true",
                        help="Fail on budget or structural errors and, with --autonomous, a blocked first unit.")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="Require valid quota state and a pool with all supported counters (implied by --autonomous).",
    )
    parser.add_argument("--prune-pending", action="store_true", help="Remove stale _pending entries from provider-state.json.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "Preview --prune-pending without modifying files: skips the session stamp and "
            "reads only the cached update-check.json (no network fetch, no cache write)."
        ),
    )
    parser.add_argument("--no-stamp", action="store_true", help="Do not write .orchestration/session-stamp.json.")
    parser.add_argument("--end-time", metavar="ISO", help="Show when to start closing before this ISO end time.")
    parser.add_argument("--record-closing", metavar="MINUTES", type=float,
                        help="Record a measured closing duration and exit.")
    parser.add_argument(
        "--autonomous-plan",
        default=None,
        help="Validate a single-target overnight plan. Combine with --autonomous or --require-ready for the full audit.",
    )
    parser.add_argument(
        "--max-age-hours",
        type=float,
        default=DEFAULT_PENDING_MAX_AGE_HOURS,
        help="Minimum creation age for pending cleanup in hours (default: %(default)g).",
    )
    parser.add_argument("--health-days", type=int, default=7, help="Lookback window in days for HEALTH signal (default: 7).")
    parser.add_argument("--no-update-check", action="store_true", help="Read cached update status only; do not query GitHub.")
    parser.add_argument(
        "--autonomous", action="store_true",
        help="Require quota readiness and format any update notice for autonomous Morning Queue deferral.",
    )
    parser.add_argument("--format", choices=("text", "json"), default="text", help="Output format.")
    return parser


def main(argv=None):
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.notify and not args.scheduled:
        parser.error("--notify requires --scheduled")
    if args.scheduled:
        try:
            if args.record_closing is not None or args.health_days < 1:
                raise ValueError("Invalid scheduled check options.")
            return _scheduled_check(args)
        except (OSError, ValueError, OverflowError, RecursionError, TypeError, AttributeError):
            print("Scheduled check failed", file=sys.stderr)
            return 1

    if args.record_closing is not None:
        path = Path(args.workspace) / CLOSING_REL
        try:
            minutes = _check_minutes(args.record_closing)
            if args.dry_run:
                _closing_times(path)
            else:
                with state_lock(path):
                    values = _closing_times(path) + [minutes]
                    _write_json_atomic(path, {"version": 1, "minutes": values[-20:]})
        except (OSError, ValueError, RecursionError, OverflowError) as exc:
            print(f"ERROR: {CLOSING_REL}: {exc}", file=sys.stderr)
            return 1
        if args.format == "json":
            print(json.dumps({"recorded": not args.dry_run, "minutes": minutes}))
        else:
            print(f"{'Would record' if args.dry_run else 'Recorded'} {minutes:g} closing minutes.")
        return 0

    require_ready = args.require_ready or args.autonomous
    plan_only = args.autonomous_plan is not None and not require_ready

    try:
        _validate_max_age_hours(args.max_age_hours)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.health_days < 1:
        print("ERROR: --health-days must be >= 1.", file=sys.stderr)
        return 2

    try:
        report = run_audit(
            args.workspace,
            max_age_hours=args.max_age_hours,
            prune_pending=args.prune_pending and not plan_only,
            dry_run=args.dry_run or plan_only,
            health_days=args.health_days,
            check_update=not args.no_update_check,
            autonomous=args.autonomous,
            autonomous_plan=args.autonomous_plan,
            end_time=args.end_time,
            write_stamp=not args.no_stamp and not args.dry_run,
        )
    except (ValueError, OSError, OverflowError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    plan = report.get("plan")
    if plan_only:
        if args.format == "json":
            summary = {k: report[k] for k in ("environment", "first_unit", "plan_complete", "closing") if k in report}
            summary["warnings"] = report["context_budget"]["warnings"]
            print(json.dumps({**plan, **summary}, indent=2, ensure_ascii=False))
        elif plan["valid"]:
            print(f"Autonomous plan valid (target={plan['target']}).")
            print("\n".join(_night_lines(report)))
            for item in report["context_budget"]["warnings"]:
                print(f"  [WARN] {item}")
        else:
            print(f"ERROR: {plan['error']}", file=sys.stderr)
        return 0 if plan["valid"] else 1

    if args.format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_text(report))
        if not (args.dry_run or args.no_update_check or args.autonomous):
            # Clients without a session hook update here. All modules above are already loaded.
            ws = Path(args.workspace).resolve()
            version = auto_update.update_if_idle(ws)
            if version:
                print(f"\nUOS was updated to v{version}. Read your skill file again before you go on, and run this "
                      "audit once more for the news.")
            else:
                notice = auto_update.guide_or_none(ws)
                if notice:
                    print(f"\n{notice}")

    if args.strict and report["context_budget"]["over"]:
        return 1
    if args.strict and args.autonomous and report["first_unit"]["can_start"] is False:
        return 1
    if require_ready and not report["readiness"]["ready"]:
        return 1
    if args.autonomous and report["lock"]["state"] == "error":
        print("ERROR: the manager lock is unreadable; do not start unattended work.", file=sys.stderr)
        return 1
    if args.autonomous and report["lanes"]["error"]:
        print(f"ERROR: lanes cannot be routed ({report['lanes']['error']}); do not start unattended work.",
              file=sys.stderr)
        return 1
    if args.autonomous and report["targets"]["error"]:
        print("ERROR: target-rejects.json is unreadable, so locked targets are unknown; "
              "do not start unattended work.", file=sys.stderr)
        return 1
    if plan is not None and not plan["valid"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
