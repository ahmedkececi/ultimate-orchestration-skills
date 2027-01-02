"""The Quebee hooks in the settings of Claude Code, Codex and Antigravity: set them up, complete them, take them out.

`install.sh` calls this through `auto_update.py hooks` for every install and update, and the first session of a
manager does the same for folders that came another way. Other entries in these files stay as they are. A hook
that the user takes out stays out.
"""

import json
import os
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess
import sys

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from resolve_lanes import _write_json_atomic  # noqa: E402

SCRIPT = "skills/qb-benchmarks/scripts/orchestration_hook.py"
COMMAND_FIELDS = ("command", "commandWindows")
HOOK_PATH = r"(?<![\w.-]){}(?=[\\/]+scripts[\\/]+orchestration_hook\.py\b)"
PREVIOUS_HOOK = re.compile(HOOK_PATH.format("uos-benchmarks"))
CURRENT_HOOK = re.compile(HOOK_PATH.format("qb-benchmarks"))
CLIENTS = {"claude": "Claude Code", "codex": "Codex", "antigravity": "Antigravity"}
FILES = {"claude": (".claude/settings.json", ".claude/settings.local.json"), "codex": (".codex/hooks.json",),
         "antigravity": (".agents/hooks.json",)}
# A folder shared by two clients gets the hooks of those whose manager is installed.
PRESETS = {"claude": ("qb-benchmarks",), "codex": ("qb-sol", "qb-astra"), "antigravity": ("qb-neon",)}
PLUGIN_NAME = "quebee@"
# Client event -> our event. "wait" is a second hook for Claude's Stop.
CODEX_EVENTS = {"SessionStart": "session-start", "PreToolUse": "pre-tool-use", "PermissionRequest": "permission-request",
                "UserPromptSubmit": "user-prompt-submit", "Stop": "stop", "PostToolUse": "post-tool-use"}
EVENTS = {
    "claude": (*CODEX_EVENTS.items(), ("Stop", "wait"), ("SessionEnd", "session-end")),
    "codex": tuple(CODEX_EVENTS.items()),
    "antigravity": (("SessionStart", "session-start"), ("PreToolUse", "pre-tool-use"),
                    ("PreInvocation", "user-prompt-submit"), ("Stop", "stop")),
}
# Hooks of the first versions. Someone who has others but not these chose so.
FIRST = {"session-start", "pre-tool-use"}

CLAUDE_MATCHER = "Bash|Read|Grep|Glob|Write|Edit|MultiEdit|NotebookEdit|apply_patch|Agent|Task|mcp[_.:/].*"
CODEX_MATCHERS = {"SessionStart": "^(startup|resume|compact)$",
                  "PreToolUse": f"^({CLAUDE_MATCHER}|exec_command|shell|terminal)$"}
AGY_RELAY_TOOLS = "write_to_file|call_mcp_tool|manage_task|schedule"
AGY_PRE_TOOL_MATCHER = ("run_command|read_file|write_file|edit_file|view_file|replace_file_content|"
                        "multi_replace_file_content|apply_patch|grep_search|find_by_name|invoke_subagent|mcp[_.:/].*")
AGY_OLD_MATCHERS = (AGY_PRE_TOOL_MATCHER, AGY_PRE_TOOL_MATCHER.removesuffix("|mcp[_.:/].*"),
                    AGY_PRE_TOOL_MATCHER.partition("|grep_search")[0])
AGY_GROUPS = {"SessionStart": "orchestration-session-start", "PreToolUse": "orchestration-safety-gate",
              "PreInvocation": "orchestration-context", "Stop": "orchestration-context"}

# Python answers a missing script with code 2, and that code blocks the tool call. Without the skills the hooks do nothing.
RUN = "os.path.isfile(p) and runpy.run_path(p,run_name='__main__')"
CLAUDE_COMMAND = (
    f"python3 -I -B -c \"import os,runpy; p=os.path.join(os.environ.get('CLAUDE_PROJECT_DIR') or '.','.claude/{SCRIPT}'); "
    f"{RUN}\" --client claude --event {{}}; exit $LASTEXITCODE")  # Only PowerShell knows LASTEXITCODE. It needs the exit.
CODEX_ROOT = '"$(git rev-parse --show-toplevel 2>/dev/null || pwd)'
CODEX_COMMAND = (f'python3 -I -B -c "import os,runpy,sys; p=sys.argv.pop(1); {RUN}" '
                 f'{CODEX_ROOT}/{{0}}.agents/{SCRIPT}" --client codex --event {{1}}')
CODEX_OLD_COMMAND = f'python3 -I -B {CODEX_ROOT}/.agents/{SCRIPT}" --client codex --event {{}}'
# PowerShell needs an explicit exit to preserve code 2. cmd.exe passes that suffix as extra arguments.
CODEX_WINDOWS = (
    'python -I -B -c "import runpy,shutil,subprocess,sys; del sys.argv[5:]; '
    "git=shutil.which('git'); p=git and subprocess.run([git,'rev-parse','--show-toplevel'],"
    "stdin=subprocess.DEVNULL,capture_output=True); "
    "root=p.stdout.decode().rstrip() if p and not p.returncode else '.'; "
    f"runpy.run_path(root+'/{{0}}.agents/{SCRIPT}',run_name='__main__')\" --client codex --event {{1}} "
    "; exit (Get-Variable LASTEXITCODE -ValueOnly)"
)
AGY_COMMAND = f"python3 -I -B -c \"import os,runpy; p='./{SCRIPT}'; {RUN}\" --client antigravity --event {{}}"


def python_name():
    """Return how a hook starts Python here. Windows often has only `python` or `py`, and `python3` opens the Store."""
    for name in ("python3", "python", "py -3") if os.name == "nt" else ():
        with suppress(OSError, subprocess.SubprocessError):
            if subprocess.run([*name.split(), "-I", "-c", "import sys; sys.exit(sys.version_info < (3, 9))"],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=10).returncode == 0:
                return name
    return "python3"


def _hook(client, arg, prefix="", python="python3"):
    if client == "codex":
        hook = {"command": CODEX_COMMAND.format(prefix, arg), "commandWindows": CODEX_WINDOWS.format(prefix, arg)}
        if python == "py -3":
            hook["commandWindows"] = hook["commandWindows"].replace("python", python, 1)
    else:
        command = (CLAUDE_COMMAND if client == "claude" else AGY_COMMAND).format(arg)
        hook = {"command": command.replace("python3", python, 1)}
    timeout = {"permission-request": 630, "wait": 86400}.get(arg, 10)
    return {"type": "command", **hook, "timeout": timeout, **({"asyncRewake": True} if arg == "wait" else {})}


def add(data, client, event, hook):
    """Put one hook beside the entries that are there."""
    if client == "antigravity":
        entry = {"matcher": f"{AGY_PRE_TOOL_MATCHER}|{AGY_RELAY_TOOLS}", "hooks": [hook]} if event == "PreToolUse" else hook
        group = data.setdefault(AGY_GROUPS[event], {})
    else:
        matcher = CODEX_MATCHERS.get(event) if client == "codex" else CLAUDE_MATCHER if event == "PreToolUse" else None
        entry = {**({"matcher": matcher} if matcher else {}), "hooks": [hook]}
        group = data.setdefault("hooks", {})
    entries = group.setdefault(event, []) if isinstance(group, dict) else None
    if not isinstance(entries, list):
        raise ValueError("unexpected content")
    entries.append(entry)


def template(client, prefix="", python="python3"):
    """Return the whole hook file of a client."""
    data = {}
    for event, arg in EVENTS[client]:
        add(data, client, event, _hook(client, arg, prefix, python))
    return data


def _hook_events(data, client, matches=None):
    """Yield (event, hook) for each of our hooks in a client's hook file."""
    groups = list(data.values()) if client == "antigravity" else [data.get("hooks")]
    for group in groups:
        for event, entries in (group.items() if isinstance(group, dict) else ()):
            for entry in entries if isinstance(entries, list) else ():
                for hook in entry.get("hooks", [entry]) if isinstance(entry, dict) else ():
                    if isinstance(hook, dict) and (matches(hook) if matches else _is_hook(hook)):
                        yield event, hook


def _is_hook(hook):
    return any(isinstance(hook.get(field), str) and "orchestration_hook.py" in hook[field]
               for field in COMMAND_FIELDS)


def _matches_path(pattern, hook):
    return any(isinstance(hook.get(field), str) and pattern.search(hook[field]) for field in COMMAND_FIELDS)


def _arg(hook):
    for field in COMMAND_FIELDS:
        command = hook.get(field)
        found = isinstance(command, str) and re.search(r"--event ([a-z-]+)", command)
        if found:
            return found[1]


def _read(path):
    """Return (content, bytes). Raise ValueError for a file that Quebee must not change."""
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("it is a link")
    if not path.exists():
        return {}, b""
    raw = path.read_bytes()
    try:
        data = json.loads(raw.decode("utf-8-sig")) if raw.strip() else {}
    except RecursionError as exc:
        raise ValueError("it is nested too deeply") from exc
    if not isinstance(data, dict):
        raise ValueError("it is not a JSON object")
    return data, raw


def _write(path, data, raw, backups, client):
    """Save the file in its own indentation and keep a copy of what was there."""
    if raw:
        backups.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        (backups / f"{client}-hooks-{stamp}.json").write_bytes(raw)
    found = re.search(rb"\n([ \t]+)\S", raw)
    indent = found[1].decode() if found else 2
    _write_json_atomic(path, data, indent=indent, ensure_ascii=False)


def has_plugin(workspace):
    """Whether Claude Code already runs the hooks of the Quebee plugin here."""
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    state = {}
    for path in (home / "settings.json", *(Path(workspace) / name for name in FILES["claude"])):  # The last one wins.
        with suppress(OSError, ValueError, AttributeError, RecursionError):
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            state.update((name, on) for name, on in data.get("enabledPlugins", {}).items() if name.startswith(PLUGIN_NAME))
    return any(state.values())


def clients(workspace, skills):
    """Return the clients that load this skills folder in the project."""
    workspace, found = Path(workspace).resolve(), []
    if workspace == Path.home().resolve():
        return found  # Hooks there would act in every project.
    for folder, names in ((".claude", ("claude",)), (".agents", ("codex", "antigravity"))):
        place = workspace / folder / "skills"
        # `npx skills` links single skills from one folder to the other.
        if place.resolve() == skills.resolve() or (
                (place / "qb-benchmarks").exists()
                and (place / "qb-benchmarks").resolve() == (skills / "qb-benchmarks").resolve()):
            found += names
    return found


def _prefix(workspace):
    """Return the way from the Git root, where Codex hooks start to look, to the project."""
    root = next((p for p in (workspace, *workspace.parents) if (p / ".git").exists()), workspace)
    prefix = "" if root == workspace else workspace.relative_to(root).as_posix() + "/"
    if re.search(r"[\"'`$\\!{}\r\n]", prefix):
        raise ValueError("the path of the project has special characters")
    return prefix


def _rename_hooks(files, client, plugin):
    """Keep current entries first, then replace one old entry for each missing hook."""
    seen = {(event, _arg(hook)) for _, data, _, _ in files
            for event, hook in _hook_events(data, client, lambda hook: _matches_path(CURRENT_HOOK, hook))
            if not _matches_path(PREVIOUS_HOOK, hook)}
    for _, data, _, _ in files:
        duplicates = set()
        for event, hook in _hook_events(data, client, lambda hook: _matches_path(PREVIOUS_HOOK, hook)):
            key = (event, _arg(hook))
            if plugin or key in seen:
                duplicates.add(id(hook))
                continue
            for field in COMMAND_FIELDS:
                if isinstance(hook.get(field), str):
                    hook[field] = PREVIOUS_HOOK.sub("qb-benchmarks", hook[field])
            seen.add(key)
        if duplicates:
            kept = _without(data, client, lambda hook: id(hook) in duplicates)
            data.clear()
            data.update(kept)


def complete_hooks(workspace, state, skills, backups=None, skipped=None):
    """Set up the hooks of each client here, and add new ones to those that run already. Return the changed clients.

    Each hook is added once. One that the user removes later stays removed.
    """
    changed = []
    if state.get("hooks_off"):
        return changed
    workspace = here = Path(workspace).resolve()
    backups = backups or skills.parent / "skill-backups" / "auto-update"
    for client in clients(workspace, skills):
        plugin = client == "claude" and has_plugin(workspace)
        recorded = state.get("hooks", [])

        def mark(name, client=client):
            return f"{client}:{name}:{here}"

        files = []
        try:
            for name in FILES[client]:
                path = workspace / name
                data, raw = _read(path)
                files.append((path, data, raw, json.dumps(data)))
            _rename_hooks(files, client, plugin)
            record = False
            if not plugin:
                ours = []
                for _, data, _, _ in files:
                    entries = list(_hook_events(data, client))
                    if entries and not ours:
                        primary = data
                    ours.extend(entries)
                if ours:
                    record = _complete(primary, client, ours, recorded, mark)
                else:
                    path, data, _, _ = files[0]
                    known = any(m.startswith(client + ":") and m.endswith(f":{here}") for m in recorded)
                    if not known and any((skills / name / "SKILL.md").is_file() for name in PRESETS[client]):
                        prefix, python = _prefix(workspace) if client == "codex" else "", python_name()
                        for event, arg in EVENTS[client]:
                            add(data, client, event, _hook(client, arg, prefix, python))
                        record = True
            for path, data, raw, before in files:
                if json.dumps(data) != before:
                    _write(path, data, raw, backups, client)
                    if client not in changed:
                        changed.append(client)
        except (OSError, ValueError) as exc:
            if skipped is not None:
                skipped.append((client, path, str(exc)))
            continue
        if record:
            names = {"wait" if arg == "wait" else event for event, arg in EVENTS[client]}
            names |= {"codex": {"commandWindows"}, "antigravity": {"PreToolUse:relay"}}.get(client, set())
            state["hooks"] = [*recorded, *sorted(set(map(mark, names)) - set(recorded))]
    return changed


def _complete(data, client, ours, recorded, mark):
    """Add what newer versions brought to a hook file that already runs our hooks."""
    start = next((hook["command"] for _, hook in ours if _arg(hook) == "session-start" and isinstance(hook.get("command"), str)), "")
    if start.count("--event session-start") != 1:
        return False  # Every new command is made from this one, so that changes by the user carry over.
    present = {_arg(hook) for _, hook in ours}
    plain = [CODEX_OLD_COMMAND.format("session-start"), CODEX_COMMAND.format("", "session-start")]
    for event, arg in EVENTS[client]:
        if arg in present or arg in FIRST or mark("wait" if arg == "wait" else event) in recorded:
            continue
        hook = {**_hook(client, arg), "command": start.replace("--event session-start", f"--event {arg}")}
        if start not in plain:
            hook.pop("commandWindows", None)
        add(data, client, event, hook)
        ours.append((event, hook))
    if client == "codex" and mark("commandWindows") not in recorded:
        for event, hook in ours:
            arg = CODEX_EVENTS.get(event)
            if (arg and "commandWindows" not in hook
                    and hook.get("command") in (CODEX_OLD_COMMAND.format(arg), CODEX_COMMAND.format("", arg))):
                hook["commandWindows"] = CODEX_WINDOWS.format("", arg)
    if client == "antigravity" and mark("PreToolUse:relay") not in recorded:
        gate = data.get("orchestration-safety-gate")
        entries = gate.get("PreToolUse") if isinstance(gate, dict) else None
        command = start.replace("--event session-start", "--event pre-tool-use")
        for group in entries if isinstance(entries, list) else ():
            if not isinstance(group, dict) or group.get("matcher") not in AGY_OLD_MATCHERS:
                continue
            hooks = group.get("hooks")
            if isinstance(hooks, list) and any(isinstance(hook, dict) and hook.get("command") == command for hook in hooks):
                group["matcher"] = f"{AGY_PRE_TOOL_MATCHER}|{AGY_RELAY_TOOLS}"
    return True


def _without(data, client, drop):
    """Return the file without the hooks that `drop` names. Everything else stays."""
    def entries(rows):
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("hooks"), list):
                kept = [hook for hook in row["hooks"] if not mine(hook)]
                if kept or not row["hooks"]:
                    yield {**row, "hooks": kept}
            elif not mine(row):
                yield row

    def mine(hook):
        return isinstance(hook, dict) and drop(hook)

    result = {}
    for key, group in data.items():
        if isinstance(group, dict) and (client == "antigravity" or key == "hooks"):
            kept = {event: list(entries(rows)) if isinstance(rows, list) else rows for event, rows in group.items()}
            kept = {event: rows for event, rows in kept.items() if rows or not group[event]}
            if group and not kept:
                continue
            group = kept
        result[key] = group
    return result


def remove_hooks(workspace, state, skills, only_unknown=False, backups=None):
    """Take our hooks out. With `only_unknown`, just those that the installed scripts are too old for."""
    workspace = Path(workspace).resolve()
    backups = backups or skills.parent / "skill-backups" / "auto-update"
    text = ""
    if only_unknown:
        for name in ("hook_events.py", "orchestration_hook.py"):  # The first versions had only the second file.
            with suppress(OSError):
                text = text or (skills / "qb-benchmarks" / "scripts" / name).read_text(encoding="utf-8")
    changed = []
    for client in clients(workspace, skills):
        for name in FILES[client]:
            path = workspace / name
            with suppress(OSError, ValueError):
                data, raw = _read(path)
                gone = {_arg(hook) for _, hook in _hook_events(data, client)}
                gone = {arg for arg in gone if not only_unknown or f'"{arg}"' not in text}
                if not gone:
                    continue
                data = _without(data, client, lambda hook: _is_hook(hook) and _arg(hook) in gone)
                _write(path, data, raw, backups, client)
                if not data:
                    path.unlink()  # It held nothing but our hooks.
                if client not in changed:
                    changed.append(client)
                lost = {f"{client}:{'wait' if arg == 'wait' else event}:{workspace}"
                        for event, arg in EVENTS[client] if arg in gone}
                everything = not any(True for _ in _hook_events(data, client))
                state["hooks"] = [m for m in state.get("hooks", []) if m not in lost and not (
                    everything and m.startswith(client + ":") and m.endswith(f":{workspace}"))]
    return changed
