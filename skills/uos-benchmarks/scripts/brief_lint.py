"""Static pre-dispatch linter for worker briefs (agy / codex / claude).

Zero-dependency Python 3.9+ helper (`python3 -I -B`) enforcing:
1. Structural target circuit-breaker rules against `.orchestration/target-rejects.json`:
   - `PARKED`/`LOCKED` targets require an approval recorded with `reject_tracker.py approve`
     and `Operator approval: YYYY-MM-DD`.
   - Open 2nd-`impl` escalation requires `Escalation: <model> — <evidence>`.
2. 4-line return contract (`STATUS:`, `RESULT:`, `EVIDENCE:`, `NOT DONE:`).
3. Context-hygiene warnings (`> 8 KB` brief size, missing `Stop condition:` or numeric
   acceptance threshold when `Target:` is specified, and git-history `--task` check).
4. Antigravity (`--runner agy`) path safety: blocks `.claude/` paths, verifies absolute
   workspace paths exist (unless under writable `--files`), and flags `git check-ignore`
   paths unreadable by `agy`.
"""

import argparse
import json
import os
from pathlib import Path
import posixpath
import re
import subprocess
import sys

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import reject_tracker  # noqa: E402
from session_audit import strip_fenced_code_blocks  # noqa: E402


RUNNERS = ("agy", "codex", "claude")
RETURN_FIELDS = ("STATUS:", "RESULT:", "EVIDENCE:", "NOT DONE:")
SIZE_FIELDS = (
    (("Done when", "Bitti ölçütü"), "Done when: Old records open.", "Bitti ölçütü: Eski kayıtlar açılır."),
    (("Not included", "Kapsam dışı"), "Not included: New record formats.", "Kapsam dışı: Yeni kayıt biçimleri."),
    (("Check", "Kontrol"), "Check: Open an old record.", "Kontrol: Eski bir kayıt aç."),
)
MAX_BRIEF_BYTES = 8 * 1024

URL_RE = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s`\"'<>]+", re.IGNORECASE)
QUOTED_SPAN_RE = re.compile(r"`([^`\n]+)`|\"([^\"\n]+)\"|'([^'\n]+)'")
QUOTED_PATH_RE = re.compile(r"^[\w.~+@%/\\ :-]+$")
LINE_SUFFIX_RE = re.compile(r":\d+(?::\d+)?$")
SLASH_PATH_RE = re.compile(
    r"(?<![\w.~+@/%$-])(?:/[\w.~+@%/-]+|(?:[\w.~+@%-]+/)+[\w.~+@%-]*)"
)
WINDOWS_PATH_RE = re.compile(r"(?<![\w.~+@/\\%$-])(?:[A-Za-z]:)?[\w.~+@%/-]*\\[\w.~+@%/\\-]*")
BARE_FILE_RE = re.compile(r"(?<![\w.~+@/%$-])([\w.-]+\.[\w-]+)(?![\w/-]|\.\w)")
THRESHOLD_LABEL_RE = re.compile(
    r"^[\s>*_`#+-]*(?:Threshold|Acceptance|Eşik|Kabul)\b[^:\n]*:", re.IGNORECASE
)
NEXT_FIELD_RE = re.compile(r"^(?:#|[*_`]*[^\W\d][^:\n]{0,80}:(?:\s|[*_`]|$))")
ESCALATION_RE = re.compile(r"^\S.*?\s+(?:—|–|--)\s+\S")


def _configure_stdio():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def is_claude_path(raw_path):
    """Return True if raw_path references a `.claude` directory or file inside `.claude/`."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        return False
    norm = raw_path.strip().replace("\\", "/")
    candidates = [norm, posixpath.normpath(norm)]
    for cand in candidates:
        parts = [p for p in cand.split("/") if p]
        if ".claude" in parts:
            return True
    return False


def _clean_path_token(raw):
    cleaned = raw.strip().rstrip(".,;:)")
    cleaned = LINE_SUFFIX_RE.sub("", cleaned)
    return cleaned


def _is_new_path(ws, text):
    """True when quoted text with spaces is one path to create, not a sentence that names a file."""
    words = [match.start() for match in re.finditer(r"\s", text)]
    if any(re.search(r"\.[A-Za-z]\w{0,7}[.,;:]?$", text[:end]) or (ws / text[:end]).is_file() for end in words):
        return False
    return os.path.isabs(text) or (ws / text).parent.is_dir() and ("/" in text or "\\" in text)


def extract_brief_paths(text, workspace="."):
    """Extract candidate file/directory paths referenced in a brief or prompt."""
    ws = Path(workspace).resolve()
    found = []
    seen = set()

    def add(path_str):
        cleaned = _clean_path_token(path_str)
        if not cleaned or cleaned in ("/", ".", ".."):
            return
        if cleaned not in seen:
            seen.add(cleaned)
            found.append(cleaned)

    masked = URL_RE.sub(lambda m: " " * len(m.group(0)), text)

    def _replace_quoted(match):
        inner = (match.group(1) or match.group(2) or match.group(3) or "").strip()
        cand = LINE_SUFFIX_RE.sub("", inner)
        if not cand or not QUOTED_PATH_RE.match(cand):
            return match.group(0)
        looks_like_path = (
            os.path.isabs(cand)
            or "/" in cand
            or "\\" in cand
            or is_claude_path(cand)
            or (ws / cand).exists()
        )
        if not looks_like_path:
            return match.group(0)
        if re.search(r"\s", cand) and not (ws / cand).exists() and not _is_new_path(ws, cand):
            # Probably a sentence that names a file. Scan its words instead.
            words = (_clean_path_token(word) for word in cand.split() if "\\" in word)
            if "\\" in cand and not any((ws / word.replace("\\", "/")).is_file() for word in words):
                add(cand)
            return match.group(0)
        add(cand)
        return " " * len(match.group(0))

    masked = QUOTED_SPAN_RE.sub(_replace_quoted, masked)

    def _replace_windows(match):
        path = LINE_SUFFIX_RE.sub("", match.group(0)).replace("\\", "/")
        name = path.rsplit("/", 1)[-1].lower()
        # Regular expressions and escapes also contain backslashes, so only a recognizable path counts.
        if is_claude_path(path) or (name.startswith("brief") and name.endswith(".md")) or (ws / path.rstrip(".")).exists():
            add(path)
            return " " * len(match.group(0))
        return match.group(0)

    masked = WINDOWS_PATH_RE.sub(_replace_windows, masked)

    for match in SLASH_PATH_RE.finditer(masked):
        raw = match.group(0)
        if raw != "/":
            add(raw)

    for match in BARE_FILE_RE.finditer(masked):
        raw = match.group(1)
        if raw.lower().startswith("brief") and raw.lower().endswith(".md"):
            add(raw)
        elif (ws / raw).exists():
            add(raw)

    return found


def git_ignored_paths(paths, workspace="."):
    """Return sorted workspace-relative paths from `paths` that exist and are git-ignored."""
    ws = Path(workspace).resolve()
    existing_rel = set()
    for raw in paths:
        try:
            p = Path(raw)
            abs_p = p.resolve() if p.is_absolute() else (ws / p).resolve()
            rel = abs_p.relative_to(ws)
        except (OSError, ValueError):
            continue
        rel_str = rel.as_posix()
        if rel_str and rel_str != "." and abs_p.exists():
            existing_rel.add(rel_str)

    if not existing_rel:
        return []

    payload = "\0".join(sorted(existing_rel)) + "\0"
    try:
        res = subprocess.run(
            ["git", "check-ignore", "-z", "--stdin"],
            cwd=str(ws),
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="surrogateescape",
            timeout=6,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if res.returncode != 0:
        return []
    return sorted(p for p in res.stdout.split("\0") if p)


def structural_errors(text, workspace="."):
    """Validate runner-agnostic structural target & circuit-breaker rules on brief text."""
    ws = Path(workspace).resolve()
    lines = strip_fenced_code_blocks(text).splitlines()
    errors = []

    targets = reject_tracker.extract_field_values(lines, ("Target", "Hedef"))
    if not targets:
        return errors

    if len(targets) != 1 or not targets[0]:
        errors.append("Brief must specify a single non-empty `Target:` line outside fenced code blocks.")
        return errors

    target = reject_tracker.plain_target(targets[0])
    if target.lower() in ("none", "yok"):
        return errors

    try:
        reg = reject_tracker.load_registry(ws)
    except ValueError as exc:
        errors.append(f"target-rejects.json error: {exc}")
        return errors

    target = reject_tracker.resolve_target(reg, target)
    try:
        reject_tracker.validate_target_name(target.rstrip(" .,;:"))
    except ValueError as exc:
        errors.append(f"`Target:` cannot be checked against target-rejects.json. {exc}")
        return errors
    entry = reg.get(target)
    if entry is None:
        return errors

    ev = reject_tracker.evaluate_entry(entry)
    if ev["locked"] or ev["park_required"]:
        approvals = reject_tracker.extract_field_values(lines, ("Operator approval", "Kullanıcı onayı"))
        if not any(reject_tracker.is_valid_date(reject_tracker.plain_target(val).rstrip(" .,;:")) for val in approvals):
            errors.append(
                f"Target {target!r} is {entry.get('status')} (circuit breaker): "
                "requires `Operator approval: YYYY-MM-DD`."
            )
        # The brief is written by the agent being checked, so its date is not an approval by itself.
        if reject_tracker.approval_missing(entry):
            errors.append(
                f"Target {target!r} is {entry.get('status')} (circuit breaker): "
                "requires operator approval recorded with `reject_tracker.py approve`."
            )
    elif ev["escalation_allowed"]:
        escalations = reject_tracker.extract_field_values(lines, ("Escalation", "Tırmanma"))
        if not any(ESCALATION_RE.match(val) for val in escalations):
            errors.append(
                f"Target {target!r} has an open 2nd-impl escalation: "
                "requires `Escalation: <model> — <evidence>`."
            )

    return errors


def _is_under(path, root):
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _has_numeric_threshold(lines):
    """Look for a number in a threshold field or in the list right below it."""
    for idx, line in enumerate(lines):
        label = THRESHOLD_LABEL_RE.match(line)
        if not label:
            continue
        block = [line[label.end():]]
        for following in lines[idx + 1:]:
            if not following.strip() or NEXT_FIELD_RE.match(following):
                break
            block.append(re.sub(r"^\s*\d+[.)]\s", "", following))
        if re.search(r"\d", "\n".join(block)):
            return True
    return False


def _has_size_field(lines, labels):
    for index, line in enumerate(lines):
        values = reject_tracker.extract_field_values((line,), labels)
        if not values:
            continue
        if values[0].strip("*_` \t"):
            return True
        following = next((item.strip() for item in lines[index + 1:] if item.strip()), "")
        following = re.sub(r"^(?:(?:[-+*>]|\d+[.)])[ \t]+)+", "", following)
        if re.search(r"\w", following) and not NEXT_FIELD_RE.match(following):
            return True
    return False


def lint_brief(text, *, runner, files=None, task=None, workspace=".", unit_size=None):
    """Run all brief lint checks and return {'ok': bool, 'errors': [...], 'warnings': [...]}."""
    if runner not in RUNNERS:
        raise ValueError(f"Unsupported runner {runner!r}; choose from {', '.join(RUNNERS)}.")

    ws = Path(workspace).resolve()
    errors = list(structural_errors(text, workspace=ws))
    warnings = []

    missing_return = [
        field for field in RETURN_FIELDS
        if not re.search(rf"^[ \t>*_`+-]*(?:\d+[.)][ \t]*)?[*_`]*{field[:-1]}[*_`]*[ \t]*:", text, re.MULTILINE)
    ]
    if missing_return:
        errors.append(f"Missing 4-line return contract field(s): {' '.join(missing_return)}")

    size_bytes = len(text.encode("utf-8"))
    if size_bytes > MAX_BRIEF_BYTES:
        warnings.append(
            f"Brief exceeds 8 KB ({size_bytes} B > {MAX_BRIEF_BYTES} B); "
            "pass shared rules/evidence by file path."
        )

    lines = strip_fenced_code_blocks(text).splitlines()
    if unit_size in ("m", "l", "xl"):
        fields = SIZE_FIELDS[:1] if unit_size == "m" else SIZE_FIELDS
        issues = warnings if unit_size == "m" else errors
        for labels, example, example_tr in fields:
            if not _has_size_field(lines, labels):
                issues.append(f"Add a line such as `{example}` or `{example_tr}`.")
    targets = reject_tracker.extract_field_values(lines, ("Target", "Hedef"))
    if len(targets) == 1 and targets[0] and reject_tracker.plain_target(targets[0]).lower() not in ("none", "yok"):
        stops = reject_tracker.extract_field_values(lines, ("Stop condition", "Stop", "Durma"))
        if not any(stops):
            warnings.append("Target is set but `Stop condition:` is missing.")
        if not _has_numeric_threshold(lines):
            warnings.append(
                "Target is set but a numeric acceptance threshold "
                "(e.g., `Threshold:` or `Acceptance:` with a number) is missing."
            )

    if runner == "agy":
        if isinstance(files, str):
            raw_files = [item.strip() for item in files.split(",") if item.strip()]
        elif files:
            raw_files = [str(item).strip() for item in files if str(item).strip()]
        else:
            raw_files = []
        writable_paths = [(ws / Path(f)).resolve() if not Path(f).is_absolute() else Path(f).resolve() for f in raw_files]

        brief_paths = extract_brief_paths(text, ws)
        for raw_p in brief_paths:
            if is_claude_path(raw_p):
                errors.append(f"Forbidden `.claude/` path for agy runner: {raw_p}")
                continue
            if os.path.isabs(raw_p):
                abs_p = Path(raw_p).resolve()
                if abs_p.exists():
                    continue
                if _is_under(abs_p, ws):
                    if not any(_is_under(abs_p, wp) for wp in writable_paths):
                        errors.append(f"Absolute workspace path does not exist for agy runner: {raw_p}")
                elif ws.name and ws.name in abs_p.parts:
                    errors.append(f"Path not found (possible workspace root typo): {raw_p}")

        for ignored in git_ignored_paths(brief_paths, ws):
            if not is_claude_path(ignored):
                errors.append(f"Git-ignored path is unreadable by agy runner: {ignored}")

    if task and str(task).strip():
        task_str = str(task).strip()
        try:
            res = subprocess.run(
                ["git", "log", "--oneline", "--no-color", "-1", "--fixed-strings", f"--grep={task_str}"],
                cwd=str(ws),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="surrogateescape",
                timeout=6,
                env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
            )
            if res.returncode == 0 and res.stdout.strip():
                first = res.stdout.strip().splitlines()[0]
                warnings.append(f"Task {task_str!r} may already be done in git history: {first}")
        except (OSError, subprocess.SubprocessError):
            pass

    return {"ok": len(errors) == 0, "errors": errors, "warnings": warnings}


def build_parser():
    parser = argparse.ArgumentParser(
        description="Static pre-dispatch linter for worker briefs (agy / codex / claude)."
    )
    parser.add_argument("brief", help="Path to the brief Markdown file.")
    parser.add_argument("--runner", choices=RUNNERS, required=True, help="Target worker runner (agy|codex|claude).")
    parser.add_argument("--files", default="", help="Comma-separated writable target paths allowed to not exist yet.")
    parser.add_argument("--task", default=None, help="Optional task ID to check against recent git log.")
    parser.add_argument("--unit-size", choices=("xs", "s", "m", "l", "xl"), help="Check fields required for this size.")
    parser.add_argument("--workspace", default=".", help="Repository workspace root (default: .).")
    parser.add_argument("--format", choices=("text", "json"), default="text", help="Output format.")
    return parser


def main(argv=None):
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    brief_path = Path(args.brief)
    if brief_path.is_symlink():
        msg = f"Refusing symlinked brief file: {brief_path}"
        if args.format == "json":
            print(json.dumps({"ok": False, "errors": [msg], "warnings": []}, indent=2, ensure_ascii=False))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 1
    try:
        text = brief_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        msg = f"Could not read brief file {brief_path}: {exc}"
        if args.format == "json":
            print(json.dumps({"ok": False, "errors": [msg], "warnings": []}, indent=2, ensure_ascii=False))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 1

    result = lint_brief(
        text,
        runner=args.runner,
        files=args.files,
        task=args.task,
        workspace=args.workspace,
        unit_size=args.unit_size,
    )
    if args.format == "json":
        payload = {"brief": str(brief_path), "runner": args.runner, **result}
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        for err in result["errors"]:
            print(f"ERROR: {err}", file=sys.stderr)
        for warn in result["warnings"]:
            print(f"WARN: {warn}", file=sys.stderr)
        print(
            f"Brief lint ({args.runner}): {len(result['errors'])} error(s), "
            f"{len(result['warnings'])} warning(s)."
        )
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
