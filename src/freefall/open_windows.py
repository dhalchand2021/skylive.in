"""The windows open on this Mac, read from the window server (Live's `windows` tool).

Live sees the screen only as video, so it guessed app names ("a terminal",
"a browser") and could not tell a minimized app from a closed one. This reads
the real owner app, title, display and side of every normal window, including
ones that are minimized, hidden or on another desktop, so "go to Rex" or "the
window on the left" can be resolved by name.

Privacy: the Live agent refuses this tool in Private mode, which shares one app
only. Titles go to the Live model, which already sees the screen.
"""

from __future__ import annotations

import sys
from typing import Any

SKIP_OWNERS = {"Window Server", "Dock", "Control Center", "Notification Center", "Freefall", "SystemUIServer"}
MAX_WINDOWS = 40
MAX_TITLE = 80
HIDDEN = "not visible (minimized, hidden or on another desktop)"

Display = tuple[float, float, float, float]  # x, y, width, height in global points


def side(x: float, w: float, dx: float, dw: float) -> str:
    """Where a window sits on its display: full width, left, right or center."""
    if w >= dw * 0.8:
        return "full width"
    mid = (x + w / 2 - dx) / dw
    return "left" if mid < 0.4 else "right" if mid > 0.6 else "center"


def _display_of(cx: float, cy: float, displays: list[Display]) -> int:
    return next(
        (i for i, (dx, dy, dw, dh) in enumerate(displays) if dx <= cx < dx + dw and dy <= cy < dy + dh),
        0,
    )


def _keep(w: dict[str, Any]) -> bool:
    """Normal app windows only: no menu bar items, panels, helpers or tiny popovers."""
    owner = w.get("kCGWindowOwnerName")
    if w.get("kCGWindowLayer", 0) != 0 or not owner or owner in SKIP_OWNERS:
        return False
    b = w.get("kCGWindowBounds") or {}
    if float(b.get("Width", 0)) < 80 or float(b.get("Height", 0)) < 60 or w.get("kCGWindowAlpha", 1) == 0:
        return False
    # A hidden window without a title is an app's helper; a minimized one keeps its title.
    return bool(w.get("kCGWindowIsOnscreen") or w.get("kCGWindowName"))


def describe(raw: list[dict[str, Any]], displays: list[Display]) -> list[dict[str, Any]]:
    """Window-server dicts (front to back) to short rows for the model."""
    out: list[dict[str, Any]] = []
    for w in filter(_keep, raw):
        row: dict[str, Any] = {
            "app": str(w["kCGWindowOwnerName"]),
            "title": str(w.get("kCGWindowName") or "")[:MAX_TITLE],
        }
        if w.get("kCGWindowIsOnscreen"):
            b = w["kCGWindowBounds"]
            x, y, ww, hh = (float(b.get(k, 0)) for k in ("X", "Y", "Width", "Height"))
            n = _display_of(x + ww / 2, y + hh / 2, displays)
            dx, _, dw, _ = displays[n] if displays else (0.0, 0.0, ww, hh)
            row["state"] = "visible"
            row["side"] = side(x, ww, dx, dw)
            if len(displays) > 1:
                row["display"] = n + 1
        else:
            row["state"] = HIDDEN
        out.append(row)
        if len(out) >= MAX_WINDOWS:
            break
    return out


def list_windows() -> dict[str, Any]:
    """Every normal window, front to back, with the app in front first."""
    if sys.platform != "darwin":
        return {"ok": False, "error": "windows is only available on macOS"}
    import Quartz  # macOS only: imported here so other platforms never load it

    options = Quartz.kCGWindowListOptionAll | Quartz.kCGWindowListExcludeDesktopElements
    raw = Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID) or []
    _, ids, count = Quartz.CGGetActiveDisplayList(16, None, None)
    displays: list[Display] = []
    for d in (ids or [])[:count]:
        r = Quartz.CGDisplayBounds(d)
        displays.append((r.origin.x, r.origin.y, r.size.width, r.size.height))
    rows = describe([dict(w) for w in raw], displays)
    front = next((r["app"] for r in rows if r["state"] == "visible"), None)
    return {"ok": True, "frontmost": front, "windows": rows}
