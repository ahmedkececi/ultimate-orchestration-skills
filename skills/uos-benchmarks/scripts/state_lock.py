"""Short-lived process locks for local JSON read/modify/replace operations."""

from contextlib import contextmanager, nullcontext
import errno
from functools import wraps
import os
from pathlib import Path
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
