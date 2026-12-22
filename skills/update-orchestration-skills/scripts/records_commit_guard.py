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
"""

import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import manager_lock  # noqa: E402
from resolve_lanes import format_iso_utc, parse_iso_utc  # noqa: E402
from session_audit import (  # noqa: E402
    AUTONOMOUS_ACTIVE_RE,
    CHECKPOINT_REL,
    GIT_SHA_RE,
    LEDGER_REL,
    SESSION_STAMP_REL,
    discover_configured_docs,
    manager_session,
    read_session_stamp,
    strip_fenced_code_blocks,
)


RECORD_PREFIXES = (".orchestration/", "docs/archive/")


def _configure_stdio():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def build_record_files(workspace):
    """Return the set of repo-relative paths treated as orchestration records."""
    backlog_rel, verify_rel = discover_configured_docs(workspace)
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
        bool(AUTONOMOUS_ACTIVE_RE.search(strip_fenced_code_blocks(text))) for text in (before, after)
    )
    return active_before and not active_after


def _stage_ledger_line(root, line):
    """Add only the audit line to the index. Returns a warning when it cannot join this commit."""
    path = LEDGER_REL.as_posix()
    # `git commit -- <paths>` builds a throwaway index; a line added there would look reverted afterwards.
    if Path(os.environ.get("GIT_INDEX_FILE", "")).name.startswith("next-index"):
        return f"WARNING: partial commit; commit {path} separately to keep the exception reason in Git."

    def git(*args, data=None):
        return subprocess.run(["git", *args], cwd=str(root), input=data, capture_output=True, timeout=10)

    entry = git("ls-files", "--stage", "-z", "--", path)
    if entry.returncode != 0:
        raise RuntimeError("git ls-files failed")
    mode, existing = "100644", b""
    if entry.stdout:
        mode, sha, stage = entry.stdout.split(b"\t", 1)[0].decode("ascii").split()
        shown = git("cat-file", "blob", sha)
        if stage != "0" or shown.returncode != 0:
            raise RuntimeError(f"could not read the staged {path}")
        existing = shown.stdout
    elif git("check-ignore", "-q", "--", path).returncode == 0:
        return f"WARNING: {path} is git-ignored; the exception reason stays local."
    if existing and not existing.endswith(b"\n"):
        existing += b"\n"
    blob = git("hash-object", "-w", "--stdin", data=existing + line.encode("utf-8", "replace"))
    if blob.returncode != 0:
        raise RuntimeError("git hash-object failed")
    sha = blob.stdout.decode("ascii").strip()
    if git("update-index", "--add", "--cacheinfo", f"{mode},{sha},{path}").returncode != 0:
        raise RuntimeError(f"could not stage {path}")
    return None


def _append_ledger_exception(root, reason, now):
    orch_dir = root / ".orchestration"
    ledger_path = root / LEDGER_REL
    if orch_dir.is_symlink() or ledger_path.is_symlink():
        raise RuntimeError("Refusing to write exception audit line through symlinked ledger path.")
    orch_dir.mkdir(parents=True, exist_ok=True)
    prefix = ""
    if ledger_path.exists():
        existing = ledger_path.read_text(encoding="utf-8", errors="replace")
        if existing and not existing.endswith("\n"):
            prefix = "\n"
    line = f"- {format_iso_utc(now)} · RECORDS_COMMIT_EXCEPTION: {reason}\n"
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
        staged_out = _run_git(root, ["diff", "--cached", "--name-only", "--no-renames", "-z", "--"])
        staged = [p for p in staged_out.split("\0") if p]
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        return 1, f"ERROR: records commit guard failed ({exc})."

    record_files = build_record_files(root)
    if not is_records_only(staged, record_files):
        return 0, None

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
            warning = _stage_ledger_line(root, _append_ledger_exception(root, reason, now))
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
