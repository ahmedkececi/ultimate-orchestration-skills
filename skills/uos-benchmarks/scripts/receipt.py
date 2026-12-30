"""Run checks and record the files and test changes they cover."""

import argparse
import ast
import errno
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math
from operator import itemgetter
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shlex
import shutil
import stat
import subprocess
import sys
import threading
import time
import unicodedata
import warnings

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import connect_ai
import runners
from catalogs import _configure_stdio, safe_output
from resolve_lanes import _write_json_atomic
from secret_patterns import SECRET, SECRET_OPTION, redact
from state_lock import state_lock


EXIT = {"proven": 0, "valid": 0, "failed": 1, "needs-review": 3, "stale": 4}
CHECK_TIMEOUT = dict(type=float, default=300, help="Seconds per check (default 300)")
ERROR_LINE = re.compile(r"error|fail|exception|traceback|assert|expected|fatal|panic", re.I)


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


class CheckError(ValueError):
    pass


def windows_program(ws, name):
    """CreateProcess looks for npm.exe. Use PATHEXT to find npm.cmd, and the project for ./gradlew or gradlew.bat."""
    path = ws / name
    if "/" in name or path.suffix.lower() in (".bat", ".cmd"):
        for file in (path, path.with_name(path.name + ".bat"), path.with_name(path.name + ".cmd")):
            if file.suffix.lower() in (".bat", ".cmd", ".exe") and file.is_file():
                return str(file)
    return shutil.which(name) or name


def split_check(check):
    argv = shlex.split(check) if isinstance(check, str) else check
    if not argv:
        raise ValueError("Use a non-empty check.")
    shell = len(argv) >= 3 and Path(argv[0]).name in ("sh", "bash", "dash", "zsh", "ksh") and argv[1] == "-c"
    for i, word in enumerate(argv):
        if shell and i == 2:
            continue
        if word in ("&&", "||", "|", "&", ">", ">>", "<") or word.endswith(";"):
            raise CheckError("Repeat --check for each command, or use sh -c '...'.")
    return argv


def error_lines(text, limit):
    errors = "\n".join(line[:300] for line in text.splitlines() if ERROR_LINE.search(line))
    return errors.encode("utf-8")[-limit:]


def collect_output(stream, output):
    """Drain the pipe without keeping an unbounded log, even for a single long line."""
    for chunk in iter(lambda: stream.read(65536), b""):
        output.extend(chunk)
        if len(output) > 131072:
            earlier = output[:-65536].decode("utf-8", "replace")
            output[:-65536] = error_lines(redact(earlier), 8192) + b"\n...\n"


def check_hint(row, *, tr=False):
    names = row.get("hidden", [])
    if not names or not isinstance(names, list) or not all(map(connect_ai.setting_name, names)):
        return ""
    command = connect_ai.allow_command("checks", names[0])
    if tr:
        return f"Şu ayarlar kontrolden gizlendi: {', '.join(names)}. {names[0]} gerekiyorsa şu komutu çalıştırın: {command}"
    return f"These settings were hidden from the check: {', '.join(names)}. Allow {names[0]} with {command}"


def run_check(ws, argv, timeout, env=None):
    if env is None:
        env = connect_ai.check_env(ws)
    # Apply explicit assignments after filtering. Keep the original argv for the receipt.
    offset = int(argv[0] == "env")
    inline = {}
    for arg in argv[offset:]:
        name, equal, value = arg.partition("=")
        if not equal or not connect_ai.ENV_NAME.fullmatch(name):
            break
        inline[name.upper() if os.name == "nt" else name] = value
        offset += 1
    command = argv
    if inline and offset < len(argv):
        env = {**env, **inline}
        command = argv[offset:]
    start = time.monotonic()
    timed_out = False
    try:
        if os.name == "nt":
            program = windows_program(ws, command[0])
            if program.lower().endswith((".cmd", ".bat")):
                # Windows runs batch files through cmd.exe even with shell=False.
                command = [program, *command[1:]]
                if re.search(r'["&|<>^%!]', program) or any(re.search(r'["&|<>^%!()\r\n]', arg) for arg in command[1:]):
                    raise OSError("Shell characters in batch command. Run the underlying program directly.")
        with subprocess.Popen(command, cwd=ws, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, start_new_session=os.name != "nt", bufsize=0) as proc:
            job = runners._WindowsJob(proc) if os.name == "nt" else None
            output = bytearray()
            reader = threading.Thread(target=collect_output, args=(proc.stdout, output), daemon=True)
            reader.start()
            try:
                code = proc.wait(timeout=timeout)
                reader.join(max(0, timeout - (time.monotonic() - start)))
                if reader.is_alive():
                    raise subprocess.TimeoutExpired(command, timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                runners._signal_group(proc, job, hard=True)
                reader.join(1)
                code = 124
            finally:
                if job:
                    job.close()
    except OSError as exc:
        output = str(exc).encode("utf-8", "replace")
        code = 126 if exc.errno in (errno.EACCES, errno.EPERM, errno.ENOEXEC) else 127
    recorded = ["[REDACTED]" if i and re.fullmatch(SECRET_OPTION, argv[i - 1], re.I) else redact(arg)
                for i, arg in enumerate(argv)]
    raw = output.decode("utf-8", "replace")
    text = redact(raw)
    if recorded != list(argv) or inline:
        from run import hide
        checks = [shlex.join(argv)]
        text = hide(text, checks)
        recorded = [hide(arg, checks) for arg in recorded]
    shown = text.encode("utf-8")
    row = {"argv": recorded, "exit_code": code, "timed_out": timed_out,
           "duration": round(time.monotonic() - start, 6), "output_tail": shown[-2048:].decode("utf-8", "ignore")}
    if code and len(shown) > 2048:
        errors = error_lines(shown[:-2048].decode("utf-8", "ignore"), 1024)
        if errors:
            row["error_lines"] = errors.decode("utf-8", "ignore")
    if code:
        hidden = sorted(filter(connect_ai.setting_name, os.environ.keys() - env.keys()))
        if hidden:
            words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", raw))
            row["hidden"] = [name for name in hidden if name in words] or hidden[:5]
    return row


def git(ws, *args, env=None):
    if env is None:
        env = connect_ai.check_env(ws)
    result = subprocess.run(["git", *args], cwd=ws, env=env, stdin=subprocess.DEVNULL, capture_output=True)
    if result.returncode:
        raise ValueError(f"Git {args[0]} failed: {result.stderr.decode('utf-8', 'replace').strip()}")
    return result.stdout


def commit(ws, ref):
    try:
        return git(ws, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
    except ValueError as exc:
        raise ValueError(f"Unknown Git base or HEAD: {ref!r}") from exc


def changed_files(ws, base, *, blobs=None):
    raw = git(ws, "diff", "--no-ext-diff", "--no-renames", "--raw", "--no-abbrev", "-z", base, "--")
    fields = iter(os.fsdecode(raw).split("\0")[:-1])
    changes = {}
    for details, name in zip(fields, fields):
        oid, changes[name] = details.split()[-2:]
        if blobs is not None and oid.strip("0"):
            blobs[name] = oid
    for name in os.fsdecode(git(ws, "ls-files", "--others", "--exclude-standard", "-z")).split("\0")[:-1]:
        changes.setdefault(name, "A")
    return {name: changes[name] for name in sorted(changes) if project_file(name)}


def project_file(name):
    return not name.startswith(".orchestration/") or name == ".orchestration/action-gate.json"


def fingerprint(ws, name, *, blob=None):
    path = ws / name
    parent = ws
    for part in PurePosixPath(name).parts[:-1]:
        parent = parent / part
        if parent.is_symlink():
            return None
    try:
        if path.is_symlink():
            return hashlib.sha256(b"link\0" + os.fsencode(os.readlink(path))).hexdigest()
        if path.is_dir():
            return None
        with path.open("rb") as stream:
            digest = hashlib.sha256()
            if blob:
                digest = hashlib.new("sha1" if len(blob) == 40 else "sha256")
                digest.update(f"blob {os.fstat(stream.fileno()).st_size}\0".encode())
            for chunk in iter(lambda: stream.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except (FileNotFoundError, NotADirectoryError):
        return None


def fingerprints(ws, changes):
    return {name: fingerprint(ws, name) for name in changes}


def different_files(before, after):
    return sorted(name for name in before.keys() | after.keys()
                  if name not in before or name not in after or before[name] != after[name])


def owned_path(value):
    path = PurePosixPath(value.replace("\\", "/"))
    if not value or path.is_absolute() or PureWindowsPath(value).drive or ".." in path.parts:
        raise ValueError(f"Invalid workspace-relative --owned path: {value!r}")
    return path.as_posix()


def owned_paths(ws, names):
    paths = [(ws / name).resolve() for name in names]
    for path in paths:
        path.relative_to(ws)
    return paths


def overlaps(left, right):
    return left == right or left in right.parents or right in left.parents


def nfc(name):
    return unicodedata.normalize("NFC", name)


def owns(name, owned):
    name = nfc(name)
    return any(root == "." or name == root or name.startswith(root + "/") for root in map(nfc, owned))


def outside_owned(files, owned):
    return [name for name in files if not owns(name, owned)]


def dirty_state(ws, base, name, status, blobs):
    try:
        mode = (ws / name).lstat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return [status, 0, None]
    if stat.S_ISREG(mode):
        # Reuse Git's blob when the index matches the worktree.
        digest = blobs.get(name) or fingerprint(ws, name, blob=base)
    elif stat.S_ISLNK(mode) or (status == "D" and stat.S_ISDIR(mode)):
        digest = fingerprint(ws, name)
    else:
        digest = "unknown"  # A nested repository or a device cannot be compared, so it never counts as unchanged.
    return [status, mode, digest]


def since_start(ws, base, initial):
    blobs = {}
    changes = changed_files(ws, base, blobs=blobs)
    unchanged = set()
    for name, state in initial.items():
        now = dirty_state(ws, base, name, changes.get(name, state[0]), blobs)[1:]
        if now == state[1:] and now[1] != "unknown":
            unchanged.add(name)
            changes.pop(name, None)
        elif name not in changes:
            # Restoring a tracked file or removing a draft also changes it.
            changes[name] = "A" if state[0] == "A" else "M"
    return changes, unchanged


TEST_NAME = re.compile(r"(?:^|[._-])(?:tests?|specs?)(?:[._-]|$)|(?:test|spec)s?\.\w+$", re.I)
TEST_EXT = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs", ".java",
            ".rb", ".sh", ".bash", ".bats", ".zsh"}
FUNCTION = re.compile(
    r"""(?:async\s+)?def\s+(test\w*)|func\s+(Test\w*)\s*\(|
        (?:pub\s+)?(?:async\s+)?fn\s+(\w+)|(?:public\s+)?(?:static\s+)?void\s+(\w+)\s*\(|
        (?:it|test|specify|@test)(?:\.\w+)*\s*\(?\s*['"]([^'"]+)['"]|
        (?:function\s+)?(test_\w+)\s*\(\)""", re.X)
ASSERTION = re.compile(
    r"\b(?:assert\w*|refute\w*|expect|require|verify|fail|t\.(?:Fatalf?|Errorf?)|should)\b"
    r"(?=\s|[!(.]|$)|^\[\[? ", re.I)
MARKERS = {
    "skip": r"\b(?:skip(?:If|Unless|Now|f|ped|_if)?|x(?:it|test|describe)|Disabled|Ignore|pending)\b",
    "only": r"(?:\.only\b|\b(?:fit|fdescribe|focus)\b|:focus\b)",
    "xfail": r"\b(?:xfail|expectedFailure)\b",
    "tautology": (r"\b(?:assert(?:True|_true)?!?|expect|should)\s*\(?\s*(?:true|1)\s*(?:[);,#]|//|$)"
                  r"|\bassert\w*!?\s*\(?\s*(\w+)\s*(?:===?|,)\s*\1\b"),
    "swallowed-exception": (r"\bexcept\b[^:]*:\s*(?:pass\b|\.\.\.)|\bcatch\s*(?:\([^)]*\))?\s*\{\s*\}"
                            r"|\brescue\b\s*(?:nil|end)\b|\|\|\s*true\b"),
    "snapshot": r"\b(?:updateSnapshots?|UPDATE_SNAPSHOTS|toMatchInlineSnapshot)\b",
}
NUMBER = r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
TOLERANCE = re.compile(
    rf"\b(abs(?:_tol)?|rel(?:_tol)?|[ar]tol|delta|epsilon|tol(?:erance)?|places|toBeCloseTo\([^,]+,"
    rf"|abs\(.+?\)\s*<=?)"
    rf"\s*[:=]?\s*({NUMBER})", re.I)


def is_test(name):
    path = PurePosixPath(name)
    return path.suffix.lower() in TEST_EXT and (
        TEST_NAME.search(path.name) or path.name.startswith("Test") or
        any(p.lower() in ("test", "tests", "__tests__", "spec", "specs") for p in path.parts[:-1]))


def without_title(match):
    start, end = match.span(match.lastindex)
    return match.string[:start] + "<test>" + match.string[end:]


def own_returns(node):
    """The returns that end the test itself, also inside its conditions and loops."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.Return):
            yield child
        elif not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            yield from own_returns(child)


def python_checks(test):
    for node in own_returns(test):
        yield "return", node.lineno
    for node in ast.walk(test):
        if isinstance(node, ast.Assert):
            expr = node.test
            if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.And):
                expr = next((x for x in expr.values if isinstance(x, ast.Compare)), expr)
            if isinstance(expr, ast.Compare) and isinstance(expr.ops[0], ast.Eq):
                kind = "equal"
            elif isinstance(expr, ast.Compare) and not isinstance(expr.ops[0], ast.IsNot):
                kind = "other"
            else:
                kind = "truth"
            yield kind, node.lineno
        elif isinstance(node, ast.Call):
            method = getattr(node.func, "attr", "") or getattr(node.func, "id", "")
            if method.startswith("assert"):
                kind = {"assertEqual": "equal", "assertEquals": "equal", "assertTrue": "truth",
                        "assertIsNotNone": "truth"}.get(method, "other")
                yield kind, node.lineno


JS_CHECK = re.compile(
    r"\b(?:(?P<equal>toBe|toEqual|toStrictEqual|assert\.(?:equal|(?:deep|strict|deepStrict)Equal))\s*\("
    r"|(?P<truth>toBeTruthy|toBeDefined|not\.toBeNull|assert(?:\.ok)?)\s*\("
    r"|(?P<other>to[A-Z]\w*)\s*\(|(?P<return>return)\s*(?:;|$))")


def functions(files):
    for name, source in files.items():
        lines = [line.strip() for line in source]
        if name.lower().endswith(".py"):
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")  # Remarks about the project's own code are not for this output.
                    tree = ast.parse("\n".join(source))
            except (SyntaxError, ValueError, RecursionError):
                pass  # Keep the line-based scan for incomplete files.
            else:
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                        i = node.lineno - 1
                        header = lines[i].replace(node.name, "<test>", 1)
                        body = (header,) + tuple(filter(None, lines[i + 1:node.end_lineno]))
                        yield name, node.lineno, node.name, body, tuple(python_checks(node))
                continue
        starts = []
        for i, line in enumerate(lines):
            match = FUNCTION.match(line)
            if not match:
                continue
            title = match[match.lastindex]
            if (match[3] or match[4]) and not title.lower().startswith("test") and not (
                    i and lines[i - 1].startswith(("#[test]", "@Test"))):
                continue
            starts.append((i, title, without_title(match)))
        for index, (i, title, header) in enumerate(starts):
            end = starts[index + 1][0] if index + 1 < len(starts) else len(lines)
            body = (header,) + tuple(filter(None, lines[i + 1:end]))
            checks = ()
            if name.lower().endswith((".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")):
                checks = tuple((m.lastgroup, j) for j, line in enumerate([header, *lines[i + 1:end]], i + 1)
                               if not line.startswith(("//", "/*")) for m in JS_CHECK.finditer(line))
            yield name, i + 1, title, body, checks


def assertions(lines):
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line.startswith(("#", "//", "/*")):
            match = FUNCTION.match(line)
            if match:
                line = without_title(match)
            for _ in ASSERTION.finditer(line):
                yield number, line


def weaker(old, new):
    before, after = (Counter(kind for kind, _ in test[4]) for test in (old, new))
    if sum(before.values()) - before["return"] > sum(after.values()) - after["return"]:
        yield "assertion-loss", old[0], next(n for kind, n in old[4] if kind != "return")
    elif before["equal"] > after["equal"] and before["truth"] < after["truth"]:
        yield "weaker-assertion", new[0], next(n for kind, n in new[4] if kind == "truth")
    def early_return(test):
        last = max((n for kind, n in test[4] if kind != "return"), default=0)
        return next((n for kind, n in test[4] if kind == "return" and n <= last), None)

    if after["return"] and early_return(new) and not early_return(old):
        yield "early-return", new[0], early_return(new)


def losses(before, after):
    # Pair exact file moves once, including tests without functions.
    before, after = before.copy(), after.copy()
    for name in sorted(before.keys() - after.keys()):
        target = next((path for path, lines in after.items()
                       if path not in before and lines == before[name]), None)
        if target:
            del before[name], after[target]

    unmatched = list(functions(before))
    remaining = dict.fromkeys(functions(after))
    moved = set()
    counts = {name: Counter(line for _, line in assertions(lines)) for name, lines in after.items()}
    # Reserve same-file matches first. Prefer both title and body over either alone.
    for key in (itemgetter(0, 2, 3), itemgetter(0, 2), itemgetter(0, 3),
                itemgetter(2, 3), itemgetter(3), itemgetter(2)):
        candidates = defaultdict(list)
        for test in reversed(remaining):
            candidates[key(test)].append(test)
        pending, unmatched = unmatched, []
        for old in pending:
            matches = candidates.get(key(old))
            if not matches:
                unmatched.append(old)
                continue
            match = matches.pop()
            del remaining[match]
            yield from weaker(old, match)
            name = old[0]
            if match[0] != name:
                moved.add(name)
                # Count a moved test against its original file.
                transferred = Counter(line for _, line in assertions(match[3]))
                counts[match[0]].subtract(transferred)
                counts.setdefault(name, Counter()).update(transferred)
    yield from (("deleted-file", name, 1) for name in before.keys() - after.keys() if name not in moved)
    yield from (("deleted-test", name, number) for name, number, *_ in unmatched)

    for name, lines in before.items():
        old = list(assertions(lines))
        new = counts.get(name, Counter())
        if len(old) > sum(new.values()):
            for number, line in old:
                new[line] -= 1
                if new[line] < 0:
                    yield "assertion-loss", name, number
                    break


def markers(files):
    for name, source in files.items():
        lines = [line.strip() for line in source]
        for i, line in enumerate(lines):
            if not line or line.startswith(("//", "/*", "# ")) or line == "#" or (
                    name.endswith(".py") and line.startswith("#")):
                continue
            text = line
            if re.search(r"(?:except\b.*:|catch\b.*\{|rescue)$", line):
                j = i + 1
                while j < len(lines) and (not lines[j] or lines[j].startswith(("#", "//"))):
                    j += 1
                if j < len(lines):
                    text += " " + lines[j]
            for kind, pattern in MARKERS.items():
                if re.search(pattern, text, re.I):
                    yield kind, name, i + 1, text
            for match in TOLERANCE.finditer(line):
                value = float(match[2])
                if match[1].lower().startswith(("places", "tobecloseto")):
                    value = -value
                key = line[:match.start(2)] + line[match.end(2):]
                yield "tolerance", name, i + 1, (key, value)


def scan(ws, base, changes, files):
    before, after, findings = {}, {}, []
    for name, status in changes.items():
        if not is_test(name) and not name.endswith(".snap"):
            continue
        old = git(ws, "cat-file", "blob", f"{base}:{name}") if status != "A" else b""
        present = files[name] is not None and not (ws / name).is_symlink()
        new = (ws / name).read_bytes() if present else b""
        if b"\0" in old or b"\0" in new:
            continue
        left = old.decode("utf-8-sig", "replace").splitlines()
        right = new.decode("utf-8-sig", "replace").splitlines()
        if name.endswith(".snap"):
            if old != new:
                first = next((i for i, pair in enumerate(zip(left, right)) if pair[0] != pair[1]),
                             min(len(left), len(right)))
                findings.append(("snapshot", name, first + 1))
            continue
        if status != "A":
            before[name] = left
        if present:
            after[name] = right

    findings.extend(losses(before, after))
    old_markers = Counter()
    limits = defaultdict(list)
    for kind, name, number, key in markers(before):
        if kind == "tolerance":
            limits[name, key[0]].append(key[1])
        else:
            old_markers[kind, key] += 1
    for kind, name, number, key in markers(after):
        if kind == "tolerance":
            values = limits.get((name, key[0]))
            if not values or key[1] <= values.pop(0):
                continue
        elif old_markers[kind, key]:
            old_markers[kind, key] -= 1
            continue
        findings.append((kind, name, number))

    flags = []
    for kind, name, number in sorted(set(findings)):
        identity = json.dumps([kind, name, number, base, files[name]])
        flag_id = hashlib.sha256(identity.encode()).hexdigest()[:12]
        flags.append({"id": flag_id, "kind": kind, "file": name, "line": number})
    return flags


def receipt_path(ws, unit):
    # Windows keeps these names for devices, with any extension.
    device = re.match(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", unit, re.I)
    if device or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", unit):
        raise ValueError(f"Invalid unit ID: {unit!r}")
    directory = safe_output(ws, ".orchestration/receipts")
    return safe_output(directory, unit + ".json")


def verdict(data):
    if data.get("unstable_files") or not data["checks"] or any(c["exit_code"] != 0 for c in data["checks"]):
        return "failed"
    if data["outside_owned"] or any(not f.get("reason") for f in data["flags"]):
        return "needs-review"
    return "proven"


def proof_kind(data):
    if not data.get("before") or data["verdict"] == "failed":
        return None
    return "fixed" if any(code not in (0, 127) for code in data["before"]) else "kept"


def proof_lines(data):
    kind = proof_kind(data)
    if kind == "fixed":
        yield "PROOF: fixed"
    elif kind == "kept":
        if 127 in data["before"]:
            yield "PROOF: kept. A program was missing before the work. The checks do not show the change."
        else:
            yield "PROOF: kept. The checks passed before the work too, so they do not show the change."


def read_receipt(path, unit):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        files = data["fingerprints"]
        valid = (
            data["schema_version"] == 1 and data["unit"] == unit
            and all(re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", data[k]) for k in ("base", "head"))
            and all(datetime.strptime(data[k], "%Y-%m-%dT%H:%M:%S.%fZ") for k in ("started_at", "finished_at"))
            and ("before" not in data or (isinstance(data["before"], list)
                 and len(data["before"]) == len(data["checks"]) and all(type(code) is int for code in data["before"])))
            and all(name and not PureWindowsPath(name).anchor and ".." not in PureWindowsPath(name).parts
                    and (digest is None or re.fullmatch("[0-9a-f]{64}", digest)) for name, digest in files.items())
            and isinstance(data["checks"], list) and all(
                isinstance(c["argv"], list) and c["argv"] and all(isinstance(arg, str) for arg in c["argv"])
                and type(c["exit_code"]) is int and isinstance(c["timed_out"], bool)
                and math.isfinite(c["duration"]) and c["duration"] >= 0 and isinstance(c["output_tail"], str)
                for c in data["checks"])
            and isinstance(data["flags"], list) and all(
                f["file"] in files and f["line"] > 0 and f["kind"] and f["id"]
                and ("reason" not in f or f["reason"].strip()) for f in data["flags"])
            and isinstance(data["owned"], list) and (
                data["outside_owned"] == outside_owned(files, data["owned"])
                or data["owned"] == data["outside_owned"] == [])  # Standalone or older receipts.
            and isinstance(data.get("unstable_files", []), list)
            and all(isinstance(name, str) and name for name in data.get("unstable_files", []))
            and data["verdict"] == verdict(data)
        )
        if not valid:
            raise ValueError("invalid fields or verdict")
        return data
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError) as exc:
        raise ValueError(f"Cannot read receipt {path}: {exc}. Move this file away to check again.") from exc


def run(ws, args, *, unit_changes=None, env=None):
    base = commit(ws, args.base)
    commit(ws, "HEAD")
    commands = [split_check(check) for check in args.check]
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise ValueError("Use non-empty checks and a positive timeout.")
    owned = [owned_path(value) for value in args.owned]
    if bool(args.accept_flag) != bool(args.reason.strip()):
        raise ValueError("Use --accept-flag with a non-empty --reason.")
    started = utc_now()
    check_ownership = unit_changes is not None or bool(owned)
    if unit_changes is None:
        item = {}
        if owned and safe_output(ws, ".orchestration/units.jsonl").exists():
            import unit
            with state_lock(ws / unit.LOG):
                item = unit.load_units(ws / unit.LOG, only=args.unit).get(args.unit, {})
        recorded = "initial" in item and item["base"] == base and set(map(nfc, item["owned"])) == set(map(nfc, owned))
        if recorded:
            owned = item["owned"]

        def unit_changes():
            return unit.unit_changes(ws, item) if recorded else (changed_files(ws, base), {})

    changes, others = unit_changes()
    files = fingerprints(ws, changes)
    unstable, checks = [], []
    if commands and env is None:
        env = connect_ai.check_env(ws, checks=args.check)
    for _ in range(2 if commands else 0):
        checks = [run_check(ws, argv, args.timeout, env=env) for argv in commands]
        changes, others = unit_changes()
        after = fingerprints(ws, changes)
        unstable, files = different_files(files, after), after
        if not unstable:
            break
    flags = scan(ws, base, changes, files)
    unknown = set(args.accept_flag) - {f["id"] for f in flags}
    if unknown:
        raise ValueError(f"Unknown flag: {', '.join(sorted(unknown))}")
    for flag in flags:
        if flag["id"] in args.accept_flag:
            flag["reason"] = args.reason.strip()
    data = {
        "schema_version": 1, "unit": args.unit, "base": base, "head": commit(ws, "HEAD"),
        "started_at": started, "finished_at": utc_now(), "checks": checks, "fingerprints": files,
        "owned": owned, "outside_owned": outside_owned(files, owned) if check_ownership else [], "flags": flags,
    }
    for field, value in (("other_units", others), ("unstable_files", unstable)):
        if value:
            data[field] = value
    data["verdict"] = verdict(data)
    path = receipt_path(ws, args.unit)
    with state_lock(path):
        if path.exists():
            read_receipt(path, args.unit)
        _write_json_atomic(receipt_path(ws, args.unit), data)
    return data


def failures(data):
    for check in data["checks"]:
        if check["exit_code"]:
            tail = redact(check["output_tail"]).splitlines()[-15:]
            hint = check_hint(check)
            yield "\n".join([f"Exit {check['exit_code']} {shlex.join(check['argv'])!r}", *([hint] if hint else []), *tail])


def summary(data):
    yield f"{data['unit']} {data['verdict']}  {data['base'][:12]}..{data['head'][:12]}"
    yield f"{len(data['checks'])} checks, {len(data['fingerprints'])} files, {len(data['flags'])} flags"
    yield from proof_lines(data)
    if data.get("unstable_files"):
        yield "Files changed again during checks: " + ", ".join(map(repr, data["unstable_files"]))
    yield from failures(data)
    for flag in data["flags"]:
        state = "accepted" if "reason" in flag else "open"
        yield f"{flag['id']} {state} {flag['kind']} {flag['file']!r}:{flag['line']}"
    yield from (f"Outside owned paths: {name!r}" for name in data["outside_owned"])


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    sub = parser.add_subparsers(dest="command", required=True)
    commands = {name: sub.add_parser(name) for name in ("check", "show", "run")}
    for command in commands.values():
        command.add_argument("--unit", required=True)
        command.add_argument("--format", choices=("text", "json"), default=argparse.SUPPRESS)
    p = commands["run"]
    p.add_argument("--base", required=True)
    p.add_argument("--check", action="append", default=[], help="Command to run without a shell")
    p.add_argument("--timeout", **CHECK_TIMEOUT)
    p.add_argument("--owned", nargs="+", action="extend", default=[])
    p.add_argument("--accept-flag", action="append", default=[])
    p.add_argument("--reason", default="")
    args = parser.parse_args(argv)
    try:
        ws = Path(args.workspace).resolve()
        if Path(os.fsdecode(git(ws, "rev-parse", "--show-toplevel")).rstrip("\n")).resolve() != ws:
            raise ValueError("Use the Git repository root as --workspace.")
        path = receipt_path(ws, args.unit)
        if args.command != "run" or path.exists():
            data = read_receipt(path, args.unit)
        if args.command == "run":
            data = run(ws, args)
        else:
            commit(ws, data["base"])
        status = data["verdict"]
        if args.command == "check":
            changed = [name for name, digest in data["fingerprints"].items() if fingerprint(ws, name) != digest]
            if status != "failed":
                status = "stale" if changed else "valid" if status == "proven" else status
            data = {"unit": args.unit, "status": status, "changed": changed}
            lines = [status] + [repr(name) for name in changed]
        else:
            lines = list(summary(data))
            if args.command == "show":
                lines = lines[:8]
        print(json.dumps(data) if args.format == "json" else "\n".join(lines))
        return EXIT[status]
    except (ValueError, OSError, OverflowError) as exc:
        if args.format == "json":
            print(json.dumps({"error": str(exc)}))
        else:
            print(exc if isinstance(exc, CheckError) else f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
