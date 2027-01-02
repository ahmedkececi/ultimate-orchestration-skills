"""One local user's API keys. Never put a value in an argument or diagnostic."""

import ctypes
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from tempfile import NamedTemporaryFile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import shared_quota
from config_folder import config_dir


def backend():
    if sys.platform == "darwin":
        return "keychain"
    if sys.platform == "win32":
        return "dpapi"
    return "secret-tool" if shutil.which("secret-tool") else "file"


def folder(workspace=None):
    path = config_dir() / "api-keys"
    if (not path.is_absolute() or path.is_symlink() or path.parent.is_symlink()
            or workspace and path.resolve().is_relative_to(workspace.resolve())):
        raise ValueError("Use a private Quebee folder outside the project.")
    if path.exists() and os.name != "nt":
        info = path.stat()
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("The key folder must be private.")
    return path


def _run(command, data=None, *, missing=False):
    result = subprocess.run(command, input=data or b"", capture_output=True, timeout=30)
    if result.returncode and not (missing and not result.stderr.strip()):  # No error text: there was nothing to delete.
        raise ValueError
    return result.stdout.rstrip(b"\r\n")


# Keep the keychain service, secret-tool application and DPAPI file IDs so saved keys stay readable.
def _keychain(action, name, value):
    command = {"save": "add", "load": "find", "delete": "delete"}[action]
    args = f"{command}-generic-password -s org.uos.api -a {name}"
    if action == "save":
        args += " -U -w " + value.hex()
    elif action == "load":
        args += " -w"
    data = _run(["/usr/bin/security", "-i"], (args + " login.keychain-db\n").encode())
    if action == "load":
        return bytes.fromhex(data.decode("ascii"))
    # Interactive security can exit successfully even if an individual command failed.
    if action == "save" and _keychain("load", name, None) != value:
        raise ValueError


def _dpapi(data, protect):
    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]

    source = ctypes.create_string_buffer(data)
    src, dst = Blob(len(data), ctypes.addressof(source)), Blob()
    api = ctypes.windll.crypt32
    call = api.CryptProtectData if protect else api.CryptUnprotectData
    if not call(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
        raise ValueError
    try:
        return ctypes.string_at(dst.data, dst.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dst.data))


def _file(action, name, value, encrypted):
    path = folder() / (name + (".dpapi" if encrypted else ".key"))
    shared_quota._exists(path)
    if action == "delete":
        path.unlink(missing_ok=True)
    elif action == "load":
        data = path.read_bytes()
        return _dpapi(data, False) if encrypted else data
    else:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        data = _dpapi(value, True) if encrypted else value
        with NamedTemporaryFile(dir=path.parent, delete=False) as out:
            temp = Path(out.name)
            try:
                out.write(data)
                out.close()
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)


def _access(action, name, value=None, store=None):
    try:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", name):
            raise ValueError
        store = store or backend()
        if store == "keychain":
            return _keychain(action, name, value)
        if store == "secret-tool":
            args = {"save": ["store", "--label=Quebee API"], "load": ["lookup"], "delete": ["clear"]}
            return _run(["secret-tool", *args[action], "application", "uos", "account", name], value,
                        missing=action == "delete")
        if store in ("file", "dpapi"):
            return _file(action, name, value, store == "dpapi")
        raise ValueError
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
        raise ValueError("Could not access the API key store.") from None


def save(name, value, *, store=None):
    _access("save", name, value.encode(), store)
    if load(name, store=store) != value:
        raise ValueError("Could not access the API key store.")


def load(name, *, store=None):
    data = _access("load", name, store=store)
    if not data:
        raise ValueError("API key missing.")
    try:
        return data.decode()
    except UnicodeError:
        raise ValueError("Cannot read the API key.") from None


def delete(name, *, store=None):
    _access("delete", name, store=store)
