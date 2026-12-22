"""One local, read-only window lookup before the planner sees a task."""

import asyncio
import re
import uuid
from dataclasses import dataclass

from ..brain.auto_zoom import overview_tiles

_CLOSE = re.compile(r"\bclose\s+(?!up\b|to\b)", re.I)
_MONITOR = re.compile(r"\b(?:screen|display|monitor)\s*#?\s*(\d{1,2})\b", re.I)
_NEGATED = re.compile(r"\b(?:don't|don’t|do not|never|without|avoid)\s+(?:\w+\s+){0,2}clos(?:e|ing)\b", re.I)
_SKIP = re.compile(r"\b(?:do not|don't|never|without|no)\s+(?:automatically\s+)?(?:zoom|magnify|inspect)\b", re.I)


def close_requested(task):
    return bool(_CLOSE.search(task)) and not _NEGATED.search(task)


def needs_window_binding(task):
    """Keep tab-only requests separate from macOS window closures."""
    return any(
        not re.match(r"(?:(?:the|this|that|current|active)\s+)*tabs?\b", task[m.end() :], re.I)
        for m in _CLOSE.finditer(task)
    )


def explicit_close(task, name):
    """Only a complete, single user instruction naming the matched app."""
    if not isinstance(name, str) or not name or not close_requested(task):
        return False
    app = r"(?:the\s+)?" + re.escape(name) + r"(?:\s+window)?"
    return bool(
        re.fullmatch(
            r"(?:yes[,.]?\s+)?(?:(?:can|could|would|will)\s+you\s+)?(?:please[ ,]+)?"
            rf"(?:close\s+{app}|find\s+{app}\s+and\s+close\s+it)"
            r"(?:,?\s+please)?[.!?]*",
            task.strip(),
            re.I,
        )
    )


def monitor_region(task, frame):
    """A single numbered screen can be inspected even without an app name."""
    numbers = _MONITOR.findall(task)
    if len(numbers) != 1 or re.search(r"\d\s*(?:and|or|,)\s*#?\d", task, re.I):
        return None
    number = int(numbers[0])
    tiles = overview_tiles(frame.meta.get("overview"), frame.width, frame.height)
    if not 1 <= number <= len(tiles):
        return None
    x, y, r, b = tiles[number - 1]
    return number, f"inspect {x} {y} {r - x + 1} {b - y + 1}"


def enabled(s, frame, task):
    return (
        frame is not None
        and frame.meta.get("adaptive_zoom")
        and frame.meta.get("display") == 0
        and "overview.window" in s.capabilities
        and "ax.query" in s.capabilities
        and s.capture_mode == "screen"
        and not s.target_app
        and not s.local
        and s.frame_guard is None
        and not _SKIP.search(task)
    )


async def query(s, **fields):
    key = "ax_" + uuid.uuid4().hex
    reply = await s.request(key, "ax.query", 3, query_id=key, **fields)
    return reply if isinstance(reply, dict) else {}


@dataclass
class WindowPlan:
    window: int
    region: tuple
    monitor: int
    close: tuple | None
    closing: bool
    clicked: bool = False
    verified: bool = False
    verification: str = "unavailable"

    @property
    def inspect(self):
        return "inspect " + " ".join(map(str, self.region))

    @classmethod
    def read(cls, reply, frame, task):
        if reply.get("zoom_status") != "found" or reply.get("frame") != [frame.width, frame.height]:
            return None
        wid, windows = reply.get("zoom_id"), reply.get("windows")
        if type(wid) is not int or not 0 < wid <= 0xFFFFFFFF or not isinstance(windows, list) or len(windows) != 1:
            return None
        rect = windows[0]
        if not isinstance(rect, list) or len(rect) != 4 or not all(type(v) is int for v in rect):
            return None
        x, y, w, h = rect
        if min(w, h) < 1:
            return None
        tiles = overview_tiles(frame.meta.get("overview"), frame.width, frame.height)
        for i, (a, b, c, d) in enumerate(tiles, 1):
            if a <= x and b <= y and x + w <= c + 1 and y + h <= d + 1:
                p = reply.get("zoom_close")
                close = None
                if isinstance(p, list) and len(p) == 2 and all(type(v) is int for v in p):
                    if x <= p[0] < x + w and y <= p[1] < y + h:
                        close = tuple(p)
                name = reply.get("app")
                closing = (
                    close_requested(task)
                    and isinstance(name, str)
                    and bool(name)
                    and bool(
                        re.search(
                            r"\bclose\s+(?:the\s+)?(?:window (?:of|for) )?"
                            + re.escape(name)
                            + r"(?:\s+window)?(?:[.?!,]|$|\s+(?:please|on|and)\b)",
                            task,
                            re.I,
                        )
                    )
                )
                direct = explicit_close(task, name)
                return cls(wid, tuple(rect), i, close, closing or direct)
        return None

    def accepts(self, cmd):
        a = cmd.args
        return (
            not self.clicked
            and self.close is not None
            and cmd.verb == "click"
            and (a.get("x"), a.get("y")) == self.close
            and a.get("button") == "left"
            and a.get("count") == 1
        )

    async def check_closed(self, s, stopped):
        # The window server can retain an ID after the app retires its
        # Accessibility window. Require two independent polls for that case.
        retired = False
        try:
            async with asyncio.timeout(6):
                for delay in (0.15, 0.35, 0.6, 0.9, 1.2, 1.5):
                    await asyncio.sleep(delay)
                    if stopped():
                        return False
                    result = await query(s, zoom_check=self.window)
                    status = result.get("zoom_status")
                    self.verification = (
                        status if status in ("closed", "retired", "present", "minimized") else "unavailable"
                    )
                    if status == "closed" or (status == "retired" and retired):
                        self.verified = True
                        return True
                    if status == "minimized":
                        return False
                    retired = status == "retired"
        except TimeoutError:
            self.verification = "unavailable"
        return False
