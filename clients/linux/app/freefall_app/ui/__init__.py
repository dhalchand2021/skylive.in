"""The windows, and the one place that loads the toolkit: its versions are fixed
here, and an ImportError here means the distribution does not have it."""

import ctypes

import gi

try:
    # Optional (place.py). It must be loaded before GTK loads libwayland.
    ctypes.CDLL("libgtk4-layer-shell.so.0")
except OSError:
    pass

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_foreign("cairo")

from gi.repository import Adw  # noqa: E402

if not hasattr(Adw, "SwitchRow"):
    raise ImportError("libadwaita is older than 1.4")
