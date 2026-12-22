"""The Drop on the desktop: it rests at the bottom of the screen, flies to
where the next action lands, and says what Freefall is doing in a pill.

The overlay lets every click through except on the pill.
"""

from __future__ import annotations

import time

import cairo
from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk

from ..flight import Flight
from ..model import Model
from . import drop, place
from .theme import rgb
from .widgets import DOTS, ConfirmBar, box, button, dot, label

REST_ABOVE = 96  # from the bottom edge
LINGER = 1.2  # seconds at the target before it flies home
MOVING = ("listening", "thinking")


class Stage(Gtk.Widget):
    """Draws the Drop and its trail; nothing else on the screen is repainted."""

    def __init__(self):
        super().__init__(hexpand=True, vexpand=True, can_target=False)
        self.at = (0.0, 0.0)
        self.flight: Flight | None = None
        self.state, self.level = "idle", 0.0

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        now = time.monotonic()
        tilt, scale = 0.0, 1.0
        if self.flight:
            self.at, tilt, scale = self.flight.pose(now)
            for (x, y), size, alpha in self.flight.trail(now):
                rect = Graphene.Rect().init(x - size / 2, y - size / 2, size, size)
                circle = Gsk.RoundedRect()
                circle.init_from_rect(rect, size / 2)
                colour = Gdk.RGBA()
                colour.red, colour.green, colour.blue = rgb("canopy")
                colour.alpha = alpha
                snapshot.push_rounded_clip(circle)
                snapshot.append_color(colour, rect)
                snapshot.pop()
        snapshot.save()
        snapshot.translate(Graphene.Point().init(*self.at))
        snapshot.rotate(tilt)
        snapshot.scale(scale, scale)
        snapshot.translate(Graphene.Point().init(-drop.TIP[0], -drop.TIP[1]))
        cr = snapshot.append_cairo(Graphene.Rect().init(-16, -16, 64, 64))
        drop.draw(cr, self.state, now, self.level)
        snapshot.restore()


class Companion:
    def __init__(self, app: Gtk.Application, controller):
        self._controller = controller
        self._monitor: Gdk.Monitor | None = None
        self._home_at = 0.0
        self._point: tuple[float, float] | None = None
        self._ticking = False
        self._stage = Stage()
        self._dot = dot()
        self._word = label("")
        self._stop = button("Stop", "stop", controller.stop)
        self._status = box(self._dot, self._word, self._stop)
        self._confirm = ConfirmBar(controller.answer, vertical=False)  # wraps: never cut short
        self._pill = box(self._status, self._confirm, classes=("bubble",))
        self._spot = Gtk.Fixed()
        self._spot.put(self._pill, 0, 0)
        layers = Gtk.Overlay(child=self._stage)
        layers.add_overlay(self._spot)
        self._window = Gtk.Window(
            application=app, decorated=False, child=layers, css_classes=["clear"], title="Freefall"
        )
        self._window.set_can_focus(False)

    def update(self, model: Model) -> None:
        """Show it while something happens, or a question is open."""
        state = model.shown
        wanted = self._controller.settings.companion and (state != "idle" or model.confirm is not None)
        if not wanted or not place.can_overlay(self._window.get_display()):
            self._window.set_visible(False)
            self._stage.flight, self._point = None, None
            return
        self._stage.state, self._stage.level = state, self._controller.mic_level
        self._dot.set_css_classes(["dot", DOTS[state]])
        self._word.set_text(model.word())
        self._stop.set_visible(state not in ("done", "error"))
        self._confirm.update(model, time.time())
        self._status.set_visible(model.confirm is None)
        if not self._window.get_visible():
            self._place(self._monitor_at(model.point))
            self._stage.at = self._rest()
        if model.point and model.point != self._point:
            self._fly_to(model.point)
        self._stage.queue_draw()
        self._settle()
        if not self._ticking:
            self._ticking = True
            self._window.add_tick_callback(self._tick)

    @property
    def visible(self) -> bool:
        return self._window.get_visible()

    # ---- where

    def _monitor_at(self, point: tuple[float, float] | None) -> Gdk.Monitor:
        monitors = list(self._window.get_display().get_monitors())
        for m in monitors:
            g = m.get_geometry()
            if point and g.x <= point[0] < g.x + g.width and g.y <= point[1] < g.y + g.height:
                return m
        return self._monitor if self._monitor in monitors else monitors[0]

    def _place(self, monitor: Gdk.Monitor) -> None:
        self._monitor = monitor
        place.overlay(self._window, monitor)
        self._window.present()

    def _rest(self) -> tuple[float, float]:
        g = self._monitor.get_geometry()
        return g.width / 2 - 60, g.height - REST_ABOVE

    def _fly_to(self, point: tuple[float, float]) -> None:
        self._point = point
        monitor = self._monitor_at(point)
        if monitor is not self._monitor:
            self._window.set_visible(False)
            self._place(monitor)
            self._stage.at = self._rest()
        g = monitor.get_geometry()
        self._start((point[0] - g.x, point[1] - g.y))
        flying = self._stage.flight.duration if self._stage.flight else 0.0
        self._home_at = time.monotonic() + flying + LINGER

    def _start(self, target: tuple[float, float]) -> None:
        self._stage.flight = Flight.plan(self._stage.at, target, time.monotonic())
        if not Gtk.Settings.get_default().get_property("gtk-enable-animations"):
            self._stage.at, self._stage.flight = target, None

    # ---- motion

    def _tick(self, _window, _clock) -> bool:
        now = time.monotonic()
        flight = self._stage.flight
        if flight and flight.finished(now):
            self._stage.at, self._stage.flight = flight.end, None
            self._settle()
        if self._home_at and now >= self._home_at and not self._stage.flight:
            self._home_at = 0.0
            self._start(self._rest())
            self._settle()
        moving = self._stage.flight or self._home_at or self._stage.state in MOVING
        if moving:
            self._stage.queue_draw()
        self._ticking = bool(moving and self._window.get_visible())
        return GLib.SOURCE_CONTINUE if self._ticking else GLib.SOURCE_REMOVE

    def _settle(self) -> None:
        """Put the pill beside a resting Drop, and take clicks only there. A
        question stays up while it flies: it is never out of reach."""
        self._pill.set_visible(self._stage.flight is None or self._confirm.get_visible())
        # Fixed gives its children their smallest size; ask for the text's own.
        self._pill.set_size_request(-1, -1)
        size = self._pill.get_preferred_size()[1]
        self._pill.set_size_request(size.width, size.height)
        g = self._monitor.get_geometry()
        x, y = self._stage.flight.end if self._stage.flight else self._stage.at
        left = min(x + 20, g.width - size.width)
        self._spot.move(self._pill, max(0, left), max(0, min(y - 6, g.height - size.height)))
        GLib.idle_add(self._take_clicks)

    def _take_clicks(self) -> bool:
        surface = self._window.get_surface()
        if surface:
            region = cairo.Region()
            found, bounds = self._pill.compute_bounds(self._window)
            if found and self._pill.get_visible():
                area = (bounds.get_x(), bounds.get_y(), bounds.get_width(), bounds.get_height())
                region.union(cairo.RectangleInt(*(int(v) for v in area)))
            surface.set_input_region(region)
        return GLib.SOURCE_REMOVE
