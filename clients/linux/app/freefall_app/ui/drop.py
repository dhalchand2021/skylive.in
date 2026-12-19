"""The Drop, drawn with cairo: the companion, the brand mark and the tray icon.

Geometry from the Mac app's BuddyViews.swift: a circle (r 9, centre 16,16 in a
28 box) with a tangent point at (3, 3), which is the hotspot.
"""

from __future__ import annotations

import math
import sys

import cairo

from .theme import rgb

BOX = 28
TIP = (3, 3)
TOP = {"waiting": "hold", "paused": "hold", "error": "cutaway"}
BOTTOM = {"waiting": "hold_deep", "paused": "hold_deep", "error": "cutaway"}


def outline(cr: cairo.Context) -> None:
    cr.new_path()
    cr.move_to(*TIP)
    cr.line_to(18.43, 7.34)
    cr.arc(16, 16, 9, math.atan2(7.34 - 16, 18.43 - 16), math.atan2(18.43 - 16, 7.34 - 16))
    cr.close_path()


def draw(cr: cairo.Context, state: str = "idle", time: float = 0.0, level: float = 0.0, border: float = 1.6) -> None:
    """In a 28 unit box; scale the context for other sizes."""
    if state == "listening":
        for width, scale, alpha in ((1.6, 1 + level * 0.9, 0.55), (1.2, 1.3 + level * 1.3, 0.22)):
            cr.new_path()
            cr.arc(16, 16, 11 * scale, 0, 2 * math.pi)
            cr.set_source_rgba(*rgb("canopy"), alpha)
            cr.set_line_width(width)
            cr.stroke()
    outline(cr)
    fill = cairo.LinearGradient(8, 6, 22, 25)
    fill.add_color_stop_rgb(0, *rgb(TOP.get(state, "canopy_hi")))
    fill.add_color_stop_rgb(1, *rgb(BOTTOM.get(state, "canopy")))
    cr.set_source(fill)
    cr.fill_preserve()
    if state == "thinking":
        x = -10 + 48 * ((time % 1.1) / 1.1)
        band = cairo.LinearGradient(x - 8, 0, x + 8, 7)
        for stop, colour, alpha in ((0, "white", 0), (0.45, "white", 0.8), (0.6, "sky", 0.5), (1, "sky", 0)):
            band.add_color_stop_rgba(stop, *rgb(colour), alpha)
        cr.set_source(band)
        cr.fill_preserve()
    cr.set_source_rgba(1, 1, 1, 0.95)
    cr.set_line_width(border)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.stroke()
    _glyph(cr, state)


def _glyph(cr: cairo.Context, state: str) -> None:
    cr.set_source_rgb(1, 1, 1)
    cr.set_line_width(2.2)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    strokes = {
        "paused": [[(13.8, 13.5), (13.8, 18.5)], [(18.2, 13.5), (18.2, 18.5)]],
        "waiting": [[(13.8, 13.5), (13.8, 18.5)], [(18.2, 13.5), (18.2, 18.5)]],
        "error": [[(16, 11.8), (16, 16.6)], [(16, 20), (16, 20)]],
        "done": [[(12.6, 16.3), (15, 18.6), (19.4, 13.8)]],
    }.get(state, [])
    for first, *rest in strokes:
        cr.move_to(*first)
        for point in rest:
            cr.line_to(*point)
        cr.stroke()


def pixmap(size: int) -> tuple[int, int, bytes]:
    """The tray's format: width, height and ARGB32 in network byte order."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(surface)
    cr.scale(size / BOX, size / BOX)
    draw(cr, border=2.2)
    surface.flush()
    out = bytearray(surface.get_data())
    if sys.byteorder == "little":  # cairo stores native words
        out[0::4], out[1::4], out[2::4], out[3::4] = out[3::4], out[2::4], out[1::4], out[0::4]
    return size, size, bytes(out)
