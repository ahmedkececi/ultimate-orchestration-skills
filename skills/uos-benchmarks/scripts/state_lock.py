"""Short-lived process locks for local JSON read/modify/replace operations."""

from contextlib import contextmanager, nullcontext, suppress
import errno
from functools import wraps
import os
from pathlib import Path
import subprocess
import sys
import time


def _try_lock(fd):
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            raise
        return False
    return True


def replace_file(draft, path):
    """os.replace, but wait for a reader: Windows refuses while another program has the file open."""
    deadline = time.monotonic() + 2
    while True:
        try:
            return os.replace(draft, path)
        except PermissionError as error:
            if getattr(error, "winerror", None) not in (5, 32) or time.monotonic() > deadline:
                raise
            time.sleep(0.01)


@contextmanager
def file_mutex(lock_path, *, timeout_sec=15.0):
    """Keep the sidecar in place: unlinking it could split waiters across inodes."""
    path = Path(lock_path)
    if path.is_symlink() or path.parent.is_symlink():
        raise OSError(f"Refusing symlinked mutex: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        deadline = time.monotonic() + timeout_sec
        delay = 0.001  # A chat reader often holds the lock for less than a millisecond.
        while not _try_lock(fd):
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Timed out waiting for lock {path}")
            time.sleep(delay)
            delay = min(0.02, delay * 2)
        yield
    finally:
        # Both flock and Windows byte-range locks are released on close.
        os.close(fd)


def holders(lock):
    """The other processes that have this lock file open. Empty if the system does not tell."""
    lock = Path(lock)
    if sys.platform == "darwin":
        found = subprocess.run(["/usr/sbin/lsof", "-nPt", str(lock)], stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
        pids = {int(pid) for pid in found.stdout.split()}
    elif sys.platform.startswith("linux"):
        info = lock.stat()
        key = f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}"
        rows = [line.split() for line in Path("/proc/locks").read_text().splitlines()]
        pids = {int(row[4]) for row in rows if row[1:4] == ["FLOCK", "ADVISORY", "WRITE"] and row[5] == key}
        if not pids:  # Some file systems name another device there.
            for link in Path("/proc").glob("[0-9]*/fd/*"):
                with suppress(OSError):  # Programs of other users, and files closed in the meantime.
                    if link.samefile(lock):
                        pids.add(int(link.parts[2]))
    elif os.name == "nt":
        import ctypes as ct
        import msvcrt

        # FileProcessIdsUsingFileInformation lists our query handle too.
        query = ct.windll.ntdll.NtQueryInformationFile
        status, data = (ct.c_size_t * 2)(), (ct.c_size_t * 65)()
        with lock.open("rb") as stream:
            handle = ct.c_void_p(msvcrt.get_osfhandle(stream.fileno()))
            if query(handle, status, data, ct.sizeof(data), 47) != 0:
                return set()
        pids = set(data[1:1 + (data[0] & 0xFFFFFFFF)])
    else:
        return set()
    return {pid for pid in pids if pid > 1} - {os.getpid()}


def state_lock(target):
    """Lock a stable sibling, since atomic replacement changes the JSON inode."""
    path = Path(target)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError(f"Refusing to write state through symlink: {path}")
    return file_mutex(path.with_name(f".{path.name}.lock"))


def serialized_write(target_for):
    """Resolve the target before entering the writer. None denotes a read-only call."""
    def decorate(func):
        @wraps(func)
        def locked(*args, **kwargs):
            target = target_for(*args, **kwargs)
            with (nullcontext() if target is None else state_lock(target)):
                return func(*args, **kwargs)

        return locked
    return decorate
