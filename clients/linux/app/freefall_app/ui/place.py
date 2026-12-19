"""Windows GTK 4 cannot place by itself: the companion's click-through overlay
and the panel next to the tray.

Wayland: the layer-shell protocol through gtk4-layer-shell, when the library
is installed and the compositor has the protocol (KDE, Sway, Hyprland, COSMIC;
not GNOME). X11: an override-redirect window through libX11, when a compositor
draws transparency. Otherwise there is no overlay and the panel shows the rest.
"""

from __future__ import annotations

import ctypes

import gi
from gi.repository import Gdk, Gtk

try:
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import Gtk4LayerShell as Layer
except (ValueError, ImportError):
    Layer = None

try:
    gi.require_version("GdkX11", "4.0")
    from gi.repository import GdkX11
except (ValueError, ImportError):
    GdkX11 = None

NO_OVERLAY = "Not on this desktop: it needs the layer-shell protocol and the gtk4-layer-shell library."
CW_OVERRIDE_REDIRECT = 1 << 9


def has_layers() -> bool:
    return Layer is not None and Layer.is_supported()


def on_x11(display: Gdk.Display) -> bool:
    return GdkX11 is not None and isinstance(display, GdkX11.X11Display)


def can_overlay(display: Gdk.Display) -> bool:
    return has_layers() or (on_x11(display) and display.is_composited())


def overlay(window: Gtk.Window, monitor: Gdk.Monitor) -> None:
    """Cover `monitor` above every window, without taking the keyboard. The
    caller keeps the input region to what can be clicked."""
    area = monitor.get_geometry()
    window.set_default_size(area.width, area.height)
    if has_layers():
        if not Layer.is_layer_window(window):
            Layer.init_for_window(window)
            Layer.set_namespace(window, "freefall")
            Layer.set_layer(window, Layer.Layer.OVERLAY)
            Layer.set_exclusive_zone(window, -1)
            Layer.set_keyboard_mode(window, Layer.KeyboardMode.NONE)
            for edge in (Layer.Edge.TOP, Layer.Edge.BOTTOM, Layer.Edge.LEFT, Layer.Edge.RIGHT):
                Layer.set_anchor(window, edge, True)
        Layer.set_monitor(window, monitor)
        return
    window.realize()
    scale = monitor.get_scale_factor()
    _unmanaged(window.get_surface().get_xid(), *(v * scale for v in (area.x, area.y, area.width, area.height)))


def popover(window: Gtk.Window, monitor: Gdk.Monitor, at: tuple[int, int]) -> bool:
    """Put the panel in the corner next to the tray icon at `at`. False where
    the desktop places windows itself."""
    if not has_layers():
        return False
    if not Layer.is_layer_window(window):
        Layer.init_for_window(window)
        Layer.set_namespace(window, "freefall-panel")
        Layer.set_layer(window, Layer.Layer.TOP)
        Layer.set_keyboard_mode(window, Layer.KeyboardMode.ON_DEMAND)
    area = monitor.get_geometry()
    bottom = at[1] > area.y + area.height / 2
    left = at != (0, 0) and at[0] < area.x + area.width / 2
    for edge, on in (
        (Layer.Edge.TOP, not bottom),
        (Layer.Edge.BOTTOM, bottom),
        (Layer.Edge.LEFT, left),
        (Layer.Edge.RIGHT, not left),
    ):
        Layer.set_anchor(window, edge, on)
        Layer.set_margin(window, edge, 8)
    Layer.set_monitor(window, monitor)
    return True


class _WindowAttributes(ctypes.Structure):
    """XSetWindowAttributes. Only override_redirect is set."""

    _fields_ = [
        ("background_pixmap", ctypes.c_ulong),
        ("background_pixel", ctypes.c_ulong),
        ("border_pixmap", ctypes.c_ulong),
        ("border_pixel", ctypes.c_ulong),
        ("bit_gravity", ctypes.c_int),
        ("win_gravity", ctypes.c_int),
        ("backing_store", ctypes.c_int),
        ("backing_planes", ctypes.c_ulong),
        ("backing_pixel", ctypes.c_ulong),
        ("save_under", ctypes.c_int),
        ("event_mask", ctypes.c_long),
        ("do_not_propagate_mask", ctypes.c_long),
        ("override_redirect", ctypes.c_int),
        ("colormap", ctypes.c_ulong),
        ("cursor", ctypes.c_ulong),
    ]


def _unmanaged(xid: int, x: int, y: int, width: int, height: int) -> None:
    """Take the window from the window manager, before it is mapped, so it
    stays where it is put, on top, and never gets the focus."""
    lib = ctypes.CDLL("libX11.so.6")
    lib.XOpenDisplay.restype = ctypes.c_void_p
    display = ctypes.c_void_p(lib.XOpenDisplay(None))
    if not display:
        return
    window = ctypes.c_ulong(xid)
    attributes = _WindowAttributes(override_redirect=1)
    lib.XChangeWindowAttributes(display, window, ctypes.c_ulong(CW_OVERRIDE_REDIRECT), ctypes.byref(attributes))
    lib.XMoveResizeWindow(display, window, x, y, ctypes.c_uint(width), ctypes.c_uint(height))
    lib.XRaiseWindow(display, window)
    lib.XCloseDisplay(display)
