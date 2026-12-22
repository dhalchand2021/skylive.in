"""Accessibility (AX) helpers: read the element under a point, press it.

Reading needs the Accessibility permission. All calls fail soft (return None)
so the agent keeps working from pixels when AX is unavailable.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

# What a label shows of a name, and how much of each text is read for
# orders (safety/command_text.py): as much as an element table keeps.
MAX_NAME = 60
MAX_READ = 200


def _plain(text: object) -> str:
    """`text` as one line a person reads. Characters that draw nothing are
    dropped (zero-width and direction marks, soft hyphen, tags, control
    characters), a tab or a line break is a space, anything else that
    cannot be printed is a space too, and runs of spaces are one."""
    if not isinstance(text, str):
        return ""
    if not text.isprintable():
        text = "".join(_shown(ch) for ch in text)
    return " ".join(text.split())


def _shown(ch: str) -> str:
    if ch.isprintable():
        return ch
    return "" if not ch.isspace() and unicodedata.category(ch) in ("Cf", "Cc") else " "


@dataclass
class AXElement:
    role: str = ""
    title: str = ""
    description: str = ""
    value: str = ""
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0
    ref: object = None

    def texts(self) -> list[str]:
        """Title, description and value as plain lines, the empty ones left
        out. This is what gets read for text shaped like an order: the text
        itself, not the quoted form `label` shows."""
        plain = (_plain(t)[:MAX_READ] for t in (self.title, self.description, self.value))
        return [t for t in plain if t]

    def name(self) -> str:
        """The first of title, description and value that shows something."""
        return next(iter(self.texts()), "")[:MAX_NAME]

    def label(self) -> str:
        return f"{self.role.removeprefix('AX') or 'element'} {self.name()!r}".strip()


def _attr(AS, elem, name):
    try:
        err, val = AS.AXUIElementCopyAttributeValue(elem, name, None)
    except Exception:
        return None
    return val if err == 0 else None


def _describe(AS, elem) -> AXElement:
    out = AXElement(ref=elem)
    for field, attr in (
        ("role", "AXRole"),
        ("title", "AXTitle"),
        ("description", "AXDescription"),
        ("value", "AXValue"),
    ):
        v = _attr(AS, elem, attr)
        if isinstance(v, (str, int, float)):
            setattr(out, field, str(v))
    pos = _attr(AS, elem, "AXPosition")
    size = _attr(AS, elem, "AXSize")
    try:
        if pos is not None:
            ok, p = AS.AXValueGetValue(pos, AS.kAXValueCGPointType, None)
            if ok:
                out.x, out.y = float(p.x), float(p.y)
        if size is not None:
            ok, s = AS.AXValueGetValue(size, AS.kAXValueCGSizeType, None)
            if ok:
                out.w, out.h = float(s.width), float(s.height)
    except Exception:
        pass
    return out


def element_chain(gx: float, gy: float, depth: int = 4) -> list[AXElement]:
    """The element at a global point plus up to `depth` ancestors."""
    try:
        import ApplicationServices as AS
    except Exception:
        return []
    try:
        system = AS.AXUIElementCreateSystemWide()
        err, elem = AS.AXUIElementCopyElementAtPosition(system, gx, gy, None)
    except Exception:
        return []
    if err != 0 or elem is None:
        return []
    chain = [_describe(AS, elem)]
    cur = elem
    for _ in range(depth):
        cur = _attr(AS, cur, "AXParent")
        if cur is None:
            break
        d = _describe(AS, cur)
        if d.role in {"AXApplication"}:
            break
        chain.append(d)
    return chain


def press(element: AXElement) -> bool:
    """AXPress the element (live mode only). True on success."""
    try:
        import ApplicationServices as AS

        return AS.AXUIElementPerformAction(element.ref, "AXPress") == 0
    except Exception:
        return False


def is_trusted() -> bool:
    try:
        import ApplicationServices as AS

        return bool(AS.AXIsProcessTrusted())
    except Exception:
        return False
