"""Git pre-commit guard limiting records-only commits to one per session.

Zero-dependency Python 3.9+ helper (`python3 -I -B`).
When staged files touch ONLY orchestration/records documents (`.orchestration/`,
`CLAUDE.md`, `AGENTS.md`, configured task backlog / verification queue, `docs/archive/`),
checks `.orchestration/session-stamp.json` (`head`) and `git log <head>..HEAD`:
- If no records-only commit exists yet in this session -> allows (exit 0).
- If a records-only commit already exists in this session -> blocks (exit 1) unless
  - the commit closes an autonomous run (removes `AUTONOMOUS ACTIVE` from the checkpoint), or
  - `RECORDS_COMMIT_REASON` is non-empty, in which case it appends an audit line to
    `.orchestration/orchestration-ledger.md`, stages that line and allows (exit 0).

Git can still abort after this hook, for example on an empty message. The guard keeps the
lines it added in the Git directory, and its next run removes those that no commit took.
"""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import manager_lock  # noqa: E402
from resolve_lanes import _write_json_atomic, format_iso_utc, parse_iso_utc  # noqa: E402
from session_audit import (  # noqa: E402
    AUTONOMOUS_ACTIVE_RE,
    CHECKPOINT_REL,
    GIT_SHA_RE,
    LEDGER_REL,
    PROFILE_REL,
    SESSION_STAMP_REL,
    discover_configured_docs,
    manager_session,
    read_session_stamp,
    strip_fenced_code_blocks,
)


RECORD_PREFIXES = (".orchestration/", "docs/archive/")
ATTEMPTS_NAME = "orchestration-records-attempts.json"


def _configure_stdio():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def build_record_files(workspace):
    """Return the set of repo-relative paths treated as orchestration records."""
    # Judge a commit by the profile it contains, not by unstaged edits.
    staged = _git_bytes(workspace, "show", f":./{PROFILE_REL.as_posix()}")
    profile_text = staged.stdout.decode("utf-8-sig", "replace") if staged.returncode == 0 else ""
    backlog_rel, verify_rel = discover_configured_docs(workspace, profile_text=profile_text)
    record_files = {
        "CLAUDE.md",
        "AGENTS.md",
        backlog_rel.as_posix(),
    }
    if verify_rel is not None:
        record_files.add(verify_rel.as_posix())
    return record_files


def is_records_only(paths, record_files):
    """Return True iff paths is non-empty and every path is an orchestration/records file."""
    if not paths:
        return False
    for raw in paths:
        norm = raw.replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        norm = norm.lstrip("/")
        if norm in record_files:
            continue
        if norm.startswith(RECORD_PREFIXES):
            continue
        return False
    return True


def parse_commit_records(git_output):
    """Parse `git log --format=%x00%H%x00%B --name-only -z` into list of {sha, message, paths}."""
    if not git_output:
        return []
    fields = git_output.split("\0")
    commits = []
    i = 0
    while i < len(fields) - 1:
        if fields[i] != "" or i + 2 >= len(fields) or not GIT_SHA_RE.match(fields[i + 1]):
            raise ValueError("Could not parse git log output.")
        sha = fields[i + 1]
        message = fields[i + 2]
        paths = []
        i += 3
        while i < len(fields) and fields[i] != "":
            entry = fields[i].lstrip("\n") if not paths else fields[i]
            if entry:
                paths.append(entry)
            i += 1
        commits.append({"sha": sha, "message": message, "paths": paths})
    return commits


def _run_git(cwd, args):
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="surrogateescape",
        timeout=10,
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
    )
    if res.returncode != 0:
        err = (res.stderr or "").strip().splitlines()
        detail = err[0] if err else f"exit {res.returncode}"
        raise RuntimeError(f"git {' '.join(args[:2])} failed: {detail}")
    return res.stdout


def _closes_autonomous_run(root, staged):
    """True when the staged checkpoint drops the marker that HEAD still carries."""
    path = CHECKPOINT_REL.as_posix()
    if path not in staged:
        return False
    try:
        before, after = (_run_git(root, ["show", f"{rev}:{path}"]) for rev in ("HEAD", ""))
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return False  # The checkpoint is new or deleted.
    active_before, active_after = (
        bool(AUTONOMOUS_ACTIVE_RE.search(strip_fenced_code_blocks(text.lstrip("\ufeff")))) for text in (before, after)
    )
    return active_before and not active_after


def _is_partial_commit():
    """`git commit -- <paths>` runs the hook on a throwaway index."""
    return Path(os.environ.get("GIT_INDEX_FILE", "")).name.startswith("next-index")


def _git_bytes(root, *args, data=None):
    return subprocess.run(["git", *args], cwd=str(root), input=data, capture_output=True, timeout=10)


def _staged_ledger(root):
    """Return the ledger's (mode, content) in the index, or None when it is not there."""
    path = LEDGER_REL.as_posix()
    entry = _git_bytes(root, "ls-files", "--stage", "-z", "--", path)
    if entry.returncode != 0:
        raise RuntimeError("git ls-files failed")
    if not entry.stdout:
        return None
    mode, sha, stage = entry.stdout.split(b"\t", 1)[0].decode("ascii").split()
    shown = _git_bytes(root, "cat-file", "blob", sha)
    if stage != "0" or shown.returncode != 0:
        raise RuntimeError(f"could not read the staged {path}")
    return mode, shown.stdout


def _write_staged_ledger(root, mode, content):
    path = LEDGER_REL.as_posix()
    if content is None:
        args = ("update-index", "--force-remove", "--", path)
    else:
        blob = _git_bytes(root, "hash-object", "-w", "--stdin", data=content)
        if blob.returncode != 0:
            raise RuntimeError("git hash-object failed")
        args = ("update-index", "--add", "--cacheinfo", f"{mode},{blob.stdout.decode('ascii').strip()},{path}")
    if _git_bytes(root, *args).returncode != 0:
        raise RuntimeError(f"could not stage {path}")


def _attempts_path(root):
    return root / _run_git(root, ["rev-parse", "--git-path", ATTEMPTS_NAME]).rstrip("\n")


def _read_attempts(path):
    try:
        attempts = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return []
    except (ValueError, RecursionError):
        attempts = None
    if not isinstance(attempts, list) or any(
        not isinstance(item, dict) or not isinstance(item.get("line"), str) or not item["line"].strip()
        for item in attempts
    ):
        raise ValueError(f"{path} is invalid; delete it after checking the ledger")
    return attempts


def _write_attempts(path, attempts):
    if attempts:
        _write_json_atomic(path, attempts)
    else:
        path.unlink(missing_ok=True)


def _ledger_origin(content):
    """Remember what the ledger looked like, so that an abandoned line can be removed exactly."""
    return {"created": content is None, "newline": bool(content) and not content.endswith(b"\n")}


def _without_line(content, line, origin):
    """Remove one occurrence of an audit line. Returns None for a file that the guard created."""
    lines = content.splitlines(keepends=True)
    index = next((i for i, item in enumerate(lines) if item.rstrip(b"\r\n") == line), None)
    if index is None:
        return content
    del lines[index]
    rest = b"".join(lines)
    if origin.get("newline") and index == len(lines):
        rest = rest[:-2] if rest.endswith(b"\r\n") else rest[:-1]
    return None if origin.get("created") and not rest else rest


def _drop_abandoned_exceptions(root):
    """Take back audit lines whose commit never happened, before they join another commit."""
    attempts_path = _attempts_path(root)
    attempts = _read_attempts(attempts_path)
    if not attempts:
        return
    ledger_path = root / LEDGER_REL
    if ledger_path.is_symlink() or ledger_path.parent.is_symlink():
        raise RuntimeError("refusing to edit the ledger through a symlink")
    head = _run_git(root, ["rev-parse", "HEAD"]).strip()
    shown = _git_bytes(root, "cat-file", "blob", f"HEAD:{LEDGER_REL.as_posix()}")
    committed = shown.stdout if shown.returncode == 0 else None
    committed_lines = [item.rstrip(b"\r") for item in (committed or b"").split(b"\n")]
    kept = []
    for attempt in attempts:
        line = attempt["line"].encode("utf-8", "replace")
        if line in committed_lines or (not attempt.get("staged") and attempt.get("head") != head):
            continue  # Committed, or kept outside a commit that did land.
        staged = _staged_ledger(root)
        if staged is not None:
            content = _without_line(staged[1], line, attempt.get("index") or {})
            if content != staged[1]:
                _write_staged_ledger(root, staged[0], content)
        if ledger_path.is_file():
            before = ledger_path.read_bytes()
            content = _without_line(before, line, attempt.get("file") or {})
            if content is None:
                ledger_path.unlink()
            elif content != before:
                ledger_path.write_bytes(content)
        if attempt.get("staged") and _is_partial_commit():
            kept.append(attempt)  # The real index is locked by this commit. Clean it next time.
    _write_attempts(attempts_path, kept)


def _stage_ledger_line(root, line):
    """Add only the audit line to the index. Returns a warning when it cannot join this commit."""
    path = LEDGER_REL.as_posix()
    # A line added to a partial commit's throwaway index would look reverted afterwards.
    if _is_partial_commit():
        return f"WARNING: partial commit; commit {path} separately to keep the exception reason in Git."
    staged = _staged_ledger(root)
    if staged is None and _git_bytes(root, "check-ignore", "-q", "--", path).returncode == 0:
        return f"WARNING: {path} is git-ignored; the exception reason stays local."
    mode, existing = staged or ("100644", b"")
    if existing and not existing.endswith(b"\n"):
        existing += b"\n"
    _write_staged_ledger(root, mode, existing + line.encode("utf-8", "replace"))
    return None


def _record_exception(root, reason, now):
    """Write the reason to the ledger and this commit, and remember it until the commit lands."""
    attempts_path = _attempts_path(root)
    attempts = _read_attempts(attempts_path)
    # A unique mark tells this line from one that an earlier commit took in the same second.
    line = _exception_line(f"{reason} [{secrets.token_hex(4)}]", now)
    ledger_path = root / LEDGER_REL
    staged = _staged_ledger(root)
    attempt = {"line": line.rstrip("\n"), "head": _run_git(root, ["rev-parse", "HEAD"]).strip(),
               "staged": True, "index": _ledger_origin(staged and staged[1]),
               "file": _ledger_origin(ledger_path.read_bytes() if ledger_path.is_file() else None)}
    _write_attempts(attempts_path, [*attempts, attempt])
    warning = _stage_ledger_line(root, _append_ledger_exception(root, line))
    if warning is not None:
        attempt["staged"] = False
        _write_attempts(attempts_path, [*attempts, attempt])
    return warning


def _exception_line(reason, now):
    return f"- {format_iso_utc(now)} · RECORDS_COMMIT_EXCEPTION: {reason}\n"


def _append_ledger_exception(root, line):
    orch_dir = root / ".orchestration"
    ledger_path = root / LEDGER_REL
    if orch_dir.is_symlink() or ledger_path.is_symlink():
        raise RuntimeError("Refusing to write exception audit line through symlinked ledger path.")
    orch_dir.mkdir(parents=True, exist_ok=True)
    prefix = ""
    if ledger_path.exists():
        existing = ledger_path.read_text(encoding="utf-8-sig", errors="replace")
        if existing and not existing.endswith("\n"):
            prefix = "\n"
    with ledger_path.open("a", encoding="utf-8", errors="replace") as handle:
        handle.write(prefix + line)
        handle.flush()
        os.fsync(handle.fileno())
    return line


def check_records_commit(workspace=".", *, env=None, now=None):
    """Evaluate staged changes for records-only commit discipline. Returns (exit_code, message)."""
    now = now or datetime.now(timezone.utc)
    env_map = os.environ if env is None else env

    try:
        root_str = _run_git(workspace, ["rev-parse", "--show-toplevel"]).strip()
        root = Path(root_str)
        try:
            _drop_abandoned_exceptions(root)
            cleanup_error = None
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError, RecursionError) as exc:
            cleanup_error = f"could not remove an aborted exception reason from the ledger ({exc})"
        staged_out = _run_git(root, ["diff", "--cached", "--name-only", "--no-renames", "-z", "--"])
        staged = [p for p in staged_out.split("\0") if p]
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError, RecursionError) as exc:
        return 1, f"ERROR: records commit guard failed ({exc})."

    record_files = build_record_files(root)
    if not is_records_only(staged, record_files):
        return 0, cleanup_error and f"WARNING: {cleanup_error}."
    if cleanup_error:
        return 1, f"ERROR: {cleanup_error}."

    try:
        stamp = read_session_stamp(root)
    except (OSError, ValueError, RecursionError) as exc:
        return 1, f"ERROR: could not read {SESSION_STAMP_REL.as_posix()} ({exc})."
    if stamp is None:
        return (
            0,
            "WARNING: .orchestration/session-stamp.json missing; run session_audit.py to stamp this session.",
        )

    try:
        current_session, claimed_at = manager_session(root)
    except (manager_lock.LockError, OSError, ValueError, RecursionError) as exc:
        return 1, f"ERROR: could not verify the session manager claim ({exc})."

    if current_session is not None:
        stamped_session = stamp.get("manager_session_id")
        if stamped_session is not None:
            needs_stamp = current_session != stamped_session
        else:
            # Match the audit: a legacy boundary is replaced only if it predates the claim.
            stamped_at = stamp.get("stamped_at")
            needs_stamp = stamped_at is not None and parse_iso_utc(stamped_at) < claimed_at
        if needs_stamp:
            return 1, "BLOCKED: run session_audit.py to stamp the current manager session."

    head = stamp["head"]
    try:
        log_out = _run_git(
            root,
            [
                "log",
                "--no-color",
                "--no-show-signature",
                "--format=%x00%H%x00%B",
                "--name-only",
                "-z",
                "--diff-merges=first-parent",
                "--no-renames",
                f"{head}..HEAD",
                "--",
            ],
        )
        commits = parse_commit_records(log_out)
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as exc:
        return 1, f"ERROR: could not inspect session git history ({exc})."

    if not any(is_records_only(c["paths"], record_files) for c in commits):
        return 0, None

    if _closes_autonomous_run(root, staged):
        return 0, None

    reason = " ".join(str(env_map.get("RECORDS_COMMIT_REASON", "")).split())
    if reason:
        try:
            warning = _record_exception(root, reason, now)
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as exc:
            return 1, f"ERROR: could not record exception in orchestration ledger ({exc})."
        return 0, warning

    return (
        1,
        "BLOCKED: only one records-only commit is allowed per session (handoff/close). "
        "Combine additional record edits with your next product commit, or override with "
        "RECORDS_COMMIT_REASON='<reason>'.",
    )


def build_parser():
    parser = argparse.ArgumentParser(
        description="Pre-commit guard enforcing at most one records-only commit per session."
    )
    parser.add_argument("--workspace", default=".", help="Repository workspace root (default: .).")
    return parser


def main(argv=None):
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    code, message = check_records_commit(args.workspace)
    if message:
        print(message, file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
