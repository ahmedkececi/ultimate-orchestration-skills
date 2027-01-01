"""One private Serve origin and one device list for this computer.

Call serve(local_port) on the computer, serve(local_port, False) to stop.
Put pair_start() in a URL fragment. Exchange it for a persistent device key
with pair_finish(), then use device_of() on every authenticated request.
"""

from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import auto_update
from shared_quota import write_file
from state_lock import state_lock


HTTPS_PORT = 17443  # Keep the same origin even when the local panel changes ports.
APPROVAL = re.compile(r"https://(?:login|console|controlplane)\.tailscale\.com/[^\s<>\"'\\]+")
UNSAFE = "UOS cannot safely open the phone settings."
WORDS = {
    "Install Tailscale on this computer. {0}": "Bu bilgisayara Tailscale kur. {0}",
    "Open Tailscale and sign in.": "Tailscale'i aç ve giriş yap.",
    "Approve this computer in Tailscale.": "Tailscale'de bu bilgisayarı onayla.",
    "Open Tailscale and connect.": "Tailscale'i aç ve bağlan.",
    "Turn on MagicDNS in Tailscale.": "Tailscale'de MagicDNS'i aç.",
    "Run this in a terminal once: {0}": "Terminalde bir kez şunu çalıştır: {0}",
    "Allow HTTPS and Serve in Tailscale.": "Tailscale'de HTTPS ve Serve için izin ver.",
    "Open this link to allow HTTPS and Serve in Tailscale. {0}":
        "Tailscale'de HTTPS ve Serve için izin vermek üzere bu bağlantıyı aç. {0}",
    "Check Tailscale and try again.": "Tailscale'i kontrol et ve tekrar dene.",
    "Another service uses this address. UOS left it alone.":
        "Bu adresi başka bir hizmet kullanıyor. UOS değişiklik yapmadı.",
    "Choose a valid port for the panel.": "Panel için geçerli bir bağlantı noktası seç.",
    "Give the device a short name.": "Cihaza kısa bir ad ver.",
    UNSAFE: "UOS telefon ayarlarını güvenle açamıyor.",
    "This phone is no longer paired.": "Bu telefon artık eşleşmiş değil.",
    "This notification address is not supported.": "Bu bildirim adresi desteklenmiyor.",
    "UOS cannot read the notification key.": "UOS bildirim anahtarını okuyamıyor.",
    "The phone server could not start. Try again.": "Telefon sunucusu başlatılamadı. Tekrar dene.",
    "Get a new QR or code on the computer.": "Bilgisayardan yeni bir QR veya kod al.",
}


class PhoneError(ValueError):
    def text(self, lang="en"):
        sentence, *values = self.args
        return (WORDS.get(sentence, sentence) if lang == "tr" else sentence).format(*values)

    def __str__(self):
        return self.text()


def tailscale():
    found = shutil.which("tailscale.exe" if sys.platform == "win32" else "tailscale")
    if found and os.path.isabs(found):
        return found
    paths = []
    if sys.platform == "darwin":
        app = "Applications/Tailscale.app/Contents/MacOS/Tailscale"
        paths = [Path("/") / app, Path.home() / app]
    elif sys.platform == "win32":
        paths = [Path(os.environ.get(key) or r"C:\Program Files") / "Tailscale" / "tailscale.exe"
                 for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)")]
    for path in paths:
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    raise PhoneError("Install Tailscale on this computer. {0}", "https://tailscale.com/download")


def _run(program, *args):
    try:
        # The macOS app also acts as the CLI. A script must not open its window.
        env = dict(os.environ, TAILSCALE_BE_CLI="1") if sys.platform == "darwin" else None
        quiet = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        result = subprocess.run([program, *args], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=5, env=env, **quiet)
        failed = result.returncode != 0
    except subprocess.TimeoutExpired as error:
        # Serve prints the consent link, then waits for the user to visit it.
        result, failed = error, True
    except OSError:
        raise PhoneError("Open Tailscale and connect.") from None
    out = (result.stdout or b"").decode("utf-8", "replace")
    if args[-1] == "--json" and not failed:
        try:
            data = json.loads(out)
        except (ValueError, RecursionError):
            data = False
        if isinstance(data, dict) or (data is None and args[0] == "serve"):
            return data or {}
        raise PhoneError("Check Tailscale and try again.")
    message = out + "\n" + (result.stderr or b"").decode("utf-8", "replace")
    link = APPROVAL.search(message)
    if args[0] == "serve" and link:
        raise PhoneError("Open this link to allow HTTPS and Serve in Tailscale. {0}", link[0])
    if re.search(r"not logged in|not signed in|needslogin|logged out", message, re.I):
        raise PhoneError("Open Tailscale and sign in.")
    if re.search(r"config denied|--operator", message, re.I):  # Linux without root
        raise PhoneError("Run this in a terminal once: {0}", "sudo tailscale set --operator=$USER")
    if re.search(r"not enabled|enable https|enabling https|not allowed|permission denied", message, re.I):
        raise PhoneError("Allow HTTPS and Serve in Tailscale.")
    if failed:
        raise PhoneError("Check Tailscale and try again.")


def _host(program, *, check_https):
    info = _run(program, "status", "--json")
    if info.get("BackendState") == "NeedsMachineAuth":
        raise PhoneError("Approve this computer in Tailscale.")
    if info.get("BackendState") in ("NeedsLogin", "NoState") or info.get("AuthURL"):
        raise PhoneError("Open Tailscale and sign in.")
    if info.get("BackendState") != "Running":
        raise PhoneError("Open Tailscale and connect.")
    node = info.get("Self")
    dns = node.get("DNSName") if isinstance(node, dict) else None
    if not isinstance(dns, str) or not re.fullmatch(r"(?i)[a-z0-9-]+\.[a-z0-9-]+\.ts\.net\.?", dns):
        raise PhoneError("Turn on MagicDNS in Tailscale.")
    if check_https and "CertDomains" in info and not info["CertDomains"]:
        raise PhoneError("Allow HTTPS and Serve in Tailscale.")
    return dns.rstrip(".").lower()


def status():
    """The signed-in computer's DNS name, or a PhoneError with text('tr') support."""
    return _host(tailscale(), check_https=True)


def _mapping(program, address, old=()):
    """Refuse to share a web origin with any other app, even at another path.

    old holds our own [address, target] pairs from before this computer was renamed.
    Tailscale can keep them, and its command line cannot remove them on their own."""
    config = _run(program, "serve", "status", "--json")
    port = str(HTTPS_PORT)
    try:
        for entry in [*config.get("Foreground", {}).values(), config]:
            if (entry.keys() - {"Web", "TCP", "Foreground", "AllowFunnel", "Services"}
                    or not isinstance(entry.get("TCP", {}), dict)):
                raise PhoneError("Check Tailscale and try again.")
            web = {k: v for k, v in entry.get("Web", {}).items() if k.endswith(":" + port)}
            stale = [k for name, target in old if name != address
                     for k in web if k == name and web[k] == {"Handlers": {"/": {"Proxy": target}}}]
            web = {k: v for k, v in web.items() if k not in stale}
            tcp = entry.get("TCP", {})
            public = any(k.endswith(":" + port) and v for k, v in entry.get("AllowFunnel", {}).items())
            if not web and port not in tcp and not public:
                continue
            if entry is config and not public and tcp.get(port) == {"HTTPS": True} and list(web) == [address]:
                handlers = web[address]["Handlers"]
                if isinstance(handlers, dict):
                    return handlers
            if entry is config and not public and tcp.get(port) == {"HTTPS": True} and stale and not web:
                continue
            raise PhoneError("Another service uses this address. UOS left it alone.")
    except (AttributeError, KeyError, TypeError):
        raise PhoneError("Check Tailscale and try again.") from None
    return None


def serve(port, on=True):
    """Start or stop only this computer's UOS proxy. Return the HTTPS URL or None."""
    if type(port) is not int or not 1 <= port <= 65535 or type(on) is not bool:
        raise PhoneError("Choose a valid port for the panel.")
    program = tailscale()
    # Let Serve request consent even when HTTPS is not enabled yet.
    address = f"{_host(program, check_https=False)}:{HTTPS_PORT}"
    target = f"http://127.0.0.1:{port}"
    with store() as data:
        previous = data.get("serve", {})
        if previous and previous["address"] != address:
            # Remember the entry under the old name even if this attempt fails.
            pair = [previous["address"], previous["target"]]
            data["renamed"] = [row for row in data.get("renamed", []) if row != pair] + [pair]
        old = data.get("renamed", ())
        handlers = _mapping(program, address, old)
        if handlers is not None and (
            handlers.get("/") != {"Proxy": previous.get("target")}
            or (on and len(handlers) != 1) or (not on and previous.get("target") != target)
        ):
            raise PhoneError("Another service uses this address. UOS left it alone.")
        if (on and handlers != {"/": {"Proxy": target}}) or (not on and handlers is not None):
            # Without --set-path, 'off' can delete every mount on the port.
            args = ["serve", "--bg", f"--https={HTTPS_PORT}", "--set-path=/", target]
            if not on:
                args.append("off")
            _run(program, *args)
            # Some consent flows exit successfully without enabling Serve.
            current = _mapping(program, address, old)
            if on and current != {"/": {"Proxy": target}}:
                raise PhoneError("Allow HTTPS and Serve in Tailscale.")
            if not on and current and "/" in current:
                raise PhoneError("Check Tailscale and try again.")
        if on:
            data["serve"] = {"address": address, "target": target}
            return "https://" + address
        data.pop("serve", None)


def config_dir():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home().resolve() / ".config").expanduser() / "uos"


def _path():
    folder = config_dir()
    if not folder.is_absolute() or ".." in folder.parts:
        raise PhoneError(UNSAFE)
    # macOS exposes its system temporary directories via /var and /tmp.
    if sys.platform == "darwin" and folder.parts[1] in ("var", "tmp"):
        folder = Path("/private", *folder.parts[1:])
    for parent in [*reversed(folder.parents), folder]:
        try:
            info = parent.lstat()
        except FileNotFoundError:
            break
        # Also reject Windows junctions on Python versions before Path.is_junction.
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise PhoneError(UNSAFE)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt":
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
            raise PhoneError(UNSAFE)
        if stat.S_IMODE(info.st_mode) != 0o700:
            folder.chmod(0o700)
    return folder / "phone.json"


def _check_file(info):
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (os.name != "nt" and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600))):
        raise PhoneError(UNSAFE)


def _read(path):
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return {"version": 1, "devices": []}
    with os.fdopen(fd, encoding="utf-8") as stream:
        _check_file(os.fstat(fd))
        try:
            data = json.load(stream)
            if data["version"] != 1 or not isinstance(data["devices"], list):
                raise ValueError
            for device in data["devices"]:
                if (not re.fullmatch("[0-9a-f]{32}", device["id"]) or not isinstance(device["name"], str)
                        or not re.fullmatch("[0-9a-f]{64}", device["hash"])):
                    raise ValueError
            for key, row in data.get("projects", {}).items():
                if (not isinstance(row["path"], str) or key != project_id(row["path"])
                        or type(row["connected"]) is not bool):
                    raise ValueError
            if "serve" in data:
                proxy = data["serve"]
                if (not re.fullmatch(r"[a-z0-9-]+\.[a-z0-9-]+\.ts\.net:" + str(HTTPS_PORT), proxy["address"])
                        or not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}", proxy["target"])):
                    raise ValueError
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            raise PhoneError(UNSAFE) from None
    return data


@contextmanager
def store():
    """A short transaction shared by pairing, Serve and Web Push."""
    path = _path()
    for file in (path, path.with_name(".phone.json.lock")):
        try:
            _check_file(file.lstat())
        except FileNotFoundError:
            pass
    with state_lock(path):
        data = _read(path)
        before = json.dumps(data)
        yield data
        if json.dumps(data) != before:
            # The shared quota writer creates a private temporary file even on first use.
            write_file(path, data)


def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def outdated(data):
    """Whether the phone server that started last belongs to an older UOS. Before v4.9.1 it left no record."""
    row = data.get("server") or {}
    return bool(data.get("listener")) and (
        row.get("port") != data["listener"] or auto_update.newer(auto_update.version_of(), str(row.get("version"))))


def project_id(workspace):
    return _digest(str(workspace))[:16]


def remember(data, workspace, connected):
    projects = data.setdefault("projects", {})
    key = project_id(workspace)
    if connected or key not in projects:
        projects[key] = {"path": str(workspace), "connected": connected}


def pair_start(workspace=None, *, transfer=None):
    """One secret, even for the manual fallback. Only a successful exchange shares the project."""
    secret = f"{secrets.randbelow(10**8):08d}" if transfer else secrets.token_urlsafe(24)
    with store() as data:
        data["pair"] = {"hash": _digest(secret), "until": time.time() + 300, "left": 20, "tries": {}}
        if transfer:
            if not any(d["id"] == transfer for d in data["devices"]):
                raise PhoneError("This phone is no longer paired.")
            data["pair"]["transfer"] = transfer
        elif workspace is not None:
            data["pair"]["project"] = str(workspace)
    return secret


def pair_finish(secret, name, *, sender="", login=""):
    """Return the device key once, or None for an invalid or expired pairing."""
    with store() as data:
        pair = data.get("pair")
        if not pair or not 0 < pair["until"] - time.time() <= 305:  # Clocks can step back a little.
            data.pop("pair", None)
            return None
        if "tries" not in pair:  # A code issued before the update had five tries in all.
            pair.update(tries={}, left=pair["left"] + 15)
        source = _digest(sender)
        tries = pair["tries"].get(source, 0)
        if tries >= 5:
            return None
        if (not isinstance(secret, str) or not secret.isascii() or len(secret) not in (8, 32)
                or not hmac.compare_digest(pair["hash"], _digest(secret))):
            pair["tries"][source] = tries + 1
            pair["left"] -= 1
            if pair["left"] <= 0:
                del data["pair"]
            return None
        if not isinstance(name, str) or not name.isprintable() or not 1 <= len(name.strip()) <= 80:
            raise PhoneError("Give the device a short name.")
        del data["pair"]
        if "transfer" in pair:
            # An icon with separate storage replaces its browser, including the
            # old subscription. Removing the browser also invalidates its code.
            old = next((d for d in data["devices"] if d["id"] == pair["transfer"]), None)
            if not old:
                return None
            data["devices"].remove(old)
        if "project" in pair:
            remember(data, pair["project"], True)
        key = secrets.token_urlsafe(32)
        device = {"id": secrets.token_hex(16), "name": name.strip(), "hash": _digest(key)}
        if login:
            device["login"] = _digest(login)
        data["devices"].append(device)
        return key


def _public(device):
    return {"id": device["id"], "name": device["name"]}


def device_of(key, *, login=""):
    if not isinstance(key, str) or not key.isascii() or len(key) != 43:
        return None
    digest = _digest(key)
    with store() as data:
        found = None
        for device in data["devices"]:
            if hmac.compare_digest(device["hash"], digest):
                if login:
                    device.setdefault("login", _digest(login))
                if "login" in device and device["login"] != _digest(login):
                    return None
                found = _public(device)
        return found


def devices():
    with store() as data:
        return [_public(device) for device in data["devices"]]


def forget(id):
    """Revoke the device and its push subscription together."""
    with store() as data:
        for device in data["devices"]:
            if device["id"] == id:
                data["devices"].remove(device)
                return True
    return False
