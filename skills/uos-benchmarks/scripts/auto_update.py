"""Update installed UOS skills without a step for the user, and say what is left to do afterwards.

A new release is downloaded in the background, checked against the signing key that came with the
installed version, and installed when the next session starts and no work is open. `install.sh` keeps
a backup. If the new version does not run, the old one is put back.
Turn it off with `auto_update.py off` or ORCHESTRATION_NO_AUTO_UPDATE=1.
"""

import argparse
from contextlib import contextmanager, suppress
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import check_updates  # noqa: E402
from resolve_lanes import _write_json_atomic, format_iso_precise, parse_iso_utc  # noqa: E402
from state_lock import file_mutex  # noqa: E402


SKILLS = Path(__file__).resolve().parents[2]
REFERENCES = Path(__file__).resolve().parents[1] / "references"
SIGNERS, NEWS = REFERENCES / "release-signers", REFERENCES / "whats-new.json"
SIGNER, NAMESPACE = "uos-release", "uos-release"
DOWNLOADS = f"https://github.com/{check_updates.DEFAULT_REPO}/releases/download"
# Skills that existed when this version was made. A name outside this list is new in the release.
KNOWN = ("uos-add-provider", "uos-astra", "uos-awake", "uos-benchmarks", "uos-close", "uos-fable", "uos-memory", "uos-neon",
         "uos-opus", "uos-overnight", "uos-panel", "uos-protect", "uos-sol", "uos-update")
MANAGERS = ("astra", "fable", "neon", "opus", "sol")
# The panel in 4.6.0 and 4.6.1 was missing from fingerprints written by earlier updaters.
PANEL_SHA256 = "ee5fec327734a708c95f627042e6355f379002b7c5e86608cee325c3fc4b7e42"
MAX_DOWNLOAD = 30 * 1024 * 1024
MAX_UNPACKED = 120 * 1024 * 1024
RETRY = timedelta(hours=6)
FORGOTTEN_UNIT = timedelta(days=3)
MAX_NOTICES = 3
QUIET = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
# CREATE_NO_WINDOW instead of DETACHED_PROCESS, or each program that the installer starts opens a console window.
DETACHED = ({"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
            if os.name == "nt" else {"start_new_session": True})
PLUGIN, SOURCE, WORKTREE, LINKED = "plugin", "source", "worktree", "linked"
REASONS = {
    PLUGIN: "Claude Code updates plugins itself",
    SOURCE: "this is a source checkout",
    WORKTREE: "this is a linked Git worktree",
    LINKED: "a skill folder is a link",
    "off": "automatic updates are off",
    "unsigned": "this version has no signing key",
    "tools": "sh or ssh-keygen is missing" + (". Install Git for Windows" if os.name == "nt" else ""),
    "edited": "installed skill files are not the released ones, for example after a change by hand",
    "failed": "this release did not install or run here",
}


def tools():
    """Return (sh, ssh-keygen, environment), or None.

    On Windows both come from Git for Windows. Its tools go first on PATH, because Windows has its own `find` and
    `sort`. Only absolute PATH entries count, so a file in the project cannot take the place of a tool.
    """
    if os.name != "nt":
        found = shutil.which("sh"), shutil.which("ssh-keygen")
        return (*found, dict(os.environ)) if all(found) else None
    folders = [Path(p) for p in os.environ.get("PATH", "").split(os.pathsep) if p and Path(p).is_absolute()]
    roots = [parent for folder in folders if (folder / "git.exe").is_file() for parent in folder.parents]
    for variable, rest in (("ProgramFiles", "Git"), ("LOCALAPPDATA", "Programs/Git")):
        if os.environ.get(variable):
            roots.append(Path(os.environ[variable]) / rest)
    for root in roots:
        programs = root / "usr" / "bin"
        if (programs / "sh.exe").is_file() and (programs / "ssh-keygen.exe").is_file():
            path = os.pathsep.join([str(programs), str(root / "mingw64" / "bin"), os.environ.get("PATH", "")])
            return str(programs / "sh.exe"), str(programs / "ssh-keygen.exe"), {**os.environ, "PATH": path}
    return None


def home(skills=SKILLS):
    return skills.parent / "skill-backups" / "auto-update"


def load_state(skills=SKILLS):
    return check_updates.read_mapping(home(skills) / "state.json", encoding="utf-8")


def save_state(state, skills=SKILLS):
    folder = home(skills)
    if folder.is_symlink() or folder.parent.is_symlink():
        raise OSError("Refusing a linked skill-backups folder")
    folder.mkdir(parents=True, exist_ok=True)
    ignore = folder / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")  # Local to this computer, so keep it out of the project's Git.
    _write_json_atomic(folder / "state.json", state)


@contextmanager
def _change_state(skills, **lock_options):
    """Merge changes under a short lock. Downloads and the installer run outside it."""
    with file_mutex(home(skills) / ".lock", **lock_options):
        state = load_state(skills)
        yield state
        save_state(state, skills)


def version_of(skills=SKILLS):
    return check_updates.read_installed_version(script_dir=skills / "uos-benchmarks" / "scripts")


def newer(left, right):
    left, right = check_updates.parse_semver(left), check_updates.parse_semver(right)
    return bool(left and right and left > right)


def installed(skills=SKILLS):
    return sorted(p.name for p in skills.iterdir() if p.name in KNOWN and (p / "SKILL.md").is_file())


def fingerprint(skills=SKILLS, names=None, hashes=None):
    digest = hashlib.sha256()
    for name in installed(skills) if names is None else sorted(names):
        single = hashlib.sha256()
        for path in sorted((skills / name).rglob("*")):
            if "__pycache__" in path.parts or path.name == ".DS_Store" or not path.is_file():
                continue
            entry = path.relative_to(skills).as_posix().encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest()
            digest.update(entry)
            single.update(entry)
        if hashes is not None:
            hashes[name] = single.hexdigest()
    return digest.hexdigest()


def record(version, skills=SKILLS, names=None):
    """Keep the installed names with the hashes because a newer updater may know more skills."""
    names = installed(skills) if names is None else sorted(names)
    hashes = {}
    return {"version": version, "sha256": fingerprint(skills, names, hashes), "skills": names, "hashes": hashes}


def _texts(folder):
    """Its text files with the same line ends everywhere. Git can rewrite those, and nobody edits an icon by hand."""
    found = {}
    for path in sorted(folder.rglob("*")):
        if "__pycache__" not in path.parts and path.name != ".DS_Store" and path.is_file():
            data = path.read_bytes()
            if b"\0" not in data:
                found[path.relative_to(folder).as_posix()] = data.replace(b"\r\n", b"\n")
    return found


def _unverified(version, skills=SKILLS):
    """The record of an install that UOS did not make itself. An edit can be older than the first session, so only
    skills that still equal their local source count as original. The next download compares the others."""
    hashes = {}
    fingerprint(skills, None, hashes)
    return {"version": version, "sha256": fingerprint(skills, []), "skills": [],
            "hashes": {name: digest for name, digest in hashes.items() if _original(skills, name, digest)}}


def _native(path):
    """A path that install.sh wrote. In Git for Windows it has the form /c/folder."""
    if os.name != "nt" or not path.startswith("/") or not (found := tools()):
        return Path(path)
    result = subprocess.run([found[0], "-c", 'cygpath -m -l -- "$1"', "sh", path], env=found[2],
                            stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8")
    return Path(result.stdout.strip() or path)


def _original(skills, name, digest):
    """Whether a skill still equals a local source that install.sh used. A source can also be gone or newer by now."""
    backups = home(skills).parent / "by-target" / skills.name
    for manifest in sorted(backups.glob("[0-9]*/manifest"), reverse=True):
        lines = manifest.read_text(encoding="utf-8").splitlines()
        if len(lines) < 2 or not lines[0].startswith("target=") or not lines[1].startswith("source="):
            continue
        if _native(lines[0][7:]) == skills:
            source = _native(lines[1][7:]) / "skills"
            if (source.is_absolute() and source.resolve() != skills.resolve() and (source / name / "SKILL.md").is_file()
                    and fingerprint(source, [name]) == digest):
                return True
    return False


def edited(known, skills=SKILLS, pending=None):
    """Whether a skill differs from its release. `pending` collects those that only a download can tell."""
    if known.get("version") != version_of(skills):
        known = {"sha256": fingerprint(skills, []), "skills": []}
    current = installed(skills)
    names = known.get("skills")
    if not isinstance(names, list):
        if known.get("sha256") == fingerprint(skills, current):
            return False
        names = [n for n in current if n != "uos-panel"]
    hashes = known.get("hashes", {})
    removed = set(names) - set(current)
    if removed and hashes:
        if (any((skills / name).exists() for name in removed)
                or any(hashes.get(name) != fingerprint(skills, [name]) for name in set(names) & set(current))):
            return True
    elif known.get("sha256") != fingerprint(skills, names):
        return True
    for name in set(current) - set(names):
        digest = fingerprint(skills, [name])
        if name == "uos-panel" and digest == PANEL_SHA256:
            continue
        if name in hashes:
            if hashes[name] != digest:
                return True
        elif not _original(skills, name, digest):
            if pending is None:
                return True
            pending.append(name)
    return False


def _repository(skills):
    return next((p for p in skills.parents if (p / ".git").exists()), None)


def placement(skills=SKILLS):
    """Name an install that something else owns, or None."""
    parts = skills.parts
    if any(parts[i:i + 2] == (".claude", "plugins") for i in range(len(parts))):
        return PLUGIN
    if (skills.parent / ".claude-plugin" / "plugin.json").is_file():
        return SOURCE
    repository = _repository(skills)
    if repository and (repository / ".git").is_file():
        return WORKTREE
    if skills.is_symlink() or any((skills / name).is_symlink() for name in installed(skills)):
        return LINKED
    return None


def blocker(state, skills=SKILLS, signers=SIGNERS, pending=None):
    """Return why this install cannot update itself, or None."""
    owner = placement(skills)
    if owner:
        return owner
    if state.get("off") or check_updates.enabled("ORCHESTRATION_NO_AUTO_UPDATE"):
        return "off"
    if not signers.is_file():
        return "unsigned"
    if not tools():
        return "tools"
    return "edited" if edited(state.get("fingerprint", {}), skills, pending) else None


def open_work(workspace, now=None):
    """Return what is still going on in one project, or None. Anything unreadable counts as work."""
    import manager_lock
    from markdown_blocks import strip_fenced_code_blocks
    from unit import load_units

    now = now or datetime.now(timezone.utc)
    folder = Path(workspace) / ".orchestration"
    if not folder.is_dir():
        return None
    try:
        if manager_lock.get_status(workspace, now=now)["active"]:
            return "a manager session is active"
        checkpoint = folder / "orchestration-checkpoint.md"
        if checkpoint.is_file():
            text = strip_fenced_code_blocks(checkpoint.read_text(encoding="utf-8-sig", errors="replace"))
            if re.search(r"^\s*[-*]\s*\*\*AUTONOMOUS ACTIVE\*\*", text, re.MULTILINE):
                return "unattended work is active"
        for uid, item in load_units(folder / "units.jsonl").items():
            if item["event"] != "closed" and now - parse_iso_utc(item["time"]) < FORGOTTEN_UNIT:
                return f"unit {uid} is open"
    except (OSError, ValueError, KeyError, TypeError, manager_lock.LockError) as exc:
        return f"the work records cannot be read ({type(exc).__name__})"
    return None


def busy(state):
    return next(filter(None, map(open_work, state.get("workspaces", []))), None)


class _HttpsOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlparse(newurl)
        host = (target.hostname or "").lower()
        if target.scheme != "https" or not (host == "github.com" or host.endswith(".githubusercontent.com")):
            raise ValueError(f"Refusing redirect to {host!r}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url):
    request = Request(url, headers={"User-Agent": "ultimate-orchestration-skills-update-check"})
    with build_opener(_HttpsOnly()).open(request, timeout=30) as response:
        data = response.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise ValueError("The download is too large")
    return data


def verify(sums, signature, archive, version, signers=SIGNERS):
    """The signature covers SHA256SUMS, which names the version and the archive's hash."""
    _, keygen, env = tools()
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "SHA256SUMS.sig"
        path.write_bytes(signature)
        result = subprocess.run(
            [keygen, "-Y", "verify", "-f", signers.as_posix(), "-I", SIGNER, "-n", NAMESPACE, "-s", path.as_posix()],
            input=sums, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
    if result.returncode:
        raise ValueError("The release signature is not valid")
    if sums.decode("ascii").split() != [hashlib.sha256(archive).hexdigest(), f"uos-{version}.tar.gz"]:
        raise ValueError("The archive does not match its signed SHA-256")


def unpack(archive, version, target):
    name = f"uos-{version}"
    with gzip.GzipFile(fileobj=io.BytesIO(archive)) as stream:
        data = stream.read(MAX_UNPACKED + 1)
    if len(data) > MAX_UNPACKED:
        raise ValueError("The archive is too large")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as bundle:
        for member in bundle.getmembers():
            parts = member.name.split("/")
            if (parts[0] != name or ".." in parts or ".git" in parts or "\\" in member.name or ":" in member.name
                    or not (member.isfile() or member.isdir())):
                raise ValueError(f"Unsafe archive member: {member.name!r}")
            member.mode &= 0o755
        bundle.extractall(target)
    root = Path(target) / name
    if version_of(root / "skills") != version:
        raise ValueError("The archive holds another version")
    return root


def runs(skills):
    """Start the scripts every session needs. Uses an empty project, so nothing is written."""
    scripts = skills / "uos-benchmarks" / "scripts"
    env = {**os.environ, "ORCHESTRATION_NO_UPDATE_CHECK": "1", "ORCHESTRATION_NO_AUTO_UPDATE": "1"}
    env["ORCHESTRATION_UPDATE_SMOKE"] = "1"
    with tempfile.TemporaryDirectory() as folder:
        for script, args in (("orchestration_hook.py", ["--client", "claude", "--event", "session-start"]),
                             ("resolve_lanes.py", ["--help"]), ("session_audit.py", ["--help"])):
            try:
                result = subprocess.run([sys.executable, "-I", "-B", str(scripts / script), *args], env=env,
                                        input=json.dumps({"cwd": folder}).encode(), stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, timeout=20)
            except (OSError, subprocess.TimeoutExpired):
                return False
            if result.returncode:
                return False
    return True


def wanted(release, skills=SKILLS):
    """Keep the installed set and add helpers that are new in this release for the installed managers."""
    names = installed(skills)
    shell, _, env = tools()
    for manager in MANAGERS:
        if f"uos-{manager}" not in names:
            continue
        plan = subprocess.run(
            [shell, (release / "install.sh").as_posix(), "--source", release.as_posix(), "--dir", skills.as_posix(),
             "--preset", manager, "--dry-run"], env=env, stdin=subprocess.DEVNULL, capture_output=True,
            text=True, encoding="utf-8", timeout=60)
        if plan.returncode:
            raise ValueError("The new installer refused this folder")
        for name in re.findall(r"^  - ([a-z0-9-]+)$", plan.stdout, re.MULTILINE):
            if name not in names and name not in KNOWN:
                names.append(name)
    return names


def _release(version, signers, fetch, temporary):
    base = f"{DOWNLOADS}/v{version}"
    sums, signature = fetch(f"{base}/SHA256SUMS"), fetch(f"{base}/SHA256SUMS.sig")
    archive = fetch(f"{base}/uos-{version}.tar.gz")
    verify(sums, signature, archive, version, signers)
    return unpack(archive, version, temporary)


def stage(version, skills=SKILLS, signers=SIGNERS, fetch=download):
    """Download, verify and try a release. Nothing in the skills folder changes."""
    folder = home(skills)
    with file_mutex(folder / ".stage.lock", timeout_sec=0.2):
        pending = []
        state = load_state(skills)
        reason = blocker(state, skills, signers, pending)
        if reason or not newer(version, version_of(skills)) or (not pending and state.get("staged") == version):
            return reason
        with _change_state(skills) as state:
            state["attempt"] = {"version": version, "time": format_iso_precise(datetime.now(timezone.utc))}
        try:
            with tempfile.TemporaryDirectory(dir=folder) as temporary:
                release = _release(version, signers, fetch, temporary)
                if pending:
                    # Only the background download may need a second signed release for an older addition.
                    source, here = release / "skills", {n: _texts(skills / n) for n in pending}
                    if any(here[n] != _texts(source / n) for n in pending):
                        source = _release(version_of(skills), signers, fetch, temporary) / "skills"
                    hashes = {n: fingerprint(skills if here[n] == _texts(source / n) else source, [n]) for n in pending}
                    with _change_state(skills) as state:
                        if state.get("fingerprint", {}).get("version") != version_of(skills):
                            state["fingerprint"] = _unverified(version_of(skills), skills)
                        state["fingerprint"].setdefault("hashes", {}).update(hashes)
                    if edited(state["fingerprint"], skills):
                        return "edited"
                if not runs(release / "skills"):
                    raise ValueError("The new version does not run on this computer")
                names = wanted(release, skills)
                shutil.rmtree(folder / "staged", ignore_errors=True)
                os.replace(release, folder / "staged")
        except Exception as exc:
            with _change_state(skills) as state:
                state["attempt"]["error"] = str(exc)[:160]
            raise
        with _change_state(skills) as state:
            state.update(staged=version, skills=names)
    return None


def _installer(folder, *args):
    shell, _, env = tools()
    return subprocess.Popen([shell, (folder / "staged" / "install.sh").as_posix(), *args], env=env,
                            cwd=folder, **QUIET, **DETACHED)


def _remove_new(target, source):
    """Undo only the new release's files, keeping any local additions or edits."""
    if target.is_symlink():
        return
    if source.is_dir():
        for child in source.iterdir():
            _remove_new(target / child.name, child)
        with suppress(OSError):
            target.rmdir()
    elif target.is_file() and target.read_bytes() == source.read_bytes():
        target.unlink()


def apply(skills=SKILLS, signers=SIGNERS, wait=5.0):
    """Install the staged release. Return the new version, or None when it has to wait."""
    folder = home(skills)
    with file_mutex(folder / ".stage.lock", timeout_sec=0):
        state = load_state(skills)
        version, old = state.get("staged"), version_of(skills)
        upgrade = newer(version, old)
        if version and not upgrade:
            with _change_state(skills) as state:
                state.pop("staged")
            shutil.rmtree(folder / "staged", ignore_errors=True)
            return None
        if (not upgrade or version in state.get("failed", []) or blocker(state, skills, signers)
                or version_of(folder / "staged" / "skills") != version):
            return None
        names = [name for name in state.get("skills", []) if re.fullmatch(r"uos-[a-z0-9-]+", name)]
        before = installed(skills)
        if sorted(n for n in names if n in KNOWN) != before:
            names = wanted(folder / "staged", skills)
            if before != installed(skills) or edited(state.get("fingerprint", {}), skills):
                return None
        # A client may stop its hook early. The installer runs on its own, so it is never cut in half.
        with file_mutex(folder / ".lock", timeout_sec=0.2):
            state = load_state(skills)
            if state.get("off") or busy(state):
                return None
            existing = [name for name in names if (skills / name).exists() or (skills / name).is_symlink()]
            child = _installer(folder, "--source", (folder / "staged").as_posix(), "--dir", skills.as_posix(),
                               "--skills", " ".join(names), "--ref", f"v{version}")
        try:
            code = child.wait(wait)
        except subprocess.TimeoutExpired:
            return None
        if code == 0 and version_of(skills) == version and runs(skills):
            known = record(version, skills, names)
            with _change_state(skills) as state:
                state.pop("staged", None)
                state["from"] = old
                state["fingerprint"] = known
            shutil.rmtree(folder / "staged", ignore_errors=True)
            return version
        if version_of(skills) != old:
            rollback = _installer(folder, "--rollback", "--dir", skills.as_posix(), "--skills", " ".join(existing))
            if rollback.wait() == 0:
                for name in set(names) - set(existing):
                    _remove_new(skills / name, folder / "staged" / "skills" / name)
        with _change_state(skills) as state:
            state["failed"] = [*state.get("failed", []), version][-10:]
            state.pop("staged", None)
    return None


def _spawn_stage(version):
    subprocess.Popen([sys.executable, "-I", "-B", str(Path(__file__).resolve()), "stage", version], **QUIET, **DETACHED)


def remember(workspace, skills=SKILLS):
    """Note this project and the files as installed, so that later checks can see open work and hand edits."""
    here = str(Path(workspace).resolve())
    with file_mutex(home(skills) / ".lock", timeout_sec=0.2):
        state = load_state(skills)
        known = [w for w in state.get("workspaces", []) if (Path(w) / ".orchestration").is_dir()]
        if here not in known:
            known.append(here)
        version = version_of(skills)
        if state.get("fingerprint", {}).get("version") != version:
            state["fingerprint"] = _unverified(version, skills)
        elif known == state.get("workspaces"):
            return
        state["workspaces"] = known
        save_state(state, skills)


def follow(report, workspace, skills=SKILLS, spawn=_spawn_stage, signers=SIGNERS):
    """Turn an update check into the next automatic step. Return the sentence for the manager."""
    latest = report.get("latest_version")
    if not report.get("update_available"):
        return None
    state = load_state(skills)
    pending = []
    reason = "failed" if latest in state.get("failed", []) else blocker(state, skills, signers, pending)
    if reason in (SOURCE, WORKTREE):
        return report.get("notice")
    if reason:
        return f"{report['notice']} It was not installed automatically: {REASONS[reason]}."
    if not pending and state.get("staged") == latest:
        waiting = busy(state)
        return (f"[Update ready] UOS v{latest} is downloaded and verified. It installs itself when the next session "
                f"starts{f' and no work is open (now: {waiting})' if waiting else ''}. Nothing to do.")
    attempt = state.get("attempt", {})
    same = attempt.get("version") == latest
    recent = same and timedelta(0) <= datetime.now(timezone.utc) - parse_iso_utc(attempt["time"]) < RETRY
    if not recent:
        spawn(latest)
    if same and attempt.get("error"):
        return f"{report['notice']} The automatic download failed ({attempt['error']}) and is tried again later."
    return f"[Update] UOS v{latest} is being downloaded. It installs itself when a later session starts. Nothing to do."


def _hook_events(data, client):
    """Yield (event, hook) for each of our hooks in a client's hook file."""
    groups = [data.get("hooks")] if client == "codex" else list(data.values())
    for group in groups:
        for event, entries in (group.items() if isinstance(group, dict) else ()):
            for entry in entries if isinstance(entries, list) else ():
                for hook in entry.get("hooks", [entry]) if isinstance(entry, dict) else ():
                    command = hook.get("command") if isinstance(hook, dict) else None
                    if isinstance(command, str) and "orchestration_hook.py" in command:
                        yield event, hook


# Lifecycle additions: client, file, client event, hook event.
NEW_HOOKS = (
    ("codex", Path(".codex") / "hooks.json", "Stop", "stop"),
    ("codex", Path(".codex") / "hooks.json", "PostToolUse", "post-tool-use"),
    ("codex", Path(".codex") / "hooks.json", "PermissionRequest", "permission-request"),
    ("antigravity", Path(".agents") / "hooks.json", "PreInvocation", "user-prompt-submit"),
    ("antigravity", Path(".agents") / "hooks.json", "Stop", "stop"),
)
CODEX_EVENTS = {"SessionStart": "session-start", "PreToolUse": "pre-tool-use", "PostToolUse": "post-tool-use",
                "UserPromptSubmit": "user-prompt-submit", "Stop": "stop", "PermissionRequest": "permission-request"}
CODEX_SCRIPT = "/.agents/skills/uos-benchmarks/scripts/orchestration_hook.py"
CODEX_COMMAND = f'python3 -I -B "$(git rev-parse --show-toplevel 2>/dev/null || pwd){CODEX_SCRIPT}" --client codex --event '
# PowerShell needs an explicit exit to preserve code 2. cmd.exe passes that suffix as extra arguments.
CODEX_WINDOWS = (
    'python -I -B -c "import runpy,shutil,subprocess,sys; del sys.argv[5:]; '
    "git=shutil.which('git'); p=git and subprocess.run([git,'rev-parse','--show-toplevel'],"
    "stdin=subprocess.DEVNULL,capture_output=True); "
    "root=p.stdout.decode().rstrip() if p and not p.returncode else '.'; "
    f"runpy.run_path(root+'{CODEX_SCRIPT}',run_name='__main__')\" --client codex --event {{}} "
    "; exit (Get-Variable LASTEXITCODE -ValueOnly)"
)
AGY_RELAY_TOOLS = "write_to_file|call_mcp_tool|manage_task|schedule"
AGY_PRE_TOOL_MATCHER = ("run_command|read_file|write_file|edit_file|view_file|replace_file_content|"
                        "multi_replace_file_content|apply_patch|grep_search|find_by_name|invoke_subagent|mcp[_.:/].*")
AGY_OLD_MATCHERS = (AGY_PRE_TOOL_MATCHER, AGY_PRE_TOOL_MATCHER.removesuffix("|mcp[_.:/].*"),
                    AGY_PRE_TOOL_MATCHER.partition("|grep_search")[0])


def complete_hooks(workspace, state, skills=SKILLS):
    """Add new reminders to a hook file that already runs our hook. Return the clients that changed.

    Each reminder is added once. One that the user removes later stays removed.
    """
    changed = []
    # Older scripts do not know the new events, so touch only hooks that run this install.
    if (Path(workspace) / ".agents" / "skills").resolve() != skills.resolve():
        return changed
    here = Path(workspace).resolve()
    matcher_mark = f"antigravity:PreToolUse:relay:{here}"
    windows_mark = f"codex:commandWindows:{here}"
    for client, relative, event, argument in NEW_HOOKS:
        path = Path(workspace) / relative
        mark = f"{client}:{event}:{here}"
        recorded = state.get("hooks", [])
        update_matcher = client == "antigravity" and event == "Stop" and matcher_mark not in recorded
        update_windows = client == "codex" and windows_mark not in recorded
        if (mark in recorded and not update_matcher and not update_windows or not path.is_file() or path.is_symlink()
                or path.parent.is_symlink()):
            continue
        try:
            raw = path.read_bytes()
            data = json.loads(raw)
            ours = list(_hook_events(data, client)) if isinstance(data, dict) else []
        except (OSError, ValueError, RecursionError):
            continue
        start = next((hook["command"] for name, hook in ours if name == "SessionStart"), None)
        if not start or start.count("--event session-start") != 1:
            continue
        edited = mark not in recorded and not any(name == event for name, _ in ours)
        if edited:
            hook = {"type": "command", "command": start.replace("--event session-start", f"--event {argument}"),
                    "timeout": 630 if event == "PermissionRequest" else 10}
            if client == "codex":
                if start == CODEX_COMMAND + "session-start":
                    hook["commandWindows"] = CODEX_WINDOWS.format(argument)
                data["hooks"].setdefault(event, []).append({"hooks": [hook]})
                ours.append((event, hook))
            else:
                data.setdefault("orchestration-context", {}).setdefault(event, []).append(hook)
        if update_windows:
            for name, hook in ours:
                arg = CODEX_EVENTS.get(name)
                if arg and hook["command"] == CODEX_COMMAND + arg and "commandWindows" not in hook:
                    hook["commandWindows"] = CODEX_WINDOWS.format(arg)
                    edited = True
        if update_matcher:
            gate = data.get("orchestration-safety-gate")
            entries = gate.get("PreToolUse") if isinstance(gate, dict) else None
            command = start.replace("--event session-start", "--event pre-tool-use")
            for group in entries if isinstance(entries, list) else ():
                if not isinstance(group, dict) or group.get("matcher") not in AGY_OLD_MATCHERS:
                    continue
                hooks = group.get("hooks")
                if isinstance(hooks, list) and any(isinstance(hook, dict) and hook.get("command") == command for hook in hooks):
                    group["matcher"] = f"{AGY_PRE_TOOL_MATCHER}|{AGY_RELAY_TOOLS}"
                    edited = True
        if edited:
            if client not in changed:
                home(skills).mkdir(parents=True, exist_ok=True)
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                (home(skills) / f"{client}-hooks-{stamp}.json").write_bytes(raw)
                changed.append(client)
            _write_json_atomic(path, data)
        recorded = state.setdefault("hooks", [])
        if mark not in recorded:
            recorded.append(mark)
        if update_matcher:
            recorded.append(matcher_mark)
        if update_windows:
            recorded.append(windows_mark)
    return changed


def _previous(state, skills):
    """The version before this one: the last one announced, or the newest backup."""
    if state.get("told"):
        return state["told"]
    backups = skills.parent / "skill-backups"
    for pattern in (f"by-target/{skills.name}/[0-9]*/uos-benchmarks/VERSION", "renamed/*/*/VERSION"):
        for path in sorted(backups.glob(pattern), reverse=True):
            version = path.read_text(encoding="utf-8").strip()
            if check_updates.parse_semver(version):
                return version
    return None


def _tracked(skills):
    if not shutil.which("git"):
        return False
    result = subprocess.run(["git", "-C", str(skills), "ls-files", "--", "."], stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=3)
    return result.returncode == 0 and bool(result.stdout)


def _plugin_updates():
    try:
        path = Path.home() / ".claude" / "plugins" / "known_marketplaces.json"
        known = json.loads(path.read_text(encoding="utf-8"))
        return known["ultimate-orchestration-skills"].get("autoUpdate") is True
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def news(before, now, path=NEWS):
    entries = json.loads(path.read_text(encoding="utf-8"))
    versions = sorted(entries, key=check_updates.parse_semver)
    picked = [entries[v] for v in versions if newer(v, before) and not newer(v, now)]
    return [x for e in picked for x in e["automatic"]], [x for e in picked for x in e["optional"]]


def guide(workspace, skills=SKILLS):
    """After an update, tell the manager what changed and what the user still has to do. None when there is nothing."""
    owner = placement(skills)
    if owner in (SOURCE, WORKTREE):
        return None
    if owner == PLUGIN:
        skills_home = Path.home() / ".claude" / "uos-plugin" / "skills"
        home(skills_home).mkdir(parents=True, exist_ok=True)
    else:
        skills_home = skills
    with file_mutex(home(skills_home) / ".lock", timeout_sec=0.2):
        state = load_state(skills_home)
        now = version_of(skills)
        saved = json.dumps(state, sort_keys=True)
        hooks = complete_hooks(workspace, state, skills)
        steps = state.setdefault("steps", [])
        if "codex" in hooks:
            steps.append("Codex: type /hooks and review the new or changed hooks. Codex skips them until you trust them.")
        if now and state.get("told") != now:
            # News that nobody has passed on yet is joined with the new one.
            before = (state.get("notice") or {}).get("from") or _previous(state, skills_home)
            if before and newer(now, before):
                state["notice"] = {"from": before, "to": now, "shown": 0}
                if owner is None and _tracked(skills):
                    steps.append("This project keeps the skills in Git, so the update shows up as changed files. "
                                 "Commit them.")
            if owner == PLUGIN and not state.get("told") and not _plugin_updates():
                steps.append("Claude Code: open /plugin, choose Marketplaces, choose ultimate-orchestration-skills and "
                             "turn on auto-update. This is needed once. Later versions then arrive by themselves.")
            state["told"] = now
        notice = state.get("notice")
        text = None
        if notice or steps:
            shown = (notice or state).get("shown", 0)
            if shown >= MAX_NOTICES:
                for key in ("notice", "steps", "shown"):
                    state.pop(key, None)
            else:
                (notice or state)["shown"] = shown + 1
                text = _guide_text(notice, steps)
        if json.dumps(state, sort_keys=True) != saved:
            save_state(state, skills_home)
    return text


def _guide_text(notice, steps):
    lines = []
    if notice:
        automatic, optional = news(notice["from"], notice["to"])
        lines.append(f"[UOS updated] v{notice['from']} -> v{notice['to']}. Your old files are kept in skill-backups.")
        if automatic:
            lines += ["Works from now on, without a step:", *(f"- {item}" for item in automatic)]
    if steps:
        lines += ["The user still has to do this, one step at a time:", *(f"{n}. {s}" for n, s in enumerate(steps, 1))]
    elif notice:
        lines.append("The user has nothing to do.")
    if notice and optional:
        lines += ["Optional. You set it up when the user says so:",
                  *(f"- {item['what']} (they can say: \"{item['say']}\")" for item in optional)]
    # A command after the answer makes the manager write a second one to end its turn.
    lines.append(f"Before you write your first answer, run: python3 -I -B \"{Path(__file__).resolve()}\" told\n"
                 "Then write one answer, after all commands: tell the user this in their own language, in a few short plain "
                 "sentences, and answer their request. Write nothing to them before the commands.")
    return "\n".join(lines)


def told(skills=SKILLS):
    for place in (skills, Path.home() / ".claude" / "uos-plugin" / "skills"):
        if (home(place) / "state.json").is_file():
            with _change_state(place, timeout_sec=5) as state:
                for key in ("notice", "steps", "shown"):
                    state.pop(key, None)


def update_if_idle(workspace):
    """Install a downloaded release when nothing is open. Return its version or None. Never raises."""
    with suppress(Exception):  # An update must never stop a session.
        if (Path(workspace) / ".orchestration").is_dir() and placement() is None:
            remember(workspace)
            return apply()
    return None


def guide_or_none(workspace):
    with suppress(Exception):
        if (Path(workspace) / ".orchestration").is_dir():
            return guide(workspace)
    return None


def main(argv=None):
    check_updates._configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="Show the installed version and what happens next.")
    commands.add_parser("on", help="Turn automatic updates on.")
    commands.add_parser("off", help="Turn automatic updates off.")
    commands.add_parser("told", help="Mark the news and steps as told to the user.")
    commands.add_parser("stage", help="Download and verify one release now.").add_argument("version")
    commands.add_parser("apply", help="Install the downloaded release now, if no work is open.")
    args = parser.parse_args(argv)
    try:
        if args.command == "stage":
            if check_updates.parse_semver(args.version) is None:
                parser.error("expected a version like 4.4.0")
            reason = stage(args.version.strip().lstrip("v"))
            print(f"Not downloaded: {REASONS[reason]}." if reason else "Ready.")
            return bool(reason)
        if args.command == "apply":
            version = apply(wait=120)
            print(f"Installed v{version}. Start a new session." if version else "Nothing was installed. See status.")
            return 0
        if args.command == "told":
            told()
            return 0
        if args.command in ("on", "off"):
            with _change_state(SKILLS, timeout_sec=5) as state:
                state["off"] = args.command == "off"
        state = load_state()
        reason = blocker(state, pending=[])
        print(f"Installed: v{version_of()}")
        print(f"Automatic updates: {'no, ' + REASONS[reason] if reason else 'yes'}")
        if state.get("staged"):
            print(f"Ready to install: v{state['staged']}" + (f", waiting because {busy(state)}" if busy(state) else ""))
        if state.get("attempt", {}).get("error"):
            print(f"Last download of v{state['attempt']['version']} failed: {state['attempt']['error']}")
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
