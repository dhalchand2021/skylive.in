"""Small pieces the windows share."""

from __future__ import annotations

import time
from collections.abc import Callable, Hashable

from gi.repository import Gtk, Pango

from ..model import Confirm, Model, Task, duration
from . import drop

DOTS = {
    "idle": "landed",
    "listening": "canopy",
    "thinking": "canopy",
    "working": "canopy",
    "done": "landed",
    "waiting": "hold",
    "paused": "hold",
    "error": "cutaway",
}
GLYPHS = {"done": "\u2713", "active": "\u2022", "failed": "\u2715"}


def label(text: str, *classes: str, wrap: bool = False, grow: bool = False) -> Gtk.Label:
    out = Gtk.Label(label=text, xalign=0, hexpand=grow, css_classes=list(classes))
    if wrap:
        out.set_wrap(True)
        out.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        out.set_max_width_chars(36)  # what it asks for; it fills what it gets
    else:
        out.set_ellipsize(Pango.EllipsizeMode.END)
    return out


def button(text: str, kind: str, clicked: Callable[[], object]) -> Gtk.Button:
    out = Gtk.Button(label=text, css_classes=[kind], valign=Gtk.Align.CENTER)
    out.connect("clicked", lambda _b: clicked())
    return out


def box(*children: Gtk.Widget, vertical: bool = False, spacing: int = 8, classes: tuple[str, ...] = ()) -> Gtk.Box:
    direction = Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL
    out = Gtk.Box(orientation=direction, spacing=spacing, css_classes=list(classes))
    for child in children:
        out.append(child)
    return out


def dot(colour: str = "") -> Gtk.Box:
    return Gtk.Box(css_classes=["dot", colour] if colour else ["dot"], valign=Gtk.Align.CENTER)


def glyph(status: str) -> Gtk.Label:
    return Gtk.Label(label=GLYPHS[status], css_classes=["glyph", status], valign=Gtk.Align.CENTER)


def mark(size: int) -> Gtk.DrawingArea:
    """The Drop as a brand mark."""
    out = Gtk.DrawingArea(content_width=size, content_height=size, valign=Gtk.Align.CENTER)

    def paint(_area, cr, width, _height):
        cr.scale(width / drop.BOX, width / drop.BOX)
        drop.draw(cr)

    out.set_draw_func(paint)
    return out


def task_row(task: Task, when: str) -> Gtk.Box:
    status = "active" if task.running else "done" if task.landed else "failed"
    title = label(task.title, grow=True)
    return box(glyph(status), title, label(duration(task.seconds(time.time())), "mono"), label(when, "small"))


class Section(Gtk.Box):
    """A part of a window made from the model. It is built again only when
    `key` changes, so a click or a text selection in it is not lost."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, visible=False)
        self._key: Hashable = None

    def render(self, key: Hashable, build: Callable[[], Gtk.Widget]) -> None:
        """A `key` of None hides it."""
        if key == self._key:
            return
        self._key = key
        while child := self.get_first_child():
            self.remove(child)
        self.set_visible(key is not None)
        if key is not None:
            self.append(build())


class ConfirmBar(Gtk.Box):
    """A question only the user can answer. "Allow" is never the default and
    never takes the focus by itself, so a stray Return approves nothing."""

    def __init__(self, answer: Callable[[str, bool], None], vertical: bool):
        direction = Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL
        super().__init__(orientation=direction, spacing=8, visible=False)
        self._answer = answer
        self._shown: Confirm | None = None
        self._summary = label("", "headline", wrap=True, grow=True)
        self._left = label("", "callout")
        self.allow = button("Allow", "primary", lambda: self._reply(True))
        cancel = button("Cancel", "secondary", lambda: self._reply(False))
        self.append(self._summary)
        self.append(box(self._left, cancel, self.allow))
        self._left.set_hexpand(vertical)

    def _reply(self, approved: bool) -> None:
        if self._shown:
            self._answer(self._shown.id, approved)

    def update(self, model: Model, now: float) -> None:
        self._shown = c = model.confirm
        self.set_visible(c is not None)
        if c:
            self._summary.set_text(f"Freefall wants to {c.summary[:1].lower()}{c.summary[1:]}")
            self._left.set_text(f"{c.remaining(now):.0f} s, then no")
            self.allow.set_sensitive(model.may_approve(c.id, now))
