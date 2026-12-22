"""One agent acts on this computer at a time.

A run that moves the pointer or types (CLI `run --live`, and any app or
`connect` session outside Dry-run and Guide) holds an exclusive lock on a
file at a fixed path in the user's home, whatever `data_dir` says. Another
run that would act while it is held refuses to start: two agents typing into
the same screen fight over it, and a model that types a Freefall command into
a terminal (public #63) cannot start a second agent behind the first one's
back, however the command was typed (in pieces, from shell history, through
an alias).

The lock is flock on macOS and Linux and a per-user Windows named mutex. A
crashed Windows process abandons its mutex so the next run can take it, and
two sessions in one brain exclude each other like separate processes do.
"""

from __future__ import annotations

import os
import hashlib
import ctypes
import threading
from ctypes import wintypes
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

try:
    import fcntl
except ImportError:  # Windows: msvcrt.locking below instead
    fcntl = None
try:
    import msvcrt
except ImportError:  # macOS and Linux: fcntl.flock above
    msvcrt = None

FILE_NAME = "acting.lock"
MESSAGE = (
    "Another Freefall agent is acting on this computer. Stop it first (Esc twice, or Stop in the app), then try again."
)
_WINDOWS_HELD = threading.local()


class AgentActing(ValueError):
    """Another run holds the acting lock. A ValueError, so the control
    endpoint and MCP callers get its message, not "control request failed"."""

    def __init__(self, message: str = MESSAGE):
        super().__init__(message)


class LockUnavailable(AgentActing):
    """The lock file cannot be created or opened (a read-only home folder):
    the run refuses, since it could not tell whether another one acts."""

    def __init__(self, exc: OSError):
        why = exc.strerror or type(exc).__name__
        super().__init__(
            f"Freefall cannot create its acting lock ({why}), so it will not act. "
            "Check that your home folder is writable, then try again."
        )


def lock_path() -> Path:
    """Fixed per user: a run cannot pick another lock with --data-dir."""
    return Path.home() / ".freefall" / FILE_NAME


def _try_lock(fd: int) -> bool:
    if fcntl is not None:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True
    if msvcrt is not None:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    return True  # no lock call on this system


def _windows_mutex(path: Path):
    """Acquire the per-user acting mutex, returning None when another run owns it.

    A named mutex becomes abandoned when its process is terminated. The CRT
    byte-range lock used by msvcrt can remain unavailable to another handle in
    the same process after a competing process dies, so it cannot safely back
    a long-lived app that retries a run after another app exits.
    """
    identity = str(path.resolve()).casefold().encode("utf-8", errors="surrogatepass")
    name = "Global\\FreefallActing-" + hashlib.sha256(identity).hexdigest()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.ReleaseMutex.argtypes = (wintypes.HANDLE,)
    kernel32.ReleaseMutex.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        error = ctypes.get_last_error()
        raise OSError(error, "CreateMutexW failed")
    result = kernel32.WaitForSingleObject(handle, 0)
    if result in (0, 0x80):  # WAIT_OBJECT_0 or WAIT_ABANDONED
        return kernel32, handle
    kernel32.CloseHandle(handle)
    if result == 0x102:  # WAIT_TIMEOUT
        return None
    error = ctypes.get_last_error()
    raise OSError(error, "WaitForSingleObject failed")


@contextmanager
def acting() -> Iterator[None]:
    """Hold the acting lock for the block; AgentActing at once if another run
    holds it, LockUnavailable if the lock file cannot be opened."""
    path = lock_path()
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as exc:
        raise LockUnavailable(exc) from None
    try:
        if fcntl is None and msvcrt is not None:
            # The lock file still verifies that the chosen user directory is
            # writable. Windows process death is handled by mutex abandonment.
            os.close(fd)
            fd = -1
            # Windows mutexes are recursive for their owning thread. The file
            # lock contract is exclusive even for nested calls in the same
            # process, so enforce that part explicitly.
            if getattr(_WINDOWS_HELD, "active", False):
                raise AgentActing()
            try:
                mutex = _windows_mutex(path)
            except OSError as exc:
                raise LockUnavailable(exc) from None
            if mutex is None:
                raise AgentActing()
            kernel32, handle = mutex
            _WINDOWS_HELD.active = True
            try:
                yield
            finally:
                _WINDOWS_HELD.active = False
                kernel32.ReleaseMutex(handle)
                kernel32.CloseHandle(handle)
            return
        if not _try_lock(fd):
            raise AgentActing()
        try:
            yield
        finally:
            if fcntl is None and msvcrt is not None and fd >= 0:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        if fd >= 0:
            os.close(fd)  # closing releases a flock
