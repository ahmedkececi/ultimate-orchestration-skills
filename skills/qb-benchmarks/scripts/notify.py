"""Show an OS notice and wake subscribed phones with an empty push."""

from contextlib import suppress
import json
import os
import re
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import phone_link
from receipt import redact


# An iPhone shows about four lines of a closed notice (some 150 characters), Android one line (some 45).
# Neither maker names a number, so the point comes first and the rest is in the chat.
LONGEST = 120
MAC = ("on run argv", "display notification (item 2 of argv) with title (item 1 of argv)", "end run")
# Windows PowerShell 5.1 is part of Windows 10 and 11. The text comes from the environment, never from the script.
WINDOWS = """$ErrorActionPreference = 'Stop'
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$kind = [Windows.UI.Notifications.ToastTemplateType]::ToastText02
$toast = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent($kind)
$text = $toast.GetElementsByTagName('text')
$null = $text.Item(0).AppendChild($toast.CreateTextNode($env:QUEBEE_NOTIFY_TITLE))
$null = $text.Item(1).AppendChild($toast.CreateTextNode($env:QUEBEE_NOTIFY_BODY))
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'
$note = New-Object Windows.UI.Notifications.ToastNotification $toast
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show($note)
"""
_started = []


def command(title, body, platform=sys.platform):
    """The command and the extra environment, or None if this system has no notifier."""
    if platform == "darwin":
        return ["osascript", *(part for line in MAC for part in ("-e", line)), title, body], {}
    if platform == "win32":
        return (["powershell", "-NoProfile", "-NonInteractive", "-Command", WINDOWS],
                {"QUEBEE_NOTIFY_TITLE": title, "QUEBEE_NOTIFY_BODY": body})
    return (["notify-send", "--", title, body], {}) if shutil.which("notify-send") else None


def short(text, question=False):
    """One short paragraph without Markdown marks. Of a long text the first sentences stay, of a long question the question."""
    # Marks can be part of a token or hide a label. Check both spellings.
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", redact(text))
    text = " ".join(re.sub(r"^\s*(?:#+|[-*>]|\d+\.)\s+", "", line) for line in text.splitlines())
    text = redact(" ".join(re.sub(r"`|\*\*|__", "", text).split()))
    if len(text) <= LONGEST:
        return text
    sentences = re.split(r"(?<=[.!?…])\s+", text)
    if question:
        sentences = [next((s for s in reversed(sentences) if s.endswith("?")), text)]
    kept = ""
    for sentence in sentences:
        if len(kept) + len(sentence) >= LONGEST:
            break
        kept = (kept + " " + sentence).strip()
    if kept:
        return kept
    cut = sentences[0][:LONGEST - 1]
    return (cut.rpartition(" ")[0] or cut).rstrip(" ,;:") + "…"


def send(title, body, question=None, *, cwd=None):
    """Never wait for phone settings or the network. Return the desktop notifier's status.

    `question` is the ID of the question in the chat that the notice is about.
    """
    _started[:] = [process for process in _started if process.poll() is None]
    title, body = redact(title), short(body, question is not None)
    # A short-lived caller can exit immediately. Keep text out of command lines and
    # let the detached child take the settings lock even if Serve is waiting for consent.
    with suppress(Exception):
        # Without a paired phone this costs one small read and starts nothing.
        if json.loads((phone_link.config_dir() / "phone.json").read_text(encoding="utf-8"))["devices"]:
            from auto_update import DETACHED, QUIET

            env = dict(os.environ, QUEBEE_NOTIFY_TITLE=title[:120], QUEBEE_NOTIFY_BODY=body,
                       QUEBEE_NOTIFY_AT=str(time.time_ns()), QUEBEE_NOTIFY_QUESTION=str(question or ""))
            _started.append(subprocess.Popen([sys.executable, "-I", "-B", os.path.abspath(__file__), "--push"],
                                             cwd=cwd, env=env, **QUIET, **DETACHED))
    found = command(title, body)
    if not found:
        return False
    argv, extra = found
    try:
        _started.append(subprocess.Popen(
            argv, env={**os.environ, **extra}, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
    except (OSError, ValueError):
        return False
    return True


if __name__ == "__main__" and sys.argv[1:] == ["--push"]:
    import web_push

    web_push.deliver(os.environ["QUEBEE_NOTIFY_TITLE"], os.environ["QUEBEE_NOTIFY_BODY"], int(os.environ["QUEBEE_NOTIFY_AT"]),
                     int(os.environ["QUEBEE_NOTIFY_QUESTION"] or 0))
