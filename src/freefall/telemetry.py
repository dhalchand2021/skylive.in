"""Local-only JSONL log of timings and events. Nothing ever leaves the machine.

One file per session under `runs/`. Each line is a JSON object with `t`
(session seconds), `type` and fields. Frames are not stored, only their
sizes and timestamps. Typed text is stored, so treat runs/ as private.

The newest `KEEP_RUNS` session logs are kept and older ones are removed when a
new log starts, so a folder that grows one file per session does not grow for
ever. Only files this module named are removed: anything else a user pointed
`runs_dir` at stays, and a log that cannot be removed is left alone.

The log a session is writing is never one of the ones removed, and it counts
toward `KEEP_RUNS`, so reopening an old session cannot delete the file that
session has open. That protection is per process: a log another process is
still writing can be the oldest one and go, and the writer keeps writing into
the file it holds open while its name is gone. The limit is therefore best
effort while logs are active, not a promise that every open log stays
reachable by name.
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from codecs import BOM_UTF8
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .clock import SessionClock

# Session logs kept. They are diagnostic history: `freefall replay` reads one at
# a time, and the newest are the ones anyone looks at.
KEEP_RUNS = 50
# Exactly what this module names a log, so a prune cannot touch anything else.
LOG_NAME = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}\.jsonl")


def prune_runs(runs_dir: str | Path, keep: int = KEEP_RUNS, keep_path: str | Path | None = None) -> list[Path]:
    """Remove the oldest session logs past `keep`; return what was removed.

    `keep_path` is the log the caller is writing: it is never removed and it
    counts toward `keep`, so a session that reopens an old log keeps the file
    it has open even when every other log is newer.

    Never raises: a folder that cannot be read, or a log that cannot be
    removed, leaves the run it was called for untouched."""
    try:
        logs = [p for p in Path(runs_dir).iterdir() if p.is_file() and LOG_NAME.fullmatch(p.name)]
    except OSError:
        return []
    held = 0
    if keep_path is not None:
        keep_path = Path(keep_path)
        if keep_path in logs:
            logs.remove(keep_path)
            held = 1
    if len(logs) + held <= keep:
        return []

    def age(path: Path) -> tuple[int, str]:
        try:
            return (path.stat().st_mtime_ns, path.name)
        except OSError:
            return (0, path.name)  # unreadable metadata: treat it as the oldest

    removed = []
    for path in sorted(logs, key=age)[: len(logs) + held - keep]:
        try:
            path.unlink()
        except OSError:
            continue
        removed.append(path)
    return removed


class Telemetry:
    def __init__(self, runs_dir: str | Path, clock: SessionClock, session_id: str | None = None, enabled: bool = True):
        self.clock = clock
        self.session_id = session_id or time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        self.enabled = enabled
        self.path: Path | None = None
        self._fh = None
        if enabled:
            d = Path(runs_dir)
            # Typed text lands here: a new runs dir and every log are owner-only.
            # An existing dir keeps the mode its owner gave it.
            d.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.path = d / f"{self.session_id}.jsonl"
            fd = os.open(self.path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
            self._fh = os.fdopen(fd, "a", encoding="utf-8")
            prune_runs(d, keep_path=self.path)  # the log this session writes is never pruned

    def event(self, type_: str, **fields: Any) -> None:
        if not self._fh:
            return
        rec = {"t": round(self.clock.now(), 4), "type": type_, **fields}
        self._fh.write(json.dumps(rec, default=str) + "\n")
        self._fh.flush()

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None


class RunRecordError(ValueError):
    def __init__(self, line: int, message: str, *, unterminated: bool = False) -> None:
        super().__init__(f"line {line}: {message}")
        self.unterminated = unterminated


def iter_run(path: str | Path) -> Iterator[dict[str, Any]]:
    """Read events in order, identifying a possibly interrupted final write."""
    path = Path(path)
    if path.exists() and not path.is_file():
        # A device such as /dev/zero, or a FIFO: reading it never ends, so it
        # is not a run log. Reported like any other unreadable record.
        raise RunRecordError(0, "not a regular file")
    with path.open("rb") as fh:
        for lineno, row in enumerate(fh, 1):
            # Windows PowerShell may prepend a BOM to the file, never to each record.
            if lineno == 1:
                row = row.removeprefix(BOM_UTF8)
            if not row.strip():
                continue
            unterminated = not row.endswith(b"\n")
            # Decode each record separately so a partial UTF-8 sequence at EOF
            # does not prevent earlier records from being read.
            try:
                line = row.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise RunRecordError(
                    lineno,
                    "invalid UTF-8",
                    unterminated=unterminated and exc.reason == "unexpected end of data",
                ) from None
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                raise RunRecordError(lineno, "invalid JSON record", unterminated=unterminated) from None
            if not isinstance(record, dict) or not isinstance(record.get("type"), str):
                raise RunRecordError(lineno, "expected an event object with a string type")
            yield record


def read_run(path: str | Path) -> list[dict[str, Any]]:
    return list(iter_run(path))
