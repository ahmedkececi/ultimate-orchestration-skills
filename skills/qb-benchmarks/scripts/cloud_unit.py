"""Send an open unit to a cloud worker and check its patch locally."""

import argparse
from contextlib import nullcontext, suppress
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from urllib.parse import urlsplit

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import accounts
import codex_pool
import connect_ai
import read_quota
import receipt
import resolve_lanes as lanes
import unit
from catalogs import _configure_stdio, safe_output, write_atomic
from state_lock import state_lock


CLOUD = ".orchestration/cloud-units.json"
MAX_DIFF = 5 * 1024 * 1024
POOLS = {"codex": "codex", "claude": "claude", "agy": "gemini"}


class Refused(ValueError):
    pass


def clean(value):
    text = receipt.redact(value)
    return "".join(c if c.isprintable() else "?" for c in text[:300]) + ("..." if len(text) > 300 else "")


def run(ws, *argv, data=None, env=None, check=True, limit=MAX_DIFF):
    # Codex writes account details to error.log in its working directory. On Windows it can be codex.cmd.
    program = codex_pool._resolve_codex_bin(argv[0])
    workdir = TemporaryDirectory() if argv[:2] == ("codex", "cloud") else nullcontext(ws)
    with workdir as cwd, TemporaryFile(dir=ws / ".orchestration") as output:
        env = {**os.environ, "GIT_NO_LAZY_FETCH": "1", **(env or {})}
        if argv[0] == "codex":
            from run import worker_env, worker_hint
            env = worker_env(ws, "codex", env)
        else:
            env = connect_ai.check_env(ws, env)
        result = subprocess.run([program, *argv[1:]], cwd=cwd, env=env, timeout=120,
                                input=data, stdin=subprocess.DEVNULL if data is None else None,
                                stdout=output, stderr=subprocess.DEVNULL)
        if check and result.returncode:
            hint = ""
            if argv[0] == "codex":
                hint = " Check the login and the environment at chatgpt.com/codex." + worker_hint("codex", env)
            raise Refused(f"{argv[0]} {argv[1]} failed.{hint}")
        output.seek(0)
        raw = output.read(limit + 1)
    if len(raw) > limit:
        raise Refused("Diff or command output exceeds the size limit.")
    return result.returncode, raw


def git(ws, *args, **kwargs):
    return run(ws, "git", *args, **kwargs)[1]


def login(ws, account):
    if lanes._is_codex_account(account):
        homes = codex_pool.load_config(codex_pool.resolve_config_path(ws))["homes"]
        for home in homes:
            if codex_pool._account_key(home) == account:
                return {"CODEX_HOME": home["path"]}
    elif accounts.named(account):
        entry = accounts.find(ws, account)
        if entry:
            return accounts.login_env(ws, account.partition(":")[0], entry)
    elif account in POOLS.values():
        return {}
    raise Refused("Reserved account is missing.")


def records(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def save(path, uid, row):
    with state_lock(path):
        rows = records(path)
        if row is None:
            del rows[uid]
        else:
            rows[uid] = row
        write_atomic(path, json.dumps(rows, indent=2) + "\n")


def open_unit(ws, uid, runner, events=("started",)):
    path = safe_output(ws, unit.LOG)
    with state_lock(path):
        item = unit.load_units(path).get(uid)
    if not item or item["event"] not in events:
        raise Refused("Use an open unit from unit.py start.")
    lane = item["lane"]
    if lane["pool"] != POOLS[runner] or "connection" in lane:
        raise Refused(f"Use a {POOLS[runner]} pool unit for {runner}.")
    state = safe_output(ws, lanes.WORKSPACE_STATE)
    with state_lock(state):
        snap, skipped = unit.burn_snapshot(state, uid, datetime.now(timezone.utc))
    if skipped == "burn expired" and item["event"] == "launched":
        # The remote task already ran. Its result can outlive the burn snapshot.
        return item, snap
    if (skipped or (snap.get("started_at") and "launched_at" not in item)
            or snap.get("finished_at") or snap["pool"] != item["account"]):
        raise Refused("Use a live, unused reservation.")
    return item, snap


def tracking(ws, ref):
    remote, sep, branch = ref.partition("/")
    if (not sep or not branch or remote.startswith("-") or branch.startswith("-")
            or remote not in git(ws, "remote").decode().splitlines()):
        raise Refused("Use REMOTE/BRANCH.")
    git(ws, "check-ref-format", "refs/remotes/" + ref)
    return remote, branch


def tip(ws, ref):
    return git(ws, "rev-parse", "--verify", "--end-of-options", f"refs/remotes/{ref}^{{commit}}").strip().decode()


def source(ws, item, branch):
    if branch is None:
        upstream = git(ws, "rev-parse", "--symbolic-full-name", "@{upstream}", check=False).decode().strip()
        if not upstream.startswith("refs/remotes/"):
            raise Refused("No remote upstream. Set --branch REMOTE/BRANCH.")
        branch = upstream.removeprefix("refs/remotes/")
    elif branch.partition("/")[0] not in git(ws, "remote").decode().splitlines():
        branch = "origin/" + branch
    remote, name = tracking(ws, branch)
    head = tip(ws, branch)
    if run(ws, "git", "merge-base", "--is-ancestor", item["base"], head, check=False)[0]:
        raise Refused("The fetched branch does not contain the unit base. Push and fetch first.")
    common = git(ws, "merge-base", "HEAD", head).strip().decode()
    if git(ws, "--literal-pathspecs", "diff", "--no-ext-diff", "--no-renames", "--name-only",
           "--ignore-submodules=none", common, "HEAD", "--", *item["owned"]):
        raise Refused("Push changes in the owned paths first.")
    url = git(ws, "remote", "get-url", remote).decode().strip()
    repo = url.split("?", 1)[0].split("#", 1)[0].rsplit("@", 1)[-1]
    return repo, remote, name


def require_clean(ws, item):
    if not item["owned"]:
        raise Refused("Reserve paths with --owns first.")
    if git(ws, "--literal-pathspecs", "status", "--porcelain", "--untracked-files=all",
           "--ignore-submodules=none", "--", *item["owned"]):
        raise Refused("Commit or put aside local changes in the owned paths first.")


def launch(ws, path, args, prior):
    uid, runner = args.unit, args.runner
    if prior:
        if prior["state"] != "submitting":
            raise Refused("Already submitted. Use status.")
        print("Submission interrupted. A task may already be running. Check the provider page first.")
        if runner != "codex" or not args.again:
            raise Refused("Use --again only if another submission is needed.")
    item, snap = open_unit(ws, uid, runner)
    try:
        lanes.require_reserved_start(ws, uid, snap)
    except ValueError as error:
        raise Refused(str(error)) from error
    require_clean(ws, item)
    repo, remote, branch = source(ws, item, args.branch)
    env = login(ws, item["account"])
    prompt = (ws / args.prompt_file).read_text(encoding="utf-8-sig")
    prompt += "\n\nOwned paths: " + json.dumps(item["owned"], ensure_ascii=False)
    prompt += ". Change nothing else. Do not open a pull request, merge or publish."
    row = {"runner": runner, "account": item["account"], "branch": branch}
    print(f"Repository: {clean(repo)}  Branch: {clean(branch)}  Provider: {runner}")
    if runner != "codex":
        git(ws, "check-ref-format", f"refs/heads/quebee/{uid}")
        prompt += f" Push only to branch quebee/{uid}."
        row.update(state="waiting", remote=remote)
        cmd = [runner, "--cloud" if runner == "claude" else "--remote-agent", prompt]
        from run import OWN_KEYS, worker_env
        child = worker_env(ws, runner, {**os.environ, **env})
        remove = [name for names in OWN_KEYS.values() for name in names if name in os.environ and name not in child]
        if remove:
            cmd = ["env", *(part for name in remove for part in ("-u", name)), *cmd]
        prefix = "".join(f"{key}={shlex.quote(value)} " for key, value in env.items())
        command = prefix + shlex.join(cmd)
        if receipt.redact(command) != command or any(not c.isprintable() and c not in "\n\t" for c in command):
            raise Refused("Remove credentials and control characters before printing the command.")
        save(path, uid, row)
        print(command)
        return
    preview = receipt.redact(prompt)
    print(f"Environment: {clean(args.env)}\n" + "".join(
        c if c.isprintable() or c in "\n\t" else "?" for c in preview), flush=True)
    if not args.yes:
        raise Refused("Review the repository and prompt, then repeat with --yes.")
    # codex.cmd on Windows passes its arguments through a shell. The prompt goes to standard input.
    if not args.env or args.env.startswith("-") or re.search(r'[&|<>^%"!\x00-\x1f]', args.env + branch):
        raise Refused("Invalid environment or branch.")
    row.update(state="submitting")
    save(path, uid, row)
    _, raw = run(ws, "codex", "cloud", "exec", "--env", args.env, "--branch", branch, "-",
                 data=prompt.encode(), env=env, limit=4096)
    address = raw.decode().strip()
    url = urlsplit(address)
    task = url.path.rstrip("/").rsplit("/", 1)[-1]
    if (url.scheme != "https" or not url.hostname or any(c.isspace() for c in address)
            or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,199}", task) or receipt.redact(task) != task):
        raise Refused("Missing task URL. Check the provider page before retrying.")
    row.update(state="submitted", task=task)
    save(path, uid, row)
    print(f"Submitted {clean(uid)}: {clean(task)}")
    return True


def status(ws, row):
    if row["state"] != "submitted":
        return row["state"]
    with suppress(OSError, ValueError, codex_pool.PoolError, subprocess.TimeoutExpired):
        if row["runner"] != "codex":
            return "ready" if tip(ws, row["ref"]) else "unknown"
        code, raw = run(ws, "codex", "cloud", "status", row["task"], env=login(ws, row["account"]),
                        check=False, limit=4096)
        match = re.fullmatch(r"\[(READY|PENDING|APPLIED|ERROR)\] ([^\r\n]+)\r?\n?", raw.decode())
        if match and match[2].isprintable() and (match[1] == "READY") == (code == 0):
            return match[1].lower()
    return "unknown"


def show(ws, rows, as_json):
    result = []
    for uid, row in rows.items():
        entry = {"unit": clean(uid), "runner": row["runner"], "state": status(ws, row)}
        for field in ("task", "ref"):
            if row.get(field):
                entry[field] = clean(row[field])
        if row.get("remote"):
            entry["fetch"] = shlex.join(["git", "fetch", clean(row["remote"])])
        result.append(entry)
        if not as_json:
            print(" ".join(entry.values()))
    if as_json:
        print(json.dumps(result, indent=2))


def safe_path(ws, name, owned, links):
    parts = name.split("/")
    if (not receipt.owns(name, owned) or "\\" in name or ":" in name or not name.isprintable()
            or parts[0].casefold() == ".orchestration"):
        return False
    path = Path()
    for part in parts:
        if part in ("", ".", "..") or part.rstrip(" .").casefold() == ".git":
            return False
        path /= part
        if path in links or (ws / path).is_symlink():
            return False
    return True


def check_patch(ws, patch, owned):
    if b"\0" in patch or re.search(rb"(?m)^(GIT binary patch|Binary files )", patch):
        raise Refused("Binary changes are not allowed.")
    if re.search(rb'(?m)^(?:diff --git |--- |\+\+\+ )"?(?:/(?!dev/null(?:\s|$))|\.\./|[A-Za-z]:)', patch):
        raise Refused("Absolute and parent paths are not allowed.")
    for mode in re.findall(rb"(?m)^(?:(?:new|old|new file|deleted file) mode|index \S+)[ \t]+(\S+)", patch):
        if mode not in (b"100644", b"100755"):
            raise Refused("Symlink, submodule or unsupported file mode.")
    # Use Git's own path decoding and strip count for inspection and application.
    stats = b"".join(git(ws, "apply", "-p1", "--numstat", "-z", *flags, data=patch) for flags in ((), ("-R",)))
    links = {Path(os.fsdecode(entry.split(b"\t", 1)[1])) for entry in git(ws, "ls-files", "--stage", "-z").split(b"\0")
             if entry.startswith((b"120000 ", b"160000 "))}
    names = set()
    for entry in stats.split(b"\0")[:-1]:
        added, removed, raw = entry.split(b"\t", 2)
        if b"-" in (added, removed):
            raise Refused("Binary changes are not allowed.")
        names.add(os.fsdecode(raw))
    bad = [clean(name) for name in sorted(names) if not safe_path(ws, name, owned, links)]
    if bad:
        raise Refused("Unsafe or unowned paths:\n" + "\n".join(bad))
    if re.search(rb"(?m)^(?:rename |copy )", patch):
        raise Refused("Send renames and copies as separate file changes.")
    git(ws, "apply", "-p1", "--check", data=patch)


def fetch(ws, path, uid, row):
    if row["state"] == "applied":
        raise Refused("Already applied.")
    item, _ = open_unit(ws, uid, row["runner"], ("started", "launched"))
    require_clean(ws, item)
    if status(ws, row) != "ready":
        raise Refused("Result is not ready. Check status and fetch any remote branch first.")
    if row["runner"] == "codex":
        _, patch = run(ws, "codex", "cloud", "diff", row["task"], env=login(ws, row["account"]))
    else:
        head = tip(ws, row["ref"])
        upstream = tip(ws, row.get("source", row["remote"] + "/" + row["branch"]))
        base = git(ws, "merge-base", upstream, head).strip().decode()
        patch = git(ws, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--no-color",
                    "--ignore-submodules=none", "--src-prefix=a/", "--dst-prefix=b/", base, head, "--")
    check_patch(ws, patch, item["owned"])
    git(ws, "apply", "-p1", data=patch)
    save(path, uid, dict(row, state="applied"))
    lanes.mark_unit_finished(ws / lanes.WORKSPACE_STATE, unit=uid, skip_expired=True)
    print("Review the changes, then replace CHECK with a local command:")
    print(shlex.join(["python3", "-I", "-B", str(Path(unit.__file__).resolve()), "finish",
                      "--unit", uid, "--result", "accepted", "--check", "CHECK"]))


def dispatch(ws, args):
    path = safe_output(ws, CLOUD)
    uid = args.unit
    if uid:
        receipt.receipt_path(ws, uid)
    if args.command == "status":
        rows = records(path)
        if uid and uid not in rows:
            raise Refused("Unknown cloud unit.")
        show(ws, {uid: rows[uid]} if uid else rows, args.json)
        return
    began = False
    with state_lock(path.with_name("unit-" + uid)):
        row = records(path).get(uid)
        if args.command == "forget":
            if not row:
                raise Refused("Unknown cloud unit.")
            save(path, uid, None)
            print("Removed local record. The task continues until stopped on the provider page.")
            return
        if Path(os.fsdecode(git(ws, "rev-parse", "--show-toplevel")).rstrip("\n")).resolve() != ws:
            raise Refused("Use the Git repository root.")
        if args.command in ("submit", "command"):
            began = launch(ws, path, args, row)
        elif not row:
            raise Refused("Unknown cloud unit.")
        elif args.command == "attach":
            if row["state"] != "waiting":
                raise Refused("Unit is not waiting for a branch.")
            remote, _ = tracking(ws, args.ref)
            save(path, uid, dict(row, state="submitted", ref=args.ref, remote=remote,
                                 source=row["remote"] + "/" + row["branch"]))
            began = True
            print(shlex.join(["git", "fetch", clean(remote)]))
        else:
            fetch(ws, path, uid, row)
        if began:
            unit.save_launch(ws, uid, {"runner": records(path)[uid]["runner"]}, submitted=True)


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path("."))
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("submit", "command", "attach", "status", "fetch", "forget"):
        sub = commands.add_parser(name, allow_abbrev=False)
        sub.add_argument("--workspace", type=Path, default=argparse.SUPPRESS)
        sub.add_argument("--unit", required=name != "status")
        if name in ("submit", "command"):
            sub.add_argument("--prompt-file", type=Path, required=True)
            sub.add_argument("--branch")
        if name == "submit":
            sub.set_defaults(runner="codex")
            sub.add_argument("--env", required=True)
            sub.add_argument("--yes", action="store_true")
            sub.add_argument("--again", action="store_true")
        elif name == "command":
            sub.add_argument("--runner", choices=("claude", "agy"), required=True)
        elif name == "attach":
            sub.add_argument("--ref", required=True)
        elif name == "status":
            sub.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        dispatch(args.workspace.resolve(), args)
    except Refused as error:
        print(error, file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired, codex_pool.PoolError,
            read_quota.QuotaError):
        print("Cloud operation failed. Check local state, login and client setup.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
