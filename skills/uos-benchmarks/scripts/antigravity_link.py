"""Hand messages from the UOS panel to an open chat of the Antigravity app.

The app runs a copy of this file as a sidecar, the only programs it lets write to its chats. The copy needs
nothing but Python, so moving a project does not break it.
"""

from contextlib import suppress
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

NAME = "uos-panel"
LIMIT = 20_000  # The app's program takes the text as an argument. Windows allows 32,767 characters in all.

LISTENER = '''"""An Antigravity chat in a terminal wakes up when this ends. UOS touches this file when a panel message waits."""
import os
import time

first, parent = os.stat(__file__).st_mtime_ns, os.getppid()
while os.stat(__file__).st_mtime_ns == first and os.getppid() == parent:
    time.sleep(0.2)
print("UOS panel: message / mesaj")
'''


def folder():
    return Path.home() / ".gemini" / "config" / "sidecars" / NAME


def _write(path, text):
    draft = path.with_name(f".{path.name}.{os.getpid()}")
    with open(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as stream:
        stream.write(text)
    os.replace(draft, path)


def install():
    """Add the helper and switch it on once. The app keeps it off after the user turns it off."""
    home, config = folder(), Path.home() / ".gemini" / "config" / "config.json"
    if not (Path.home() / ".gemini" / "antigravity").is_dir() or config.is_symlink() or home.is_symlink():
        return False
    (home / "mail").mkdir(parents=True, exist_ok=True)
    os.chmod(home, 0o700)
    python = Path(sys.executable)
    if os.name == "nt" and python.with_name("pythonw.exe").is_file():
        python = python.with_name("pythonw.exe")  # No console window.
    script = home / "helper.py"
    spec = {"display_name": "UOS panel", "description": "Passes the messages you write in the UOS panel to your chat.",
            "command": str(python), "args": ["-I", "-B", str(script)], "restart_policy": "always"}
    for path, text in ((script, Path(__file__).read_text(encoding="utf-8")),
                       (home / "sidecar.json", json.dumps(spec, indent=2) + "\n")):
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            _write(path, text)
    data = json.loads(config.read_text(encoding="utf-8")) if config.exists() else {}
    entry = data.setdefault("sidecars", {}).setdefault(NAME, {})
    if "enabled" not in entry:
        entry["enabled"] = True
        _write(config, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return True


def listener(ws, *, write=False, wake=False):
    """A chat in a terminal has no sidecar and may read only its project. It wakes up when this background task ends."""
    path = Path(ws) / ".orchestration" / "panel-listen.py"
    if (write or wake) and not path.is_symlink() and not path.parent.is_symlink():
        if not path.is_file() or path.read_text(encoding="utf-8") != LISTENER:
            _write(path, LISTENER)  # A new file ends an older task too.
        elif wake:
            os.utime(path)
    return path


def beat():
    """Return the helper's PID and the time of its last sign of life, or None if the app never started it."""
    with suppress(OSError, ValueError):
        path = folder() / "mail" / "alive"
        return int(path.read_text(encoding="ascii")), path.stat().st_mtime_ns
    return None


def send(session, text, wait=15):
    """True when the app took the message, False when it did not, None when nobody can tell."""
    path = folder() / "mail" / f"{os.urandom(16).hex()}.json"
    answer = path.with_suffix(".done")
    _write(path, json.dumps({"session": session, "text": text, "until": time.time() + wait}))
    end, taken = time.monotonic() + wait, False
    while True:
        if answer.exists():
            result = answer.read_text(encoding="ascii")
            answer.unlink()
            return result == "yes"
        if time.monotonic() >= end:
            if taken:
                return None
            try:
                path.unlink()  # Take it back, so it cannot arrive later.
                return False
            except FileNotFoundError:
                taken, end = True, time.monotonic() + 65
        time.sleep(0.1)


def _deliver(path):
    letter, ok = path.with_suffix(".taken"), False
    try:
        path.replace(letter)
    except OSError:
        return  # The panel took it back.
    try:
        with suppress(OSError, ValueError, KeyError, subprocess.SubprocessError):
            data = json.loads(letter.read_text(encoding="utf-8"))
            text = data["text"] if not data["text"].startswith("-") else " " + data["text"]
            if data["until"] > time.time():
                hidden = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
                ok = not subprocess.run([os.environ["ANTIGRAVITY_AGENTAPI_EXE"], "agentapi", "send-message", "--as-user",
                                         data["session"], text], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, timeout=60, **hidden).returncode
    finally:
        letter.unlink(missing_ok=True)
        _write(path.with_suffix(".done"), "yes" if ok else "no")


def serve():
    host, port = os.environ["ANTIGRAVITY_LS_ADDRESS"].rpartition("/")[2].rsplit(":", 1)
    script, box, due = Path(__file__), Path(__file__).with_name("mail"), 0
    version = script.stat().st_mtime_ns
    for path in (*box.glob("*.taken"), *box.glob("*.done")):
        path.unlink(missing_ok=True)
    while script.stat().st_mtime_ns == version:  # The app starts the new version.
        if time.monotonic() >= due:
            socket.create_connection((host, int(port)), 5).close()  # Ends this helper if the app has gone.
            _write(box / "alive", str(os.getpid()))
            due = time.monotonic() + 2
        before = box.stat().st_mtime_ns
        for path in sorted(box.glob("*.json")):
            _deliver(path)
        for _ in range(3):
            time.sleep(0.1)
            if box.stat().st_mtime_ns != before:
                break


if __name__ == "__main__":
    with suppress(OSError, KeyError, ValueError, KeyboardInterrupt):
        serve()
