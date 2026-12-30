#!/usr/bin/env python3
"""Open the UOS panel or run a project command."""

import argparse
import os
from pathlib import Path
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from catalogs import _configure_stdio


HERE = Path(os.path.abspath(__file__)).parent
WINDOWS = os.name == "nt"
MARK = "Written by UOS"  # Only a file with this text is ours to replace.
WORDS = {
    "en": ("Close the browser tab when you are done. The panel then stops by itself.",
           "Could not open a terminal window. Type this in a terminal of the project: uos t",
           "In your own terminal: uos opens it in the browser, uos t in place."),
    "tr": ("İşin bitince tarayıcı sekmesini kapat. Panel sonra kendisi durur.",
           "Terminal penceresi açılamadı. Projenin terminalinde şunu yaz: uos t",
           "Kendi terminalinde: uos tarayıcıda, uos t olduğun yerde açar."),
}
SANDBOX = ("The sandbox of this client blocks the panel. Run the same command again outside the sandbox: "
           "ask the user for that approval. Do not try another way.")
COMMANDS = {
    "run": ("run.py",), "why": ("why.py",), "doctor": ("doctor.py",), "queue": ("work_queue.py",),
    "undo": ("run.py", "undo"), "budget": ("connect_ai.py", "budget"), "plan": ("plan.py",),
    "status": ("unit.py", "list"), "review": ("unit.py", "review-mode"),
    "rename": ("connect_ai.py", "rename"), "todo": ("todo.py",), "relay": ("relay.py",), "awake": ("awake.py",),
    "memory": ("../../uos-memory/scripts/memory_due.py",),
}


def language():
    if any(os.environ.get(name, "").lower().startswith("tr") for name in ("LC_ALL", "LC_MESSAGES", "LANG")):
        return "tr"
    if sys.platform == "darwin":  # Terminal.app often sets an English LANG on a Turkish Mac.
        try:
            first = subprocess.run(["/usr/bin/defaults", "read", "-g", "AppleLanguages"], stdin=subprocess.DEVNULL,
                                   capture_output=True, text=True, timeout=5).stdout.strip("( \n\"")
        except (OSError, ValueError, subprocess.SubprocessError):
            return "en"
        return "tr" if first.startswith("tr") else "en"
    return "en"


def command_language(override=None):
    from dashboard import load_settings

    return override or load_settings().get("lang") or language()


def project(start, script=HERE):
    """The project around a folder. A new terminal starts in the home folder, so fall back to the installed project."""
    home, start = Path.home(), Path(os.path.abspath(start))
    around = [path for path in (start, *start.parents) if path != home and path not in home.parents]
    for name in (".orchestration", ".git"):
        if found := next((path for path in around if (path / name).exists()), None):
            return found
    base = script.parents[2]  # <project>/.claude/skills/uos-benchmarks/scripts
    installed = start == home and base.name in (".claude", ".agents") and base.parent != home
    return base.parent if installed else start


# --- The short command ---

def folders():
    """Places for a user's own commands. The first one that the shell already searches wins."""
    home = Path.home()
    if WINDOWS:
        local = os.environ.get("LOCALAPPDATA")
        return [Path(local) / "Microsoft" / "WindowsApps"] if local else []
    return [home / ".local" / "bin", home / "bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")]


def temporary(path):
    return any(root in path.resolve().parents for root in (Path(tempfile.gettempdir()).resolve(), Path("/tmp").resolve()))


def launcher(scripts):
    """Try the newest install first. The others take over when a project was deleted."""
    if WINDOWS:
        # A plain `exit /b` can lose the exit code, and %errorlevel% inside a block is read too early.
        lines = ['if not defined uos if exist "{0}" set "uos={0}"'.format(path.replace("%", "%%")) for path in scripts]
        return "\r\n".join(["@echo off", f"rem {MARK}. Opens the UOS panel. You can delete this file.",
                            "setlocal", "chcp 65001 >nul", 'set "uos="', *lines,
                            "if not defined uos echo UOS was not found. Write /uos-panel in a project with UOS.",
                            "if not defined uos exit /b 1",
                            '"' + sys.executable.replace("%", "%%") + '" -I -B "%uos%" %*', "exit /b %errorlevel%", ""])
    lines = [f'[ -f {shlex.quote(path)} ] && exec python3 -I -B {shlex.quote(path)} "$@"' for path in scripts]
    return "\n".join(["#!/bin/sh", f"# {MARK}. Opens the UOS panel. You can delete this file.", *lines,
                      'echo "UOS was not found. Write /uos-panel in a project with UOS." >&2', "exit 1", ""])


def known(text):
    """The installs that an older launcher names, if they still exist."""
    prefix = "if not defined uos if exist " if WINDOWS else "[ -f "
    found = [line.split('"')[1].replace("%%", "%") if WINDOWS else shlex.split(line)[2]
             for line in text.splitlines() if line.startswith(prefix)]
    return [path for path in found if Path(path).is_file()]


def setup(places=None, script=HERE / "uos.py"):
    """Write the `uos` command. Return (path, usable now), or None when another program has this name."""
    name = "uos.cmd" if WINDOWS else "uos"
    search = [Path(os.path.abspath(part)) for part in os.environ.get("PATH", "").split(os.pathsep) if part]
    places = folders() if places is None else places
    ready = [place for place in places if place in search and place.is_dir() and os.access(place, os.W_OK)]
    place = next((p for p in places if (p / name).is_file()), None) or (ready or places or [None])[0]
    if place is None:
        return None
    path, text = place / name, ""
    taken = shutil.which("uos")
    if path.is_symlink() or path.exists():
        text = "" if path.is_symlink() else path.read_text(encoding="utf-8", errors="replace")
        if MARK not in text:
            return None
    elif taken:
        return None
    script = str(script)
    data = launcher([script, *(old for old in known(text) if old != script)][:20])
    if data != text:
        place.mkdir(parents=True, exist_ok=True)
        handle, draft = tempfile.mkstemp(dir=place, prefix=".uos-")
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(data)
        os.chmod(draft, 0o755)
        os.replace(draft, path)
    return path, place in search


def command():
    """Write the short command if this install stays and the user did not turn it off."""
    if not (temporary(HERE) or os.environ.get("ORCHESTRATION_NO_COMMAND")):
        try:
            return setup()
        except (OSError, ValueError, IndexError):
            return None  # The panel opens without it too.


# --- Opening ---

def window(command, workspace):
    """Run a command in a new terminal window. Return False where there is none."""
    if WINDOWS:
        subprocess.Popen(command, cwd=workspace, creationflags=subprocess.CREATE_NEW_CONSOLE)
        return True
    if os.environ.get("SSH_CONNECTION"):
        return False
    if sys.platform == "darwin":
        handle, path = tempfile.mkstemp(prefix="uos-", suffix=".command")
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(f'#!/bin/sh\nrm -f "$0"\ncd {shlex.quote(str(workspace))} && exec {shlex.join(command)}\n')
        os.chmod(path, 0o700)
        return subprocess.run(["/usr/bin/open", path], stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    for name, flag in (("x-terminal-emulator", "-e"), ("gnome-terminal", "--"), ("konsole", "-e"), ("xterm", "-e")):
        if shutil.which(name):
            subprocess.Popen([name, flag, *command], cwd=workspace, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            return True
    return False


def command_index(argv):
    """Skip project options that may precede a command in uos or todo."""
    index = 0
    while index < len(argv) and argv[index].split("=", 1)[0] in ("--workspace", "--lang"):
        index += 1 if "=" in argv[index] else 2
    return index


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(prog="uos", description="uos opens the panel in the browser. uos t opens it in this terminal.",
                                     epilog="Project commands: " + ", ".join(COMMANDS) + ".")
    parser.add_argument("place", nargs="?", choices=("web", "t", "terminal", *COMMANDS), default="web", metavar="command")
    parser.add_argument("--workspace", type=Path, help="Project folder. Default: the project around this folder.")
    parser.add_argument("--lang", choices=("en", "tr"))
    parser.add_argument("--window", action="store_true", help="Open the terminal panel in a new window.")
    parser.add_argument("--setup", action="store_true", help="Only write the short command `uos`.")
    argv = sys.argv[1:] if argv is None else argv
    index = command_index(argv)
    child = index < len(argv) and argv[index] in COMMANDS
    args = parser.parse_args(argv[:index + 1] if child else argv)
    if not child:
        made = command()
        if args.setup:
            if made:
                print(f"Command: uos ({made[0]})" + ("" if made[1] else f"\nNot in PATH yet: {made[0].parent}"))
            return 0
        try:  # Codex keeps its sandbox variables after an approval, so they prove nothing.
            socket.create_server(("127.0.0.1", 0)).close()
        except OSError:
            print(SANDBOX)
            return 3
    workspace = args.workspace.resolve() if args.workspace else project(Path.cwd())
    if not workspace.is_dir():
        parser.error("--workspace must be a directory")
    if child:
        script, *prefix = COMMANDS[args.place]
        path = HERE / script
        if not path.is_file():
            print(f"UOS {script} dosyasını bulamadı." if command_language(args.lang) == "tr"
                  else f"UOS could not find {script}.", file=sys.stderr)
            return 1
        if args.lang and args.place in ("doctor", "why", "queue", "todo", "memory", "relay"):
            prefix += ["--lang", args.lang]
        if args.place in ("todo", "memory"):
            prefix += ["--workspace", str(workspace)]
        rest = argv[index + 1:]
        if not rest and args.place in ("queue", "plan"):
            tr = command_language(args.lang) == "tr"
            if args.place == "queue":
                usage, example = ("uos queue KOMUT" if tr else "uos queue COMMAND"), "uos queue list"
            else:
                usage, example = ("uos plan --units DOSYA" if tr else "uos plan --units FILE"), "uos plan --units units.json"
            print(f"Kullanım: {usage}\nÖrnek: {example}" if tr else f"Usage: {usage}\nExample: {example}", file=sys.stderr)
            return 2
        if args.place == "review" and not rest:
            rest = ["status"]
        if args.place == "rename" and len(rest) == 2:
            rest = ["--pool", rest[0], "--name", rest[1]]
        return subprocess.run([sys.executable, "-I", "-B", str(path), *prefix, *rest], cwd=workspace).returncode
    import dashboard

    saved = dashboard.load_settings()
    chosen = args.lang or saved.get("lang")
    if args.lang and args.lang != saved.get("lang"):
        dashboard.save_settings({**saved, "lang": args.lang})  # So that a plain `uos` speaks it too.
    lang = chosen or language()
    if args.place == "web":
        import web_panel

        code = web_panel.main(["--workspace", str(workspace), "--background", *(["--lang", chosen] if chosen else [])])
        if not code:
            print(WORDS[lang][0])
            if made and made[1]:
                print(WORDS[lang][2])
        return code
    options = ["--workspace", str(workspace), "--lang", lang]
    if args.window:
        if window([sys.executable, "-I", "-B", str(HERE / "uos.py"), "t", *options], workspace):
            return 0
        print(WORDS[lang][1])
        return 1
    import panel

    return panel.main(options)


if __name__ == "__main__":
    sys.exit(main())
