"""Optional Claude Code PostToolUse hook for long Bash output."""

# Bash response fields and exclusions from avenoxai/avenoxbeyin extras/uzun-cikti/kisalt.py
# (MIT License, Copyright (c) 2026 Avenox).
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import time


LIMIT, HEAD, TAIL = 12000, 4000, 2000
MAX_BYTES = 50_000_000
OUTPUT = re.compile(r"output-[0-9a-f]{32}\.txt")
COUNTS = {"shortened": 0, "characters_before": 0, "characters_after": 0, "opened": 0}
ISSUE = re.compile(r"error|fail|warn|fatal|exception|traceback|panic|denied|hata|başarısız|uyarı", re.I)
PRIVATE_KEY = re.compile(
    r"-----BEGIN [\w ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [\w ]*PRIVATE KEY(?: BLOCK)?-----|\Z)",
    re.I | re.S,
)
SECRET = re.compile(
    r"(?i:\bauthorization[ \t]*:[^\r\n]*|\bbearer[ \t]+\S+)"
    r"|(?i:(?<![\w.-])(?=[\w.-]*(?:secret|token|password|passwd|key))[\w.-]+[ \t]*=[^\r\n]*)"
    r"|://[^\s/:@]*:[^\s/]+@"
    r"|\b(?:sk-|sk_live_|sk_test_|gh[pousr]_|github_pat_|glpat-|xox[baprs]-|AKIA|ASIA|AIza|hf_|npm_|ya29\.)[\w.-]+"
)


def mask(text):
    # Mask whole blocks first, keeping the line numbers in the saved copy.
    text = PRIVATE_KEY.sub(lambda m: "[REDACTED]" + "\n" * m[0].count("\n"), text)
    return SECRET.sub("[REDACTED]", text)


def excerpt(text, path):
    head = text[:HEAD]
    end = max(len(head), len(text) - TAIL)
    middle = text[len(head):end]
    omitted = len(middle)
    lines = []
    budget = 4000
    for number, line in enumerate(middle.splitlines(keepends=True), head.count("\n") + 1):
        match = ISSUE.search(line)
        if match:
            width = min(500, budget)
            start = max(0, min(match.start() - 60, len(line) - width))
            piece = line[start:start + width]
            lines.append(f"{number}: " + piece.rstrip("\r\n") + "\n")
            omitted -= len(piece)
            budget -= len(piece)
            if len(lines) == 40 or budget < 100:
                break
    return (f"{head}\n[{omitted} characters omitted. Full masked output: {path}]\n"
            + "".join(lines) + text[end:])


@contextmanager
def storage(path, create):
    import fcntl

    # Pin each directory before opening the next component, including HOME.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    try:
        for index, part in enumerate(path.parts[1:], 1):
            if create and index == len(path.parts) - 1:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if create:
                    raise
                yield None
                return
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise OSError("Unsafe output directory")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield fd
    finally:
        os.close(fd)


def prune(fd, reserve=0, clean=False):
    files = []
    for name in os.listdir(fd):
        if OUTPUT.fullmatch(name):
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISREG(info.st_mode):
                files.append((info.st_mtime, info.st_size, name))
    total = reserve + sum(size for _, size, _ in files)
    cutoff = time.time() - 7 * 86400
    kept = set()
    for modified, size, name in sorted(files):
        if not clean and modified > cutoff and total <= MAX_BYTES:
            kept.add(name)
        else:
            os.unlink(name, dir_fd=fd)
            total -= size
    return kept


def counts(fd):
    try:
        source = os.open("counts.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return COUNTS.copy()
    with open(source, encoding="utf-8") as stream:
        info = os.fstat(source)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
            raise ValueError("Invalid counts file")
        data = json.load(stream)
    if data.keys() != COUNTS.keys() or any(type(v) is not int or v < 0 for v in data.values()):
        raise ValueError("Invalid counts")
    return data


def write_file(fd, name, data):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    target = os.open(name, flags, 0o600, dir_fd=fd)
    try:
        with open(target, "wb") as stream:
            stream.write(data)
    except Exception:
        os.unlink(name, dir_fd=fd)
        raise


def save_counts(fd, data):
    name = secrets.token_hex(16) + ".tmp"
    write_file(fd, name, json.dumps(data).encode())
    try:
        os.replace(name, "counts.json", src_dir_fd=fd, dst_dir_fd=fd)
    except Exception:
        os.unlink(name, dir_fd=fd)
        raise


def hook(event, path):
    if event.get("tool_name") != "Bash" or event.get("hook_event_name", "PostToolUse") != "PostToolUse":
        return
    command = event["tool_input"]["command"]
    response = event["tool_response"]
    text = response["stdout"]
    if (not isinstance(command, str) or not isinstance(text, str)
            or not isinstance(response.get("stderr", ""), str)
            or response.get("interrupted") or response.get("isImage")):
        return
    for project in (event.get("cwd"), os.environ.get("CLAUDE_PROJECT_DIR"), os.getcwd()):
        if project and path.is_relative_to(os.path.abspath(project)):
            return

    names = set(OUTPUT.findall(command))
    shorten = (len(text) > LIMIT and not response.get("persistedOutputPath")
               and "UOS_FULL_OUTPUT=1" not in command and path.name not in command and not names)
    if shorten:
        masked = mask(text)
        data = masked.encode("utf-8")
        if len(data) > MAX_BYTES:
            return
        name = "output-" + secrets.token_hex(16) + ".txt"
        short = excerpt(masked, path / name)
        update = dict(response, stdout=short)
        if "stderr" in update:
            update["stderr"] = mask(update["stderr"])
        result = json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": update}},
                            allow_nan=False)

    with storage(path, shorten) as fd:
        if fd is None:
            return
        opened = names & prune(fd, len(data) if shorten else 0)
        if opened:
            totals = counts(fd)
            totals["opened"] += len(opened)
            save_counts(fd, totals)
        if shorten:
            totals = counts(fd)
            totals["shortened"] += 1
            totals["characters_before"] += len(text)
            totals["characters_after"] += len(short)
            write_file(fd, name, data)
            try:
                save_counts(fd, totals)
            except Exception:
                os.unlink(name, dir_fd=fd)
                raise
            return result


def _configure_stdio():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", choices=("report", "clean"))
    action = parser.parse_args(argv).action
    try:
        _configure_stdio()
        path = Path.home() / ".uos-long-output"
        if not path.is_absolute() or ".." in path.parts:
            raise ValueError("Invalid home directory")
        if action:
            with storage(path, False) as fd:
                if fd is not None:
                    prune(fd, clean=action == "clean")
                if action == "report":
                    print(json.dumps(counts(fd) if fd is not None else COUNTS))
        else:
            result = hook(json.loads(sys.stdin.buffer.read().decode("utf-8-sig")), path)
            if result:
                print(result)
    except Exception:
        # No hook response leaves the original Bash result intact.
        if action:
            print("Cannot access private output storage.", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
