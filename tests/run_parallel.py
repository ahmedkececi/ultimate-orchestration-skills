#!/usr/bin/env python3
"""Run the unittest suite in parallel across isolated Python processes."""

import argparse
import ast
import compileall
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import suppress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time


TESTS_DIR = Path(__file__).resolve().parent
RAN_RE = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)
_LIST_TESTS_SCRIPT = (
    "import json, sys, unittest\n"
    "target = sys.argv[1]\n"
    "out = sys.stdout\n"
    "sys.stdout = sys.stderr\n"
    "def iter_tests(suite):\n"
    "    for item in suite:\n"
    "        if isinstance(item, unittest.TestSuite):\n"
    "            yield from iter_tests(item)\n"
    "        else:\n"
    "            yield item\n"
    "suite = unittest.TestLoader().loadTestsFromName(target)\n"
    "tests = list(iter_tests(suite))\n"
    "if not tests or any(t.__class__.__name__ == '_FailedTest' for t in tests):\n"
    "    sys.exit(2)\n"
    "json.dump([t.id() for t in tests], out)\n"
)

# Modules that take longer than 15 seconds, slowest first. They start first and run in parts,
# so that no single straggler holds up the tail. The runner prints the slowest units at the end.
SLOW_FIRST = (
    "test_codex_pool",
    "test_run",
    "test_unit",
    "test_workcopy",
    "test_auto_update",
    "test_relay_publish",
    "test_receipt",
    "test_relay",
    "test_session_audit",
    "test_records_commit_guard",
    "test_cloud_unit",
    "test_hooks",
    "test_unit_stages",
    "test_audit5",
    "test_work_queue",
    "test_updater",
    "test_resolve_lanes_quota",
    "test_audit6",
    "test_install_transactions",
    "test_read_quota",
    "test_shared_quota",
    "test_relay_panel",
    "test_memory_audit",
    "test_live_quota",
    "test_night_ready",
    "test_manager_lock",
    "test_todo",
    "test_memory_due",
    "test_phone_server",
    "test_accounts",
    "test_seats2",
    "test_script_isolation",
    "test_relay_hook",
    "test_memory_clients",
    "test_json_query",
)
MAX_TESTS_PER_UNIT = 10


def default_jobs():
    return min(os.cpu_count() or 1, 12)


def _discover_test_files(tests_dir):
    """Discover test*.py modules under tests_dir and its Python subpackages."""
    paths = {}

    def walk(directory):
        for entry in directory.iterdir():
            if entry.is_dir() and entry.name.isidentifier() and (entry / "__init__.py").is_file():
                walk(entry)
            elif entry.match("test*.py") and entry.stem.isidentifier() and entry.is_file():
                module = entry.relative_to(tests_dir).with_suffix("")
                paths[".".join(module.parts)] = entry

    walk(tests_dir)
    return paths


def _select_modules(changed, sources, tests):
    """Follow imports and file references back to the tests that use them."""
    for path in sorted(changed):
        if path.name == "__init__.py" or (path.parts[0] == "tests" and path.suffix == ".py" and path not in tests):
            print(f"Running all tests: shared or missing test code {path.as_posix()}")
            return None

    users = defaultdict(set)
    globs = defaultdict(set)
    names = {path.name for path in sources} | {path.name for path in changed}
    data_names = {path.name for path in changed if path.suffix != ".py"}
    for path, source in sources.items():
        for node in ast.walk(ast.parse(source, filename=str(path))):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                imports = [alias.name for alias in node.names]
                if isinstance(node, ast.ImportFrom) and node.module:
                    imports.append(node.module)
                for name in imports:
                    users[name.split(".")[-1] + ".py"].add(path)
            elif (path in tests and isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                  and node.func.attr in ("glob", "rglob") and node.args
                  and isinstance(node.args[0], ast.Constant)):
                pattern = node.args[0].value
                if isinstance(pattern, str) and pattern.startswith("*."):
                    globs[pattern].add(path)
        for name in names if path.parts[0] == "tests" else data_names:
            if name in source and re.search(r"(?<![\w.-])" + re.escape(name) + r"(?![\w-])", source):
                users[name].add(path)

    reasons = defaultdict(set)
    for path in sorted(changed):
        seen = set()
        pending = [path]
        while pending:
            current = pending.pop()
            if current not in seen:
                seen.add(current)
                pending.extend(users[current.name] - seen)
        matches = seen.intersection(tests)
        if not matches:
            print(f"Running all tests: no known test for {path}")
            return None
        if path not in tests:
            for pattern, readers in globs.items():
                if path.match(pattern):
                    matches.update(readers)
        for match in matches:
            reasons[tests[match]].add(path.name)
    for module in sorted(reasons):
        print(f"{module}: {', '.join(sorted(reasons[module]))}")
    return sorted(reasons)


def _changed_modules(tests_dir, base):
    root = tests_dir.parent

    def git(*args):
        return os.fsdecode(subprocess.check_output(["git", *args], cwd=root, stderr=subprocess.PIPE))

    if base is True:
        commit = git("merge-base", "origin/main", "HEAD").strip()
    else:
        commit = git("rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}").strip()
    diff = git("diff", "--name-only", "--no-renames", "-z", commit, "--")
    others = git("ls-files", "--others", "--exclude-standard", "-z")
    changed = {Path(name) for name in (diff + others).split("\0") if name}
    if not changed:
        print("No changes. No tests to run.")
        return []

    files = git("ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", "*.py")
    tests = {path.relative_to(root): mod for mod, path in _discover_test_files(tests_dir).items()}
    try:
        sources = {Path(name): (root / name).read_text(encoding="utf-8-sig")
                   for name in files.split("\0") if name}
        return _select_modules(changed, sources, tests)
    except (OSError, SyntaxError, ValueError) as exc:
        print(f"Running all tests: cannot read dependencies ({exc})")
        return None


def _normalize_requested(name, tests_dir):
    pkg = tests_dir.name
    cleaned = name.replace("\\", "/")
    if "/" in cleaned or cleaned.endswith(".py"):
        path = Path(name)
        if path.is_absolute():
            try:
                rel = path.resolve().relative_to(tests_dir)
                return ".".join(rel.with_suffix("").parts)
            except ValueError:
                pass
        if cleaned.endswith(".py"):
            cleaned = cleaned[:-3]
        parts = [p for p in cleaned.split("/") if p and p != "."]
        if parts and parts[0] == pkg:
            parts = parts[1:]
        return ".".join(parts)
    if cleaned.startswith(f"{pkg}."):
        return cleaned[len(pkg) + 1:]
    return cleaned


def prepare(root):
    """Save work that every helper process would otherwise repeat."""
    # A script started with -B compiles each module it imports, unless the compiled file is there.
    compileall.compile_dir(str(root / "skills"), quiet=2, workers=0)
    if sys.platform == "darwin":  # The git in /usr/bin looks for the real one at each start.
        with suppress(OSError, subprocess.CalledProcessError):
            folder = subprocess.check_output(["git", "--exec-path"], text=True, stderr=subprocess.DEVNULL).strip()
            if os.path.exists(os.path.join(folder, "git")):
                os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")


def _run_python(cwd, *args):
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return subprocess.run(
        [sys.executable, "-B", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


def split_module(cwd, pkg, mod):
    """List tests in a child process so imports cannot terminate the runner."""
    target = f"{pkg}.{mod}"
    proc = _run_python(cwd, "-c", _LIST_TESTS_SCRIPT, target)
    if proc.returncode != 0:
        return [(target, [target])]
    try:
        test_ids = json.loads(proc.stdout)
    except ValueError:
        return [(target, [target])]
    if not isinstance(test_ids, list) or not test_ids or not all(
        isinstance(item, str) and "." in item for item in test_ids
    ):
        return [(target, [target])]

    by_class = defaultdict(list)
    for test_id in test_ids:
        cls_name = test_id.rsplit(".", 1)[0]
        by_class[cls_name].append(test_id)

    units = []
    for cls_name, ids in sorted(by_class.items(), key=lambda pair: (-len(pair[1]), pair[0])):
        if len(ids) <= MAX_TESTS_PER_UNIT:
            units.append((cls_name, [cls_name]))
        else:
            parts = (len(ids) + MAX_TESTS_PER_UNIT - 1) // MAX_TESTS_PER_UNIT
            for idx in range(parts):
                units.append((f"{cls_name}[{idx + 1}/{parts}]", ids[idx::parts]))
    return units


def discover_units(tests_dir, requested=None):
    """Return ordered (label, unittest_targets) pairs, slowest modules first."""
    tests_dir = Path(tests_dir).resolve()
    paths = _discover_test_files(tests_dir)
    if requested:
        modules = [_normalize_requested(name, tests_dir) for name in requested]
    else:
        rank = {name: i for i, name in enumerate(SLOW_FIRST)}
        modules = sorted(
            paths,
            key=lambda m: (
                0 if m in rank else 1,
                rank.get(m, 0),
                -paths[m].stat().st_size,
                m,
            ),
        )

    pkg = tests_dir.name
    cwd = tests_dir.parent

    def parts(mod):
        if mod in SLOW_FIRST and mod in paths:
            return split_module(cwd, pkg, mod)
        return [(f"{pkg}.{mod}", [f"{pkg}.{mod}"])]

    with ThreadPoolExecutor(default_jobs()) as pool:
        return [unit for units in pool.map(parts, modules) for unit in units]


def run_unit(cwd, label, targets):
    """Run one test unit in its own subprocess and parse its test count."""
    proc = _run_python(cwd, "-m", "unittest", *targets)
    matches = RAN_RE.findall(proc.stderr)
    ran = int(matches[-1]) if matches else None

    # Python 3.12 and later exit with 5 when no test ran.
    if ran == 0 and proc.returncode in (0, 5):
        return label, False, 0, "ran 0 tests", proc.stdout, proc.stderr
    if proc.returncode != 0:
        return label, False, ran or 0, f"exit {proc.returncode}", proc.stdout, proc.stderr
    if ran is None:
        return label, False, 0, "no test summary", proc.stdout, proc.stderr
    return label, True, ran, "", proc.stdout, proc.stderr


def run_suite(tests_dir=TESTS_DIR, jobs=None, requested=None, shard=(1, 1)):
    tests_dir = Path(tests_dir).resolve()
    jobs = default_jobs() if jobs is None else jobs
    units = discover_units(tests_dir, requested=requested)[shard[0] - 1::shard[1]]
    if not units:
        print(f"FAILED: 0 tests (no test modules found in {tests_dir})")
        return 1

    cwd = tests_dir.parent
    workers = min(jobs, len(units))
    start = time.monotonic()
    total_tests = 0
    failures = 0
    seconds = {}

    def timed(label, targets):
        began = time.monotonic()
        try:
            return run_unit(cwd, label, targets)
        finally:
            seconds[label] = time.monotonic() - began

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(timed, label, targets) for label, targets in units]
        for fut in as_completed(futures):
            label, ok, count, reason, stdout, stderr = fut.result()
            total_tests += count
            if not ok:
                failures += 1
                print(f"=== FAIL: {label} ({reason}) ===")
                if stdout:
                    print(stdout, end="" if stdout.endswith("\n") else "\n")
                if stderr:
                    print(stderr, end="" if stderr.endswith("\n") else "\n")

    elapsed = time.monotonic() - start
    slowest = sorted(seconds.items(), key=lambda pair: -pair[1])[:10]
    print("Slowest: " + ", ".join(f"{label} {took:.0f}s" for label, took in slowest))
    if failures:
        print(f"FAILED: {total_tests} tests, {failures} failed in {elapsed:.1f}s ({workers} workers)")
        return 1
    print(f"OK: {total_tests} tests in {elapsed:.1f}s ({workers} workers)")
    return 0


def _shard(text):
    """Read "2/3" as the second of three parts."""
    part, _, parts = text.partition("/")
    if not (part.isdecimal() and parts.isdecimal() and 1 <= int(part) <= int(parts)):
        raise argparse.ArgumentTypeError("use K/N, for example 1/2")
    return int(part), int(parts)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Run unittest modules in parallel.")
    parser.add_argument(
        "-j",
        "--jobs",
        type=int,
        default=default_jobs(),
        help="Worker process count (default: min(cpu_count, 12)).",
    )
    parser.add_argument(
        "--changed",
        nargs="?",
        const=True,
        metavar="BASE",
        help="Run tests affected since BASE (default: merge base with origin/main).",
    )
    parser.add_argument(
        "--shard",
        type=_shard,
        default=(1, 1),
        metavar="K/N",
        help="Run only part K of N, so that several machines share the suite.",
    )
    parser.add_argument(
        "modules",
        nargs="*",
        help="Optional test module names or paths to run (default: all test*.py in tests/ and subpackages).",
    )
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("-j/--jobs must be at least 1")
    if args.changed is not None and args.modules:
        parser.error("--changed cannot be combined with module names")
    return args


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    args = parse_args(argv)
    requested = args.modules or None
    if args.changed is not None:
        try:
            requested = _changed_modules(TESTS_DIR, args.changed)
        except (OSError, subprocess.CalledProcessError) as exc:
            base = "origin/main" if args.changed is True else args.changed
            print(f"Cannot find changes since {base}: {exc}", file=sys.stderr)
            return 2
        if requested == []:
            return 0
    prepare(TESTS_DIR.parent)
    # A test that forgets its own home folder must not reach the user's chats, accounts or running phone server.
    home = str(Path(tempfile.mkdtemp(prefix="uos-tests-")).resolve())
    os.environ.update(HOME=home, USERPROFILE=home)
    os.environ.pop("XDG_CONFIG_HOME", None)
    try:
        return run_suite(TESTS_DIR, jobs=args.jobs, requested=requested, shard=args.shard)
    finally:
        shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
