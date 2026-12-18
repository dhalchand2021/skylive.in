"""Written routines: a named request in the user's own words, saved as a text file.

A recorded routine (routines.py) replays steps. A written one is read by the
planner each time, so it can look at what is on screen and judge it:

    name: Check my draft
    app: TextEdit
    mode: review
    ---
    List missing dates and owners. Quote the line each belongs to.

`review` runs in Guide mode (it answers and points, never acts). `act` runs in
the session's own mode. Neither changes the safety gate or confirmations.
"""

from __future__ import annotations

import os
import re
import tempfile
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path

from ..app_notes import _while_shared

FOLDER = "written-routines"
MODES = ("review", "act")
MAX_ROUTINES = 32
MAX_NAME = 80
MAX_APP = 256
MAX_INSTRUCTIONS = 4000
MAX_VALUE = 200
MAX_FILE_BYTES = 32_768

_BLANK = re.compile(r"\{([a-z][a-z0-9_]{0,39})\}")


class WrittenError(ValueError):
    """A routine, value or file that is refused; the message is for the user."""


def name_key(name: str) -> str:
    """How names compare: case, spacing and the end mark speech adds do not matter."""
    return " ".join(name.split()).casefold().rstrip(".!?。！？… ")


def plain(text: str, extra: str = "") -> bool:
    """Visible text in any language: every kind of space and the joiners that
    Persian, Indic scripts and emoji need. Control characters and the ones
    that reorder text are refused, so a shared routine reads as it runs."""
    return all(c.isprintable() or c in "\u200c\u200d" or unicodedata.category(c) == "Zs" or c in extra for c in text)


@dataclass(frozen=True)
class Written:
    name: str
    instructions: str
    app: str = ""
    mode: str = "review"

    def __post_init__(self) -> None:
        if not plain(self.name) or len(self.name) > MAX_NAME or not any(c.isalnum() for c in self.name):
            raise WrittenError(f"a routine needs a one-line name of at most {MAX_NAME} characters")
        if ":" in self.name:
            raise WrittenError("a routine name cannot contain a colon")
        if not plain(self.app) or len(self.app) > MAX_APP:
            raise WrittenError(f"app must be one line of at most {MAX_APP} characters")
        if self.mode not in MODES:
            raise WrittenError(f"mode must be review or act, not {self.mode!r}")
        if not self.instructions.strip() or len(self.instructions) > MAX_INSTRUCTIONS:
            raise WrittenError(f"instructions must be 1 to {MAX_INSTRUCTIONS} characters")
        if not plain(self.instructions, "\n\t"):
            raise WrittenError("instructions must be plain text")

    @property
    def blanks(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(_BLANK.findall(self.instructions)))

    def fill(self, values: dict[str, str]) -> str:
        """The request the planner gets. Values are inserted once, as plain text."""
        if unknown := [k for k in values if k not in self.blanks]:
            raise WrittenError(f"{self.name} has no blank named {', '.join(unknown)}")
        if missing := [b for b in self.blanks if not values.get(b, "").strip()]:
            raise WrittenError(f"{self.name} needs a value for {', '.join(missing)}")
        for blank, value in values.items():
            if len(value) > MAX_VALUE or not plain(value):
                raise WrittenError(f"{blank} must be one line of at most {MAX_VALUE} characters")
        text = _BLANK.sub(lambda m: values[m[1]].strip(), self.instructions)
        where = f"Work only in {self.app}. If it is not on screen, say so and stop.\n" if self.app else ""
        return where + text

    def dump(self) -> str:
        app = f"app: {self.app}\n" if self.app else ""
        return f"name: {self.name}\n{app}mode: {self.mode}\n---\n{self.instructions}\n"

    @classmethod
    def parse(cls, text: str) -> Written:
        lines = text.removeprefix("﻿").replace("\r\n", "\n").split("\n")
        fields: dict[str, str] = {}
        for i, line in enumerate(lines):
            if line.strip() == "---":
                break
            if not line.strip():
                continue
            key, colon, value = line.partition(":")
            key = key.strip().lower()
            if not colon or key not in ("name", "app", "mode"):
                raise WrittenError(f"unknown setting on line {i + 1}: use name, app and mode, then a --- line")
            if key in fields:
                raise WrittenError(f"{key} is set twice")
            fields[key] = value.strip()
        else:
            raise WrittenError("a --- line must separate the settings from the instructions")
        return cls(
            name=fields.get("name", ""),
            instructions="\n".join(lines[i + 1 :]).strip(),
            app=fields.get("app", ""),
            mode=fields.get("mode", "review").lower(),
        )


def read_file(path: Path) -> Written:
    """Parse one routine file; every failure is a WrittenError."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            raise WrittenError("the file is too large")
        return Written.parse(raw.decode("utf-8"))
    except WrittenError as exc:
        raise WrittenError(f"{path.name}: {exc}") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise WrittenError(f"{path.name}: cannot be read ({type(exc).__name__})") from None


class WrittenStore:
    """One private text file per routine. Filenames are random, so a name never
    becomes a path; files the user drops in or edits by hand work too."""

    def __init__(self, folder: str | Path):
        self.folder = Path(folder).expanduser()

    @classmethod
    def in_data_dir(cls, data_dir: str | Path) -> WrittenStore:
        return cls(Path(data_dir).expanduser() / FOLDER)

    def _read(self) -> tuple[dict[str, tuple[Path, Written]], list[str]]:
        found: dict[str, tuple[Path, Written]] = {}
        warnings = []
        for path in sorted(self.folder.glob("*.md")):
            try:
                w = read_file(path)
            except WrittenError as exc:
                warnings.append(str(exc))
                continue
            key = name_key(w.name)
            if key in found:
                warnings.append(f"{path.name}: another file already has the name {w.name}")
            else:
                found[key] = (path, w)
        return found, warnings

    def all(self) -> tuple[list[Written], list[str]]:
        """(routines by name, one warning per file that was skipped)"""
        found, warnings = self._read()
        return [found[key][1] for key in sorted(found)], warnings

    def get(self, name: str) -> Written | None:
        entry = self._read()[0].get(name_key(name))
        return entry[1] if entry else None

    def add(self, w: Written, replace: bool = False) -> None:
        found, _ = self._read()
        old = found.get(name_key(w.name))
        if old and not replace:
            raise WrittenError(f"a routine named {old[1].name} already exists")
        if not old and len(found) >= MAX_ROUTINES:
            raise WrittenError(f"at most {MAX_ROUTINES} routines are kept; remove one first")
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = old[0] if old else self.folder / f"{uuid.uuid4()}.md"
        fd, tmp = tempfile.mkstemp(dir=self.folder, suffix=".tmp")  # mkstemp makes it 0600
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(w.dump())
            _while_shared(lambda: os.replace(tmp, path))
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def remove(self, name: str) -> bool:
        entry = self._read()[0].get(name_key(name))
        if entry is None:
            return False
        _while_shared(entry[0].unlink)
        return True


def parse_values(pairs: list[str]) -> dict[str, str]:
    """["client=Acme"] as a dict; blank names ignore case."""
    values: dict[str, str] = {}
    for pair in pairs:
        key, equals, value = pair.partition("=")
        key = key.strip().casefold()
        if not equals or not key:
            raise WrittenError(f"write each value as name=value, not {pair.strip()!r}")
        if key in values:
            raise WrittenError(f"{key} is given twice")
        values[key] = value.strip()
    return values


def request(store: WrittenStore, text: str) -> tuple[Written, dict[str, str]] | None:
    """`run <name>` or `run <name>: blank=value; blank=value`, or None when the
    text is not a request for a saved routine."""
    verb, _, rest = text.strip().partition(" ")
    if verb.casefold() != "run" or not rest.strip():
        return None
    name, _, values = rest.partition(":")
    w = store.get(name)
    if w is None:
        return None
    return w, parse_values([v for v in values.split(";") if v.strip()])
