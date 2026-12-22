"""One agent acts on this computer at a time.

A run that moves the pointer or types (CLI `run --live`, and any app or
`connect` session outside Dry-run and Guide) holds an exclusive lock on a
file at a fixed path in the user's home, whatever `data_dir` says. Another
run that would act while it is held refuses to start: two agents typing into
the same screen fight over it, and a model that types a Freefall command into
a terminal (public #63) cannot start a second agent behind the first one's
back, however the command was typed (in pieces, from shell history, through
an alias).

The lock is flock on macOS and Linux and msvcrt.locking on Windows. Both
belong to the open file, so a run that crashes or is killed lets go at once,
and two sessions in one brain exclude each other like two processes do.

A home folder the system cannot lock at all (a network share with locking
turned off raises ENOLCK) refuses in the same plain words, because a lock that
was never taken is not a lock that was taken by nobody.
"""

from __future__ import annotations

import errno
import os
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


class LockNotTaken(LockUnavailable):
    """The file is there but the system cannot lock it (a home folder on a
    network share with locking off): the run refuses for the same reason, and
    says what to check instead of blaming the folder's permissions."""

    def __init__(self, exc: OSError):
        why = exc.strerror or type(exc).__name__
        AgentActing.__init__(
            self,
            f"Freefall cannot lock its acting file ({why}), so it will not act. "
            "Check that your home folder can hold file locks, then try again.",
        )


def lock_path() -> Path:
    """Fixed per user: a run cannot pick another lock with --data-dir."""
    return Path.home() / ".freefall" / FILE_NAME


def _flock(fd: int) -> bool:
    """True once this process holds the exclusive lock on fd. A signal can cut
    the call short before the lock is taken, so that one case tries again; a
    system that cannot lock the file at all refuses instead of acting."""
    retried = False
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:  # another run holds it
            return False
        except OSError as exc:  # ENOLCK, ENOTSUP: this system cannot lock it
            if exc.errno == errno.EINTR and not retried:
                retried = True
                continue
            raise LockNotTaken(exc) from None
        return True


def _try_lock(fd: int) -> bool:
    if fcntl is not None:
        return _flock(fd)
    if msvcrt is not None:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            # EACCES is the C runtime's "another process holds this byte".
            # Anything else (a handle that cannot be locked at all) is not
            # another agent acting, and saying so would send the user to
            # stop a run that is not there.
            if exc.errno == errno.EACCES:
                return False
            raise LockNotTaken(exc) from None
        return True
    return True  # no lock call on this system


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
        if not _try_lock(fd):
            raise AgentActing()
        try:
            yield
        finally:
            if fcntl is None and msvcrt is not None:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(fd)  # closing releases a flock
