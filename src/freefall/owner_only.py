"""Owner-only folders and files for what Freefall keeps on disk.

The data folder (~/.freefall by default) holds the brain's control socket,
the task database and app notes, so it is 0700 and its files 0600. Whichever
command runs first creates it, so every writer goes through here rather than
relying on `serve` to tighten it later. Windows uses ACLs, so nothing is
changed there.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def default_data_dir() -> Path:
    return Path.home() / ".freefall"


def private_dir(directory: Path) -> Path:
    """Create `directory` as 0700 (missing parents as `mkdir -p` would).

    An existing folder keeps the mode its owner gave it, except the default
    data folder: one made earlier under the default umask is tightened. A
    folder others can write to is left as it is, since something could have
    been planted there, and `serve` refuses it (server.socket_path)."""
    if sys.platform == "win32":
        directory.mkdir(parents=True, exist_ok=True)
        return directory
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.expanduser().absolute() != default_data_dir().absolute():
        return directory
    info = directory.stat()
    if info.st_uid == os.getuid() and info.st_mode & 0o077 and not info.st_mode & 0o022:
        directory.chmod(0o700)
    return directory


def private_file(path: Path) -> Path:
    """Create `path` as an empty 0600 file if it is missing, or tighten one
    of ours that others can read. Never truncates."""
    if sys.platform == "win32":
        return path
    os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    info = path.stat()
    if info.st_uid == os.getuid() and info.st_mode & 0o077:
        path.chmod(0o600)
    return path
