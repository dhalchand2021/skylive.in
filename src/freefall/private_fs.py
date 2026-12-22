"""The data folder and its stores are private to the account that made them.

The task database, the model catalog cache, session notes and the brain's
control socket hold what the user typed or said, so every store is created
owner-only on POSIX (0700 folders, 0600 files), and a folder made earlier
under the default umask is tightened when that is safe: others could read it
but never write to it, so nothing can have been planted. Windows uses ACLs
and is left alone.
"""

from __future__ import annotations

import contextlib
import os
import sys
from pathlib import Path


def ensure_private_dir(path: str | Path) -> Path:
    """A folder only its owner can use; tighten an existing owner-only-readable one."""
    path = Path(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if sys.platform == "win32":
        return path
    info = path.stat()
    if info.st_uid == os.getuid() and info.st_mode & 0o077 and not info.st_mode & 0o022:
        # Made earlier under the default umask: others could read it but never
        # write to it, so nothing can have been planted and tightening is safe.
        path.chmod(0o700)
        info = path.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError(f"{path} must be private (0700)")
    return path


def make_owner_only(path: str | Path) -> None:
    """A store we already hold is only readable by its owner (POSIX only)."""
    if sys.platform == "win32":
        return
    os.chmod(path, 0o600)


@contextlib.contextmanager
def owner_only_umask():
    """While active, files this process creates are owner-only (POSIX only).

    SQLite makes the journal and the write-ahead log with the process umask,
    so the store and its side files are opened inside this to stay 0600.
    """
    if sys.platform == "win32":
        yield
        return
    previous = os.umask(0o177)
    try:
        yield
    finally:
        os.umask(previous)
