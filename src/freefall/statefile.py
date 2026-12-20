"""Replace a state file in place, durably.

Every file the brain keeps and rewrites is replaced the same way: write a temp
file in the same folder, flush it to the disk, rename it over the old file, and
flush the folder so the rename itself survives a power cut. The rename alone is
what makes a reader see either the old file or the new one; the two flushes are
what stop the disk from keeping the rename and losing the bytes, which leaves a
file that was the model cache or the control endpoint empty.

Windows cannot open a folder to flush it, and some filesystems refuse the call,
so a folder that cannot be flushed never fails the write. A temp file a killed
write left behind is removed by the next writer, which is safe only where a
lock guarantees no other writer is mid-write (app notes: the store's lock;
the model cache: writers overlap, so it does not sweep).
"""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

# Windows: another program can hold the destination open for a moment (a
# reader, a virus scan), and renaming over it is retried then.
SHARING_RETRY_S = (0.001, 0.004, 0.016, 0.032, 0.064)


def fsync_dir(path: str | Path) -> None:
    """Flush the folder so a rename or a delete in it is durable."""
    if os.name == "nt":
        return
    try:
        fd = os.open(Path(path), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def replace(src: str | Path, dst: str | Path) -> None:
    """`os.replace`, retrying only while Windows says the file is in use."""
    for delay in SHARING_RETRY_S:
        try:
            os.replace(src, dst)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32):
                raise
            time.sleep(delay)
    os.replace(src, dst)


def sweep_temps(path: str | Path) -> None:
    """Remove temp files a killed write left behind for `path`. Call only where
    a lock guarantees no other writer is mid-write."""
    target = Path(path)
    for stale in target.parent.glob(target.name + ".*.tmp"):
        try:
            stale.unlink()
        except OSError:
            pass


def write_atomic(path: str | Path, data: bytes, *, mode: int = 0o600) -> None:
    """Replace `path` with `data`, flushed to the disk, in one rename. A failed
    write leaves the old file as it was and no temp file behind."""
    target = Path(path)
    fd, name = tempfile.mkstemp(dir=target.parent, prefix=target.name + ".", suffix=".tmp")
    tmp = Path(name)
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, mode)  # mkstemp makes it 0600; honour a wider mode if asked
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())  # before the rename: the disk must have the bytes
        replace(tmp, target)
        fsync_dir(target.parent)  # after the rename: the disk must have the name
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
