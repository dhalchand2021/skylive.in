"""Redacted local action audit trail and in-flight journal.

One owner-only JSONL file in the data folder (`action-audit.jsonl`) records
events, policy and rate decisions, approval requests and answers, every action
that went in flight, its outcome and any reconciliation after a stop or crash.
Secrets are scrubbed with `redact.redact` before anything is written; typed
text into a credential field is stored as `[redacted]`. The trail is local,
capped and can be inspected and cleared (`freefall audit`, `clear()`).

The same file is the in-flight journal: an `in_flight` entry without a later
`outcome` is an action whose result is unknown after a stop or crash. The
brain reconciles it from a fresh observation or asks the user before it is
retried, never replaying it blindly.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from ..redact import redact

FILE_NAME = "action-audit.jsonl"
MAX_ENTRIES = 4000
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_TEXT = 400
_SAFE_KEYS = frozenset({"ts", "kind", "cmd_id", "session", "task", "status"})
# Secret assignments inside typed text or a line (password=hunter2, token: x).
_SECRET_ASSIGN = re.compile(
    r"(?i)\b(password|passwd|passcode|pass|secret|token|api[ _-]?key|api|card(?: number)?|cvv|cvc|pin|otp|"
    r"credential|credentials|seed|mnemonic)\b(\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|\S+)"
)


def _scrub(text: str) -> str:
    text = _SECRET_ASSIGN.sub(lambda m: f"{m.group(1)}{m.group(2)}[redacted]", text)
    return " ".join(redact(text).split())[:MAX_TEXT]


def _clean(value: object, key: str = "") -> object:
    """Redact secrets and cap every string recursively. Typed text into a
    credential field is replaced with [redacted] (the caller marks it)."""
    if isinstance(value, str):
        if key == "typed":
            return "[redacted]"
        return _scrub(value)
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    if isinstance(value, dict):
        return {str(k): _clean(v, str(k)) for k, v in list(value.items())[:64]}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in list(value)[:64]]
    return _clean(str(value), key)


class ActionAudit:
    """A redacted audit trail; persisted to `path` when the folder exists."""

    def __init__(self, path: str | Path | None = None):
        self.path: Path | None = Path(path).expanduser() if path else None
        self._memory: list[dict] = []
        self._loaded = False
        self._warned = False

    @classmethod
    def for_data_dir(cls, data_dir: str | Path | None) -> ActionAudit:
        if not data_dir:
            return cls(None)
        folder = Path(data_dir).expanduser()
        if not folder.is_dir():
            return cls(None)
        return cls(folder / FILE_NAME)

    @property
    def persistent(self) -> bool:
        return self.path is not None and self.path.parent.is_dir()

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if not self.path or not self.path.is_file():
            return
        try:
            self._memory = []
            with self.path.open("r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(entry, dict):
                        self._memory.append(entry)
            del self._memory[:-MAX_ENTRIES]
        except OSError:
            pass

    def _append_file(self, entry: dict) -> None:
        if not self.persistent or self.path is None:
            return
        try:
            line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(fd, line.encode("utf-8"))
            finally:
                os.close(fd)
            try:
                if self.path.stat().st_size > MAX_FILE_BYTES:
                    keep = self._memory[-MAX_ENTRIES // 2 :]
                    tmp = self.path.with_suffix(".tmp")
                    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    try:
                        for e in keep:
                            os.write(
                                fd,
                                (json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"),
                            )
                    finally:
                        os.close(fd)
                    os.replace(tmp, self.path)
            except OSError:
                pass
        except OSError:
            if not self._warned:
                self._warned = True

    def record(self, kind: str, **fields: object) -> dict:
        """Append one redacted entry (`kind`: event, policy, approval, action,
        outcome, reconcile, budget). Never raises on an unwritable folder."""
        self._load()
        entry: dict[str, object] = {
            "ts": round(time.time(), 3),
            "kind": str(kind)[:32],
        }
        for k, v in fields.items():
            if v is None:
                continue
            entry[str(k)[:64]] = _clean(v, str(k))
        self._memory.append(entry)
        del self._memory[:-MAX_ENTRIES]
        self._append_file(entry)
        return entry

    def event(self, name: str, **fields: object) -> dict:
        return self.record("event", event=name, **fields)

    def approval(self, action: str, **fields: object) -> dict:
        return self.record("approval", event=action, status=action, **fields)

    def action(self, cmd_id: str, **fields: object) -> dict:
        return self.record("in_flight", cmd_id=cmd_id, **fields)

    def outcome(self, cmd_id: str, status: str, **fields: object) -> dict:
        return self.record("outcome", cmd_id=cmd_id, status=status, **fields)

    def reconcile(self, cmd_id: str, status: str, **fields: object) -> dict:
        return self.record("reconcile", cmd_id=cmd_id, status=status, **fields)

    def budget(self, **fields: object) -> dict:
        return self.record("budget", **fields)

    def entries(self, limit: int | None = None) -> list[dict]:
        self._load()
        if self.path is not None and not self.path.exists() and self._memory:
            # Cleared elsewhere (another process or `freefall audit clear`):
            # the file is the record once it was persisted.
            self._memory = []
        out = self._memory
        if limit is not None and limit >= 0:
            out = out[-limit:]
        return [dict(e) for e in out]

    def clear(self) -> int:
        """Forget every entry in memory and delete the file. Returns how many
        entries were cleared."""
        self._load()
        n = len(self._memory)
        self._memory = []
        self._loaded = True
        if self.path is not None:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass
        return n

    def unresolved(self) -> list[dict]:
        """In-flight actions with no later outcome or reconciliation (a stop,
        crash or dropped connection left them unknown)."""
        self._load()
        active: dict[str, dict] = {}
        for e in self._memory:
            kind = e.get("kind")
            cmd_id = e.get("cmd_id")
            if not isinstance(cmd_id, str):
                continue
            if kind == "in_flight":
                active[cmd_id] = e
            elif kind == "outcome":
                if e.get("status") in ("ok", "refused"):
                    active.pop(cmd_id, None)
                # An uncertain outcome stays unresolved: it is reconciled
                # from a fresh observation or by asking before any retry.
            elif kind == "reconcile":
                active.pop(cmd_id, None)
        return list(active.values())
