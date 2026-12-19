"""Freefall's desktop app for Linux (GTK 4, libadwaita).

It draws; it never captures, judges or acts. `freefall-linux ui` (Rust) does
that behind the same consent, modes and stop rules as the terminal client, and
the brain runs as a child on loopback. No Python package is installed for it:
PyGObject, GTK and libadwaita come from the distribution.

No GTK import: model, settings, flight, launch. Their tests run on any OS.
"""

__version__ = "0.3.0"
