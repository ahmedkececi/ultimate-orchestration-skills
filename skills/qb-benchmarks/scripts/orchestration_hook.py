"""Start the lifecycle hook. Its code is in hook_events.py, so that it can stay compiled.

Clients start this file before every tool call. Python compiles a started file each time, and Apple's Python in
isolated mode also its standard library. Both therefore stay compiled in a folder of the user, never in the skills folder.
"""

import os
import stat
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, HERE)

MAX_AGE = 30 * 86400  # Older versions of Quebee leave files behind.
STARTED = __name__ in ("__main__", "<run_path>")  # The hooks for waiting and for Windows use runpy.


def private(info, kind=stat.S_IFDIR):
    """Compiled files are programs. Take them only from real folders and files that nobody else can write to."""
    if stat.S_IFMT(info.st_mode) != kind:
        return False
    if os.name == "nt":
        return not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    return info.st_uid == os.getuid() and not info.st_mode & 0o022


def find_cache(args):
    """Return the folder if it is safe. Tool calls only use it. The other events make it and clear out old files."""
    path = os.path.expanduser("~")
    for name in (".cache", "quebee", "python"):
        path = os.path.join(path, name)
        if not os.path.lexists(path):
            if {"pre-tool-use", "post-tool-use", "permission-request"}.intersection(args):
                return None
            os.mkdir(path, 0o700)
        if not private(os.lstat(path)):
            return None
    if "session-start" in args:
        import time

        with os.scandir(path) as files:
            for file in files:
                if file.name.endswith(".code") and time.time() - file.stat(follow_symlinks=False).st_mtime > MAX_AGE:
                    os.unlink(file.path)
    return path


def use_cache(cache):
    import _frozen_importlib_external as files
    import _imp
    import marshal

    load = files.SourceFileLoader.get_code

    def get_code(self, name):
        path = self.get_filename(name)
        if os.path.dirname(path) != HERE and os.path.exists(files.cache_from_source(path)):
            return load(self, name)  # Python has its own.
        source = self.get_data(path)
        # The name follows from the source, so changed source never meets old code.
        known = _imp.source_hash(sys.hexversion, os.fsencode(path) + b"\0" + source).hex()
        file = os.path.join(cache, f"{name}-{known}.code")
        try:
            if private(os.lstat(file), stat.S_IFREG):
                with open(file, "rb") as stream:
                    data = stream.read()
                if data[:8] == _imp.source_hash(sys.hexversion, data[8:]):  # Damaged, for example by a power cut?
                    return marshal.loads(data[8:])
        except (OSError, EOFError, ValueError, TypeError):
            pass
        code = self.source_to_code(source, path)
        data, draft = marshal.dumps(code), f"{file}.{os.getpid()}"
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            with open(os.open(draft, flags, 0o600), "wb") as stream:
                stream.write(_imp.source_hash(sys.hexversion, data) + data)
            os.replace(draft, file)
        except OSError:
            pass
        return code

    files.SourceFileLoader.get_code = get_code


if STARTED:
    try:
        cache = find_cache(sys.argv)
        if cache:
            use_cache(cache)
    except (OSError, ImportError, AttributeError):
        pass  # Compile the source, as without the folder.

def main():
    try:
        from hook_events import main as run
        return run()
    except (ImportError, SyntaxError):  # An update can replace the entry module or any of its checks.
        import argparse
        import json

        parser = argparse.ArgumentParser(add_help=False)
        parser.add_argument("--client")
        parser.add_argument("--event")
        args, _ = parser.parse_known_args()
        if args.event != "pre-tool-use":
            raise
        reason = "Quebee could not check this tool call. Try again after the update."
        if args.client == "antigravity":
            sys.stdout.write(json.dumps(dict(decision="deny", reason=reason)) + "\n")
            return 0
        sys.stderr.write(reason + "\n")
        return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(1 if os.environ.get("ORCHESTRATION_UPDATE_SMOKE") == "1" else 0)
if not STARTED:
    import hook_events

    sys.modules[__name__] = hook_events  # Other modules import the hook by this name.
