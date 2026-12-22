"""Bounded, account-protected Windows chat snapshots with optimistic concurrency."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

MAX_BYTES = 8 * 1024 * 1024


class Changed(OSError):
    """The in-memory snapshot is older than the on-disk one."""


class Damaged(OSError):
    """The snapshot could not be decoded for this account."""


class ChatStore:
    def __init__(self, folder: Path, scope: tuple[str, ...]):
        if sys.platform != "win32":
            raise OSError("Encrypted chat storage requires Windows.")
        self.scope = scope
        self.entropy = hashlib.sha256(json.dumps(scope, ensure_ascii=False).encode()).digest()
        self.path = folder / ("chat-" + self.entropy.hex() + ".dpapi")
        self.revision: bytes | None = None
        self._loaded = False

    def _read(self) -> bytes | None:
        try:
            with self.path.open("rb") as stream:
                raw = stream.read(MAX_BYTES + 1)
        except FileNotFoundError:
            return None
        if len(raw) > MAX_BYTES:
            raise Damaged("Chat archive exceeds the size limit.")
        return raw

    @staticmethod
    def _digest(raw: bytes | None) -> bytes | None:
        return None if raw is None else hashlib.sha256(raw).digest()

    def load(self) -> dict | None:
        import pywintypes
        import win32crypt

        self._loaded = False
        raw = self._read()
        self.revision = self._digest(raw)
        if raw is None:
            self._loaded = True
            return None
        try:
            clear = win32crypt.CryptUnprotectData(raw, self.entropy, None, None, 1)[1]
            data = json.loads(clear.decode("utf-8"))
            if not isinstance(data, dict) or data.get("scope") != list(self.scope):
                raise ValueError("Wrong profile")
        except (pywintypes.error, ValueError, RecursionError) as exc:
            raise Damaged("Unreadable chat archive. Original retained.") from exc
        self._loaded = True
        return data

    def invalidate(self) -> None:
        """Reject version checks and writes after a consumer rejects the decoded schema."""
        self._loaded = False

    def check(self) -> None:
        if not self._loaded or self._digest(self._read()) != self.revision:
            raise Changed("Chat archive changed. Use /reload before continuing.")

    @contextmanager
    def _exclusive(self):
        import msvcrt

        # Share the byte lock with older versions of the Windows launcher.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with (self.path.parent / "chat.lock").open("a+b") as lock:
            lock.seek(0)
            deadline = time.monotonic() + 2
            while True:
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.025)
            try:
                # Only this profile's abandoned ciphertext, while no writer can be active.
                for orphan in self.path.parent.glob(self.path.name + ".pending-*.tmp"):
                    orphan.unlink(missing_ok=True)
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)

    def _replace(self, raw: bytes) -> None:
        import pywintypes
        import win32file

        prefix = self.path.name + ".pending-"
        temp = tempfile.NamedTemporaryFile(dir=self.path.parent, prefix=prefix, suffix=".tmp", delete=False)
        try:
            with temp:
                temp.write(raw)
                temp.flush()
                os.fsync(temp.fileno())
            # MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH on the same volume.
            win32file.MoveFileEx(temp.name, str(self.path), 0x1 | 0x8)
        except pywintypes.error as exc:
            raise OSError("Cannot replace the chat archive.") from exc
        finally:
            Path(temp.name).unlink(missing_ok=True)

    def save(self, data: dict) -> None:
        import pywintypes
        import win32crypt

        if not self._loaded:
            raise Damaged("Load a valid archive before writing.")
        clear = json.dumps({**data, "scope": self.scope}, ensure_ascii=False, allow_nan=False).encode()
        if len(clear) > MAX_BYTES:
            raise ValueError("Chat archive exceeds the size limit.")
        try:
            raw = win32crypt.CryptProtectData(clear, "Freefall chat", self.entropy, None, None, 1)
        except pywintypes.error as exc:
            raise OSError("Cannot protect chat data.") from exc
        if len(raw) > MAX_BYTES:
            raise ValueError("Encrypted chat archive exceeds the size limit.")
        with self._exclusive():
            self.check()
            self._replace(raw)
            self.revision = self._digest(raw)

    def delete(self, *, damaged: bool = False) -> None:
        with self._exclusive():
            if damaged and self.revision is not None:
                if self._digest(self._read()) != self.revision:
                    raise Changed("Chat archive changed. Reload before deleting.")
            else:
                self.check()
            self.path.unlink(missing_ok=True)
            self.revision = None
            self._loaded = True
