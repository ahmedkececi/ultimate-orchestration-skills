"""Show a notification of the operating system. Nothing leaves this computer."""

import os
import shutil
import subprocess
import sys


MAC = ("on run argv", "display notification (item 2 of argv) with title (item 1 of argv)", "end run")
# Windows PowerShell 5.1 is part of Windows 10 and 11. The text comes from the environment, never from the script.
WINDOWS = """$ErrorActionPreference = 'Stop'
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$kind = [Windows.UI.Notifications.ToastTemplateType]::ToastText02
$toast = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent($kind)
$text = $toast.GetElementsByTagName('text')
$null = $text.Item(0).AppendChild($toast.CreateTextNode($env:UOS_NOTIFY_TITLE))
$null = $text.Item(1).AppendChild($toast.CreateTextNode($env:UOS_NOTIFY_BODY))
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
                {"UOS_NOTIFY_TITLE": title, "UOS_NOTIFY_BODY": body})
    return (["notify-send", "--", title, body], {}) if shutil.which("notify-send") else None


def send(title, body):
    """Start the notifier and do not wait for it. False if there is none."""
    _started[:] = [process for process in _started if process.poll() is None]
    found = command(title, body)
    if not found:
        return False
    argv, extra = found
    try:
        _started.append(subprocess.Popen(
            argv, env={**os.environ, **extra}, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
    except OSError:
        return False
    return True
