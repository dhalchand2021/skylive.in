"""In-memory cache for the decider's answer to the risk question.

Keyed by everything the decider sees for the question (its name, the scale,
the threshold, the decider's name, the question text and the frame's bytes):
a repeated check on the same frame and the same command (a retried line, two
identical pixel clicks, a replanned turn on the same screenshot) costs no
second decider call, and a changed screenshot is a different key, so an allow
can never carry over from one screen to another. Entries are per session and
bounded.
"""

from __future__ import annotations

import hashlib
from collections import OrderedDict


class DecisionCache:
    def __init__(self, maxsize: int = 128):
        self.maxsize = max(1, int(maxsize))
        self._items: OrderedDict[bytes, tuple[float, str]] = OrderedDict()

    def __len__(self) -> int:
        return len(self._items)

    @staticmethod
    def key(*, name: str, levels: int, threshold: float, decider: str, text: str, jpeg: bytes) -> bytes:
        h = hashlib.blake2b(digest_size=16)
        h.update(f"{name}\0{levels}\0{threshold!r}\0{decider}\0".encode())
        h.update(text.encode("utf-8", "replace"))
        h.update(b"\0")
        h.update(jpeg)
        return h.digest()

    def get(self, key: bytes) -> tuple[float, str] | None:
        value = self._items.get(key)
        if value is not None:
            self._items.move_to_end(key)
        return value

    def put(self, key: bytes, score: float, backend: str) -> None:
        self._items[key] = (score, backend)
        self._items.move_to_end(key)
        while len(self._items) > self.maxsize:
            self._items.popitem(last=False)

    def clear(self) -> None:
        self._items.clear()
