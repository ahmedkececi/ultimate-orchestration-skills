"""Show a local notification and optionally relay short notices to a phone."""

import os
from pathlib import Path
import re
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
QUIET = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
PHONE_TEXT = (
    r"Notifications are on\.|Bildirimler açık\.|[0-9]+ (?:done|waiting for you|iş bitti|iş seni bekliyor)"
    r"|(?:context errors|context warnings|units open over 24h|stale reservations|unknown ages|quota issues"
    r"|lane errors|unmeasured lanes|manager lock errors|target errors|locked or parked targets"
    r"|tracked local files|yellow health|red health): [0-9]+"
)


def command(title, body, platform=sys.platform):
    """The command and the extra environment, or None if this system has no notifier."""
    if platform == "darwin":
        return ["osascript", *(part for line in MAC for part in ("-e", line)), title, body], {}
    if platform == "win32":
        return (["powershell", "-NoProfile", "-NonInteractive", "-Command", WINDOWS],
                {"UOS_NOTIFY_TITLE": title, "UOS_NOTIFY_BODY": body})
    return (["notify-send", "--", title, body], {}) if shutil.which("notify-send") else None


def _start(argv, **kwargs):
    try:
        _started.append(subprocess.Popen(argv, **QUIET, **kwargs))
    except OSError:
        return False
    return True


def _settings_path():
    root = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(root).expanduser() / "uos" / "notify.json"


def _parse_url(value):
    from ipaddress import ip_address
    from urllib.parse import urlsplit

    if not value.isascii() or any(ord(char) <= 32 or ord(char) == 127 for char in value):
        raise ValueError
    url = urlsplit(value)
    if not url.hostname or url.port == 0 or "@" in url.netloc or url.fragment:
        raise ValueError
    if url.scheme == "https":
        return url
    if url.scheme == "http" and (url.hostname == "localhost" or ip_address(url.hostname).is_loopback):
        return url
    raise ValueError


def _phone_url():
    try:
        path = _settings_path()
        if path.is_file() and not path.is_symlink():
            import json

            return _parse_url(json.loads(path.read_text(encoding="utf-8"))["url"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        pass
    return None


def _save_url(value):
    import json
    from tempfile import NamedTemporaryFile

    path = _settings_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump({"url": value}, stream)
            stream.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def _phone_safe(title, body):
    # Only the panel's fixed notices and the audit's numeric summary are safe to relay.
    return title == "UOS" and all(re.fullmatch(PHONE_TEXT, part) for part in body.split(", "))


def _post(url, title, body):
    from contextlib import closing
    from http.client import HTTPConnection, HTTPException, HTTPSConnection
    from threading import Thread

    result = []

    def request():
        try:
            secure = url.scheme == "https"
            host = "127.0.0.1" if not secure and url.hostname == "localhost" else url.hostname
            connect = HTTPSConnection if secure else HTTPConnection
            target = (url.path or "/") + ("?" + url.query if url.query else "")
            data = body[:200 - len(title)].encode("utf-8")
            headers = {"Title": title, "Host": url.netloc, "Content-Type": "text/plain; charset=utf-8"}
            with closing(connect(host, url.port, timeout=5)) as connection:
                connection.request("POST", target, data, headers)
                with connection.getresponse() as response:
                    result.append(200 <= response.status < 300)
        except (OSError, ValueError, HTTPException):
            pass

    # A socket timeout alone does not bound DNS or a slow response.
    worker = Thread(target=request, daemon=True)
    worker.start()
    worker.join(5)
    return bool(result and result[0])


def phone(title, body):
    """Relay a notice to the phone only. False if that is off or the text is private."""
    if not _phone_safe(title, body) or not _phone_url():
        return False
    detached = ({"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
                if os.name == "nt" else {"start_new_session": True})
    return _start([sys.executable, "-I", "-B", str(Path(__file__).absolute()), "_phone", title, body], **detached)


def send(title, body):
    """Start the notifiers without waiting. False if neither starts."""
    _started[:] = [process for process in _started if process.poll() is None]
    found = command(title, body)
    local = False
    if found:
        argv, extra = found
        local = _start(argv, env={**os.environ, **extra}, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return phone(title, body) or local


def main(argv=None):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from catalogs import _configure_stdio

    _configure_stdio()
    args = sys.argv[1:] if argv is None else argv
    if len(args) == 3 and args[0] == "_phone":
        url = _phone_url()
        if url and _phone_safe(*args[1:]):
            _post(url, *args[1:])
        return 0
    if len(args) == 3 and args[:2] == ["phone", "--url"]:
        try:
            _parse_url(args[2])
        except ValueError:
            print("Use HTTPS or HTTP on this computer.")
            return 2
        print("Messages go through that server. Anyone who knows the topic can read them.", flush=True)
        print("Use a long random topic.", flush=True)
        try:
            _save_url(args[2])
        except (OSError, RuntimeError, ValueError):
            print("Could not save phone settings.")
            return 1
    elif args == ["phone", "--off"]:
        try:
            _settings_path().unlink(missing_ok=True)
        except (OSError, RuntimeError, ValueError):
            print("Could not turn off phone notices.")
            return 1
    elif args == ["phone", "--test"]:
        url = _phone_url()
        if not url:
            print("Phone notices are off.")
            return 1
        if not _post(url, "UOS", "Phone notices are on."):
            print("Could not send test notice.")
            return 1
        print("Test notice sent.")
        return 0
    elif args == ["phone"]:
        if _phone_url():
            print("Phone notices are on.")
            return 0
        from secrets import token_hex

        topic = token_hex(16)
        print("1. Install the ntfy app.")
        print(f"2. Subscribe to this topic on ntfy.sh: {topic}")
        print(f"3. Run: uos phone --url https://ntfy.sh/{topic}")
        return 0
    else:
        print("Usage: notify.py phone [--url URL | --test | --off]")
        return 0 if args in ([], ["--help"], ["phone", "--help"]) else 2
    print("Phone notices are on." if _phone_url() else "Phone notices are off.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
