#!/usr/bin/env python3
"""Offline project transcript extractor for the uos-memory skill.

Clean English/universal port of avenoxai/avenoxbeyin `extras/ruya/ozet.py`
(MIT License, Copyright (c) 2026 Avenox). Zero external dependencies; stdlib
only (Python 3.9+); safe under `python3 -I -B`.

Reads timestamped user messages and assistant context from one project. Skips tool output, hook chatter,
system reminders, meta/skill messages (`isMeta`), compact summaries
(`isCompactSummary`), sidechains (`isSidechain`), and subagent subdirectories.
Makes zero network calls and invokes zero models.

Security & hygiene invariants:
- Strict project-name validation: no path separators, parent refs, globs, or
  symlinks/Windows reparse points.
- Regular-file-only `.jsonl` reading: symlinks and Windows reparse points are
  skipped and counted.
- Strips `<system-reminder>` and IDE/command XML tags, drops hook prefixes,
  and redacts common secret patterns and 6+ digit numeric sequences.
- Per-project cursor files (`<out-dir>/state/<short>-<sha256[:12]>.json`)
  protected by cross-platform OS file locking (`fcntl.flock` on POSIX,
  `msvcrt.locking` on Windows) and atomic temp-file replacement.
- Cursors advance ONLY via `--close`; `--clean` aborts without advancing the
  cursor while preserving the review note.
- Temporary run directory is created `0o700` with a `.memory-audit-run` marker
  recording `(st_dev, st_ino)` identity, verified before deleting only known
  run files.

Usage:
  python3 -I -B extract_transcripts.py --list [--projects-dir <dir>]
  python3 -I -B extract_transcripts.py --project=<name> --out-dir <dir>
      [--workspace <dir>] [--client claude|codex|antigravity|all]
      [--since YYYY-MM-DD|ISO] [--projects-dir <dir>]
      [--user-limit 600] [--assistant-limit 200]
  python3 -I -B extract_transcripts.py --close <summary_path>
  python3 -I -B extract_transcripts.py --clean <summary_path>
"""

import argparse
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
from heapq import merge
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import time
import tempfile


# Redact common API keys/tokens and long digit sequences (6+ digits).
SECRET_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{16,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|AIza[0-9A-Za-z_-]{30,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|xox[abpr]-[A-Za-z0-9-]{10,}"
    r"|\d{6,})"
)
# Tags that a client writes at the start of a record. A user's own HTML is part of the message.
CLIENT_TAG_RE = re.compile(
    r"</?(?:system-reminder|command-(?:name|message|args|contents)|local-command-\w+|bash-(?:input|stdout|stderr)"
    r"|task-notification|teammate-message|cross-session-message|agent-message|persisted-output|new-diagnostics"
    r"|user-memory-input|side-sessions-event|ci-monitor-event|fork-boilerplate|[a-z-]+-hook|ide_\w+|tool_\w+"
    r"|function_\w+)[\s>]")
SYSTEM_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
TAG_RE = re.compile(r"<(ide_[a-z_]+|command-[a-z-]+|local-command-[a-z-]+)>.*?</\1>", re.S)
# What a client writes about a hook, unlike a user's own sentence that mentions one.
HOOK_NOTICE_RE = re.compile(
    r"(?:stop|subagentstop|pretooluse|posttooluse|userpromptsubmit|sessionstart|notification)(?::\S+)*\s+hook"
    r"(?:\s*$|\s*[:(\[]|\s+(?:feedback|blocked|success|additional context|(?:blocking )?error:))",
    re.IGNORECASE,
)
CLIENT_NOTICES = ("[request interrupted by user", "another claude session sent a message:")
CLIENT_FLAGS = ("isMeta", "isCompactSummary", "isSidechain")
AGENT_ORIGINS = ("agent", "task", "task-notification", "peer", "coordinator")
CLIENTS = ("claude", "codex", "antigravity")

SUMMARY_FILE = "memory-audit-summary.md"
MARKER_FILE = ".memory-audit-run"
RUN_FILES = (SUMMARY_FILE, MARKER_FILE)  # MARKER_FILE is always deleted last.
RUN_DIR_PREFIX = "memory-audit-"
STATE_DIR = "state"
DEFAULT_LOOKBACK = timedelta(days=7)
MAX_SEEN_IDS = 2000  # Bounded message-identity memory kept in the cursor.


class AuditError(SystemExit):
    """User-facing error that terminates the CLI with exit status 1."""

    def __init__(self, message: str):
        super().__init__(message)


def default_projects_root() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(base) / "projects" if base else Path.home() / ".claude" / "projects"


def extract_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            block["text"]
            for block in content
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
        )
    return ""


def sanitize_text(text: str) -> str:
    # Lone surrogates from truncated emoji escapes cannot be written as UTF-8.
    text = text.encode("utf-8", errors="replace").decode("utf-8")
    cleaned = SYSTEM_REMINDER_RE.sub("", text)
    cleaned = TAG_RE.sub("", cleaned)
    return SECRET_RE.sub("[REDACTED]", cleaned).strip()


def _is_regular_file(path: Path) -> bool:
    """Return True iff path is a regular file (never following symlinks/reparse points)."""
    try:
        st = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and not getattr(st, "st_reparse_tag", 0)


def _is_real_dir(path: Path) -> bool:
    """Return True iff path is an existing real directory (not a symlink/reparse point)."""
    try:
        st = path.lstat()
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and not getattr(st, "st_reparse_tag", 0)


def _is_symlink_or_reparse(path: Path) -> bool:
    try:
        st = path.lstat()
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_reparse_tag", 0))


def _open_regular_binary(path: Path):
    """Open a verified regular file in binary mode without following symlinks on POSIX."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        raise AuditError(f"Could not open transcript file {path}: {exc}")
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise AuditError(f"Transcript entry is not a regular file: {path}")
    except BaseException:
        os.close(fd)
        raise
    return os.fdopen(fd, "rb")


def _open_regular_text(path: Path):
    """Open a verified regular file without following symlinks on POSIX."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        raise AuditError(f"Could not open transcript file {path}: {exc}")
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise AuditError(f"Transcript entry is not a regular file: {path}")
    except BaseException:
        os.close(fd)
        raise
    return os.fdopen(fd, "r", encoding="utf-8", errors="replace")


def validate_project_name(project: str):
    if (
        not project
        or project in (".", "..")
        or "/" in project
        or "\\" in project
        or project != Path(project).name
        or any(ch in project for ch in "*?[]")
    ):
        raise AuditError(
            f"Invalid project name: {project!r}. Pass the exact folder name from --list."
        )


def resolve_project_dir(project, root, missing_ok=False):
    project_dir = root / project
    try:
        st = project_dir.lstat()
    except OSError as exc:
        if missing_ok and isinstance(exc, FileNotFoundError):
            return None
        raise AuditError(
            f"Project directory not found: {project_dir}. Use --list to inspect available projects."
        )
    if stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0):
        raise AuditError(f"Refusing to read symlinked/reparse project directory: {project_dir}")
    if not stat.S_ISDIR(st.st_mode):
        raise AuditError(
            f"Project path is not a directory: {project_dir}. Use --list to inspect available projects."
        )
    return project_dir


def list_transcript_files(project_dir: Path):
    """Return (regular_jsonl_files, skipped_non_regular_count) from direct children only."""
    files = []
    skipped = 0
    for entry in sorted(project_dir.iterdir(), key=lambda p: p.name):
        if entry.suffix != ".jsonl":
            continue
        if _is_regular_file(entry):
            files.append(entry)
        else:
            skipped += 1
    return files, skipped


def list_projects(root=None):
    """List project directories with session counts and last-modified UTC timestamps."""
    projects_root = Path(root) if root else default_projects_root()
    rows = []
    if not _is_real_dir(projects_root):
        return rows
    for entry in sorted(projects_root.iterdir(), key=lambda p: p.name):
        if not _is_real_dir(entry):
            continue
        sessions, _ = list_transcript_files(entry)
        if not sessions:
            continue
        latest_mtime = max(f.lstat().st_mtime for f in sessions)
        rows.append(
            {
                "project": entry.name,
                "sessions": len(sessions),
                "last_modified": datetime.fromtimestamp(
                    latest_mtime, timezone.utc
                ).isoformat(timespec="minutes"),
            }
        )
    return rows


def load_benchmarks():
    path = Path(__file__).resolve().parent.parent.parent / "uos-benchmarks" / "scripts" / "spend.py"
    if path.is_file():
        spec = spec_from_file_location("spend", path)
        spend = module_from_spec(spec)
        try:
            spec.loader.exec_module(spend)
        except ImportError:
            pass
        else:
            return spend
    print("Benchmark helpers are unavailable. Reading Claude Code only.", file=sys.stderr)
    return None


def project_name(folder):
    return re.sub(r"[^A-Za-z0-9-]", "-", str(folder))


def in_workspace(cwd, workspace, project):
    if not isinstance(cwd, str) or not cwd:
        return False
    if os.name == "nt" and re.match(r"^/[A-Za-z]:/", cwd):
        cwd = cwd[1:]
    path = Path(cwd)
    try:
        if not path.is_absolute():
            return False
        return path.resolve().is_relative_to(workspace) if workspace else project_name(path) == project
    except (OSError, ValueError, RuntimeError):
        return False


def _is_regular_log(path, root):
    return _is_regular_file(path) and not _has_link(path, root)


def _has_link(path, root):
    return any(_is_symlink_or_reparse(entry) for entry in (path, *path.parents) if entry.is_relative_to(root))


def _antigravity_transcript(database):
    return database.parent.parent / "brain" / database.stem / ".system_generated/logs/transcript.jsonl"


def _antigravity_history(root):
    path = root / "history.jsonl"
    history = set()
    if _is_regular_log(path, root):
        try:
            with _open_regular_binary(path) as stream:
                for raw in stream:
                    ident = (_json_record(raw) or {}).get("conversationId")
                    if isinstance(ident, str):
                        history.add(ident)
        except (AuditError, OSError):
            pass
    return history


def _antigravity_logs(spend, home, workspace, counters, databases):
    cli = home / ".gemini" / "antigravity-cli"
    history = _antigravity_history(cli)
    counters["legacy_antigravity"] = sum(
        _is_regular_log(path, root)
        for root in (home / ".gemini" / folder for folder in spend.GEMINI_FOLDERS)
        for path in (root / "conversations").glob("*.pb")
    )
    sessions = {}
    unknown = set()
    for database in databases:
        root = database.parent.parent
        path = _antigravity_transcript(database)
        if not _is_regular_log(database, root) or _has_link(path, root):
            counters["skipped_links"] += 1
            continue
        try:
            with spend.open_gemini(database) as base:
                blobs = [blob for (blob,) in base.execute("SELECT data FROM trajectory_metadata_blob")]
                if not any(in_workspace(cwd, workspace, None) for blob in blobs for cwd in spend.gemini_folders(blob)):
                    continue
                source = None
                if base.execute("SELECT 1 FROM sqlite_master WHERE name = 'trajectory_meta'").fetchone():
                    source = base.execute("SELECT source FROM trajectory_meta LIMIT 1").fetchone()
                desktop = source == (1,) or (source != (17,) and root != cli)
            if not desktop:
                mode = None
                for blob in blobs:
                    try:
                        mode = spend._fields(blob or b"").get((25,))
                    except (ValueError, IndexError):
                        continue
                    if mode in (1, 2):
                        break
                if mode == 2:
                    continue
                if mode != 1 and database.stem not in history:
                    unknown.add(database.stem)
                    continue
        except (OSError, sqlite3.Error):
            counters["unreadable_antigravity"] = counters.get("unreadable_antigravity", 0) + 1
            continue
        prior = sessions.get(database.stem)
        if prior is None or (_is_regular_file(path) and not _is_regular_file(_antigravity_transcript(prior))):
            sessions[database.stem] = database
    counters["unknown_antigravity_mode"] = len(unknown.difference(sessions))
    yield from (("antigravity", database, session) for session, database in sessions.items())


def codex_logs(spend, workspace, counters):
    home = Path.home()
    homes = {home / ".codex", Path(os.environ.get("CODEX_HOME") or home / ".codex")}
    try:
        homes.update(folder for pool, folder in spend.logins([workspace]) if pool == "codex")
    except (OSError, ValueError, spend.codex_pool.PoolError):
        pass
    for folder in sorted(homes):
        for path in spend.FILES["codex"](folder):
            if _is_regular_log(path, folder):
                yield "codex", path, path.name.removesuffix(".zst").removesuffix(".jsonl")
            else:
                counters["skipped_links"] += 1


def transcript_files(workspace, project, client, projects_root, counters, changed=None):
    files = []
    if client in ("all", "claude"):
        claude_dir = resolve_project_dir(project, projects_root, missing_ok=bool(workspace) or not projects_root.exists())
        if claude_dir is not None:
            paths, counters["skipped_links"] = list_transcript_files(claude_dir)
            files.extend(("claude", path, path.stem) for path in paths)
    spend = load_benchmarks() if client != "claude" and workspace is not None else None
    home = Path.home()
    databases = []
    if spend is not None:
        if client in ("all", "codex"):
            files.extend(codex_logs(spend, workspace, counters))
        if client in ("all", "antigravity"):
            databases = list(spend.FILES["gemini"](home))
    if changed is not None and not changed(
        [path for _, path, _ in files] +
        [path for db in databases for path in (db, _antigravity_transcript(db)) if _is_regular_log(path, db.parent.parent)]
    ):
        return None, spend
    if spend is not None and client in ("all", "antigravity"):
        files.extend(_antigravity_logs(spend, home, workspace, counters, databases))
    return files, spend


def parse_iso_utc(ts_text: str) -> datetime:
    """Parse an ISO-8601 date or timestamp into an aware UTC datetime (Python 3.9+)."""
    raw = ts_text.strip()
    if raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    # Before Python 3.11, fromisoformat accepts only 3 or 6 fractional digits and an offset with a colon.
    raw = re.sub(r"(:\d{2})[.,](\d+)", lambda m: f"{m.group(1)}.{m.group(2)[:6]:0<6}", raw, count=1)
    raw = re.sub(r"(:\d{2}(?:\.\d+)?[+-]\d{2})(\d{2})?$", lambda m: f"{m.group(1)}:{m.group(2) or '00'}", raw)
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def message_id(record: dict, file_name: str, msg_type: str, ts: str, cleaned: str) -> str:
    """Return a stable unique identity for a transcript message.

    Prefers the transcript's own `uuid` / `id` / `message.id`; otherwise a SHA-256
    fingerprint of (file, type, timestamp, sanitized text) so two distinct messages
    in the same second differ while re-reading the same message is idempotent.
    """
    message = record.get("message")
    for value in (
        record.get("uuid"),
        record.get("id"),
        message.get("id") if isinstance(message, dict) else None,
    ):
        if isinstance(value, str) and value:
            return "id:" + value.encode("utf-8", errors="backslashreplace").decode("utf-8")
    # Queued rows must not renumber ordinary fingerprints in existing cursors.
    if record.get("type") == "attachment":
        msg_type = "queued_command"
    digest = hashlib.sha256(
        "\x1f".join((file_name, msg_type, ts, cleaned)).encode("utf-8", errors="replace")
    ).hexdigest()
    return "fp:" + digest[:32]


ANCHOR_BYTES = 256


def _file_state(st) -> dict:
    return {"size": st.st_size, "mtime": st.st_mtime, "ino": st.st_ino or None, "scanned_at": time.time()}


def _anchor(stream, offset: int):
    """Return the legacy hash of up to ANCHOR_BYTES immediately before `offset`."""
    start = max(0, offset - ANCHOR_BYTES)
    stream.seek(start)
    data = stream.read(offset - start)
    if len(data) != offset - start:
        return None
    return hashlib.sha256(data).hexdigest()[:32]


def _verified_prefix(stream, prior: dict):
    """Hash the saved prefix in chunks and return its digest state if it still matches."""
    offset = prior["offset"]
    expected = prior.get("prefix_sha256")
    legacy_anchor = prior.get("anchor")
    if not isinstance(expected, str) and isinstance(legacy_anchor, str):
        if _anchor(stream, offset) != legacy_anchor:
            return None

    stream.seek(0)
    digest = hashlib.sha256()
    remaining = offset
    while remaining:
        data = stream.read(min(remaining, 64 * 1024))
        if not data:
            return None
        digest.update(data)
        remaining -= len(data)
    if isinstance(expected, str) and digest.hexdigest() != expected:
        return None
    return digest


# Row flags and copy window from avenoxai/avenoxbeyin extras/ruya/ozet.py (MIT, Copyright (c) 2026 Avenox).
def _not_typed(record):
    # Mobile input sets both flags together.
    flags = record.get("textNotTyped"), record.get("mayNotBeTyped")
    return record.get("hostSaysNotTyped") or (any(flags) and not all(flag is True for flag in flags))


def _json_record(raw):
    try:
        record = json.loads(raw.decode("utf-8-sig", errors="replace"))
    except (ValueError, RecursionError):
        return None
    return record if isinstance(record, dict) else None


def _conversation_row(raw: bytes, client="claude"):
    """Parse a transcript line into (record, type, timestamp text, datetime), or None when it is no message."""
    record = _json_record(raw)
    if record is None or any(record.get(flag) for flag in CLIENT_FLAGS):
        return None
    if client == "codex":
        # Response items also carry injected prompts and duplicate the user events.
        body = record.get("payload")
        if record.get("type") != "event_msg" or not isinstance(body, dict):
            return None
        role = {"user_message": "user", "agent_message": "assistant"}.get(str(body.get("type")))
        record = {**body, "type": role, "timestamp": record.get("timestamp"),
                  "message": {"content": body.get("message")}}
    elif client == "antigravity":
        kind = record.get("type"), record.get("source")
        role = ("user" if kind == ("USER_INPUT", "USER_EXPLICIT") else
                "assistant" if kind == ("PLANNER_RESPONSE", "MODEL") else None)
        record.update(type=role, message={"content": record.get("content")})
    ts = record.get("timestamp")
    msg_type = record.get("type")
    if not isinstance(ts, str) or msg_type not in ("user", "assistant", "attachment"):
        return None
    if any(record.get(flag) for flag in CLIENT_FLAGS):
        return None
    if msg_type == "attachment":
        attachment = record.get("attachment")
        if not isinstance(attachment, dict) or attachment.get("type") != "queued_command":
            return None
        if any(attachment.get(flag) for flag in CLIENT_FLAGS):
            return None
        record["message"] = {"content": attachment.get("prompt")}
        msg_type = "user"
    try:
        return record, msg_type, ts, parse_iso_utc(ts)
    except ValueError:
        return None


def _session_identity(stream, session, client, workspace, project):
    matched = client != "codex"
    for raw in stream:
        if client == "codex" and b'"session_meta"' not in raw and b'"turn_context"' not in raw:
            continue
        if client == "claude" and not any(key in raw for key in (
            b'"cwd"', b'"entrypoint"', b'"isNonInteractive"', b'"isHeadless"'
        )):
            continue
        row = _json_record(raw)
        if row is None:
            continue
        if client == "codex":
            kind = row.get("type")
            if kind not in ("session_meta", "turn_context") or not isinstance(row.get("payload"), dict):
                continue
            row = row["payload"]
            source = row.get("source")
            if source == "exec" or isinstance(source, dict) or row.get("originator") == "codex_exec":
                return None
            ident = row.get("id")
            if kind == "session_meta" and isinstance(ident, str) and re.fullmatch(r"[A-Za-z0-9._-]+", ident):
                session = ident
        elif client == "claude" and row.get("entrypoint") in ("sdk-cli", "sdk", "headless"):
            return None
        elif client == "antigravity" and (row.get("mode") == "headless" or (
            row.get("rootConversationId") and row["rootConversationId"] != row.get("conversationId")
        )):
            return None
        if row.get("isNonInteractive") or row.get("isHeadless"):
            return None
        if client != "antigravity" and row.get("cwd"):
            if not in_workspace(row["cwd"], workspace, project):
                return None
            matched = True
    return session if matched else None


def _excluded_origin(record):
    if record["type"] == "assistant":
        return "client" if record.get("isSynthetic") else None
    sources = (record, record["attachment"]) if record["type"] == "attachment" else (record,)
    for source in sources:
        if source.get("isSynthetic") or _not_typed(source):
            return "client"
        if source is record and "origin" not in source:
            continue  # Ordinary user rows predate origin metadata.
        origin = source.get("origin")
        kind = origin.get("kind") if isinstance(origin, dict) else None
        if kind in AGENT_ORIGINS:
            return "agent"
        if kind != "human":
            return "unknown"
    return None


def _queued_copy(previous, row):
    first, second = previous[0], row[0]
    return (
        first["type"] != second["type"]
        and first.get("sessionId") == second.get("sessionId")
        and abs(previous[3] - row[3]) <= timedelta(seconds=5)
        and extract_text(first["message"]["content"]) == extract_text(second["message"]["content"])
    )


def _message_text(record: dict) -> str:
    """Return the sanitized text of a message, or an empty string for hook and command output."""
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    cleaned = sanitize_text(extract_text(content))
    if record.get("type") != "assistant" and cleaned.lower().startswith(CLIENT_NOTICES):
        return ""
    return "" if CLIENT_TAG_RE.match(cleaned) or HOOK_NOTICE_RE.match(cleaned) else cleaned


def _row_ids(ident, row, client, session, cleaned, occurrences):
    identities = [ident]
    if client == "antigravity":
        # The database has seconds and no transcript UUIDs.
        stamp = row[3].isoformat(timespec="seconds")
        identities.append(message_id({}, session + ":second", row[1], stamp, cleaned))
    for index, ident in enumerate(identities):
        if ident.startswith("fp:"):
            occurrence = occurrences.get(ident, 0) + 1
            occurrences[ident] = occurrence
            if occurrence > 1:
                identities[index] = f"{ident}:{occurrence}"
    return identities


def _fingerprint_counts(stream, client, session, end: int) -> dict:
    """Count the messages without their own ID before `end`, so later ones keep a stable number."""
    counts = {}
    offset = 0
    position = stream.tell()
    stream.seek(0)
    for raw in stream:
        offset += len(raw)
        if offset > end:
            break
        row = _conversation_row(raw, client)
        cleaned = _message_text(row[0]) if row else ""
        if cleaned:
            ident = message_id(row[0], session, row[1], row[2], cleaned)
            _row_ids(ident, row, client, session, cleaned, counts)
    stream.seek(position)
    return counts


@contextmanager
def _open_transcript(path, spend):
    if path.suffix == ".zst":
        # The external decompressor is a pipe. Keep its seekable copy in memory only.
        try:
            with spend.open_log(path) as stream:
                data = stream.read()
        except (OSError, spend.NeedsZstd):
            yield None
            return
        with BytesIO(data) as unpacked:
            yield unpacked
    else:
        with _open_regular_binary(path) as stream:
            yield stream


def _antigravity_database_log(database, spend, stream):
    kinds = {14: ("USER_INPUT", "USER_EXPLICIT", (19, 2)), 15: ("PLANNER_RESPONSE", "MODEL", (20, 1))}
    with spend.open_gemini(database) as base:
        for kind, metadata, payload in base.execute(
            "SELECT step_type, metadata, step_payload FROM steps WHERE step_type IN (14, 15) ORDER BY idx"
        ):
            row_type, source, field = kinds[kind]
            try:
                stamp = spend._fields(metadata or b"").get((1, 1))
                content = spend._fields(payload or b"", text_paths=(field,)).get(field)
                if type(stamp) is not int or not isinstance(content, str):
                    continue
                ts = (datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=stamp)).isoformat()
            except (ValueError, IndexError, OverflowError):
                continue
            row = {"type": row_type, "source": source, "timestamp": ts, "content": content}
            stream.write(json.dumps(row).encode("ascii") + b"\n")
    stream.seek(0)


@contextmanager
def _open_message_log(path, client, spend, counters):
    if client != "antigravity":
        with _open_transcript(path, spend) as stream:
            yield path, stream
        return

    transcript = _antigravity_transcript(path)
    if _is_regular_log(transcript, path.parent.parent):
        with ExitStack() as stack:
            try:
                stream = stack.enter_context(_open_transcript(transcript, spend))
                readable = any(_json_record(raw) is not None for raw in stream)
                stream.seek(0)
            except (AuditError, OSError):
                readable = False
            if readable:
                yield transcript, stream
                return
    with BytesIO() as stream:
        try:
            _antigravity_database_log(path, spend, stream)
        except (OSError, sqlite3.Error):
            counters["unreadable_antigravity"] = counters.get("unreadable_antigravity", 0) + 1
            yield path, None
        else:
            yield path, stream


def iter_messages(since, project, workspace, files, counters, state, pending, spend, bounded=False):
    """Yield (client, session, [(ts, role, clean_text), ...]) for new messages.

    Without `state` (or with a legacy cursor lacking `files`), a message is new when
    its timestamp is strictly after `since` (original behaviour). With incremental
    `state` ({"files": {...}, "seen_ids": [...]}) from a cursor:
      - tracked files resume from their saved byte offset (reset to 0 if the file
        shrank, was replaced, or its saved prefix changed), regardless of timestamp;
      - untracked (late-arriving) files are scanned from byte 0;
      - any message whose identity is already in `seen_ids` or was yielded this run is skipped.
    `pending` (dict) receives "files" (per-file end offsets) and "ids" (identities of
    yielded messages and their copies) to be committed by `close_run()`.
    """
    incremental = isinstance(state, dict) and isinstance(state.get("files"), dict)
    tracked = state.get("files", {}) if incremental else {}
    seen = set(state.get("seen_ids") or ()) if isinstance(state, dict) else set()
    if pending is not None:
        pending.setdefault("files", {})
        pending.setdefault("ids", [])

    for client, file_path, session in sorted(set(files), key=lambda item: (item[1].lstat().st_mtime, item)):
        if not _is_regular_file(file_path):
            if counters is not None:
                counters["skipped_links"] = counters.get("skipped_links", 0) + 1
            continue

        chunks = []
        ids = []
        positions = []
        occurrences = None
        has_user = False
        previous = None
        start = 0
        saved_offset = 0
        prefix = None
        with _open_message_log(file_path, client, spend, counters) as (path, stream):
            if stream is None:
                continue
            try:
                st = path.lstat()
            except OSError:
                continue
            name = path.name if client == "claude" else f"{client}:{hashlib.sha256(os.fsencode(path)).hexdigest()}"
            prior = tracked.get(name) if isinstance(tracked.get(name), dict) else None
            session = _session_identity(stream, session, client, workspace, project)
            if session is None:
                continue
            size = stream.tell()
            fingerprint = file_path.name if client == "claude" else session
            namespace = "" if client == "claude" else f"{client}:{session}:"
            if prior is not None:
                prior_offset = prior.get("offset")
                if (
                    isinstance(prior_offset, int)
                    and 0 <= prior_offset <= size
                    and prior.get("ino") in (None, st.st_ino or None)
                ):
                    prefix = _verified_prefix(stream, prior)
                    if prefix is not None:
                        if prior_offset == size:
                            if pending is not None and not isinstance(prior.get("prefix_sha256"), str):
                                pending["files"][name] = {**prior, "prefix_sha256": prefix.hexdigest()}
                            continue
                        saved_offset = prior_offset
                        # Older cursors may have counted peer messages as user history.
                        if "last_user_offset" in prior:
                            has_user = bool(prior.get("has_user"))
                            start = prior_offset
                            last = prior["last_user_offset"]
                            if isinstance(last, int) and 0 <= last < start:
                                stream.seek(last)
                                row = _conversation_row(stream.readline(start - last), client)
                                if row and row[1] == "user" and not _excluded_origin(row[0]) and _message_text(row[0]):
                                    previous = (row, last, None)

            if start == 0:
                prefix = hashlib.sha256()
            offset = start
            stream.seek(start)
            while offset < size:
                raw = stream.readline(size - offset)
                if not raw:
                    break
                if not raw.endswith(b"\n"):
                    # Possibly a partially flushed final line: only consume it if complete JSON.
                    try:
                        json.loads(raw.decode("utf-8-sig", errors="replace"))
                    except (ValueError, RecursionError):
                        break
                if bounded:
                    before = prefix.copy()
                    had_user = has_user
                line_start = offset
                offset += len(raw)
                prefix.update(raw)
                adjacent, previous = previous, None
                row = _conversation_row(raw, client)
                if row is None:
                    continue
                record, msg_type, ts, msg_dt = row
                is_new = line_start >= saved_offset and (incremental or msg_dt > since)
                excluded = _excluded_origin(record)
                if excluded == "unknown" and is_new and counters is not None:
                    counters["skipped_unknown_origins"] = counters.get("skipped_unknown_origins", 0) + 1
                if client != "antigravity" and (
                    excluded or (not is_new and offset != saved_offset and (msg_type == "assistant" or has_user))
                ):
                    if not message_id(record, fingerprint, msg_type, ts, "").startswith("fp:"):
                        continue
                cleaned = _message_text(record)
                if not cleaned:
                    continue
                ident = message_id(record, fingerprint, msg_type, ts, cleaned)
                identities = [ident]
                if client == "antigravity" or ident.startswith("fp:"):
                    if occurrences is None:
                        occurrences = _fingerprint_counts(stream, client, fingerprint, start) if start else {}
                    identities = _row_ids(ident, row, client, fingerprint, cleaned, occurrences)
                # Old cursors numbered peer rows too. Reserve their positions without emitting them.
                if excluded:
                    continue
                identities = [namespace + key for key in identities]
                ident = identities[0]
                known = any(key in seen for key in identities)
                # Pair adjacent copies once. Keep both identities in case a rewrite drops one.
                copy = False
                if msg_type == "user":
                    has_user = True
                    if adjacent and _queued_copy(adjacent[0], row):
                        copy = True
                    elif is_new or known:
                        previous = (row, line_start, ident if is_new and not known else None)
                if not is_new:
                    continue
                if known:
                    if copy and adjacent[2] and adjacent[2] != ident:
                        chunks.pop()  # The second copy was already reviewed under its own ID.
                        if bounded:
                            positions.pop()
                    continue
                seen.update(identities)
                ids.extend(identities)
                if not copy:
                    chunks.append((ts, "USER" if msg_type == "user" else "ASSISTANT", cleaned))
                    if bounded:
                        positions.append((len(ids) - len(identities), {
                            "offset": line_start, "prefix_sha256": before.hexdigest(), "has_user": had_user,
                            "last_user_offset": adjacent[1] if adjacent else None,
                        }))
            anchor = _anchor(stream, offset)

        if pending is not None and (has_user or not chunks):
            # Files with only assistant text keep their old position so that text is not
            # lost once a user message arrives.
            pending["files"][name] = {
                **_file_state(st),
                "offset": offset,
                "has_user": has_user,
                "last_user_offset": previous[1] if previous else None,
                "anchor": anchor,
                "prefix_sha256": prefix.hexdigest(),
            }
        if has_user:
            if pending is not None:
                if bounded:
                    pending.setdefault("by_file", {})[name] = ids
                else:
                    pending["ids"].extend(ids)
            if chunks:
                yield (client, session, chunks, name, positions) if bounded else (client, session, chunks)
        elif ids:
            seen.difference_update(ids)  # Assistant-only files never yielded these messages.


# --- Per-project cursor state ---


def short_name(project: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "-", project).strip("-")[-60:] or "project"


def validate_out_dir(out_dir) -> Path:
    """Validate the output directory without following a symlink at the target path."""
    path = Path(out_dir).absolute()
    if _is_symlink_or_reparse(path) or (path.exists() and not _is_real_dir(path)):
        raise AuditError(f"Output directory is a symlink or not a directory: {path}")
    return path


def cursor_path(out_dir, project: str) -> Path:
    """Return per-project cursor file path (`state/<short>-<sha256[:12]>.json`)."""
    digest = hashlib.sha256(project.encode("utf-8")).hexdigest()[:12]
    return Path(out_dir) / STATE_DIR / f"{short_name(project)[-40:]}-{digest}.json"


def read_cursor(out_dir, project: str):
    """Read and validate the project cursor, or return None if absent."""
    path = cursor_path(out_dir, project)
    if not (path.exists() or _is_symlink_or_reparse(path)):
        return None
    if not _is_regular_file(path):
        raise AuditError(f"Cursor path is not a regular file; left untouched: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        data = None
    if (
        not isinstance(data, dict)
        or data.get("schema") != 1
        or data.get("project") != project
        or not isinstance(data.get("timestamp"), str)
    ):
        raise AuditError(
            f"Cursor file is corrupted or belongs to another project; inspect manually: {path}"
        )
    return data


def write_cursor(out_dir, project: str, data: dict) -> Path:
    """Atomically write the per-project cursor file via a unique temporary file."""
    state_dir = Path(out_dir) / STATE_DIR
    if _is_symlink_or_reparse(state_dir) or (state_dir.exists() and not _is_real_dir(state_dir)):
        raise AuditError(f"State directory is a symlink or not a directory: {state_dir}")
    state_dir.mkdir(parents=True, exist_ok=True)
    target = cursor_path(out_dir, project)
    if _is_symlink_or_reparse(target) or (target.exists() and not _is_regular_file(target)):
        raise AuditError(f"Cursor target is not a regular file; refused to overwrite: {target}")

    write_json(target, {"schema": 1, "project": project, **data})
    return target


def write_json(target, payload):
    fd, tmp_path = tempfile.mkstemp(prefix=".memory-audit-", suffix=".json", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, str(target))
    finally:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


@contextmanager
def cursor_lock(out_dir, project: str, blocking=True):
    """Hold an OS-level exclusive lock while comparing and updating a project cursor."""
    state_dir = validate_out_dir(out_dir) / STATE_DIR
    if _is_symlink_or_reparse(state_dir) or (state_dir.exists() and not _is_real_dir(state_dir)):
        raise AuditError(f"State directory is not a real directory: {state_dir}")
    state_dir.mkdir(parents=True, exist_ok=True)
    if not _is_real_dir(state_dir):
        raise AuditError(f"State directory is not a real directory: {state_dir}")
    lock_path = cursor_path(out_dir, project).with_suffix(".lock")
    if _is_symlink_or_reparse(lock_path) or (lock_path.exists() and not _is_regular_file(lock_path)):
        raise AuditError(f"Lock path is not a regular file: {lock_path}")

    with lock_path.open("a+b") as lock_file:
        if os.name == "nt":
            import msvcrt

            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
            try:
                yield
            finally:
                try:
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
        else:
            import fcntl

            fcntl.flock(lock_file, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            yield


DUE_LOCK = ".memory-due"


def due_path(out_dir):
    return Path(out_dir) / STATE_DIR / "due.json"


def read_due(out_dir):
    path = due_path(out_dir)
    if _has_link(path, Path(out_dir).parent) or not _is_regular_file(path):
        return {}
    try:
        with _open_regular_text(path) as handle:
            data = json.loads(handle.read(4096))
    except (AuditError, OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def resolve_since(out_dir, project: str, since_text):
    """Determine start timestamp from explicit --since, existing cursor, or 7-day default."""
    if since_text:
        try:
            return parse_iso_utc(since_text), "since"
        except ValueError:
            raise AuditError(
                f"Invalid --since value: {since_text!r}. Expected ISO-8601 date or datetime."
            )
    cursor = read_cursor(out_dir, project)
    if cursor:
        try:
            return parse_iso_utc(cursor["timestamp"]), "cursor"
        except ValueError:
            raise AuditError(
                f"Invalid timestamp in cursor file for {project!r}: {cursor['timestamp']!r}"
            )
    return datetime.now(timezone.utc) - DEFAULT_LOOKBACK, "default"


# --- Review notes ---


def note_placeholder(day: str, project: str) -> str:
    return (
        f"# Memory Audit {day} — {project}\n\n"
        "(The uos-memory agent will fill in this review note.)\n"
    )


def create_review_note(out_dir, project: str, today=None) -> Path:
    """Create a new review note exclusively; same-day reruns append -2, -3, ..."""
    target_dir = validate_out_dir(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    day = (today or datetime.now().astimezone().date()).isoformat()
    slug = short_name(project)
    for index in range(1, 100):
        name = f"{day}-{slug}.md" if index == 1 else f"{day}-{slug}-{index}.md"
        note_path = target_dir / name
        try:
            fd = os.open(str(note_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(note_placeholder(day, project))
        return note_path
    raise AuditError(f"Already reached 99 review notes for {day} in {target_dir}; none created.")


# --- Temporary run directory & safe cleanup ---


def dir_identity(path: Path):
    """Return [st_dev, st_ino] for directory verification, or None if unavailable."""
    try:
        st = Path(path).lstat()
    except OSError:
        return None
    return [st.st_dev, st.st_ino] if st.st_ino else None


def verify_run_dir(summary_path):
    """Verify summary path, marker file ownership, and (dev, ino) directory identity."""
    summary = Path(summary_path)
    run_dir = summary.parent
    marker_path = run_dir / MARKER_FILE
    if (
        summary.name != SUMMARY_FILE
        or not run_dir.name.startswith(RUN_DIR_PREFIX)
        or not _is_real_dir(run_dir)
        or not _is_regular_file(marker_path)
    ):
        raise AuditError(f"Path is not a valid uos-memory summary; left untouched: {summary}")
    if hasattr(os, "getuid"):
        uid = os.getuid()
        if marker_path.lstat().st_uid != uid or run_dir.lstat().st_uid != uid:
            raise AuditError(f"Run directory is owned by another user; left untouched: {run_dir}")
    try:
        marker = json.loads(marker_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        raise AuditError(f"Could not read run marker; left untouched: {marker_path}")
    actual_identity = dir_identity(run_dir)
    if (
        not isinstance(marker, dict)
        or actual_identity is None
        or marker.get("dir_identity") != actual_identity
    ):
        raise AuditError(f"Run marker identity mismatch; left untouched: {run_dir}")
    return run_dir, marker


def clean_run(summary_path, aborted: bool = False) -> dict:
    """Delete only known temporary run files; preserve review notes and unknown files."""
    run_dir, marker = verify_run_dir(summary_path)
    deleted = []
    errors = []
    for filename in RUN_FILES:
        file_path = run_dir / filename
        if not (file_path.exists() or _is_symlink_or_reparse(file_path)):
            continue
        if not _is_regular_file(file_path):
            errors.append(f"{filename}: not a regular file, refused to delete")
            continue
        try:
            file_path.unlink()
            deleted.append(filename)
        except OSError as exc:
            errors.append(f"{filename}: {exc.strerror or exc}")

    remaining = sorted(p.name for p in run_dir.iterdir()) if run_dir.exists() else []
    if not remaining and not errors:
        try:
            run_dir.rmdir()
        except OSError as exc:
            errors.append(f"{run_dir.name}: {exc.strerror or exc}")

    result = {
        "run_dir": str(run_dir),
        "deleted": deleted,
        "remaining": remaining,
        "errors": errors,
        "dir_removed": not run_dir.exists(),
    }
    if aborted and marker.get("review_note") and marker.get("out_dir"):
        result["review_note"] = {
            "path": str(Path(marker["out_dir"]) / marker["review_note"]),
            "status": "preserved",
        }
    if remaining or errors:
        result["warning"] = (
            "Unexpected files or deletion errors found in run directory; directory was left intact."
        )
    return result


def cursor_state(cursor):
    """Return sanitized incremental state from a cursor ({} for legacy schema-1 cursors)."""
    if not isinstance(cursor, dict):
        return {}
    files = cursor.get("files")
    seen = cursor.get("seen_ids")
    state = {}
    if isinstance(files, dict):
        state["files"] = {
            k: v
            for k, v in files.items()
            if isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("offset"), int)
        }
    state["seen_ids"] = [s for s in seen if isinstance(s, str)] if isinstance(seen, list) else []
    return state


def merge_cursor_files(previous: dict, pending: dict) -> dict:
    """Merge per-file positions; an older observation never overwrites a newer one."""
    merged = dict(previous)
    for name, entry in pending.items():
        if not isinstance(name, str) or not isinstance(entry, dict) or not isinstance(entry.get("offset"), int):
            continue
        old = merged.get(name)
        old_mtime = old.get("mtime") if isinstance(old, dict) else None
        new_mtime = entry.get("mtime")
        old_scan = old.get("scanned_at") if isinstance(old, dict) else None
        new_scan = entry.get("scanned_at")
        moved = isinstance(old, dict) and any(old.get(key) != entry.get(key) for key in ("offset", "mtime", "ino"))
        if moved and isinstance(old_scan, (int, float)) and isinstance(new_scan, (int, float)) and old_scan != new_scan:
            # Later scans win, also when the file was truncated or replaced in between. For the same
            # position, the richer entry wins below.
            if old_scan > new_scan:
                continue
        elif (
            isinstance(old_mtime, (int, float))
            and isinstance(new_mtime, (int, float))
            and old.get("ino") == entry.get("ino")
            and isinstance(old.get("offset"), int)
        ):
            old_position = (old_mtime, old["offset"], bool(old.get("prefix_sha256")), bool(old.get("anchor")))
            new_position = (new_mtime, entry["offset"], bool(entry.get("prefix_sha256")), bool(entry.get("anchor")))
            if old_position > new_position:
                continue  # An out-of-order close must preserve the newer or richer file position.
        elif isinstance(old, dict) and old.get("ino") != entry.get("ino"):
            # The file was replaced between two scans: keep the position of the later scan.
            old_scan, new_scan = (
                item.get("scanned_at", item.get("mtime")) for item in (old, entry)
            )
            if isinstance(old_scan, (int, float)) and isinstance(new_scan, (int, float)) and old_scan > new_scan:
                continue
        merged[name] = entry
    return merged


def close_run(summary_path) -> dict:
    """Commit per-file positions + seen message IDs and advance the cursor, then clean temp files."""
    _, marker = verify_run_dir(summary_path)
    candidate = marker.get("candidate")
    out_dir = marker.get("out_dir")
    project = marker.get("project")
    pending_files = marker.get("pending_files")
    pending_ids = marker.get("pending_ids")
    pending_files = pending_files if isinstance(pending_files, dict) else {}
    pending_ids = [s for s in pending_ids if isinstance(s, str)] if isinstance(pending_ids, list) else []
    has_candidate = isinstance(candidate, dict) and bool(candidate.get("timestamp"))
    cursor = None
    if out_dir and project and (has_candidate or pending_files):
        with cursor_lock(out_dir, project):
            previous = read_cursor(out_dir, project)
            cursor = previous
            state = cursor_state(previous)
            preserve_legacy_floor = False
            if previous and marker.get("has_explicit_since") and (
                not has_candidate
                or "files" in state
                or parse_iso_utc(marker["since"]) > parse_iso_utc(previous["timestamp"])
            ):
                # A timestamp override can pass over unread bytes. Keep the saved scan position.
                pending_files = {}
                preserve_legacy_floor = "files" not in state
            if has_candidate or (previous and pending_files):
                if has_candidate and not preserve_legacy_floor and (
                    not previous
                    or parse_iso_utc(candidate["timestamp"]) > parse_iso_utc(previous["timestamp"])
                ):
                    session, timestamp = candidate.get("session"), candidate["timestamp"]
                else:
                    session, timestamp = previous.get("session"), previous["timestamp"]
                seen = []
                seen_set = set()
                for ident in state.get("seen_ids", []) + pending_ids:
                    if ident not in seen_set:
                        seen_set.add(ident)
                        seen.append(ident)
                cursor = {
                    "session": session,
                    "timestamp": timestamp,
                    "note": marker.get("review_note") if has_candidate else previous.get("note"),
                    "closed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "seen_ids": seen[-MAX_SEEN_IDS:],
                }
                if not preserve_legacy_floor:
                    cursor["files"] = merge_cursor_files(state.get("files", {}), pending_files)
                write_cursor(out_dir, project, cursor)
                output = Path(out_dir)
                if (
                    output.name == "memory-audit" and output.parent.name == ".orchestration"
                    and project == project_name(output.parent.parent.resolve())
                    and ("remaining_chars" in marker or due_path(output).is_file())
                    and not _has_link(due_path(output), output.parent)
                ):
                    with cursor_lock(out_dir, DUE_LOCK):
                        due = read_due(out_dir)
                        remaining = marker.get("remaining_chars") if not marker.get("has_explicit_since") else None
                        due.update(chars=remaining or 0, closed=parse_iso_utc(cursor["closed_at"]).timestamp(),
                                   expires=None, later=None, dirty=remaining is None)
                        write_json(due_path(out_dir), due)
    if isinstance(cursor, dict):
        # Keep CLI output compact: report counts instead of the full incremental state.
        summary = {k: v for k, v in cursor.items() if k not in ("files", "seen_ids")}
        summary["tracked_files"] = len(cursor.get("files") or {})
        summary["seen_ids"] = len(cursor.get("seen_ids") or [])
        cursor = summary
    return {"cursor": cursor, **clean_run(summary_path, aborted=False)}


def summary_lines(client, chunks, args):
    for ts, role, content in chunks:
        limit = args.user_limit if role == "USER" else args.assistant_limit
        if role == "ASSISTANT" and not limit:
            yield None
        else:
            suffix = " [...]" if role == "USER" and len(content) > limit else ""
            yield f"[{ts[:16]}] [{client}] {role}: {content[:limit]}{suffix}"


def bounded_sections(messages, args, pending):
    def ordered(client, session, chunks, name, positions):
        order = datetime.min.replace(tzinfo=timezone.utc)
        for chunk, line, position in zip(chunks, summary_lines(client, chunks, args), positions):
            if line is not None:
                # Keep each file's byte order even when timestamps go backwards.
                order = max(order, parse_iso_utc(chunk[0]))
                yield order, (client, session), chunk, line, name, position

    sessions = {}
    candidate = None
    used = remaining = remaining_chars = 0
    cut = set()
    sources = [ordered(*entry) for entry in messages]
    for _, key, (ts, _, text), line, name, (id_count, position) in merge(*sources, key=lambda entry: entry[0]):
        client, session = key
        section = f"\n## Session {session[:8]} [{client}]\n"
        cost = len(line) + (1 if key in sessions else len(section) + bool(sessions))
        if remaining or used + cost > args.max_chars:
            if not used:
                raise AuditError("--max-chars is too small for the first message excerpt.")
            remaining += 1
            remaining_chars += len(text)
            if name not in cut:
                cut.add(name)
                pending["files"][name].update(position, anchor=None)
                del pending["by_file"][name][id_count:]
        else:
            used += cost
            sessions.setdefault(key, []).append(line)
            if candidate is None or parse_iso_utc(ts) > parse_iso_utc(candidate["timestamp"]):
                candidate = {"session": session, "timestamp": ts}
    pending["ids"] = [ident for ids in pending.pop("by_file", {}).values() for ident in ids]
    return sessions, candidate, remaining, remaining_chars


def extract_project(args) -> dict:
    """Extract sanitized transcript summary, write marker, and open review note if needed."""
    if args.user_limit < 0 or args.assistant_limit < 0:
        raise AuditError("--user-limit and --assistant-limit must be >= 0")
    limit = getattr(args, "max_chars", None)
    if limit is not None and limit <= 0:
        raise AuditError("--max-chars must be positive")

    workspace = Path(args.workspace or Path.cwd()).resolve()
    name = project_name(workspace)
    project = args.project if args.project is not None else name
    validate_project_name(project)
    if not args.workspace and project != name:
        workspace = None  # A legacy folder name can refer to a project outside the current folder.

    out_dir = validate_out_dir(args.out_dir)
    since, source = resolve_since(out_dir, project, args.since)
    state = cursor_state(read_cursor(out_dir, project)) if source == "cursor" else None

    projects_root = Path(args.projects_dir) if args.projects_dir else default_projects_root()
    counters = {"skipped_links": 0}
    files, spend = transcript_files(workspace, project, args.client, projects_root, counters)

    pending = {}
    sessions = {}
    candidate = None

    messages = iter_messages(since, project, workspace, files, counters, state, pending, spend, bounded=bool(limit))
    if limit:
        sessions, candidate, remaining, remaining_chars = bounded_sections(messages, args, pending)
    else:
        for client, session, chunks in messages:
            lines = sessions.setdefault((client, session), [])
            for (ts, _, _), line in zip(chunks, summary_lines(client, chunks, args)):
                if candidate is None or parse_iso_utc(ts) > parse_iso_utc(candidate["timestamp"]):
                    candidate = {"session": session, "timestamp": ts}
                if line is not None:
                    lines.append(line)
    sections = [f"\n## Session {session[:8]} [{client}]\n" + "\n".join(lines)
                for (client, session), lines in sessions.items()]
    session_count = len(sections)

    note_path = create_review_note(out_dir, project) if session_count else None
    run_dir = Path(tempfile.mkdtemp(prefix=RUN_DIR_PREFIX))
    if os.name != "nt":
        os.chmod(str(run_dir), 0o700)

    summary_path = run_dir / SUMMARY_FILE
    marker = {
        "project": project,
        "projects_root": str(projects_root.resolve()),
        "since": since.isoformat(),
        "has_explicit_since": source == "since",
        "out_dir": str(out_dir),
        "dir_identity": dir_identity(run_dir),
        "review_note": note_path.name if note_path else None,
        "candidate": candidate,
        "pending_files": pending.get("files", {}),
        "pending_ids": pending.get("ids", []),
        "skipped_links": counters.get("skipped_links", 0),
    }
    if limit:
        marker["remaining_chars"] = remaining_chars

    marker_fd = os.open(str(run_dir / MARKER_FILE), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(marker_fd, "w", encoding="utf-8") as handle:
        json.dump(marker, handle, ensure_ascii=False)

    header = (
        f"# Transcript summary, project {project}, "
        f"since {since.isoformat(timespec='minutes')} ({source}), {session_count} sessions\n"
        f"Temporary file. Remove after review: "
        f"python3 -I -B extract_transcripts.py --close {summary_path}\n"
    )
    unknown = counters.get("skipped_unknown_origins", 0)
    if unknown:
        header += f"Skipped {unknown} {'row' if unknown == 1 else 'rows'} with unknown origin.\n"
    unknown_mode = counters.get("unknown_antigravity_mode", 0)
    legacy = counters.get("legacy_antigravity", 0)
    unreadable = counters.get("unreadable_antigravity", 0)
    if unknown_mode:
        header += f"Skipped {unknown_mode} Antigravity CLI session{'s' if unknown_mode != 1 else ''} with unknown mode.\n"
    if legacy:
        header += f"Skipped {legacy} legacy Antigravity {'file with unknown project' if legacy == 1 else 'files with unknown projects'}.\n"
    if unreadable:
        header += f"Skipped {unreadable} unreadable Antigravity database{'s' if unreadable != 1 else ''}.\n"
    summary_fd = os.open(str(summary_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(summary_fd, "w", encoding="utf-8") as handle:
        handle.write(header + "\n".join(sections))

    return {
        "project": project,
        "since": since.isoformat(timespec="minutes"),
        "source": source,
        "sessions": session_count,
        "chars": sum(len(s) for s in sections),
        **({"remaining_messages": remaining} if limit else {}),
        "skipped_links": counters.get("skipped_links", 0),
        "skipped_unknown_origins": unknown,
        "unknown_antigravity_mode": unknown_mode,
        "legacy_antigravity": legacy,
        "unreadable_antigravity": unreadable,
        "summary_path": str(summary_path),
        "review_note": str(note_path) if note_path else None,
        "close_cmd": f"python3 -I -B extract_transcripts.py --close {summary_path}",
        "clean_cmd": f"python3 -I -B extract_transcripts.py --clean {summary_path}",
    }


def configure_stdio() -> None:
    """Preserve terminal encoding on TTYs; force UTF-8 when redirected (Windows safety)."""
    for stream in (sys.stdout, sys.stderr):
        if stream is None or not hasattr(stream, "reconfigure"):
            continue
        if stream.isatty():
            stream.reconfigure(errors="backslashreplace")
        else:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Offline transcript extractor for one project."
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--list",
        action="store_true",
        help="List Claude Code project folders without reading transcript contents.",
    )
    action.add_argument(
        "--project",
        help="Exact project directory name to extract; pass as --project=<name>.",
    )
    action.add_argument(
        "--close",
        metavar="SUMMARY_PATH",
        help="Advance the project cursor and delete temporary run files.",
    )
    action.add_argument(
        "--clean",
        metavar="SUMMARY_PATH",
        help="Delete temporary run files without advancing the cursor (preserves review note).",
    )
    parser.add_argument(
        "--out-dir",
        help="Output directory for review notes and cursors (required for extraction).",
    )
    parser.add_argument("--client", choices=(*CLIENTS, "all"), default="all", help="Clients to read (default: all).")
    parser.add_argument("--workspace", help="Project working folder. With no --project, use its Claude folder name.")
    parser.add_argument(
        "--since",
        help="ISO-8601 date or timestamp; defaults to the project cursor or the last 7 days.",
    )
    parser.add_argument(
        "--projects-dir",
        help="Override projects root (default: $CLAUDE_CONFIG_DIR/projects or ~/.claude/projects).",
    )
    parser.add_argument(
        "--max-chars", type=int, help="Keep the oldest portion within this summary body size.",
    )
    parser.add_argument(
        "--user-limit",
        type=int,
        default=600,
        help="Maximum characters kept per user message (default: 600).",
    )
    parser.add_argument(
        "--assistant-limit",
        type=int,
        default=200,
        help="Maximum characters kept per assistant message; 0 omits assistant text (default: 200).",
    )
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.list:
        result = list_projects(args.projects_dir)
    elif args.close:
        result = close_run(args.close)
    elif args.clean:
        result = clean_run(args.clean, aborted=True)
    else:
        if args.project is None and not args.workspace:
            parser.error("Choose --project, --workspace, --list, --close or --clean.")
        if not args.out_dir:
            parser.error("--out-dir is required for extraction")
        result = extract_project(args)

    print(json.dumps(result, ensure_ascii=False, indent=2))
    if isinstance(result, dict) and result.get("warning"):
        raise SystemExit(1)
    return 0


if __name__ == "__main__":
    configure_stdio()
    main()
