"""Pending user requests, kept out of planner-visible tasks and history."""

import re
import sqlite3
from dataclasses import dataclass


def follow_up(text: str) -> str | None:
    match = re.match(r"\s*(?:then|after\s+that)(?:\s*[:,]\s*|\s+)", text, re.I)
    if not match:
        return None
    return text[match.end() :].strip() or None


@dataclass(frozen=True)
class Request:
    id: int
    text: str
    mode: str
    target: str | None
    capture: str


class RequestQueue:
    """One owner per private store. Only pending requests survive a restart."""

    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS pending_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT, position INTEGER NOT NULL,
                text TEXT NOT NULL, mode TEXT NOT NULL, target TEXT, capture TEXT NOT NULL
            )"""
        )
        self.paused = bool(self.pending())

    def pending(self) -> list[Request]:
        rows = self.db.execute("SELECT id,text,mode,target,capture FROM pending_requests ORDER BY position")
        return [Request(*row) for row in rows]

    def append(self, text: str, mode: str, target: str | None, capture: str) -> None:
        if not text.strip():
            raise ValueError("empty task")
        with self.db:
            self.db.execute(
                """INSERT INTO pending_requests (position,text,mode,target,capture)
                   SELECT COALESCE(MAX(position),0)+1,?,?,?,? FROM pending_requests""",
                (text, mode, target, capture),
            )

    def remove(self, key: int) -> None:
        with self.db:
            if not self.db.execute("DELETE FROM pending_requests WHERE id=?", (key,)).rowcount:
                raise ValueError("unknown request")

    def reorder(self, keys: list[int]) -> None:
        with self.db:
            if sorted(keys) != sorted(r.id for r in self.pending()):
                raise ValueError("expected every pending request exactly once")
            self.db.executemany("UPDATE pending_requests SET position=? WHERE id=?", enumerate(keys, 1))
