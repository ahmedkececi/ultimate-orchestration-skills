#!/usr/bin/env python3
"""Keep the computer awake while the user is away. A closed laptop lid still wins."""

import argparse
from contextlib import suppress
import json
import os
from pathlib import Path
import subprocess
import sys
import time

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import phone_link
from auto_update import DETACHED, QUIET
from state_lock import replace_file

HOURS = 12


class Awake:
    """Hold off sleep on an idle computer while on. Ends with this process, also after a crash."""

    child = on = None

    def __call__(self, on):
        if on == self.on:
            return
        self.on = on
        if sys.platform == "win32":
            import ctypes

            # The system drops this by itself when the thread ends.
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if on else 0x80000000)
            return
        if self.child:
            self.child.terminate()
            self.child.wait()
            self.child = None
        pid = str(os.getpid())
        argv = (["/usr/bin/caffeinate", "-i", "-w", pid] if sys.platform == "darwin" else
                ["systemd-inhibit", "--what=idle:sleep", "--who=Quebee", "--why=Quebee is in use",
                 "tail", "--pid=" + pid, "-f", os.devnull])
        if on:
            with suppress(OSError):
                self.child = subprocess.Popen(argv, **QUIET)

    def works(self):
        return bool(self.on) and (sys.platform == "win32" or self.child is not None and self.child.poll() is None)


def _path():
    return phone_link.config_dir() / "awake.json"


def current():
    """The running hold, or None. Its process refreshes the time every two seconds."""
    with suppress(OSError, ValueError, KeyError, TypeError):
        data = json.loads(_path().read_text(encoding="utf-8"))
        if data["until"] > time.time() and abs(time.time() - data["seen"]) < 15:
            return data
    return None


def _save(data):
    path = _path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    draft = path.with_name(f".awake.{os.getpid()}")
    draft.write_text(json.dumps(data), encoding="utf-8")
    replace_file(draft, path)


def _ours(token):
    """False once the file is gone or names another hold. A file that cannot be read right now changes nothing."""
    try:
        return json.loads(_path().read_text(encoding="utf-8"))["token"] == token
    except PermissionError:
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _hold(token, until):
    awake = Awake()
    awake(True)
    time.sleep(0.3)
    try:
        while awake.works() and time.time() < until and _ours(token):
            _save(dict(token=token, until=until, seen=time.time()))
            time.sleep(2)
    finally:
        awake(False)
        if _ours(token):
            _path().unlink(missing_ok=True)


def start(hours):
    """Start a hold in its own process, instead of an earlier one. False if this computer does not allow it."""
    token, until = os.urandom(8).hex(), time.time() + hours * 3600
    _save(dict(token=token, until=until, seen=0))
    child = subprocess.Popen([sys.executable, "-I", "-B", os.path.abspath(__file__), "_hold", token, str(until)],
                             cwd=Path.home(), **QUIET, **DETACHED)
    for _ in range(150):  # A busy computer can need seconds to start a program.
        if child.poll() is not None:
            break
        time.sleep(0.1)
        if current():
            return True
    if _ours(token):
        stop()
    return False


def stop():
    _path().unlink(missing_ok=True)


def main(argv=None):
    from resolve_lanes import _configure_stdio
    from qb import command_language

    _configure_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["_hold"]:
        _hold(argv[1], float(argv[2]))
        return 0
    parser = argparse.ArgumentParser(prog="awake.py", description=__doc__)
    parser.add_argument("action", nargs="?", choices=("on", "off", "status"), default="on")
    parser.add_argument("--hours", type=float, default=HOURS, help=f"end by itself after this many hours (default {HOURS})")
    parser.add_argument("--lang", choices=("en", "tr"))
    args = parser.parse_args(argv)
    if not 0 < args.hours <= 168:
        parser.error("Use 0 to 168 hours.")
    tr = command_language(args.lang) == "tr"
    if args.action == "off":
        stop()
    elif args.action == "on" and not start(args.hours):
        print("Bu bilgisayar uyanık tutulamadı. Uykuyu sistem ayarlarından kapat." if tr else
              "This computer could not be kept awake. Turn off sleep in the system settings.")
        return 1
    hold = current()
    if not hold:
        print("Bilgisayar yine her zamanki gibi uyuyabilir." if tr else "The computer can sleep as usual.")
    else:
        end = time.strftime("%d.%m %H:%M" if tr else "%d %b %H:%M", time.localtime(hold["until"]))
        print(f"Bilgisayar {end} saatine kadar uyanık kalır. Ekran kapanabilir. Dizüstünü prizde ve kapağı açık bırak." if tr else
              f"The computer stays awake until {end}. The screen may turn off. Keep a laptop plugged in with its lid open.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
