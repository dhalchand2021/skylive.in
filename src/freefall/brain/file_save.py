"""Verify a text save specified by the owner of a local brain."""

import codecs
import stat
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class FileSaveCheck:
    path: Path
    text: str

    def fingerprint(self) -> tuple[int, int, int, int] | None:
        """Identify an existing destination so a new write can end planning."""
        try:
            info = self.path.stat()
        except OSError:
            return None
        return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size

    def failure(self) -> str | None:
        """None only when the exact text is present in the specified file."""
        utf8 = self.text.encode("utf-8")
        expected = (
            utf8,
            codecs.BOM_UTF8 + utf8,
            codecs.BOM_UTF16_LE + self.text.encode("utf-16-le"),
            codecs.BOM_UTF16_BE + self.text.encode("utf-16-be"),
        )
        try:
            if not stat.S_ISREG(self.path.stat().st_mode):
                return "The save destination is not a regular file."
            with self.path.open("rb") as f:
                actual = f.read(max(map(len, expected)) + 1)
        except FileNotFoundError:
            return "The file was not found at the requested destination."
        except OSError:
            return "The file at the requested destination could not be read."
        if actual not in expected:
            return "The file at the requested destination does not contain the exact requested text."
        return None
