"""Folders only the user can open, missing parents included.

`Path.mkdir(mode=0o700, parents=True)` gives the mode to the last folder
only: parents it creates get the umask's mode. Under umask 0002 (user private
groups, the default on Debian, Ubuntu and Fedora) the first run that made
`~/.freefall/chatgpt-workdir` left `~/.freefall` at 0775, and the brain then
refused to start ("~/.freefall must be private (0700)").
"""

from __future__ import annotations

from pathlib import Path


def make_private_dirs(path: str | Path) -> Path:
    """Create `path` and every missing parent with mode 0700. Folders that
    already exist keep their mode; a file in the way raises FileExistsError."""
    path = Path(path)
    missing: list[Path] = []
    p = path
    while not p.exists():
        missing.append(p)
        if p.parent == p:
            break
        p = p.parent
    if path.exists() and not path.is_dir():
        raise FileExistsError(f"{path} is not a folder")
    for d in reversed(missing):
        try:
            d.mkdir(mode=0o700)
        except FileExistsError:
            if not d.is_dir():
                raise
    return path
