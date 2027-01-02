"""Private relay state, conversation and local manager selection. No client is run here."""

from collections import deque
from contextlib import contextmanager, nullcontext, suppress
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import sys
import time

sys.path.insert(0, str(Path(__file__).absolute().parent))

import accounts
from catalogs import safe_output, write_atomic
import codex_pool
import connect_ai
from config_folder import config_dir
import live_quota
import logins
import manager_lock
import pool_limits
import read_quota
from receipt import redact, utc_now
import resolve_lanes as lanes
import runners
from shared_quota import write_file
from state_lock import file_mutex, state_lock
import usage_credits


class RelayError(ValueError):
    """The first argument is the English message, the rest are its format values."""


NO_PROFILE = "Set up Quebee in this project first. Ask your AI to start working with Quebee here."
FORGET_ON = "Turn off the chat in the panel before forgetting its data."
APP_ONLY = "Only the app can change the model of this chat now."
SORTED = "Turn off Automatic before you move accounts yourself."
NO_REMOTE = "Full access needs a branch that is connected to an online repository. Here “Approve for me” is enough."
WORDS = {
    "Choose a private folder outside the project.": "Projenin dışında özel bir klasör seç.",
    "The relay data could not be read or saved.": "Devir bilgileri okunamadı veya kaydedilemedi.",
    "Check the project accounts and limits.": "Projenin hesaplarını ve sınırlarını kontrol et.",
    "Choose an account from the list.": "Listeden bir hesap seç.",
    "This account cannot take over now. Turn it on or choose another one.": "Bu hesap şu an devralamaz. Hesabı aç veya başka birini seç.",
    "Turn this on under Managers first.": "Önce Yöneticiler ekranında bunu aç.",
    "The manager still runs an older version of Quebee. Try again when its present work is finished.":
        "Yönetici hâlâ Quebee'nin eski sürümüyle çalışıyor. Şu anki işi bitince yeniden dene.",
    "This account manages the project already.": "Projeyi zaten bu hesap yönetiyor.",
    "Only Claude Code can compact, and only once it has answered. Refresh instead.":
        "Yalnızca Claude Code sıkıştırabilir, o da en az bir cevap verdikten sonra. Bunun yerine tazele.",
    "Choose a handover limit from the list.": "Listeden bir devir sınırı seç.",
    "Choose a model from the list.": "Listeden bir model seç.",
    "Choose a thinking level from the list.": "Listeden bir düşünme seviyesi seç.",
    "API accounts have no fast mode.": "API hesaplarında hızlı mod yok.",
    "Only Codex has a fast mode here.": "Hızlı mod burada yalnızca Codex'te var.",
    "Move the account up or down.": "Hesabı yukarı veya aşağı taşı.",
    "Choose on or off.": "Açık veya kapalı seç.",
    "Choose permission to push or release.": "Gönderme veya yayımlama iznini seç.",
    "Allow": "İzin ver", "Deny": "Reddet", "No": "Hayır", "My own chat": "Kendi sohbetim", "Keep this manager": "Bu yönetici kalsın",
    "Choose ask, auto or full.": "ask, auto veya full seç.",
    NO_REMOTE: "Tam yetki için dalın çevrimiçi bir depoya bağlı olması gerekir. Burada “Benim yerime onayla” yeterli.",
    "Choose a branch to push to.": "Gönderilecek dalı seç.",
    "Choose a duration above zero and up to 8 hours.": "Sıfırdan uzun, en çok 8 saatlik bir süre seç.",
    "Check the message and try again.": "Mesajı kontrol edip tekrar dene.",
    "Keep the message within 16 KB.": "Mesaj en fazla 16 KB olmalı.",
    "Select up to 1000 characters in one message.": "Bir mesajdan en fazla 1000 karakter seç.",
    "Write a reply of up to 2000 characters.": "En fazla 2000 karakterlik bir yanıt yaz.",
    "Quote up to 10 passages in one message.": "Bir mesajda en çok 10 alıntı yap.",
    "Choose a message to quote.": "Alıntılamak için bir mesaj seç.",
    "Choose one of your own messages to edit.": "Düzenlemek için kendi mesajlarından birini seç.",
    "Keep the handover note within 6 KB.": "Devir notu en fazla 6 KB olmalı.",
    NO_PROFILE: "Önce bu projede Quebee'yi kur. Yapay zekâna burada Quebee ile çalışmaya başlamasını söyle.",
    SORTED: "Hesapları kendin taşımak için önce Otomatik'i kapat.",
    APP_ONLY: "Bu sohbetin modelini şu an yalnızca kendi uygulaması değiştirebilir.",
    FORGET_ON: "Verileri silmeden önce panelden yazışmayı kapat.",
}
BROKEN = "The relay data could not be read or saved."
WATCH_LOCK = ".watch.lock"
PHASES = ("off", "watching", "running", "waiting", "stopped", "finished")
MODES = ("ask", "auto", "full")  # What waits for the user's yes. "full" ends by itself.
CONTROLS = ("handover", "pause", "resume", "stop", "back", "stay", "fresh")
CLIENTS = {"codex": "codex", "claude": "claude", "gemini": "agy"}
LABELS = {"codex": "Codex", "claude": "Claude", "gemini": "Antigravity"}
# Only manager presets from the resolver catalog. Antigravity takes the effort suffix too.
MODELS = {"codex": {"gpt-6.3-astra": "high", "gpt-6.2-sol": "xhigh"},
          "claude": {"claude-opus-5-6": "high", "claude-fable-5-2": "medium"},
          "gemini": {"gemini-4-neon": "high"}}  # The recommended effort of each model.
EFFORTS = ("low", "medium", "high", "xhigh", "max")
HANDOVER_LIMITS = (0, 5, 10, 15, 20, 30, 50)  # Percent left. 5 without a chosen account is the default.


def api_manager(manager):
    return (manager or {}).get("pool", "").startswith("api:")


def efforts(provider):
    """Levels at which a model works alone. "ultra" and "ultracode" start helpers that Quebee cannot see."""
    if provider == "api":
        return ("default",)
    return EFFORTS[:4] if provider == "gemini" else EFFORTS

_CODEX_READINGS = {}


def folder(ws):
    project = Path(ws).resolve()
    override = os.environ.get("QUEBEE_RELAY_HOME")
    base = Path(override).expanduser() if override else config_dir() / "relay"
    root = Path(os.path.abspath(base)) / hashlib.sha256(str(project).encode()).hexdigest()[:16]
    if project in root.parents or root == project:
        raise RelayError("Choose a private folder outside the project.")
    try:
        for path in (*reversed(root.parents), root):
            try:
                mode = path.lstat().st_mode
            except FileNotFoundError:
                path.mkdir(mode=0o700, exist_ok=True)
                mode = path.lstat().st_mode
            if stat.S_ISLNK(mode) or getattr(path, "is_junction", lambda: False)():
                raise RelayError("Choose a private folder outside the project.")
        if not stat.S_ISDIR(mode):
            raise RelayError(BROKEN)
        if os.name != "nt" and stat.S_IMODE(mode) != 0o700:
            root.chmod(0o700)
    except OSError as error:
        raise RelayError(BROKEN) from error
    return root


def _path(ws, name):
    try:
        path = safe_output(folder(ws), name)
        with suppress(FileNotFoundError):
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise RelayError(BROKEN)
        return path
    except (OSError, ValueError) as error:
        raise RelayError(BROKEN) from error


@contextmanager
def _locked(ws, *, quick=False):
    try:
        path = _path(ws, "state.json")
        with (file_mutex(path.with_name(".state.json.lock"), timeout_sec=2) if quick else state_lock(path)):
            yield
    except RelayError:
        raise
    except (OSError, ValueError, TypeError, RecursionError) as error:
        raise RelayError(BROKEN) from error


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _number(value):
    return type(value) is int and value >= 0


def _branch(name):
    return (_text(name) and name not in ("@", "HEAD") and not name.startswith("-")
            and not re.search(r"[\x00-\x20\x7f~^:?*\[\\]|\.\.|@{|\.$", name)
            and all(part and not part.startswith(".") and not part.endswith(".lock") for part in name.split("/")))


def _valid(name, data):
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        return False
    if name == "settings":
        rows = data["order"]
        return (all(type(data[key]) is bool for key in ("enabled", "handover", "adapt")) and isinstance(rows, list)
                and data["mode"] in (None, *MODES) and data["lang"] in (None, "en", "tr") and _number(data["picked"])
                and all(row.keys() == {"pool", "model", "effort", "fast", "on"}
                        and type(row["on"]) is bool and type(row["fast"]) is bool
                        and (provider := row["pool"].partition(":")[0]) in MODELS and row["model"] in MODELS[provider]
                        and row["effort"] in efforts(provider) and (provider == "codex" or not row["fast"])
                        for row in rows)
                and len({row["pool"] for row in rows}) == len(rows))
    for manager in (data["first"], data["manager"]):
        if manager is not None and (manager.keys() != {"pool", "model", "effort", "label"}
                                    or not all(map(_text, manager.values()))):
            return False
    return (data["phase"] in PHASES and all(_number(data[k]) for k in ("generation", "empty", "read"))
            and all(data[k] is None or (_number(data[k]) and data[k] > 0) for k in ("pid", "question", "approval"))
            and (data["session"] is None or isinstance(data["session"], str))
            and (data["reason"] is None or isinstance(data["reason"], list) and len(data["reason"]) == 2
                 and all(map(_text, data["reason"])))  # English and Turkish
            and (data["context"] is None or isinstance(data["context"], list) and len(data["context"]) == 2
                 and _number(data["context"][0]) and (data["context"][1] is None or _number(data["context"][1])))
            and all(data[k] is None or lanes._quota_time(data[k]) for k in ("beat", "until"))
            and isinstance(data["handovers"], list) and len(data["handovers"]) <= 50
            and all(h.keys() == {"at", "from", "to", "why", "accepted"} and lanes._quota_time(h["at"])
                    and h["why"] in ("quota", "crash", "hang", "asked", "login") for h in data["handovers"]))


def _record(ws, name, data=None):
    path = _path(ws, name + ".json")
    defaults = {
        "settings": dict(version=1, enabled=False, handover=True, mode=None, adapt=False, picked=0, lang=None, order=[]),
        "state": dict(version=1, generation=0, phase="off", manager=None, first=None, session=None, context=None,
                      handovers=[], empty=0, read=0, question=None, approval=None, until=None, reason=None, pid=None, beat=None),
    }
    writing = data is not None
    try:
        if not writing:
            try:
                data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=accounts._unique)
            except FileNotFoundError:
                return defaults[name]
            if name == "settings":
                data.setdefault("handover", True)
        if not _valid(name, data) or data.keys() != defaults[name].keys():
            raise RelayError(BROKEN)
        if writing:
            # Versions before v4.9 know no chat without handover. They must refuse this file, not hand over.
            if name == "settings" and data["handover"]:
                data = {key: value for key, value in data.items() if key != "handover"}
            write_file(path, data)  # Private mode before replacement, as for the manager lock.
        return data
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError) as error:
        raise RelayError(BROKEN) from error


def settings(ws):
    return _record(ws, "settings")


def grants(ws):
    """What full access allows and until when, or None."""
    try:
        try:
            data = json.loads(_path(ws, "grants.json").read_text(encoding="utf-8"), object_pairs_hook=accounts._unique)
        except FileNotFoundError:
            return None
        if (data.keys() != {"version", "branch", "until", "remote", "destination", "head"} or data["version"] != 1
                or not _branch(data["branch"]) or not _text(data["remote"]) or not lanes._quota_time(data["until"])
                or not data["until"].endswith(("Z", "+00:00")) or not re.fullmatch(r"[0-9a-f]{64}", data["destination"])
                or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", data["head"])):
            raise RelayError(BROKEN)
        return data
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError) as error:
        raise RelayError(BROKEN) from error


def state(ws):
    return _record(ws, "state")


def save_state(ws, **changes):
    with _locked(ws):
        current = state(ws)
        if current["phase"] == "off" and changes.get("phase") == "watching":
            current["first"] = current["manager"] = None
        manager = changes.get("manager", current["manager"])
        if manager != current["manager"]:
            changes["generation"] = current["generation"] + 1
            changes["session"] = changes.get("session") if current["manager"] is None else None
            if current["first"] is None:
                changes.setdefault("first", manager)
            elif manager is not None:
                changes["first"] = current["first"]
        if current["phase"] == "watching" and current["approval"] and (
                changes.get("phase", "watching") != "watching" or "generation" in changes):
            turn = interactive(ws)
            if turn.get("request"):
                cancel_permission(ws, turn)
                current["approval"] = None
        if isinstance(changes.get("handovers"), list):
            changes["handovers"] = changes["handovers"][-50:]
        return _record(ws, "state", {**current, **changes})


def _switch(on):
    if type(on) is not bool:
        raise RelayError("Choose on or off.")


def _grant(ws, branch, hours):
    if type(hours) not in (int, float) or not 0 < hours <= 8:
        raise RelayError("Choose a duration above zero and up to 8 hours.")
    if branch is not None and not _branch(branch):
        raise RelayError("Choose a branch to push to.")
    # Resolve the same destination that publishing will use, without contacting it.
    from subprocess import SubprocessError
    from relay_publish import CHECK_FAILED, NO_UPSTREAM, PublishError, Repository, _env

    try:
        project = Path(ws).resolve(strict=True)
        repo = Repository(project, _env(project), branch=branch)
    except PublishError as error:
        raise RelayError(NO_REMOTE if str(error) in (CHECK_FAILED, NO_UPSTREAM) else str(error)) from error
    except (OSError, ValueError, SubprocessError) as error:
        raise RelayError(NO_REMOTE) from error
    until = datetime.now(timezone.utc) + timedelta(hours=hours)
    write_file(_path(ws, "grants.json"), dict(version=1, until=lanes.format_iso_precise(until), branch=repo.branch,
                                              head=repo.head, remote=repo.address, destination=repo.destination))


def allowed(ws, branch=None):
    """Full access is on, for this branch if one is named."""
    row, now = grants(ws), datetime.now(timezone.utc)
    return bool(settings(ws)["mode"] == "full" and row and branch in (None, row["branch"])
                and now < lanes.parse_iso_utc(row["until"]) <= now + timedelta(hours=8, minutes=1))


STEP = ("do", "ok", "detail", "lines")  # What a manager did. Only the panel shows these rows.


def quotes(row):
    """The passages that the user quoted. A stored row keeps the first alone, because versions up to v4.8.1 read only that."""
    quote = row.get("quote") or []
    return quote if isinstance(quote, list) else [quote, *row.get("more", ())]


def check_quote(quote):
    if isinstance(quote, list):
        if not 1 < len(quote) <= 10:
            raise RelayError("Quote up to 10 passages in one message.")
        for part in quote:
            if isinstance(part, list):
                raise RelayError("Check the message and try again.")
            check_quote(part)
        return
    if (not isinstance(quote, dict) or quote.keys() - {"reply"} != {"id", "text"} or not _number(quote["id"])
            or not quote["id"] or not _text(quote["text"]) or len(quote["text"]) > 1000):
        raise RelayError("Select up to 1000 characters in one message.")
    if "reply" in quote and (not _text(quote["reply"]) or len(quote["reply"]) > 2000):
        raise RelayError("Write a reply of up to 2000 characters.")


def redacted_quotes(row):
    return [{key: redact(value) if key in ("text", "reply") else value for key, value in quote.items()}
            for quote in quotes(row)]


def _message(sender, kind, text, fields):
    if (sender not in ("user", "manager", "system") or not _text(text)
            or kind not in ("message", "question", "answer", "notice", "control", "step")
            or fields.keys() - {"who", "options", "to", "now", "place", *(("tr",) if sender != "user" else ()),
                                *(("pool",) if (kind, text) == ("control", "handover") else ()),
                                *(("quote",) if sender == "user" and kind in ("message", "answer") else ()),
                                *(("edit",) if (sender, kind) == ("user", "message") else ()),
                                *(STEP if kind == "step" else ()), *(("approve",) if kind == "question" else ())}
            or not _text(fields.get("tr", text)) or not isinstance(fields.get("approve", {}), dict)
            or kind == "step" and (sender != "system" or type(fields.get("ok")) is not bool)
            or fields.get("place", "chat") not in ("chat", "panel")
            or not _text(fields.get("pool", "any"))
            or fields.get("who") is not None and not _text(fields["who"])
            or type(fields.get("now", False)) is not bool
            or "edit" in fields and (not _number(fields["edit"]) or not fields["edit"])
            or fields.get("now") and (sender, kind) != ("user", "message")
            or kind == "control" and (sender != "user" or text not in CONTROLS)
            or kind == "answer" and (sender != "user" or not _number(fields.get("to")) or not fields["to"])
            or "to" in fields and kind != "answer"
            or "options" in fields and (kind != "question" or not isinstance(fields["options"], list)
                                        or not all(map(_text, fields["options"])))):
        raise RelayError("Check the message and try again.")
    if len(text.encode()) > 16 * 1024:
        raise RelayError("Keep the message within 16 KB.")
    if "quote" in fields:
        check_quote(fields["quote"])


def _chat(path, *, repair=False):
    if not path.exists():
        return
    with path.open("r+b" if repair else "rb") as stream:
        previous = 0
        for line in stream:
            if not line.endswith(b"\n"):  # A cut can split a UTF-8 character.
                if repair:
                    stream.truncate(stream.tell() - len(line))
                return
            row = json.loads(line)
            stamp = lanes._quota_time(row.get("at")) if isinstance(row, dict) else None
            if (not isinstance(row, dict) or not _number(row.get("id")) or row["id"] <= previous
                    or not stamp or not {"from", "kind", "text"} <= row.keys()):
                raise RelayError(BROKEN)
            previous = row["id"]
            yield row, stamp


def watch_version(ws, pid):
    path = _path(ws, "watch.json")
    running = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return running.get("version") if pid and running.get("pid") == pid else "4.8.0"


def built():
    """The newest change of the relay's own files. A trial can change them without a new version."""
    return max(path.stat().st_mtime_ns for path in Path(__file__).parent.glob("*.py"))


def watch_built(ws, pid):
    path = _path(ws, "watch.json")
    running = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return running.get("built") or 0 if running.get("pid") == pid else 0


def older_watch(ws):
    """Under the state lock. A v4.8.0 watcher puts panel messages on the command line."""
    try:
        with file_mutex(folder(ws) / WATCH_LOCK, timeout_sec=0):
            return False
    except TimeoutError:
        from auto_update import newer

        return not newer(watch_version(ws, state(ws)["pid"]), "4.8.0")


def publish_waiting(ws):
    """Only the new watcher, holding both locks, can make the rows visible to v4.8.0 hooks."""
    path = _path(ws, "chat.jsonl")
    rows = [row for row, _ in _chat(path)]
    changed = False
    for row in rows:
        if row.get("place") == "waiting":
            row["place"] = "panel"
            changed = True
    if changed:
        write_atomic(path, "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), newline="\n")


def post(ws, sender, kind, text, *, require_enabled=False, _held=False, _source=None, _request=None, **fields):
    with (nullcontext() if _held else _locked(ws)):
        if require_enabled and not settings(ws)["enabled"]:
            return None
        _message(sender, kind, text, fields)
        for key in ("who", "tr"):
            if fields.get(key):
                fields[key] = redact(fields[key])
        if "options" in fields:
            fields["options"] = [redact(option) for option in fields["options"]]
        cited = redacted_quotes(fields)
        if cited:
            fields["quote"] = cited if len(cited) > 1 else cited[0]
        unknown = {quote["id"] for quote in cited}
        path = _path(ws, "chat.jsonl")
        number, question, edited = 0, False, "edit" not in fields
        held = False
        cutoff = datetime.now(timezone.utc) - timedelta(days=30)
        read, expired, references = None, set(), {}
        for row, stamp in _chat(path, repair=True):
            number = row["id"]
            held = held or row.get("place") == "waiting"
            if _source and row.get("source") == _source:  # Restart between append and transcript cursor.
                return row
            if number in unknown and row["kind"] in ("message", "answer", "question"):
                unknown.remove(number)
            if number == fields.get("edit"):
                edited = (row["from"], row["kind"]) == ("user", "message")
            if "quote" in row:
                references[number] = {quote["id"] for quote in quotes(row)}
            if number == fields.get("to"):
                question = row if row.get("kind") == "question" else None
            elif "to" in row and row["to"] == fields.get("to"):
                question = False
            if stamp < cutoff:
                if read is None:
                    current = state(ws)
                    turn = {}
                    try:
                        turn = json.loads(_path(ws, "turn.json").read_text(encoding="utf-8"))
                    except FileNotFoundError:
                        pass
                    # A pending manager turn can still retry rows already marked as read.
                    read = min(current["read"], turn.get("since", current["read"]))
                    control, opened = turn.get("control", 0), {current["question"], current["approval"]} - {None}
                if (number <= read and number not in opened and row.get("to") not in opened
                        and (row["kind"] not in ("control", "answer") or number <= control)):
                    expired.add(number)
        if kind == "answer" and (not question or fields["to"] not in map(state(ws).get, ("question", "approval"))):
            raise RelayError("Check the message and try again.")
        if kind == "answer" and (question.get("approve") or {}).get("do") == "permission":
            if not _request or question["approve"].get("request") != _request:
                raise RelayError("Check the message and try again.")
        elif _request is not None:
            raise RelayError("Check the message and try again.")
        if unknown:
            raise RelayError("Choose a message to quote.")
        if not edited:
            raise RelayError("Choose one of your own messages to edit.")
        if fields.get("now") or kind == "control" and text in ("stop", "pause", "handover", "back", "fresh"):
            cancel_permission(ws, interactive(ws))
        row = {"id": number + 1, "at": utc_now(), "from": sender, "kind": kind, "text": redact(text), **fields}
        _message(sender, kind, row["text"], fields)
        if len(cited) > 1:
            row.update(quote=cited[0], more=cited[1:])
        if sender == "user" and kind == "message" and fields.get("place") == "panel" and (held or older_watch(ws)):
            # A later row must not advance the chat's delivery cursor past a held row during replacement.
            from relay import start_watch

            start_watch(ws)
            row["place"] = "waiting"
        if _source:
            row["source"] = _source
        if _request:
            row["permission"] = True  # An audit entry, never a user prompt.
        line = json.dumps(row, ensure_ascii=False) + "\n"
        # A retained quote still needs its original, even across a restart.
        expired -= {quote["id"] for quote in cited}
        if expired:
            for reply, sources in reversed(references.items()):
                if reply not in expired:
                    expired -= sources
        if expired:
            with suppress(Exception):
                import relay_memory

                rows = relay_memory.load(ws)
                expired -= relay_memory.sources(rows, relay_memory.decisions(ws))
        if expired:
            kept = [json.dumps(item, ensure_ascii=False) + "\n" for item, _ in _chat(path) if item["id"] not in expired]
            kept.append(line)
            write_atomic(path, "".join(kept), newline="\n")
        else:
            flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
            with os.fdopen(os.open(path, flags, 0o600), "ab") as stream:
                stream.write(line.encode())
        return question if _request else row


def process_alive(pid):
    """Only a definite 'gone' permits a second writer. An inaccessible process is unknown."""
    if type(pid) is not int or not 1 < pid <= 0x7fffffff:
        return None
    if os.name == "nt":
        import ctypes as ct
        from ctypes import wintypes as wt

        kernel = ct.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wt.HANDLE
        handle = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return False if ct.get_last_error() == 87 else None  # ERROR_INVALID_PARAMETER
        try:
            return {0: False, 258: True}.get(kernel.WaitForSingleObject(wt.HANDLE(handle), 0))
        finally:
            kernel.CloseHandle(wt.HANDLE(handle))
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return None


def stamp(path):
    try:
        info = path.lstat()
        return info.st_mtime_ns, info.st_size
    except OSError:
        return None


def wait_for_change(path, previous, *, interval=0.03):
    for _ in range(round(1 / interval)):
        time.sleep(interval)
        if stamp(path) != previous:
            return True
    return False


def interactive(ws):
    try:
        return json.loads(_path(ws, "interactive.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def cancel_permission(ws, turn, *, expired=False):
    """Under the relay lock. Only the live hook's card belongs to the interactive turn."""
    request = turn.pop("request", None)
    if request:
        current = state(ws)
        if current["approval"] == request["id"]:
            _record(ws, "state", dict(current, approval=None))
            if expired:
                post(ws, "system", "notice", "No answer in 10 minutes. Quebee did not give permission.",
                     tr="10 dakika içinde yanıt gelmedi. Quebee izin vermedi.", _held=True)
        write_file(_path(ws, "interactive.json"), turn)


def permission_live(ws, current, turn):
    request = turn.get("request")
    if not request or current["approval"] != request["id"] or current["phase"] != "watching":
        return False
    app = turn.get("child") if turn.get("background") else turn.get("pid")
    return (turn.get("open") and not turn.get("stopped") and not turn.get("failure")
            and not (turn.get("overlap") if turn.get("background") else turn.get("ended"))
            and request["generation"] == current["generation"] and request["until"] > time.time()
            and process_alive(request["pid"]) is True and (not app or process_alive(app) is True)
            and (not request["watcher"] or request["watcher"] == current["pid"] and process_alive(current["pid"]) is True)
            and settings(ws)["enabled"])


def reap_permission(ws):
    """A killed hook cannot run its finally block. Caller holds the state lock."""
    current = state(ws)
    if current["approval"]:
        turn = interactive(ws)
        if turn.get("request") and not permission_live(ws, current, turn):
            cancel_permission(ws, turn, expired=time.time() >= turn["request"]["until"])
            current = state(ws)
    return current


def permission_proof(request, question, choice):
    # The per-call key stays in the private relay directory. Sign the entire card
    # so even an edited command in the display log cannot authorize the original.
    data = json.dumps([question, choice], sort_keys=True).encode()
    return hmac.digest(bytes.fromhex(request["key"]), data, "sha256")


def panel_permission(ws, number, choice, ticket):
    """Only called by the panel's answer handlers. Send directly to this waiting hook.

    chat.jsonl records the response for display. No hook reads a decision from it.
    """
    with _locked(ws):
        current, turn = state(ws), interactive(ws)
        if (choice not in ("Allow", "Deny") or not ticket or number != current["approval"]
                or not permission_live(ws, current, turn)):
            raise RelayError("Check the message and try again.")
        request = turn["request"]
        question = post(ws, "user", "answer", choice, place="panel", to=number, _held=True, _request=ticket)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as channel:
            channel.sendto(permission_proof(request, question, choice), ("127.0.0.1", request["port"]))


def inbox(ws, turn):
    """Under the state lock. A pending change of manager takes priority over delivery."""
    current = state(ws)
    if current["phase"] != "watching" or not settings(ws)["enabled"] or turn.get("failure"):
        return []
    after = max(current["read"], turn.get("delivered", 0))
    messages = []
    control = None
    for row, _ in _chat(_path(ws, "chat.jsonl")):
        if row["id"] <= after or row["from"] != "user":
            continue
        if row["kind"] == "control" and row["text"] in ("handover", "pause", "stop", "back"):
            if control is None:
                path = _path(ws, "turn.json")
                control = json.loads(path.read_text(encoding="utf-8"))["control"] if path.exists() else 0
            if row["id"] > control:
                return []
        if row["kind"] == "message" and row.get("place") == "panel":
            messages.append(row)
    return newest(messages)


def newest(rows):
    """Leave out messages that the user edited before anyone read them."""
    edited = {row.get("edit") for row in rows}
    return [row for row in rows if row["id"] not in edited]


def replaced(ws, row, turn):
    """The message that this one replaces, if the chat has read it. No app lets another program take it back."""
    if "edit" not in row:
        return None
    seen = max(state(ws)["read"], turn.get("delivered", 0), *(sent[1] for sent in turn.get("sent", ())))
    users = {old["id"]: old for old, _ in _chat(_path(ws, "chat.jsonl")) if old["from"] == "user" and old["id"] < row["id"]}
    old = users.get(row["edit"])
    while old and old["id"] > seen and old.get("place") != "chat":
        old = users.get(old.get("edit"))
    return old


def digest(text):
    return hashlib.sha256(text.strip().encode("utf-8", "replace")).hexdigest()


def edit_note(ws, rows):
    """What the chat has to know about edited messages. It goes beside the message, so the user sees only the new version."""
    turn = interactive(ws) if any("edit" in row for row in rows) else {}
    tr = settings(ws)["lang"] == "tr"

    def versions(old, row):
        texts = [panel_text(ws, [item], plain=True) for item in (old, row)]
        # A long unchanged passage can otherwise hide the entire edit.
        if texts[0][:300] == texts[1][:300] and texts[0] != texts[1]:
            start = len(os.path.commonprefix(texts)) - 100
            texts = ["…" + text[start:] for text in texts]
        return [text if len(text) <= 300 else text[:299] + "…" for text in texts]

    return "\n\n".join((
        "Kullanıcı Quebee panelinde daha önceki bir mesajını düzenledi. Eski hâli:\n{}\n\nYeni hâli şimdi geldi:\n{}\n\n"
        "Eskisinden sonra konuşulanları yok say ve yeni hâlinden devam et. Kullanıcı istemedikçe dosya değişikliklerini "
        "geri alma. Bu nottan söz etme." if tr else
        "The user edited an earlier message in the Quebee panel. The old version:\n{}\n\nThe new version has just arrived:\n{}\n\n"
        "Ignore what was said after the old one and go on from the new version. Do not undo file changes unless the user "
        "asks. Do not mention this note.").format(*versions(old, row))
        for row in rows for old in [replaced(ws, row, turn)] if old)


def amend(ws, number, old, after):
    """Under the state lock. The user went back in the app, so this message takes the place of an older one.

    "after" is the last message in front of it that the app still shows. An edit made in the panel has no such field.
    """
    path = _path(ws, "chat.jsonl")
    rows = [dict(row, edit=old, after=after) if row["id"] == number and "edit" not in row else row for row, _ in _chat(path)]
    write_atomic(path, "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), newline="\n")


def panel_text(ws, rows, *, plain=False):
    tr = settings(ws)["lang"] == "tr"

    def message(row):
        title = "Kullanıcı Quebee panelinden yazdı" if tr else "The user wrote in the Quebee panel"
        label = "Alıntı" if tr else "Quoted passage"
        reply = "Yanıt" if tr else "Reply"
        parts = []
        for quote in quotes(row):
            parts.append(f'{label}: {quote["text"]}')
            if "reply" in quote:
                parts.append(f'{reply}: {quote["reply"]}')
        text = "\n\n".join([*parts, row["text"]])
        return text if plain else f"{title}:\n{text}"
    return "\n\n".join(map(message, rows))


def delivered(turn, through):
    # The handover cursor (state.read) waits for a successful Stop.
    turn.update(delivered=max(through, turn.get("delivered", 0)), panel=True, open=True, stopped=False, wait=None)
    for key in ("queued", "queue_sent", "quiet", "knocked", "knocks"):
        turn.pop(key, None)


def sending(turn, text, rows, note=""):
    """The hook of the app finds its message in this list, also when another one overtook it, and adds the note."""
    turn["sent"] = [*turn.get("sent", ())[-7:], [digest(text), rows[-1]["id"], *([note] if note else [])]]


def waiting(turn):
    """A message that Quebee gave to the app and that its hook has not shown yet."""
    sent = turn.get("sent")
    return bool(sent) and sent[-1][1] > turn.get("delivered", 0)


def _settle(ws, turn, through):
    """Under the state lock. A panel message that this chat has not received yet stays unread, and so does all after it."""
    current, read = state(ws), 0
    if current["phase"] != "watching":
        return
    seen = max(current["read"], turn.get("delivered", 0))
    for row, _ in _chat(_path(ws, "chat.jsonl")):
        if (row["id"] > through or row["id"] > seen and (row["from"], row["kind"]) == ("user", "message")
                and row.get("place") in ("panel", "waiting")):
            break
        read = row["id"]
    if read > current["read"]:
        _record(ws, "state", dict(current, read=read))


def settle(ws, turn):
    """The chat has finished its answer."""
    _settle(ws, turn, max(turn.get("delivered", 0), turn.get("prompt") or 0))


def noted(ws):
    """The manager has just saved its note, which covers all that it knows."""
    with _locked(ws):
        _settle(ws, interactive(ws), float("inf"))


def _mind(turn):
    """The model and the thinking level of the user's own chat."""
    model, effort = turn.get("model"), turn.get("effort")
    if model and turn["client"] == "antigravity" and model.rpartition("-")[2] in EFFORTS:
        model, _, effort = model.rpartition("-")
    return dict(model=model, effort=effort)


def tunable(turn):
    """Can Quebee change the model of the user's own chat? Only trying shows whether Codex lets go of a chat."""
    if api_manager(turn.get("manager")) or not turn.get("session") or not turn.get("model"):
        return False
    return bool(turn.get("module") and turn.get("tunes") if turn["client"] == "claude" else
                turn.get("desktop") if turn["client"] == "antigravity" else
                turn.get("held", 0) < time.time()) or process_alive(turn.get("pid")) is False


BIG = ("fresh", "compact")


def freshable(turn):
    """Can the user's own chat go on in a new conversation? Antigravity shortens its chats by itself."""
    if api_manager(turn.get("manager")):
        return False
    if turn.get("client") == "claude":
        return tunable(turn) and bool(turn.get("freshens")) and process_alive(turn.get("pid")) is not False
    return turn.get("client") == "codex" and bool(turn.get("session") and turn.get("model"))


def compactable(turn):
    return freshable(turn) and tunable(turn)


def moved(ws, turn, session, **more):
    """The same chat goes on in a new conversation of its app. Caller holds the lock."""
    kept = ("client", "home", "manager", "delivered", "pid", "model", "effort", "fast", "window", "fixed", "permission", "sandbox",
            "policy", "reviewer", "warned", "tunes", "freshens", "freshened")
    if refreshing(turn):
        post(ws, "system", "notice", "Context refreshed. The chat goes on in a new conversation.",
             tr="Bağlam tazelendi. Sohbet yeni bir yazışmada kaldığı yerden sürüyor.", _held=True)
    with suppress(Exception):  # Without it only the search for older messages is missing.
        import relay_memory

        more["past"] = relay_memory.past(ws, turn)
        relay_memory.remember(ws, turn)
    return dict({key: turn[key] for key in kept if key in turn}, session=session, open=False, prompt=0, at=utc_now(), seen=utc_now(),
                **more)


def refreshing(turn):
    return time.time() - turn.get("refreshing", 0) < 300


def claude_windows(ws):
    """At how many tokens Claude Code shortens a chat by itself, for each login and model. relay.py asks for it."""
    with suppress(OSError, ValueError):
        data = json.loads(_path(ws, "windows.json").read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    return {}


def fitting(ws, home, model, used, window):
    """Claude names the window of the model, which can be larger than the part it uses."""
    least = claude_windows(ws).get(f"{home}|{model}", {}).get("window")
    return least if least and used and used <= least < (window or least + 1) else window


def _context(ws, turn):
    from hook_events import _relay_transcript, read_context

    desk = turn.get("client") == "antigravity"
    used, window, _ = read_context(str(_relay_transcript(turn.get("transcript")) or ""), desk)
    window = window or (runners.AGY_WINDOW if desk else turn.get("window"))
    if turn.get("client") == "claude" and not turn.get("fixed"):
        window = fitting(ws, turn.get("home"), turn.get("model"), used, window)
    return used, window


def overfull(ws, turn):
    """Refresh an idle chat at most once after each message, if the user wants that."""
    from hook_events import context_limits
    from relay import at_work

    mark = max(turn.get("prompt", 0), turn.get("delivered", 0))
    if (turn.get("freshened") == mark or not refreshes(ws) or state(ws)["phase"] != "watching"
            or not freshable(turn) or turn["client"] == "codex" and not turn.get("panel")):  # Its open window stays behind.
        return None
    used, window = _context(ws, turn)
    if not used or used < context_limits(window)[1] or at_work(ws):
        return None
    turn["freshened"] = mark
    return {"fresh": "now"}


def tune(ws, name, value):
    """The user changes the own chat. A model or thinking level counts from the next message there."""
    with _locked(ws):
        turn, current = interactive(ws), state(ws)
        if current["phase"] != "watching" or not (freshable(turn) if name == "fresh" else tunable(turn)):
            raise RelayError(APP_ONLY)
        provider = turn["manager"]["pool"].partition(":")[0]
        if value not in {"model": (*MODELS.get(provider, ()), _mind(turn)["model"]), "effort": efforts(provider),
                         "speed": ("normal", "fast") if provider == "codex" else (),
                         "fresh": ("now",), "compact": ("now",) if compactable(turn) else ()}.get(name, ()):
            raise RelayError("Choose a model from the list.")
        turn["want"] = {**turn.get("want", {}), name: value}
        write_file(_path(ws, "interactive.json"), turn)


def tuned(turn, all=False):
    """Take the user's choice as the chat's own from now on. The caller tells the app.

    A refresh waits for running units, so it stays unless the caller does that too.
    """
    want = turn.pop("want", None) or {}
    later = {} if all else {key: want.pop(key) for key in BIG if key in want}
    if later:
        turn["want"] = later
    turn.pop("asked", None)
    if want:
        mind = {key: want.get(key, value) for key, value in _mind(turn).items()}
        turn.update(mind)
        if "speed" in want:
            turn["fast"] = want["speed"] == "fast"
        if turn["client"] == "antigravity":  # The name ends with the thinking level.
            turn["model"] = "-".join(filter(None, mind.values()))
    return want


def delivery(ws):
    turn = interactive(ws)
    reason = (turn.get("wait") or ("quota" if turn.get("failure") == "quota" else "queue" if turn.get("queued") else
              "busy" if turn.get("open") else None))
    listener = turn.get("listener") or turn.get("module")  # Before v4.9 only the module left its number.
    if not reason and turn.get("waiter") and (not listener or process_alive(listener) is not False):
        reason = "wake"
    if not reason and turn.get("client"):
        alive = process_alive(turn.get("pid"))  # Codex and Antigravity can be reached while they are open.
        reason = "unknown" if alive is None else "write" if alive and turn["client"] == "claude" else None
    # Only the hook listens, so Claude reads a message as a note. hooks/panel.ts may need a moment to take over.
    note = reason == "wake" and not turn.get("module") and time.time() - turn.get("waits", 0) > 5
    used, window = _context(ws, turn)
    if refreshing(turn):
        reason = None  # It listens again afterwards.
    return dict(client=turn.get("client"), delivered=turn.get("delivered", 0), wait=reason,
                background=bool(turn.get("background")), **_mind(turn), note=note, want=turn.get("want") or {},
                tunable=tunable(turn), context=[used, window] if used else None, fast=bool(turn.get("fast")),
                freshable=freshable(turn), compactable=compactable(turn), refreshing=refreshing(turn))


def chat(ws, after=0, limit=200, *, before=None):
    if not _number(after) or limit is not None and not _number(limit) or before is not None and not _number(before):
        raise RelayError("Check the message and try again.")
    with _locked(ws):
        rows = deque(maxlen=limit)
        for row, _ in _chat(_path(ws, "chat.jsonl")):
            if before is not None and row["id"] >= before:
                break
            if row["id"] > after:
                rows.append(row)
        return list(rows)


def earlier(ws, before):
    return chat(ws, before=before, limit=201)  # One extra tells the page whether it reached the start.


def originals(ws, ids):
    """Look up quoted messages outside the latest page."""
    found = {}
    with _locked(ws):
        for row, _ in _chat(_path(ws, "chat.jsonl")):
            if row["id"] in ids:
                found[row["id"]] = row
                if len(found) == len(ids):
                    break
    return found


def note(ws):
    try:
        return _path(ws, "note.md").read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeError) as error:
        raise RelayError(BROKEN) from error


def save_note(ws, text):
    with _locked(ws):
        if not isinstance(text, str) or len(text.encode()) > 6 * 1024:
            raise RelayError("Keep the handover note within 6 KB.")
        text = redact(text)
        if len(text.encode()) > 6 * 1024:
            raise RelayError("Keep the handover note within 6 KB.")
        path = _path(ws, "note.md")
        if not path.exists():
            path.touch(mode=0o600, exist_ok=False)  # write_atomic preserves the target's mode.
        elif os.name != "nt":
            path.chmod(0o600)
        write_atomic(path, text, newline="\n")


def api_home(ws, pool):
    path = folder(ws) / ("api-" + hashlib.sha256(pool.encode()).hexdigest()[:24])
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        raise RelayError(BROKEN)
    path.mkdir(mode=0o700, exist_ok=True)
    if os.name != "nt":
        path.chmod(0o700)
    return path


def forget(ws):
    if settings(ws)["enabled"]:
        raise RelayError(FORGET_ON)
    with file_mutex(folder(ws) / WATCH_LOCK), _locked(ws):
        if settings(ws)["enabled"]:
            raise RelayError(FORGET_ON)
        files = [_path(ws, name) for name in ("chat.jsonl", "note.md", "interactive.json", "turn.json", "state.json",
                                         "grants.json", "watch.json", "sessions.json",
                                         "decisions.json", "joined.json", "windows.json", "api-managers.json", "compact.json")]
        for home in folder(ws).glob("api-*"):
            if re.fullmatch("api-[0-9a-f]{24}", home.name) and home.is_dir() and not home.is_symlink():
                shutil.rmtree(home)
        for path in files:
            path.unlink(missing_ok=True)


def mode(ws):
    """The choice that counts now. Without one, the project's own autonomous session decides."""
    chosen = settings(ws)["mode"]
    if chosen is None:
        from orchestration_hook import AUTONOMOUS_ACTIVE_RE, _checkpoint_text

        checkpoint = _checkpoint_text(ws)
        active = AUTONOMOUS_ACTIVE_RE.search(checkpoint) or re.search(r"^\s*AUTONOMOUS ACTIVE\s*$", checkpoint, re.M)
        return "auto" if active else "ask"
    return "auto" if chosen == "full" and not allowed(ws) else chosen


def autonomous(ws):
    """The manager decides by itself and asks no questions about the work."""
    return mode(ws) != "ask"


def set_mode(ws, choice, *, branch=None, hours=8):
    if choice not in MODES:
        raise RelayError("Choose ask, auto or full.")
    with _locked(ws):  # The choice and what it allows change together.
        _path(ws, "grants.json").unlink(missing_ok=True)
        if choice == "full":
            _grant(ws, branch, hours)
        _apply(ws, mode=choice)


def end_full(ws, *, now=False):
    """End full access when its time is over. A choice the user makes meanwhile stays."""
    with _locked(ws):
        if settings(ws)["mode"] != "full" or not now and allowed(ws):
            return False
        _path(ws, "grants.json").unlink(missing_ok=True)
        _apply(ws, mode="auto")
        return True


def set_lang(ws, lang):
    """The language of notices is the one the user last used in a panel."""
    if lang in ("en", "tr") and _path(ws, "settings.json").exists() and settings(ws)["lang"] != lang:
        _change(ws, lang=lang)


def _accounts(ws):
    """Use project names first. Include ordinary and unlisted logins without changing the project."""
    listed = accounts.load_all(ws)
    for provider, entries in listed.items():
        for entry in entries:
            home = accounts.home_of(ws, entry)
            default = logins.default_login(provider, Path.home()) if home is None else None
            signed = logins.signed_in(provider, home) if home else bool(default)
            yield provider + ":" + entry["name"], home or default, signed

    config = codex_pool.resolve_config_path(ws)
    if config.is_symlink() or config.parent.is_symlink():
        raise RelayError("Check the project accounts and limits.")
    if config.is_file():
        for seat in codex_pool.load_config(config)["homes"]:
            home = Path(seat["path"])
            expired = seat["expires"] and seat["expires"] < datetime.now().date().isoformat()
            yield "codex:" + seat["name"].lower(), home, not expired and logins.signed_in("codex", home)

    for login in logins.find():
        provider = login["pool"]
        key = provider + ":" + login["name"] if login["own"] else provider
        home = Path(login["folder"])
        # Discovery also finds an installed Antigravity client before its first login.
        if provider != "gemini" or login["own"] or home.is_dir() or logins.signed_in(provider, Path.home()):
            yield key, home, True


def _readings(entries, provider, now):
    """Keep limits separate. A passed five-hour reset says nothing about the weekly counter."""
    for place, entry in enumerate(entries):
        for window in entry.get("supported_windows", lanes.QUOTA_WINDOWS):
            observation = lanes._quota_observation(entry, window)
            pct = observation["pct"]
            reset = lanes._quota_time(observation["resets_at"])
            source = lanes._quota_time(observation["source_time"])
            if reset and reset <= now:
                if pct is None or source is None or source < reset:
                    pct = 0 if provider == "codex" else None
                reset = None
            yield place, window, pct, reset


def quota_windows(entries, provider, now):
    """What the panel shows: each window by itself. A model's own quota stays apart from that of the account."""
    found = {}
    for place, window, pct, reset in _readings(entries, provider, now):
        own = place == 1  # See quota_entries().
        if own and pct is None:
            continue
        old = found.get((own, window))
        if old is None or pct is not None and (old["pct"] is None or pct > old["pct"]):
            found[own, window] = dict(window=window, own=own, pct=pct, reset=lanes.format_iso_precise(reset) if reset else None)
    rows = [found[key] for key in sorted(found, key=lambda key: (key[0], lanes.QUOTA_WINDOWS.index(key[1])))]
    return rows if any(row["pct"] is not None for row in rows) else []


def _quota(entries, provider, now):
    readings = [(pct, reset) for _, _, pct, reset in _readings(entries, provider, now) if pct is not None]
    peak = max((pct for pct, _ in readings), default=None)
    if peak is not None and peak >= 90:
        blocking = [reset for pct, reset in readings if reset and pct >= 90]
        return peak, min(blocking or [reset for _, reset in readings if reset], default=None)
    # A fresh short window cannot renew the smaller weekly allowance.
    return peak, min((reset for pct, reset in readings if reset and pct == peak), default=None)


def _failures(ws, current):
    """A quota refusal can precede the first usage event of a turn."""
    import unit

    failures, early = {}, _early(ws)
    for item in unit.load_units(safe_output(ws, unit.LOG)).values():
        run = item.get("run") or {}
        if run.get("kind") == "quota" and item.get("account"):
            when = lanes._quota_time(run.get("ended") or item.get("time"))
            if when:
                key = item["account"]
                failures[key] = max(failures.get(key, when), when)
    for hand in current["handovers"]:
        if hand["why"] == "quota" and hand["at"] not in early:
            old = hand["from"]
            key = old["pool"] if isinstance(old, dict) else old
            when = lanes.parse_iso_utc(hand["at"])
            failures[key] = max(failures.get(key, when), when)
    return failures


def _early(ws):
    """Handovers at the user's own limit. The account did not refuse work, so it stays usable."""
    try:
        data = json.loads(_path(ws, "early.json").read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError, RecursionError):
        return []


def record_early(ws, at):
    write_file(_path(ws, "early.json"), [*_early(ws), at][-50:])


def quota_entries(pools, pool, model, account=None):
    provider, _, name = pool.partition(":")
    if provider == "api":
        return []
    if account is None:
        # Codex uses a dash for named seats in provider-state.json and the unit log.
        account = pools.get(pool.replace("codex:", "codex-", 1), pools.get(pool, {}))
    entries = [account, pools.get(pool + "/" + model if provider != "codex" and name else model, {})
               or provider == "claude" and usage_credits.model_entry(account, usage_credits.family(model)) or {}]
    if provider == "codex" and name:
        shared = pools.get("codex", {})
        if any(lanes._quota_observation(account, window)["pct"] is not None for window in lanes.QUOTA_WINDOWS):
            # A figure that was read from Codex belongs to one login. A limit that the user wrote counts for all.
            read = tuple(window + "_" for window in lanes.QUOTA_WINDOWS
                         if shared.get(window + "_origin", shared.get("origin")) in ("app_server", "session_log"))
            shared = {key: value for key, value in shared.items() if not key.startswith(read)}
        entries.append(shared)
    return entries


def _codex_reading(home, key, identity, now):
    """Reuse log scans only. Reapply project limits, failures and resets on every call."""
    path = home.resolve()
    login = (key, identity, read_quota._auth_json_account_id(path), live_quota.saved_codex(path, now),
             live_quota.activity(live_quota.codex_login(path)))
    start = time.monotonic()
    cached = _CODEX_READINGS.get(path)
    if cached:
        previous, at, stamp, reading, refusal = cached
        if (previous == login and 0 <= start - stamp < 20 and 0 <= (now - at).total_seconds() < 20
                and (refusal is None or refusal > now)):
            return reading, refusal
    reading = refusal = None
    try:
        reading = read_quota.read_codex(path, now, explicit_codex_home=True, pool=key)
    except read_quota.QuotaError as error:
        if error.kind in ("quota", "sentinel"):
            refusal = error.until or now + timedelta(minutes=15)
    _CODEX_READINGS[path] = login, now, start, reading, refusal
    return reading, refusal


def api_managers(ws):
    try:
        data = json.loads(_path(ws, "api-managers.json").read_text(encoding="utf-8"), object_pairs_hook=accounts._unique)
        return {key: row for key, row in data.items() if key.startswith("api:") and isinstance(row, dict)
                and type(row.get("on")) is bool and _text(row.get("model"))
                and _number(row.get("place")) and 0 < row["place"] <= sys.maxsize}
    except (OSError, ValueError, AttributeError, RecursionError):
        return {}


def remove_api(ws, pool):
    with _locked(ws):
        saved = api_managers(ws)
        removed = saved.pop("api:" + pool, None)
        if removed:
            for row in saved.values():
                if row["place"] > removed["place"]:
                    row["place"] -= 1
            write_file(_path(ws, "api-managers.json"), saved)


def _api_rows(ws, now, restricted, limits, failures, only=None):
    try:
        cards = connect_ai.load(ws)
    except (OSError, ValueError, RecursionError):
        return
    if not any(map(connect_ai.panel_card, cards.values())):
        return
    names = connect_ai.display_names(cards)
    saved = api_managers(ws)
    for key, card in cards.items():
        if (only and only != "api:" + key) or not connect_ai.panel_card(card):
            continue
        models = [m for m in card["models"] if connect_ai.approved(card, m)]
        if not models:
            continue
        pool, client, label = "api:" + key, card["runner"], names[key]
        choice = saved.get(pool, {})
        model = choice["model"] if choice.get("model") in models else models[0]
        pct = reset = None
        unlimited = False
        try:
            ledger = connect_ai.read(connect_ai.budget_path(ws, card))
            _, period, spent, limit = connect_ai.balance(ledger, key, card, now.strftime("%Y-%m"))
            unlimited = limit == connect_ai.NO_LIMIT
            pct = 0 if unlimited else float(spent * 100 / limit)
            if period != "total":
                reset = (now.replace(day=1, hour=0, minute=0, second=0, microsecond=0) + timedelta(days=31)).replace(day=1)
        except (OSError, ValueError, AttributeError, ArithmeticError, RecursionError):
            pass
        failed = max((failures[k] for k in (key, pool, label) if k in failures), default=None)
        if failed and failed <= now < failed + timedelta(minutes=15) and pct is not None and pct < 90:
            refusal = failed + timedelta(minutes=15)
            pct, reset = 100, min(refusal, reset) if reset else refusal
        signed = False
        with suppress(OSError, ValueError, KeyError, RecursionError):
            connect_ai.binding(ws, key, card)
            signed = True
        if not shutil.which(client):
            status = "missing"
        elif not signed:
            status = "login"
        elif restricted and card["data_class"] != "restricted":
            status = "restricted"
        elif pct is None or limits.get(key) == "close" or runners.resting(ws, key, now):
            status = "closed"
        else:
            status = "full" if pct >= 90 else "ready"
        yield dict(pool=pool, api=True, unlimited=unlimited, client=client, label=label, model=model, models=models, fast=False,
                   effort="default", efforts=list(efforts("api")), recommended="default", status=status, pct=pct,
                   reset=lanes.format_iso_precise(reset) if reset else None, on=choice.get("on", False),
                   place=choice.get("place", sys.maxsize))


def _candidates(ws, only=None):
    now = datetime.now(timezone.utc)
    path = safe_output(ws, lanes.WORKSPACE_STATE)
    raw = read_quota.load_state(path) if path.exists() else {}
    restricted = any(item.get("request", {}).get("restricted_data") for item in raw.get("_pending", {}).values())
    limits = pool_limits.read_limits(ws, now)
    current = state(ws)
    failures = _failures(ws, current)
    if only and only.startswith("api:"):
        return list(_api_rows(ws, now, restricted, limits, failures, only))

    saved = {row["pool"]: row for row in settings(ws)["order"]}
    initial = not _path(ws, "settings.json").exists()
    pools = {lanes.normalize_state_key(key): value for key, value in raw.items() if not key.startswith("_")}
    profile = safe_output(ws, lanes.WORKSPACE_PROFILE)
    text = profile.read_text(encoding="utf-8-sig") if profile.exists() else ""
    authorized = lanes.parse_authorized_lanes(text)
    permitted = {key[2] for key, lane in (authorized or {}).items() if not restricted or lane["restricted_data"]}
    found = list(_accounts(ws))
    names = {pool for pool, _, _ in found}
    for provider in CLIENTS:
        # The default login is called "codex" until the project lists it as "codex:main".
        old, new = provider, provider + ":main"
        if new not in names:
            old, new = new, old
        if old in saved and new in names:
            row = saved[old]
            saved = {new if key == old else key: row if key == old else value for key, value in saved.items() if key != new}
    # A login that got a name in the project keeps the place and the choices of its old row.
    homes = {}
    for pool, home, _ in found:
        if home:
            homes.setdefault((pool.partition(":")[0], home.resolve()), pool)
    for pool, home, _ in found:
        new = homes[pool.partition(":")[0], home.resolve()] if home else pool
        if new != pool and pool in saved and pool not in homes.values():
            row = saved[pool]
            saved = {new if key == pool else key: row if key == pool else value for key, value in saved.items() if key != new}
    # Keep the user's order across sign-outs.
    found.extend((key, None, False) for key in saved)
    rows, seen = {}, set()
    for pool, home, signed in found:
        provider, _, name = pool.partition(":")
        client = CLIENTS[provider]
        marks = {(provider, home.resolve())} if home else set()
        if signed and provider == "codex":
            identity = logins.codex_plan(home)[1]
            if identity:
                marks.add(identity)
        marks.add(pool)
        if marks & seen:
            continue
        seen.update(marks)
        if only and pool != only:
            continue
        # Codex uses a dash for named seats in provider-state.json and the unit log.
        key = pool.replace("codex:", "codex-", 1)
        account = pools.get(key, pools.get(pool, {}))
        cover = {model: usage_credits.cover(account, model, now) for model in MODELS[provider]} if provider == "claude" else {}
        hidden = [] if usage_credits.allowed() else [model for model, by in cover.items() if by in ("credits", "unknown")]
        models = {model: effort for model, effort in MODELS[provider].items() if model not in hidden}
        choice, wish = saved.get(pool, {}), {}
        if choice.get("model") in hidden:  # The user's choice counts again as soon as the plan includes the model.
            wish = {key: choice[key] for key in ("model", "effort") if key in choice}
            choice = {key: value for key, value in choice.items() if key not in wish}
        model = choice.get("model", next(iter(models)))
        refusal = None
        if provider == "codex" and signed:
            reading, refusal = _codex_reading(home, key, identity, now)
            if reading:
                # apply_reading annotates its input when newer project counters win.
                try:
                    copy = dict(reading, warnings=list(reading.get("warnings", ())))
                    account = read_quota.apply_reading({key: dict(account)}, copy)[key]
                except read_quota.QuotaError:
                    pass
        entries = quota_entries(pools, pool, model, account)
        pct, reset = _quota(entries, provider, now)
        windows = quota_windows(entries, provider, now)
        label = LABELS[provider] + (" · " + name if name else "")
        failed = max((failures[k] for k in (key, pool, label) if k in failures), default=None)
        if failed and failed <= now < failed + timedelta(minutes=15):
            # Rereading a pre-reset log is not evidence of a successful start.
            observations = [lanes._quota_observation(account, w) for w in lanes.QUOTA_WINDOWS]
            evidence = [obs["source_time"] for obs in observations if obs["pct"] is not None]
            evidence.extend(obs["resets_at"] for obs in observations)
            if not any(t and failed < t <= now for t in map(lanes._quota_time, evidence)):
                refusal = refusal or failed + timedelta(minutes=15)
        if refusal and (pct is None or pct < 90):
            pct, reset = 100, min(refusal, reset) if reset else refusal
            windows = []  # Claude or Codex refused work, so the saved readings are too old to show.

        modes = (limits.get(provider), limits.get(key), limits.get(pool))
        if not shutil.which(client) and not (client == "agy" and read_quota.find_agy()):
            status = "missing"
        elif not signed:
            status = "login"
        elif (authorized is not None or restricted) and provider not in permitted:
            status = "restricted"
        elif "close" in modes or any(e.get("status") == "down" for e in entries):
            status = "closed"
        elif pct is not None and pct >= 90:
            status = "full"
        elif runners.resting(ws, key, now):
            status = "closed"
        elif "protect" in modes:
            status = "protected"
        else:
            status = "unknown" if pct is None else "ready"
        rows[pool] = dict(pool=pool, label=label, client=client, model=model, models=list(models),
                          effort=choice.get("effort", models[model]), efforts=list(efforts(provider)),
                          recommended=models[model], fast=choice.get("fast", False), status=status, pct=pct,
                          windows=windows, on=choice.get("on", initial),
                          paid=[model for model, by in cover.items() if by == "credits"],
                          unsure=[model for model, by in cover.items() if by == "unknown"],
                          charges=usage_credits.charges(account), wish=wish, reset=lanes.format_iso_precise(reset) if reset else None)

    if only:
        return list(rows.values())
    if initial:
        manager = (current["manager"] or {}).get("pool")
        if not manager:
            lock = manager_lock.get_status(ws)["lock"]
            manager = lanes.normalize_pool(lanes.infer_provider_from_model(lock["holder"])) if lock else "unknown"
            if manager == "unknown":
                manager = lanes.parse_routing(text)["manager_pool"] or ""
        order = sorted(rows, key=lambda k: (k.partition(":")[0] == manager.partition(":")[0],
                                            rows[k]["pct"] if rows[k]["pct"] is not None else 101))
    else:
        order = [k for k in saved if k in rows] + [k for k in rows if k not in saved]
    for row in sorted(_api_rows(ws, now, restricted, limits, failures), key=lambda r: r["place"]):
        rows[row["pool"]] = row
        order.insert(row["place"] - 1, row["pool"])
    return [dict(rows[key], place=i) for i, key in enumerate(order, 1)]


def candidates(ws, *, saved=False, only=None):
    """In saved or automatic order. A single manager needs no ranking or quota reads for other accounts."""
    try:
        rows = _candidates(Path(ws), only)
        if not only and not saved and automatic(ws):
            sort_order(rows, handover_limits(ws))
            rows = [dict(row, place=place) for place, row in enumerate(rows, 1)]
        return rows
    except RelayError:
        raise
    except (OSError, ValueError, RuntimeError, LookupError, AttributeError, TypeError, read_quota.QuotaError,
            codex_pool.PoolError, manager_lock.LockError) as error:
        raise RelayError("Check the project accounts and limits.") from error


def _change(ws, *args, **changes):
    with _locked(ws):
        _apply(ws, *args, **changes)


def _apply(ws, pool=None, *, step=None, model=None, effort=None, **flags):
    data = settings(ws)
    if flags.keys() & {"enabled", "handover", "mode", "adapt", "lang"}:
        data.update(flags)
        if _path(ws, "settings.json").exists():
            _record(ws, "settings", data)
            return
        rows = candidates(ws, saved=True)
    else:
        rows = candidates(ws, saved=True)
        index = next((i for i, row in enumerate(rows) if row["pool"] == pool), None)
        if index is None:
            raise RelayError("Choose an account from the list.")
        row = rows[index]
        if (effort is not None or model is not None) and pool == (state(ws)["manager"] or {}).get("pool"):
            data["picked"] += 1  # The same level again still replaces what the manager chose for itself.
        if step is not None:
            if automatic(ws):
                raise RelayError(SORTED)
            target = max(0, min(len(rows) - 1, index + step))
            if abs(step) > 1:  # The account in between keeps its place.
                rows[index], rows[target] = rows[target], rows[index]
            else:
                rows.insert(target, rows.pop(index))
        elif model is not None:
            if model not in row["models"]:
                raise RelayError("Choose a model from the list.")
            row.update(wish={}, model=model, effort="default" if row.get("api") else MODELS[pool.partition(":")[0]][model])
        elif effort is not None:
            if effort not in row["efforts"]:
                raise RelayError("Choose a thinking level from the list.")
            row.update(wish={}, effort=effort)
        elif flags.get("fast") and row.get("api"):
            raise RelayError("API accounts have no fast mode.")
        elif flags.get("fast") and row["client"] != "codex":
            raise RelayError("Only Codex has a fast mode here.")
        else:
            row.update(flags)
    data["order"] = [{**{k: row[k] for k in ("pool", "model", "effort", "fast", "on")}, **row.get("wish", {})} for row in rows
                     if not api_manager(row)]
    _record(ws, "settings", data)
    api = {row["pool"]: dict(model=row["model"], on=row["on"], place=i)
           for i, row in enumerate(rows, 1) if api_manager(row)}
    if api:
        write_file(_path(ws, "api-managers.json"), api)


def set_enabled(ws, on, *, handover=True):
    """The chat in the panel, and with `handover` another AI that goes on when the quota ends."""
    if on and not safe_output(ws, lanes.WORKSPACE_PROFILE).is_file():
        raise RelayError(NO_PROFILE)  # No worker could start.
    _switch(on)
    _switch(handover)
    if not on:
        end_full(ws, now=True)
    _change(ws, enabled=on, handover=handover or not on)
    if not on:
        with _locked(ws):
            reap_permission(ws)


def move(ws, pool, step):
    if step in ("up", "down"):
        step = -1 if step == "up" else 1
    if type(step) is not int or step not in (-2, -1, 1, 2):  # Two when it passes the account in use, which the list leaves out.
        raise RelayError("Move the account up or down.")
    _change(ws, pool, step=step)


def _takes_choices(ws):
    """Under the state lock. A watcher up to v4.8.1 would hand over to the next account in order instead."""
    if not settings(ws)["enabled"]:
        raise RelayError("Turn this on under Managers first.")
    try:
        with file_mutex(folder(ws) / WATCH_LOCK, timeout_sec=0):
            return
    except TimeoutError:
        if not _wish(ws, "watch.json").get("choices"):
            raise RelayError("The manager still runs an older version of Quebee. "
                             "Try again when its present work is finished.") from None


def manage(ws, pool):
    """Hand over to this account now."""
    with _locked(ws):
        _takes_choices(ws)
        current = state(ws)
        row = next((row for row in candidates(ws) if row["pool"] == pool), None)
        if not row or not row["on"] or row["status"] not in ("ready", "unknown", "protected"):
            raise RelayError("This account cannot take over now. Turn it on or choose another one.")
        if current["phase"] in ("running", "finished") and (current["manager"] or {}).get("pool") == pool:
            raise RelayError("This account manages the project already.")
        post(ws, "user", "control", "handover", place="panel", pool=pool, _held=True)


def _wish(ws, name):
    with suppress(OSError, ValueError, RecursionError):
        data = json.loads(_path(ws, name).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    return {}


def compact(ws):
    """Ask the manager that has taken over to shorten its conversation. Its next pause is soon enough."""
    with _locked(ws):
        _takes_choices(ws)
        current = state(ws)
        pool = (current["manager"] or {}).get("pool")
        client = next((row["client"] for row in candidates(ws) if row["pool"] == pool), None)
        if current["phase"] not in ("running", "finished") or client != "claude" or not current["session"]:
            raise RelayError("Only Claude Code can compact, and only once it has answered. Refresh instead.")
        write_file(_path(ws, "compact.json"), dict(session=current["session"]))


def compacting(ws, current, *, done=False):
    wanted = bool(current["session"]) and _wish(ws, "compact.json").get("session") == current["session"]
    if done:
        _path(ws, "compact.json").unlink(missing_ok=True)
    return wanted


def switch(ws, pool, on):
    _switch(on)
    _change(ws, pool, on=on)


def choose_model(ws, pool, model):
    if not _text(model):
        raise RelayError("Choose a model from the list.")
    _change(ws, pool, model=model)


def choose_effort(ws, pool, effort):
    if not _text(effort):
        raise RelayError("Choose a thinking level from the list.")
    _change(ws, pool, effort=effort)


def set_fast(ws, pool, on):
    _switch(on)
    _change(ws, pool, fast=on)


def set_adapt(ws, on):
    """Let a manager change its own thinking level."""
    _switch(on)
    _change(ws, adapt=on)


def set_credits(ws, on):
    """One choice for all projects: may Quebee use models that a Claude plan bills to usage credits?"""
    _switch(on)
    usage_credits.allow(on)


def set_refresh(ws, on):
    """Let Quebee refresh the user's own chat when its context is full."""
    _switch(on)
    write_file(_path(ws, "refresh.json"), {"on": on})


def refreshes(ws):
    """This choice has its own file, because older versions refuse settings with a new entry."""
    with suppress(OSError, ValueError, AttributeError):
        return json.loads(_path(ws, "refresh.json").read_text(encoding="utf-8")).get("on") is True
    return False


def login(pool):
    """The default login is called "codex" until the project lists it as "codex:main"."""
    pool = pool or ""
    return pool[:-5] if pool.endswith(":main") and not pool.startswith("api:") else pool


def _charges(ws, pool):
    with suppress(OSError, ValueError, read_quota.QuotaError):
        raw = read_quota.load_state(safe_output(ws, lanes.WORKSPACE_STATE))
        return any(usage_credits.charges(entry) for key, entry in raw.items()
                   if not key.startswith("_") and isinstance(entry, dict) and login(lanes.normalize_state_key(key)) == login(pool))
    return False


def handover_limits(ws, *, saved=False):
    """Keep per-account choices out of settings.json, which older versions read strictly. Look them up with login().

    With Automatic on, Quebee chooses who goes on, so a chosen account waits until the user turns that off again.
    """
    chosen = saved or not automatic(ws)
    try:
        data = json.loads(_path(ws, "limits.json").read_text(encoding="utf-8"), object_pairs_hook=accounts._unique)
        if isinstance(data, dict):
            # Claude would go on with credits after 100%, so an account that can do that hands over at 5% as usual.
            paying = {login(pool) for pool, rule in data.items() if isinstance(rule, dict) and rule.get("limit") == 0
                      and pool.partition(":")[0] == "claude" and not saved and _charges(ws, pool)}
            data = {pool: dict(rule, limit=5) if login(pool) in paying else rule for pool, rule in data.items()}
            return {login(pool): rule if chosen else dict(rule, target="") for pool, rule in data.items()
                    if isinstance(rule, dict) and rule.keys() == {"limit", "target"}
                    and _number(rule["limit"]) and rule["limit"] in HANDOVER_LIMITS
                    and isinstance(rule["target"], str) and rule["target"] != pool}
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def change_limit(rows, limits, pool, limit, target):
    names = {row["pool"] for row in rows}
    if not _text(pool) or pool not in names or not isinstance(target, str) or target and target not in names - {pool}:
        raise RelayError("Choose an account from the list.")
    if type(limit) is not int or limit not in HANDOVER_LIMITS:
        raise RelayError("Choose a handover limit from the list.")
    if limit != 5 or target:
        limits[login(pool)] = dict(limit=limit, target=target)
    else:
        limits.pop(login(pool), None)


def set_limit(ws, pool, limit, target=""):
    with _locked(ws):
        limits = handover_limits(ws, saved=True)
        if automatic(ws):
            names = {login(row["pool"]): row["pool"] for row in candidates(ws)}
            target = names.get(login(limits.get(login(pool), {}).get("target")), "")
        change_limit(candidates(ws), limits, pool, limit, target)
        write_file(_path(ws, "limits.json"), limits)


def threshold(limits, pool):
    return 100 - limits.get(login(pool), {}).get("limit", 5)


def at_limit(row, limits):
    return row.get("pct") is not None and row["pct"] >= threshold(limits, row["pool"])


def sort_order(rows, limits):
    groups = {"full": 3, "protected": 4, "closed": 5, "restricted": 5, "login": 6, "missing": 6, "unknown": 7}

    def rank(row):
        pct, status = row["pct"], row["status"]
        if not row["on"]:
            return (8,)
        if status != "ready" or pct is None:
            return (groups.get(status, 7),)
        reset = lanes._quota_time(row["reset"])
        low = pct >= 80 or at_limit(row, limits)
        return (2 if api_manager(row) else int(low), low, reset is None, reset, pct, row["pool"])

    rows.sort(key=rank)


def set_automatic(ws, on):
    """Let Quebee sort the accounts anew at every handover. The user's own order stays as it is."""
    _switch(on)
    write_file(_path(ws, "automatic.json"), {"on": on})


def automatic(ws):
    """This choice has its own file too, as set_refresh()."""
    with suppress(OSError, ValueError, AttributeError):
        return json.loads(_path(ws, "automatic.json").read_text(encoding="utf-8")).get("on") is True
    return False


def successor(ws, *, avoid=(), rows=None, limits=None, preferred=""):
    if limits is None:
        limits = handover_limits(ws)
    rows = [row for row in (candidates(ws) if rows is None else rows) if row["on"] and row["pool"] not in avoid]
    available = [r for r in rows if r["status"] in ("ready", "unknown", "protected")
                 and (r["pct"] is None or r["pct"] < 90)]
    if available:
        if ws and any(map(api_manager, available)) and automatic(ws):
            ready = next((r for r in available if r["status"] == "ready"), None)
            if ready:
                return ready, None
        return min(available, key=lambda r: (at_limit(r, limits), login(r["pool"]) != login(preferred),
                                             r["pct"] is None or r["status"] == "unknown", r["status"] == "protected")), None
    resets = (r["reset"] for r in rows if r["status"] == "full" and r["reset"])
    return None, min(resets, key=lanes.parse_iso_utc, default=None)


def conversation(ws, limit=200):
    """Return the state, the last messages and the open question and approval by ID. Those can be older."""
    messages, opened = deque(maxlen=limit), {}
    with _locked(ws):
        current = reap_permission(ws)
        for row, _ in _chat(_path(ws, "chat.jsonl")):
            if row["id"] in (current["question"], current["approval"]):
                opened[row["id"]] = row
            messages.append(row)
    return current, list(messages), opened


def order_snapshot(rows, limits, manager, handover, *, ws=None):
    pool = (manager or {}).get("pool")
    preferred = limits.get(login(pool), {}).get("target") if handover else None
    following, _ = successor(ws, avoid=[pool], rows=rows, limits=limits, preferred=preferred)
    names = {login(row["pool"]): row["pool"] for row in rows}
    choices = []
    for row in rows:
        rule = limits.get(login(row["pool"]), {"limit": 5, "target": ""})
        choices.append(dict(row, limit=rule["limit"], target=names.get(login(rule["target"]), "")))
    return dict(candidates=choices, following=following and following["pool"])


def snapshot(ws):
    current, messages, opened = conversation(ws)
    config, rows, chosen = settings(ws), candidates(ws), mode(ws)
    order = order_snapshot(rows, handover_limits(ws), current["manager"], config["enabled"] and config["handover"], ws=ws)
    return dict(enabled=config["enabled"], handover=config["enabled"] and config["handover"], adapt=config["adapt"],
                refresh=refreshes(ws), automatic=automatic(ws), credits=usage_credits.allowed(), compacting=compacting(ws, current), mode=chosen, **order,
                delivery=delivery(ws) if current["phase"] == "watching" else None,
                until_full=(grants(ws) or {}).get("until") if chosen == "full" else None,
                question=opened.get(current["question"]),
                approval=opened.get(current["approval"]), chat=messages,
                **{k: current[k] for k in ("phase", "manager", "first", "handovers", "until", "reason", "context")})
