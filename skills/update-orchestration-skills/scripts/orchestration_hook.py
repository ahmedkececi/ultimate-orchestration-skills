"""Cross-client lifecycle hook for Claude Code, Codex CLI, and Antigravity (agy).

Zero-dependency helper supporting three lifecycle events:
- PreToolUse: deterministically guards against worker `git push` commands and
  access to restricted secret/PII files (`.env`, `.env.*`, `secrets/`, `data/pii/`).
- SessionStart: injects a concise `.orchestration/` checkpoint, quota, locked-target,
  and budget summary when the workspace has orchestration state.
- UserPromptSubmit: reads the latest assistant token count from the session transcript
  tail and emits a 1-line handover reminder only when context crosses configured
  thresholds (default 250k warn / 330k handover).
"""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import sys

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import check_updates  # noqa: E402
from resolve_lanes import WORKSPACE_STATE  # noqa: E402


CLIENTS = ("claude", "codex", "antigravity")
EVENTS = ("pre-tool-use", "session-start", "user-prompt-submit")
CHECKPOINT_REL = Path(".orchestration") / "orchestration-checkpoint.md"
REJECTS_REL = Path(".orchestration") / "target-rejects.json"
CHECKPOINT_BUDGET_BYTES = 8 * 1024
TRANSCRIPT_TAIL_BYTES = 256 * 1024
DEFAULT_CTX_WARN_TOKENS = 250_000
DEFAULT_CTX_HANDOVER_TOKENS = 330_000
USAGE_TOKEN_KEYS = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
ALLOWED_ENV_SUFFIXES = (".example", ".sample", ".template", ".dist", ".schema")
SHELL_TOOLS = {"bash", "run_command", "shell", "exec_command", "terminal"}
FILE_TOOLS = {
    "read",
    "write",
    "edit",
    "multiedit",
    "read_file",
    "write_file",
    "edit_file",
    "view_file",
    "replace_file_content",
    "multi_replace_file_content",
}
SHELL_SEPARATORS = ("&&", "||", ";", "|", "\n")
MAX_CHECKPOINT_LINES = 18
MAX_SUMMARY_CHARS = 1200


def _read_stdin_json():
    """Read a JSON object from stdin; return {} on empty or non-object input."""
    try:
        raw = sys.stdin.read()
    except OSError:
        return {}
    if not raw or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, RecursionError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _extract_workspace(payload, override=None):
    if override:
        return Path(override)
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        return Path(cwd)
    workspaces = payload.get("workspacePaths")
    if isinstance(workspaces, list):
        for entry in workspaces:
            if isinstance(entry, str) and entry.strip():
                return Path(entry)
    return Path.cwd()


def _extract_tool_call(payload):
    """Normalize tool name and args across Claude Code, Codex CLI, and Antigravity payloads."""
    # Antigravity format: {"toolCall": {"name": "...", "args": {...}}}
    tc = payload.get("toolCall")
    if isinstance(tc, dict):
        name = tc.get("name") or ""
        args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
        return str(name), args

    # Claude Code & Codex CLI format: {"tool_name": "...", "tool_input": {...}}
    name = payload.get("tool_name") or payload.get("toolName") or ""
    args = payload.get("tool_input")
    if not isinstance(args, dict):
        args = payload.get("toolInput") if isinstance(payload.get("toolInput"), dict) else {}
    return str(name), args


def _split_shell_segments(command):
    """Split a shell command string into simple command token lists without executing anything."""
    # Tokenize with shlex in punctuation_chars mode so &&, ||, ;, | are separated cleanly
    # while quoted strings (like commit messages or grep patterns) remain single tokens.
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";|&")
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        # Unbalanced quotes: fall back to conservative whitespace split.
        tokens = command.split()

    segments = []
    current = []
    for tok in tokens:
        if tok in (";", "|", "||", "&&", "&"):
            if current:
                segments.append(current)
                current = []
        else:
            current.append(tok)
    if current:
        segments.append(current)
    return segments


def _command_runs_git_push(command):
    """Return True if any shell segment invokes `git ... push` (ignoring quoted args/messages)."""
    if not isinstance(command, str) or "git" not in command or "push" not in command:
        return False

    git_flags_with_arg = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
    for seg in _split_shell_segments(command):
        idx = 0
        # Skip leading KEY=VALUE env assignments or wrappers like env / sudo / command
        while idx < len(seg):
            tok = seg[idx]
            if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tok):
                idx += 1
                continue
            if os.path.basename(tok) in ("env", "command", "sudo", "nohup", "time"):
                idx += 1
                while idx < len(seg) and seg[idx].startswith("-"):
                    idx += 1
                continue
            break
        if idx >= len(seg):
            continue
        prog = os.path.basename(seg[idx])
        if prog != "git":
            continue
        j = idx + 1
        while j < len(seg):
            arg = seg[j]
            if arg == "--":
                break
            if arg in git_flags_with_arg:
                j += 2
                continue
            if arg.startswith("-"):
                j += 1
                continue
            # First non-option token after `git` is the git subcommand.
            if arg == "push":
                return True
            break
    return False


def _is_restricted_path(raw_path):
    """Return a short matched rule if raw_path targets a secret/PII location, else None."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    cleaned = raw_path.strip().strip("\"'")
    # Normalize slashes and strip leading ./ or drive prefixes
    norm = cleaned.replace("\\", "/")
    parts = [p for p in norm.split("/") if p and p != "."]
    if not parts:
        return None

    lower_parts = [p.lower() for p in parts]
    basename = lower_parts[-1]

    # .env and .env.* (allowing safe templates like .env.example / .env.sample / .env.template)
    if basename == ".env" or basename.startswith(".env."):
        if not any(basename.endswith(suffix) for suffix in ALLOWED_ENV_SUFFIXES):
            return ".env*"

    # secrets/ directory anywhere in path
    if "secrets" in lower_parts[:-1] or basename == "secrets":
        return "secrets/"

    # data/pii/ directory anywhere in path
    for i in range(len(lower_parts) - 1):
        if lower_parts[i] == "data" and lower_parts[i + 1] == "pii":
            return "data/pii/"

    return None


def _command_touches_restricted_path(command):
    """Return matched restricted rule if a shell command directly references a restricted path token."""
    if not isinstance(command, str) or not command.strip():
        return None
    for seg in _split_shell_segments(command):
        if not seg:
            continue
        # Skip pure git commit / echo / printf messages? Only inspect path-like tokens,
        # never the message argument of `git commit -m`.
        prog = os.path.basename(seg[0])
        skip_next = False
        for i, tok in enumerate(seg[1:], start=1):
            if skip_next:
                skip_next = False
                continue
            if prog == "git" and tok in ("-m", "--message"):
                skip_next = True
                continue
            # Strip simple redirections like <.env or >.env
            candidate = tok.lstrip("<>")
            if "=" in candidate and not candidate.startswith(("/", "./", "../")):
                _, candidate = candidate.split("=", 1)
            hit = _is_restricted_path(candidate)
            if hit:
                return hit
    return None


def evaluate_pre_tool_use(payload):
    """Inspect a PreToolUse payload and return (action, reason) where action is allow|deny|ask."""
    tool_name, args = _extract_tool_call(payload)
    tool_lower = tool_name.lower()

    if tool_lower in SHELL_TOOLS:
        cmd = args.get("command") or args.get("CommandLine") or args.get("cmd") or ""
        if isinstance(cmd, str):
            if _command_runs_git_push(cmd) and os.environ.get("ORCHESTRATION_ALLOW_PUSH") != "1":
                return (
                    "ask",
                    "Blocked by orchestration safety hook: `git push` requires explicit operator "
                    "approval and is forbidden for automated worker turns. Run it manually or set "
                    "ORCHESTRATION_ALLOW_PUSH=1 for an approved push.",
                )
            restricted_hit = _command_touches_restricted_path(cmd)
            if restricted_hit:
                return (
                    "deny",
                    f"Blocked by orchestration safety hook: shell command references restricted "
                    f"secret/PII path ({restricted_hit}). Keep secrets out of agent briefs and tool calls.",
                )

    if tool_lower in FILE_TOOLS or any(k in args for k in ("file_path", "path", "Path", "TargetFile")):
        for key in ("file_path", "path", "Path", "TargetFile", "AbsolutePath"):
            val = args.get(key)
            hit = _is_restricted_path(val)
            if hit:
                return (
                    "deny",
                    f"Blocked by orchestration safety hook: access to restricted secret/PII path "
                    f"({hit}) is denied. Use safe template files (e.g., .env.example) instead.",
                )

    return ("allow", None)


def build_session_summary(workspace):
    """Build a lean startup summary from `.orchestration/` checkpoint & provider state, or None."""
    orch_dir = Path(workspace) / ".orchestration"
    if not orch_dir.is_dir():
        return None

    parts = []
    state_path = Path(workspace) / WORKSPACE_STATE
    if state_path.is_file() and not state_path.is_symlink():
        try:
            raw = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, RecursionError):
            raw = None
        if isinstance(raw, dict):
            pools = []
            for key, val in raw.items():
                if key.startswith("_") or not isinstance(val, dict):
                    continue
                status = val.get("status", "unknown")
                fh = val.get("five_hour_pct")
                wk = val.get("weekly_pct")
                obs = val.get("observed_at") or "unverified"
                fh_txt = f"{fh:g}%" if isinstance(fh, (int, float)) and not isinstance(fh, bool) else "?"
                wk_txt = f"{wk:g}%" if isinstance(wk, (int, float)) and not isinstance(wk, bool) else "?"
                pools.append(f"{key}({status}, 5h:{fh_txt}, wk:{wk_txt}, obs:{obs})")
            if pools:
                parts.append("Quota snapshot (.orchestration/provider-state.json): " + "; ".join(pools))

    rejects_path = Path(workspace) / REJECTS_REL
    if rejects_path.is_file() and not rejects_path.is_symlink():
        try:
            rej_raw = json.loads(rejects_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, RecursionError):
            rej_raw = None
        if isinstance(rej_raw, dict):
            locked = sorted(
                f"{name}({entry.get('status')})"
                for name, entry in rej_raw.items()
                if isinstance(entry, dict) and entry.get("status") in ("PARKED", "LOCKED")
            )
            if locked:
                parts.append("Locked/parked targets (require operator approval): " + ", ".join(locked))

    cp_path = Path(workspace) / CHECKPOINT_REL
    cp_raw = b""
    cp_text = ""
    cp_lines = []
    if cp_path.is_file() and not cp_path.is_symlink():
        try:
            cp_raw = cp_path.read_bytes()
            cp_text = cp_raw.decode("utf-8", errors="replace")
            cp_lines = [ln.rstrip() for ln in cp_text.splitlines() if ln.strip()][:MAX_CHECKPOINT_LINES]
        except OSError:
            cp_raw = b""
            cp_text = ""
            cp_lines = []

    autonomous_active = "AUTONOMOUS ACTIVE" in cp_text
    try:
        upd = check_updates.check_for_updates(workspace, autonomous=autonomous_active)
        if upd.get("notice"):
            parts.append(upd["notice"])
    except Exception:
        pass

    if len(cp_raw) > CHECKPOINT_BUDGET_BYTES:
        parts.append(
            f"Budget warning: orchestration-checkpoint.md is {len(cp_raw)}B (> {CHECKPOINT_BUDGET_BYTES}B); "
            "run session_audit.py --strict and archive closed sessions."
        )
    if cp_lines:
        parts.append("Active checkpoint (.orchestration/orchestration-checkpoint.md):\n" + "\n".join(cp_lines))

    if not parts:
        return None

    header = "[Orchestration SessionStart] Re-read .orchestration/project-profile.md and refresh live quota before delegating."
    text = header + "\n" + "\n".join(parts)
    if len(text) > MAX_SUMMARY_CHARS:
        text = text[: MAX_SUMMARY_CHARS - 3].rstrip() + "..."
    return text


def emit_pre_tool_use(client, action, reason):
    if client == "antigravity":
        if action == "allow":
            print("{}")
        elif action == "ask":
            print(json.dumps({"decision": "force_ask", "reason": reason}, ensure_ascii=True))
        else:
            print(json.dumps({"decision": "deny", "reason": reason}, ensure_ascii=True))
        return 0

    # Claude Code & Codex CLI: exit 0 allows, exit 2 blocks with stderr reason.
    if action == "allow":
        return 0
    print(reason, file=sys.stderr)
    return 2


def _env_positive_int(name, default_value):
    raw = os.environ.get(name)
    if not raw:
        return default_value
    try:
        val = int(raw.strip())
    except ValueError:
        return default_value
    return val if val > 0 else default_value


def read_transcript_context_tokens(transcript_path):
    """Read the latest assistant total input context tokens from a JSONL transcript tail."""
    if not isinstance(transcript_path, str) or not transcript_path.strip():
        return None
    path = Path(transcript_path)
    if not path.is_file() or path.is_symlink():
        return None
    try:
        size = path.stat().st_size
        offset = max(0, size - TRANSCRIPT_TAIL_BYTES - 1)
        with path.open("rb") as handle:
            handle.seek(offset)
            chunk = handle.read()
    except OSError:
        return None

    lines = chunk.decode("utf-8", errors="replace").splitlines()
    if size > TRANSCRIPT_TAIL_BYTES and lines:
        lines = lines[1:]

    for line in reversed(lines):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except (json.JSONDecodeError, RecursionError):
            continue
        if not isinstance(row, dict) or row.get("type") != "assistant":
            continue
        msg = row.get("message")
        usage = msg.get("usage") if isinstance(msg, dict) else None
        if not isinstance(usage, dict):
            return None
        counts = []
        for key in USAGE_TOKEN_KEYS:
            val = usage.get(key)
            if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                return None
            counts.append(val)
        return sum(counts)
    return None


def build_context_warning(payload):
    """Return a 1-line context threshold warning when transcript tokens cross limits, else None."""
    transcript_path = payload.get("transcript_path") or payload.get("transcriptPath")
    tokens = read_transcript_context_tokens(transcript_path)
    if tokens is None:
        return None

    warn_at = _env_positive_int("ORCHESTRATION_CTX_WARN_TOKENS", DEFAULT_CTX_WARN_TOKENS)
    handover_at = _env_positive_int("ORCHESTRATION_CTX_HANDOVER_TOKENS", DEFAULT_CTX_HANDOVER_TOKENS)
    if handover_at < warn_at:
        handover_at = warn_at

    size_k = round(tokens / 1000)
    if tokens >= handover_at:
        return (
            f"[Orchestration Context] ~{size_k}k tokens (>= {handover_at // 1000}k handover threshold): "
            "write .orchestration/orchestration-checkpoint.md, run session_audit.py --strict, and start a fresh session."
        )
    if tokens >= warn_at:
        return (
            f"[Orchestration Context] ~{size_k}k tokens (>= {warn_at // 1000}k breakpoint threshold): "
            "plan a clean checkpoint + fresh session at the next unit boundary."
        )
    return None


def emit_session_start(client, summary):
    if client == "antigravity":
        if not summary:
            print("{}")
        else:
            print(
                json.dumps(
                    {"injectSteps": [{"systemMessage": {"systemMessage": summary}}]},
                    ensure_ascii=True,
                )
            )
        return 0

    if summary:
        print(summary)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        description="Cross-client orchestration lifecycle hook (Claude Code, Codex CLI, Antigravity)."
    )
    parser.add_argument("--client", choices=CLIENTS, required=True, help="Host client protocol.")
    parser.add_argument("--event", choices=EVENTS, required=True, help="Lifecycle hook event.")
    parser.add_argument("--workspace", default=None, help="Optional workspace path override.")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    payload = _read_stdin_json()
    if args.event == "pre-tool-use":
        action, reason = evaluate_pre_tool_use(payload)
        return emit_pre_tool_use(args.client, action, reason)
    if args.event == "user-prompt-submit":
        warning = build_context_warning(payload)
        return emit_session_start(args.client, warning)
    workspace = _extract_workspace(payload, args.workspace)
    summary = build_session_summary(workspace)
    return emit_session_start(args.client, summary)


if __name__ == "__main__":
    sys.exit(main())
