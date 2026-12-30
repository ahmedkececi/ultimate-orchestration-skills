#!/usr/bin/env python3
"""Count new conversation and keep local backups for memory reviews."""

import argparse
from contextlib import suppress
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
from threading import Timer
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import extract_transcripts as extractor


MINIMUM, LARGE = 20000, 100000
WEEK, INTERVAL, TIMEOUT = 7 * 86400, 6 * 3600, 180
DETACHED = ({"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
            if os.name == "nt" else {"start_new_session": True})


def _out(ws):
    return Path(ws) / ".orchestration" / "memory-audit"


def _ready(out):
    return extractor._is_real_dir(out.parent) and not extractor._has_link(extractor.due_path(out), out.parent)


def _update_due(ws, changes):
    out = _out(ws)
    if not _ready(out):
        raise OSError("No local orchestration folder.")
    with extractor.cursor_lock(out, extractor.DUE_LOCK):
        state = extractor.read_due(out)
        extractor.write_json(extractor.due_path(out), {**state, **changes(state)})


def _change(ws, **values):
    _update_due(ws, lambda state: values)


def _due(state, now):
    chars = state.get("chars", 0)
    closed = state.get("closed")
    expires = state.get("expires")
    later = state.get("later")
    return (not state.get("off") and chars >= MINIMUM and (expires is None or now < expires)
            and (chars >= LARGE or closed is None or now - closed >= WEEK)
            and (not later or now - later[0] >= WEEK or chars - later[1] >= LARGE))


def _locale():
    locales = ("LC_ALL", "LC_MESSAGES", "LANG")
    return "tr" if any(os.environ.get(key, "").lower().startswith("tr") for key in locales) else "en"


def _has_claude(ws):
    """Check the selected login locally. The review itself checks live quota."""
    if not shutil.which("claude"):
        return False
    scripts = str(HERE.parents[1] / "uos-benchmarks" / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    try:
        import accounts
        import logins
        import resolve_lanes

        profile = ws / ".orchestration/project-profile.md"
        lanes = resolve_lanes.parse_authorized_lanes(profile.read_text(encoding="utf-8")) if profile.exists() else None
        if lanes is not None and not any(resolve_lanes.normalize_pool(lane["pool"]).partition(":")[0] == "claude"
                                         for lane in lanes.values()):
            return False
        home = accounts.home_of(ws, accounts.load(ws).get("claude", {}))
        return logins.signed_in("claude", home) if home else bool(logins.default_login("claude", Path.home()))
    except (ImportError, OSError, ValueError):
        return False


def notice(ws, *, language=None):
    """Claim one notice for today without opening transcripts or the review cursor."""
    out = _out(ws)
    now = time.time()
    day = datetime.fromtimestamp(now).date().isoformat()
    try:
        state = extractor.read_due(out)
        if state.get("told") == day or not _due(state, now) or not _has_claude(ws):
            return None
        with extractor.cursor_lock(out, extractor.DUE_LOCK, blocking=False):
            state = extractor.read_due(out)
            if state.get("told") == day or not _due(state, now):
                return None
            extractor.write_json(extractor.due_path(out), {**state, "told": day})
    except (extractor.AuditError, OSError, TypeError, ValueError, IndexError):
        return None
    # One portion, roughly four characters per token, plus instructions, notes and output.
    chars, tokens = f"{state['chars']:,}", f"{min(state['chars'], 299000) // 4 + 25000:,}"
    skill = HERE.parent / "SKILL.md"
    if (language or _locale()) == "tr":
        approval = ('Başlamak için "ok" de. Öneriler ayrıca onay ister.' if state.get("ask") else
                    'Bir kez "ok" demen yeterli.')
        return (f"Son sayımda {chars.replace(',', '.')} karakter bulundu. İnceleme Claude aboneliğinde yaklaşık "
                f"{tokens.replace(',', '.')} token kullanır. Notlar ve kurallar güncellenebilir. Değişiklikleri geri "
                f"alabilirsin. {approval}\nArdından {skill} dosyasını izle.")
    approval = ('Say "ok" to start. Proposal approval is on.' if state.get("ask") else 'One "ok" is enough.')
    return (f"The last count found {chars} characters. Review uses about {tokens} tokens in the Claude subscription. "
            f"Notes and rules can be updated, and you can undo the changes. {approval}\nThen follow {skill}.")


def later(ws):
    _update_due(ws, lambda state: {"later": [time.time(), state.get("chars", 0)]})


def _can_count(state, now):
    return not state.get("off") and now - state.get("attempt", -INTERVAL) >= INTERVAL


def count(ws):
    """Start a detached count if the cached state allows it."""
    out = _out(ws)
    with suppress(OSError, TypeError):
        if _ready(out) and _can_count(extractor.read_due(out), time.time()):
            subprocess.Popen([sys.executable, "-I", "-B", str(HERE / "memory_due.py"),
                              "--workspace", str(Path(ws).absolute()), "_count"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **DETACHED)


def _count(ws):
    ws = Path(ws).resolve()
    out = _out(ws)
    if not _ready(out):
        return
    now = time.time()
    with extractor.cursor_lock(out, ".memory-count", blocking=False):
        with extractor.cursor_lock(out, extractor.DUE_LOCK):
            state = extractor.read_due(out)
            if not _can_count(state, now):
                return
            extractor.write_json(extractor.due_path(out), {**state, "attempt": now})

        project = extractor.project_name(ws)
        cursor = extractor.read_cursor(out, project)
        cursor_time = extractor.parse_iso_utc(cursor["timestamp"]) if cursor else None
        since = cursor_time or datetime.fromtimestamp(now - WEEK, timezone.utc)
        closed = extractor.parse_iso_utc(cursor.get("closed_at") or cursor["timestamp"]).timestamp() if cursor else None
        sources_path = out / extractor.STATE_DIR / "due-sources.json"
        previous = {}
        if extractor._is_regular_file(sources_path):
            with suppress(OSError, ValueError, AttributeError, RecursionError):
                with extractor._open_regular_text(sources_path) as handle:
                    saved = json.load(handle)
                if saved.get("generation") == state.get("generation") and isinstance(saved.get("files"), dict):
                    previous = saved["files"]
        sources = {}

        def changed(paths):
            grew = False
            for path in paths:
                try:
                    info = path.lstat()
                except OSError:
                    continue
                if not stat.S_ISREG(info.st_mode) or getattr(info, "st_reparse_tag", 0):
                    continue
                key = hashlib.sha256(os.fsencode(path)).hexdigest()
                opaque = path.suffix in (".db", ".zst")
                current = [info.st_size, info.st_ino, info.st_mtime_ns if opaque else 0]
                old = previous.get(key, [0, info.st_ino, 0])
                sources[key] = current
                # A database can add rows inside pages it already has.
                grew |= current[0] > old[0] or (current[1] != old[1] and current[0] > 0) or (
                    opaque and current != old and current[0] > 0)
            return grew or state.get("dirty") or state.get("closed") != closed

        counters = {"skipped_links": 0}
        root = extractor.default_projects_root()
        files, spend = extractor.transcript_files(ws, project, "all", root, counters, changed)
        if files is None:
            if sources != previous:
                extractor.write_json(sources_path, {"generation": state.get("generation"), "files": sources})
            return
        chars = 0
        dated = {}
        for _, _, chunks in extractor.iter_messages(since, project, ws, files, counters,
                                                    extractor.cursor_state(cursor), None, spend):
            for stamp, _, content in chunks:
                chars += len(content)
                if not cursor:
                    age = extractor.parse_iso_utc(stamp).timestamp()
                    dated[age] = dated.get(age, 0) + len(content)
        expires = None
        recent = 0
        for stamp in sorted(dated, reverse=True):
            recent += dated[stamp]
            if recent >= MINIMUM:
                expires = stamp + WEEK
                break

        with extractor.cursor_lock(out, project):
            if cursor != extractor.read_cursor(out, project):
                return
            with extractor.cursor_lock(out, extractor.DUE_LOCK):
                state = extractor.read_due(out)
                extractor.write_json(sources_path, {"generation": now, "files": sources})
                extractor.write_json(extractor.due_path(out), {**state, "chars": chars, "closed": closed,
                                     "expires": expires, "dirty": False, "generation": now})


def _file(ws, name):
    path = Path(os.path.abspath(ws / name))
    projects = extractor.default_projects_root().absolute()
    memory = projects / extractor.project_name(ws) / "memory"
    root = ws if path.is_relative_to(ws) else projects
    if ((root == projects and not path.is_relative_to(memory)) or extractor._has_link(path, root)
            or (path.exists() and not extractor._is_regular_file(path))):
        raise OSError(str(path))
    return path


def _private_file(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def _read_file(path):
    try:
        with extractor._open_regular_binary(path) as handle:
            data = handle.read()
            info = os.fstat(handle.fileno())
    except extractor.AuditError:
        if not path.exists() and not extractor._is_symlink_or_reparse(path):
            return None, None
        raise OSError(str(path)) from None
    return data, [hashlib.sha256(data).hexdigest(), stat.S_IMODE(info.st_mode), info.st_mtime_ns]


def _sets(folder):
    return sorted(path for path in folder.iterdir() if path.name.isdecimal() and extractor._is_real_dir(path))


def backup(ws, names):
    folder = _out(ws) / "backups"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    paths = dict.fromkeys(_file(ws, name) for name in names)
    target = folder / str(time.time_ns())
    with tempfile.TemporaryDirectory(dir=folder) as staging:
        staging = Path(staging)
        files = []
        for index, path in enumerate(paths):
            data, signature = _read_file(path)
            if signature:
                _private_file(staging / str(index), data)
            files.append({"path": str(path), "before": signature})
        _private_file(staging / "files.json", json.dumps(files).encode("utf-8"))
        staging.rename(target)
    for old in _sets(folder)[:-10]:
        shutil.rmtree(old)
    return target


def _restore(path, saved, before):
    if before is None:
        path.unlink(missing_ok=True)
        return
    if not extractor._is_regular_file(saved):
        raise OSError(str(saved))
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".memory-undo-")
    try:
        with os.fdopen(fd, "wb") as handle, extractor._open_regular_binary(saved) as source:
            shutil.copyfileobj(source, handle)
        os.chmod(name, before[1])
        os.utime(name, ns=(before[2], before[2]))
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _backup_action(ws, action, tr, chosen=None):
    folder = _out(ws) / "backups"
    sets = _sets(folder) if folder.is_dir() else []
    if not sets:
        print("Bellek yedeği yok." if tr else "No memory backup.")
        return 1
    last = folder / Path(chosen).name if chosen else sets[-1]
    if last not in sets:
        print("Bellek yedeği bulunamadı." if tr else "Memory backup could not be found.")
        return 1
    manifest = last / "files.json"
    with extractor._open_regular_text(manifest) as handle:
        entries = json.load(handle)
    if action == "seal":
        if any("after" in entry for entry in entries):
            print("Yedek zaten hazır." if tr else "Backup is already ready.")
            return 1
        for entry in entries:
            _, entry["after"] = _read_file(_file(ws, entry["path"]))
        extractor.write_json(manifest, entries)
        print("Bellek yedeği hazır." if tr else "Memory backup is ready.")
        return 0

    if any("after" not in entry for entry in entries):
        print("Bellek yedeği tamamlanmamış." if tr else "Memory backup is unfinished.")
        return 1
    refused = False
    for index, entry in enumerate(entries):
        try:
            path = _file(ws, entry["path"])
            _, current = _read_file(path)
            if current == entry["before"]:
                continue
            if current == entry["after"]:
                _restore(path, last / str(index), entry["before"])
                print(f"Geri alındı: {path}" if tr else f"Restored: {path}")
                continue
            message = "Dosya yeniden değişti. Geri alınmadı" if tr else "File changed again. Left in place"
            print(f"{message}: {path}")
        except (extractor.AuditError, OSError):
            path = entry["path"]
            print(f"Dosya geri alınamadı: {path}" if tr else f"Could not restore: {path}")
        refused = True
    if refused:
        return 1
    shutil.rmtree(last)
    print("Bellek değişiklikleri geri alındı." if tr else "Memory changes undone.")
    return 0


def _command_language(chosen):
    sys.path.insert(0, str(HERE.parents[1] / "uos-benchmarks" / "scripts"))
    try:
        from uos import command_language
        return command_language(chosen)
    except ImportError:
        return chosen or _locale()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--lang", choices=("en", "tr"))
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("auto", "ask"):
        commands.add_parser(name).add_argument("setting", choices=("on", "off", "status"))
    commands.add_parser("backup").add_argument("files", nargs="+")
    commands.add_parser("seal").add_argument("backup", nargs="?")
    for name in ("later", "undo", "_count"):
        commands.add_parser(name)
    args = parser.parse_args(argv)
    ws = args.workspace.resolve()
    out = _out(ws)
    if args.command == "_count":
        timer = Timer(TIMEOUT, os._exit, args=(1,))
        timer.daemon = True
        timer.start()
        try:
            _count(ws)
        except (extractor.AuditError, OSError):
            return 1
        finally:
            timer.cancel()
        return 0

    tr = _command_language(args.lang) == "tr"
    try:
        if args.command in ("auto", "ask"):
            automatic = args.command == "auto"
            key = "off" if automatic else "ask"
            if args.setting != "status":
                _change(ws, **{key: (args.setting == "on") != automatic})
            enabled = bool(extractor.read_due(out).get(key)) != automatic
            if tr:
                label = "Otomatik bellek incelemesi" if automatic else "Değişiklik onayı"
                print(f"{label} {'açık' if enabled else 'kapalı'}.")
            else:
                label = "Automatic memory review" if automatic else "Approval for each proposal"
                print(f"{label} is {'on' if enabled else 'off'}.")
        elif args.command == "later":
            later(ws)
            print("Bellek hatırlatması ertelendi." if tr else "Memory notice postponed.")
        else:
            if not _ready(out) or extractor._is_symlink_or_reparse(out / "backups"):
                raise OSError(str(out))
            with extractor.cursor_lock(out, ".memory-backup"):
                if args.command == "backup":
                    target = backup(ws, args.files)
                    print(f"Bellek yedeği {target}." if tr else f"Memory backup at {target}.")
                else:
                    return _backup_action(ws, args.command, tr, getattr(args, "backup", None))
        return 0
    except (extractor.AuditError, OSError, ValueError) as exc:
        message = "Bellek işlemi tamamlanamadı." if tr else "Could not complete the memory command."
        print(f"{message} {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    extractor.configure_stdio()
    sys.exit(main())
