"""Save undo points and test changes in isolated Git worktrees."""

import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import connect_ai
from catalogs import _configure_stdio, safe_output
from receipt import check_hint
from receipt import (commit, fingerprint, git, owned_path, owns, project_file, read_receipt, receipt_path, run_check,
                     split_check)
from state_lock import state_lock


def _git_path(ws, option):
    path = os.fsdecode(git(ws, "rev-parse", option)).rstrip("\n")
    return (ws / path).resolve()


def _project(ws):
    ws = Path(ws).resolve()
    root = _git_path(ws, "--show-toplevel")
    if ws != root:
        raise ValueError(f'Run cd "{root}" and try again from the Git repository root.')
    return ws, _git_path(ws, "--git-common-dir")


@contextmanager
def _workspace(ws):
    ws, common = _project(ws)
    with state_lock(safe_output(common, "quebee-workcopy")):
        yield ws, common


def _ref(ws, kind, uid):
    receipt_path(ws, uid)
    ref = f"refs/quebee/{kind}-{uid}"
    git(ws, "check-ref-format", ref)
    return ref


def _exists(ws, ref):
    return ref in git(ws, "for-each-ref", "--format=%(refname)", ref).decode().splitlines()


def _owned(paths):
    paths = sorted({owned_path(path) for path in paths})
    if not paths or any(part.lower() == ".git" for path in paths for part in PurePosixPath(path).parts):
        raise ValueError("Give owned paths inside the project.")
    return paths


def _names(data):
    return os.fsdecode(data).split("\0")[:-1]


def _others(ws, *flags):
    return _names(git(ws, "ls-files", "--others", "--exclude-standard", "-z", *flags))


def _entries(rows, *, index=False, skip_submodules=False):
    entries = {}
    for row in _names(rows):
        info, name = row.split("\t", 1)
        mode, kind, oid = info.split()
        if mode == "160000":
            if skip_submodules:
                continue  # A project snapshot saves files in this repository only.
            raise ValueError(f"Cannot copy submodule {name!r}. Run the job without --copy from the Git root.")
        if index:
            if oid != "0":
                raise ValueError(f"Resolve the Git index conflict in {name!r} first.")
            oid = kind
        entries[name] = (mode, oid)
    return entries


def _tracked(ws, *, skip_submodules=False):
    return _entries(git(ws, "ls-files", "--stage", "-z"), index=True, skip_submodules=skip_submodules)


def _tree(ws, ref, *, skip_submodules=False):
    return _entries(git(ws, "ls-tree", "-r", "-z", ref), skip_submodules=skip_submodules)


def _link(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _file(ws, name):
    path = ws
    try:
        for part in PurePosixPath(name).parts[:-1]:
            path /= part
            if _link(path.lstat()):
                return None
        return (ws / name).lstat()
    except (FileNotFoundError, NotADirectoryError):
        return None


def _git_input(ws, *args, data=b"", env=None):
    if env is None:
        env = connect_ai.check_env(ws)
    return subprocess.run(["git", *args], cwd=ws, input=data, capture_output=True, env=env)


def _checked(result):
    if result.returncode:
        raise ValueError(os.fsdecode(result.stderr).strip() or "Git could not save the work.")
    return result.stdout


@contextmanager
def _index(ws, tree=None):
    directory = _git_path(ws, "--absolute-git-dir")
    with tempfile.TemporaryDirectory(prefix="quebee-index-", dir=directory) as directory:
        env = dict(connect_ai.check_env(ws), GIT_INDEX_FILE=str(Path(directory) / "index"))
        args = (tree,) if tree else ("--empty",)
        _checked(_git_input(ws, "read-tree", *args, env=env))
        yield env


def _index_entries(ws, env, entries):
    data = b"".join(os.fsencode(f"{mode} {oid}\t{name}\0") for name, (mode, oid) in entries.items())
    _checked(_git_input(ws, "update-index", "-z", "--index-info", data=data, env=env))


def _index_tree(ws, env):
    return _checked(_git_input(ws, "write-tree", env=env)).decode().strip()


def _capture(ws, owned=None, *, raw=False, exclude=(), records=()):
    others = set(_others(ws)) - set(exclude)
    if not raw:
        # The records of Quebee can hold private check arguments. Git must not store them unless a job owns them.
        records = [path for path in owned or records if path.split("/")[0] == ".orchestration"]
        others = {name for name in others if project_file(name) or owns(name, records)}
    tracked = {**_tree(ws, commit(ws, "HEAD"), skip_submodules=owned is not None),
               **_tracked(ws, skip_submodules=owned is not None)}
    files = {}
    for name in sorted(tracked.keys() | others):
        if owned is not None and not owns(name, owned):
            continue
        if name.endswith("/"):
            raise ValueError(f"Nested Git repositories are not supported. Found {name!r}.")
        info = _file(ws, name)
        if info is not None and not stat.S_ISDIR(info.st_mode):
            if not (stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)):
                raise ValueError(f"Cannot save special file {name!r}.")
            files[name] = info
    with _index(ws) as env:
        if raw:
            entries = {}
            for name, info in files.items():
                mode = tracked.get(name, ("100644",))[0]
                if stat.S_ISLNK(info.st_mode):
                    mode = "120000"
                    data = os.fsencode(os.readlink(ws / name))
                    oid = _checked(_git_input(ws, "hash-object", "-w", "--stdin", data=data))
                else:
                    if os.name != "nt":
                        mode = "100755" if info.st_mode & stat.S_IXUSR else "100644"
                    oid = git(ws, "hash-object", "-w", "--no-filters", "--", name)
                entries[name] = (mode, oid.decode().strip())
            _index_entries(ws, env, entries)
        else:
            _index_entries(ws, env, {name: tracked[name] for name in files if name in tracked})
            data = b"".join(os.fsencode(name) + b"\0" for name in files)
            _checked(_git_input(ws, "update-index", "--add", "-z", "--stdin", data=data, env=env))
        return _index_tree(ws, env)


def _save(ws, ref, tree, parent, **data):
    parents = ["-p", parent]
    if ref and _exists(ws, ref):
        previous = commit(ws, ref)
        if previous != parent:
            parents.extend(["-p", previous])
    oid = git(ws, "-c", "user.name=Local", "-c", "user.email=local@localhost",
              "commit-tree", tree, *parents, "-m", json.dumps(data)).decode().strip()
    if ref:
        git(ws, "update-ref", "--no-deref", ref, oid)
    return oid


def _point(ws, ref):
    oid = commit(ws, ref)
    data = json.loads(git(ws, "show", "-s", "--format=%B", oid))
    if data["workspace"] != str(_git_path(ws, "--absolute-git-dir")):
        raise ValueError(f"{ref} belongs to another workspace.")
    return oid, data


def snapshot(ws, uid, owned):
    owned = _owned(owned)
    with _workspace(ws) as (ws, _):
        ref = _ref(ws, "pre", uid)
        if _exists(ws, ref):
            oid, data = _point(ws, ref)
            if data["owned"] != owned:
                raise ValueError(f"Snapshot for {uid} has different owned paths.")
            ignored = data["ignored"]
        else:
            tree = _capture(ws, owned, raw=True)
            ignored = sorted(name for name in _others(ws, "--ignored") if owns(name.rstrip("/"), owned))
            oid = _save(ws, ref, tree, commit(ws, "HEAD"), owned=owned, ignored=ignored,
                        workspace=str(_git_path(ws, "--absolute-git-dir")))
        return {"unit": uid, "status": "saved", "ref": ref, "commit": oid, "ignored": ignored}


def _diff(ws, old, new):
    before, after = _tree(ws, old), _tree(ws, new)
    return {name: "A" if name not in before else "D" if name not in after else "M"
            for name in sorted(before.keys() | after.keys()) if before.get(name) != after.get(name)}


def _patch(ws, old, new, names):
    return git(ws, "--literal-pathspecs", "diff", "--binary", "--full-index", "--no-renames",
               "--no-ext-diff", "--no-textconv", "--no-color", "--src-prefix=a/", "--dst-prefix=b/",
               "-O" + os.devnull, old, new, "--", *names)


def _blocked_directory(ws, path, files):
    # Git's patch check can miss files left behind when a directory becomes a file.
    for child in path.iterdir():
        name = child.relative_to(ws).as_posix()
        info = child.lstat()
        if stat.S_ISDIR(info.st_mode) and not _link(info):
            if not any(root.startswith(name + "/") and status == "D" for root, status in files.items()):
                return True
            if _blocked_directory(ws, child, files):
                return True
        elif files.get(name) != "D":
            return True
    return False


def _apply(ws, before, after, files, *, save=None, raw=False):
    if not files:
        return []
    blocked = []
    for name, status in files.items():
        if status != "D":
            info = _file(ws, name)
            if info is not None and stat.S_ISDIR(info.st_mode) and (
                    _link(info) or _blocked_directory(ws, ws / name, files)):
                blocked.append(name)
    if blocked:
        return blocked
    config = ("-c", "core.autocrlf=false") if raw else ()
    args = (*config, "apply", "--whitespace=nowarn")
    diff = _patch(ws, before, after, files)
    check = _git_input(ws, *args, "--check", data=diff)
    if check.returncode:
        # A change of file type produces a delete and an add for the same path.
        conflicts = [name for name in files
                     if _git_input(ws, *args, "--check", data=_patch(ws, before, after, [name])).returncode]
        return conflicts or list(files)
    if save:
        ref, parent, data = save
        _save(ws, ref, before, parent, **data)
    _checked(_git_input(ws, *args, data=diff))
    return []


def undo(ws, uid, *, redo=False, force=False):
    with _workspace(ws) as (ws, _):
        pre, data = _point(ws, _ref(ws, "pre", uid))
        undone = _ref(ws, "undone", uid)
        target = _point(ws, undone)[0] if redo else pre
        current = _capture(ws, data["owned"], raw=True)
        files = _diff(ws, current, target)
        result = {"unit": uid, "status": "redone" if redo else "undone", "files": files}
        if not files:
            return result
        if not force:
            path = receipt_path(ws, uid)
            if redo:
                conflicts = list(_diff(ws, pre, current))
            elif path.exists():
                proof = read_receipt(path, uid)
                digests = proof["fingerprints"]
                conflicts = {name for name, digest in digests.items() if owns(name, data["owned"])
                             and fingerprint(ws, name) != digest}
                base, present = _tree(ws, proof["base"], skip_submodules=True), _tree(ws, current)
                conflicts.update(name for name in files.keys() - digests.keys()
                                 if present.get(name) != base.get(name))
            else:
                conflicts = []
            if conflicts:
                return dict(result, status="conflict", conflicts=sorted(conflicts), files={})
        ref = _ref(ws, "redone", uid) if redo else undone
        conflicts = _apply(ws, current, target, files, save=(ref, commit(ws, "HEAD"), data), raw=True)
        if conflicts:
            return dict(result, status="conflict", conflicts=conflicts, files={})
        return dict(result, ref=ref)


def _copy_path(ws, common, uid):
    _ref(ws, "copy", uid)
    root = common.parent
    if root == ws or ws in root.parents or common.name == ".git":
        root = root.parent
    if root == ws or ws in root.parents:
        raise ValueError("Cannot place a work copy outside this workspace.")
    key = hashlib.sha256(os.fsencode(str(_git_path(ws, "--absolute-git-dir"))) + b"\0" +
                         uid.encode()).hexdigest()[:16]
    return safe_output(root, f".qb-{key}-{uid}")


def _copy_info(ws, common, uid):
    path = _copy_path(ws, common, uid)
    if not path.is_dir() or not (path / ".git").is_file() or (path / ".git").is_symlink():
        raise ValueError(f"No open copy for {uid}.")
    if _git_path(path, "--git-common-dir") != common or _git_path(path, "--show-toplevel") != path:
        raise ValueError(f"Invalid work copy for {uid}.")
    info = safe_output(_git_path(path, "--absolute-git-dir"), "quebee-copy")
    return path, json.loads(info.read_text(encoding="utf-8"))


def _command(argv):
    if not isinstance(argv, (list, tuple)) or not argv or not all(isinstance(arg, str) for arg in argv):
        raise ValueError("Use a non-empty argument list for each command.")
    return list(argv)


def _regular(info):
    return info is not None and stat.S_ISREG(info.st_mode) and not _link(info)


def _setup_fingerprint(path, name):
    info = _file(path, name)
    if _regular(info) or (info is not None and stat.S_ISLNK(info.st_mode)):
        return fingerprint(path, name)
    return None


def _setup(ws, path, *, remember=False):
    config = safe_output(ws, ".orchestration/copy-setup.json")
    data = json.loads(config.read_text(encoding="utf-8")) if config.exists() else {}
    if not isinstance(data, dict) or set(data) - {"copy", "run"} or not isinstance(data.get("copy", []), list):
        raise ValueError("Invalid copy setup.")
    ignored = set(_others(ws, "--ignored")) if data.get("copy") else set()
    copied = {}
    for entry in data.get("copy", []):
        name = _owned([entry])[0]
        if name not in ignored:
            raise ValueError(f"Copy setup requires an ignored file. Found {name!r}.")
        if not _regular(_file(ws, name)):
            raise ValueError(f"Copy setup requires a regular file. Found {name!r}.")
        target = path
        for part in PurePosixPath(name).parts:
            target = safe_output(target, part)
        if target.exists():
            raise ValueError(f"Copy setup would overwrite {name!r}.")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ws / name, target)
        copied[name] = fingerprint(path, name)
    if "run" in data:
        result = run_check(path, _command(data["run"]), 300, env=connect_ai.check_env(ws))
        if result["exit_code"]:
            raise ValueError(f"Copy setup failed with exit {result['exit_code']}. {check_hint(result)}".rstrip())
        if remember:
            for name in sorted(set(_others(path, "--ignored")) - copied.keys()):
                digest = _setup_fingerprint(path, name)
                if digest is not None:
                    copied[name] = digest
    return copied


def _add(ws, path, head):
    git(ws, "-c", "core.hooksPath=" + os.devnull, "worktree", "add", "--detach", str(path), head)


def _remove(ws, path):
    git(ws, "worktree", "remove", "--force", str(path))


def accepted(ws, dirty):
    """Only the latest accepted receipt for each file can account for its contents."""
    import unit

    pending = set(dirty)
    with state_lock(ws / unit.LOG):
        units = unit.load_units(ws / unit.LOG)
    for item in reversed(units.values()):
        if item.get("result") != "accepted" or not item.get("receipt"):
            continue
        if not any(owns(name, item["owned"]) for name in pending):
            continue
        proof = unit.current_receipt(ws, item)
        files = proof["fingerprints"]
        for name in pending.intersection(files):
            if proof["verdict"] != "proven" or fingerprint(ws, name) != files[name]:
                return False
            pending.remove(name)
        if not pending:
            return True
    return False


def open_copy(ws, uid, *, clean=None):
    ws, common = _project(ws)
    path = _copy_path(ws, common, uid)
    with state_lock(safe_output(common, path.name + "-setup")):
        with _workspace(ws):
            head = commit(ws, "HEAD")
            _tracked(ws)
            _tree(ws, head)
            pre = _ref(ws, "pre", uid)
            owned = clean or (_point(ws, pre)[1]["owned"] if _exists(ws, pre) else ["."])
            rows = _names(git(ws, "--no-optional-locks", "status", "--porcelain=v1", "-z",
                              "--untracked-files=all", "--no-renames"))
            # Be conservative on systems where a different spelling can name the same file.
            fold = str.casefold if clean and (os.name == "nt" or sys.platform == "darwin") else str
            roots = list(map(fold, owned))
            dirty = sorted(row[3:] for row in rows if owns(fold(row[3:].rstrip("/")), roots))
            create = not path.exists()
            if clean and dirty and not accepted(ws, dirty):
                raise ValueError("There are uncommitted changes in " + ", ".join(dirty[:5]) + ".")
            if clean and not create:
                raise ValueError(f"A copy already exists at {path}.")
            if create:
                info = {"base": head}
                if clean:
                    info["origin"] = head
                    info["base"] = _save(ws, None, _capture(ws), head, state="project")
                _add(ws, path, info["base"])
            else:
                _, info = _copy_info(ws, common, uid)
        if create:
            try:
                info["copied"] = _setup(ws, path, remember=True)
                record = safe_output(_git_path(path, "--absolute-git-dir"), "quebee-copy")
                record.write_text(json.dumps(info), encoding="utf-8")
            except BaseException:
                with _workspace(ws):
                    _remove(ws, path)
                raise
        result = {"unit": uid, "status": "open", "path": str(path), "base": info["base"], "uncommitted": dirty}
        if "origin" in info:
            dirty, result["uncommitted"], result["origin"] = [], [], info["origin"]
        if dirty:
            result["note"] = "The copy excludes uncommitted changes."
        return result


def _merge(ws, base, current, target, files):
    ours, theirs = (_tree(ws, ref) for ref in (current, target))
    pending = {name: change for name, change in files.items() if ours.get(name) != theirs.get(name)}
    if not pending:
        return current, []
    diff = _patch(ws, base, target, pending)
    with _index(ws, current) as env:
        args = ("apply", "--cached", "--3way", "--whitespace=nowarn")
        result = _git_input(ws, *args, data=diff, env=env)
        if result.returncode:
            conflicts = {row.split("\t", 1)[1] for row in _names(
                _checked(_git_input(ws, "ls-files", "--unmerged", "-z", env=env)))}
            for name in pending.keys() - conflicts:
                with _index(ws, current) as probe:
                    if _git_input(ws, *args, data=_patch(ws, base, target, [name]), env=probe).returncode:
                        conflicts.add(name)
            return current, sorted(conflicts or pending.keys())
        return _index_tree(ws, env), []


def _land(ws, base, target, files):
    if not files:
        return {}, []
    current = _capture(ws, records=files)
    merged, conflicts = _merge(ws, base, current, target, files)
    if conflicts:
        return {}, conflicts
    changes = _diff(ws, current, merged)
    if changes.keys() - files.keys():
        return {}, list(files)
    return changes, _apply(ws, current, merged, changes)


def land(ws, uid, owned):
    owned = _owned(owned)
    with _workspace(ws) as (ws, common):
        path, info = _copy_info(ws, common, uid)
        target = _capture(path, exclude=info["copied"], records=owned)
        files = _diff(ws, info["base"], target)
        outside = [name for name in files if not owns(name, owned)]
        if outside:
            return {"unit": uid, "status": "refused", "outside_owned": outside}
        changes, conflicts = _land(ws, info["base"], target, files)
        if conflicts:
            return {"unit": uid, "status": "conflict", "conflicts": conflicts}
        return {"unit": uid, "status": "landed", "files": changes}


def _discardable(path, name, copied):
    if name in copied:
        return copied[name] == _setup_fingerprint(path, name)
    file = PurePosixPath(name)
    return file.parent.name == "__pycache__" and file.suffix == ".pyc" and _regular(_file(path, name))


def close_copy(ws, uid, *, discard_ignored=False):
    """Remove the copy. Ignored files are never saved: other than setup files and .pyc they need discard_ignored."""
    with _workspace(ws) as (ws, common):
        path, info = _copy_info(ws, common, uid)
        tracked = _tracked(path)
        ignored = set(_others(path, "--ignored")) | {
            name for name in info["copied"].keys() - tracked.keys() if _file(path, name) is not None} | {
            name for name in _others(path) if not project_file(name)  # _capture leaves these out.
            and _setup_fingerprint(path, name) != _setup_fingerprint(ws, name)}
        ignored = [name for name in ignored if not _discardable(path, name, info["copied"])]
        if ignored and not discard_ignored:
            shown = ", ".join(sorted(ignored)[:10]) + (f" and {len(ignored) - 10} more" if len(ignored) > 10 else "")
            raise ValueError(f"Copy has ignored files that are not saved: {shown}. "
                             "Use --discard-ignored if they are only caches or build output.")
        head = commit(path, "HEAD")
        target = _capture(path, exclude=info["copied"])
        with _index(path) as env:
            _index_entries(path, env, tracked)
            index = _index_tree(path, env)
        result = {"unit": uid, "status": "closed", "path": str(path)}
        if head != info["base"] or _tree(ws, head) != _tree(ws, index) or index != target:
            # The backup must not pin the temporary project snapshot after the worktree goes away.
            parent = info.get("origin", head) if head == info["base"] else head
            if _tree(ws, head) != _tree(ws, index):
                parent = _save(ws, None, index, parent, state="index")
            ref = _ref(ws, "copy", uid)
            result.update(ref=ref, commit=_save(ws, ref, target, parent, state="copy"))
        _remove(ws, path)
        return result


def combine(ws, uids, checks, timeout):
    uids = list(uids)
    checks = [split_check(check if isinstance(check, str) else _command(check)) for check in checks]
    if not uids or len(uids) != len(set(uids)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Use distinct units and a positive timeout.")
    ws, common = _project(ws)
    root = _copy_path(ws, common, "combine").parent

    def remove():
        with _workspace(ws):
            _remove(ws, path)

    with tempfile.TemporaryDirectory(prefix=".quebee-combine-", dir=root) as directory, ExitStack() as cleanup:
        path = Path(directory) / "copy"
        with _workspace(ws) as (ws, common):
            sources = [_copy_info(ws, common, uid) for uid in uids]
            _tracked(ws)
            head = commit(ws, "HEAD")
            _tree(ws, head)
            _add(ws, path, head)
            cleanup.callback(remove)
            applied = {}
            for uid, (source, info) in zip(uids, sources):
                target = _capture(source, exclude=info["copied"])
                files = _diff(ws, info["base"], target)
                _, conflicts = _land(path, info["base"], target, files)
                if conflicts:
                    return {"status": "conflict", "checks": [], "conflicts": {
                        name: [prior for prior in applied if any(
                            owns(name, [other]) or owns(other, [name]) for other in applied[prior])] + [uid]
                        for name in conflicts}}
                applied[uid] = files
        _setup(ws, path)
        env = connect_ai.check_env(ws)
        results = [run_check(path, argv, timeout, env=env) for argv in checks]
        return {"status": "failed" if any(item["exit_code"] for item in results) else "passed",
                "units": uids, "checks": results}


def prune(ws, days=14, *, delete=False):
    if not math.isfinite(days) or days < 0:
        raise ValueError("Use a non-negative number of days.")
    cutoff = time.time() - days * 86400
    with _workspace(ws) as (ws, _):
        rows = git(ws, "for-each-ref", "--format=%(refname) %(objectname) %(creatordate:unix)", "refs/quebee/")
        old = {}
        for row in rows.decode().splitlines():
            ref, oid, *date = row.split()
            if date and int(date[0]) < cutoff:
                old[ref] = oid
        if delete:
            data = "".join(f"option no-deref\ndelete {ref} {oid}\n" for ref, oid in old.items())
            _checked(_git_input(ws, "update-ref", "--stdin", data=data.encode()))
        return {"status": "pruned" if delete else "listed", "refs": list(old)}


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    sub = parser.add_subparsers(dest="command", required=True)
    actions = dict(snapshot=snapshot, undo=undo, redo=undo, open=open_copy, land=land, close=close_copy,
                   combine=combine, prune=prune)
    for name in actions:
        cmd = sub.add_parser(name)
        cmd.add_argument("--workspace", default=argparse.SUPPRESS)
        cmd.add_argument("--format", choices=("text", "json"), default=argparse.SUPPRESS)
        if name in ("snapshot", "land"):
            cmd.add_argument("--owned", nargs="+", action="extend", required=True)
        if name in ("undo", "redo"):
            cmd.set_defaults(redo=name == "redo")
            cmd.add_argument("--force", action="store_true")
        if name == "close":
            cmd.add_argument("--discard-ignored", action="store_true")
        if name == "combine":
            cmd.add_argument("--unit", dest="uids", metavar="UNIT", action="append", required=True)
            cmd.add_argument("--check", dest="checks", metavar="CHECK", action="append", default=[])
            cmd.add_argument("--timeout", type=float, default=300)
        elif name == "prune":
            cmd.add_argument("--days", type=float, default=14)
            cmd.add_argument("--delete", action="store_true")
        else:
            cmd.add_argument("--unit", dest="uid", metavar="UNIT", required=True)
    args = parser.parse_args(argv)
    options = {key: value for key, value in vars(args).items() if key not in ("command", "workspace", "format")}
    try:
        result = actions[args.command](args.workspace, **options)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        if args.format == "json":
            print(json.dumps({"error": str(exc)}))
        else:
            print(" ".join(str(exc).splitlines()), file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(result))
    else:
        print(result["status"].capitalize() + ".")
        for key in ("path", "ref", "note"):
            if key in result:
                print(result[key])
        for key in ("files", "conflicts", "outside_owned", "ignored", "uncommitted", "refs"):
            for name in result.get(key, ()):
                label = key.replace("_", " ").capitalize()
                detail = result[key][name] if isinstance(result[key], dict) else None
                print(f"{label} {name!r}" + (f" {detail}" if detail else ""))
        for check in result.get("checks", ()):
            print(f"Exit {check['exit_code']} {shlex.join(check['argv'])}")
            if check.get("hidden"):
                print(check_hint(check))
            if check["output_tail"]:
                print(check["output_tail"])
    return int(result["status"] in ("failed", "refused", "conflict"))


if __name__ == "__main__":
    sys.exit(main())
