"""Global shortcuts through the desktop portal: hold to talk, and open the
panel. The desktop shows its own dialog and the user picks the keys there, so
this runs only after they turned shortcuts on.

Without the portal, `freefall app --talk` and `freefall app` can be bound to keys in
the desktop's settings. The stop shortcut is the client's, not the app's: it
must work when the app hangs (clients/linux/src/monitor.rs).
"""

from __future__ import annotations

import os
from collections.abc import Callable

from gi.repository import Gio, GLib

from .launch import portal_app_id

PORTAL, PATH = "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop"
IFACE = "org.freedesktop.portal.GlobalShortcuts"
WANTED = {
    "talk": ("Hold to talk to Freefall", "CTRL+space"),
    "open": ("Open Freefall", "CTRL+SHIFT+space"),
}


class Shortcuts:
    def __init__(
        self,
        pressed: Callable[[str], None],
        released: Callable[[str], None],
        bound: Callable[[dict[str, str], str], None],
    ):
        """`bound` gets {shortcut: its keys in words} or {} and why not."""
        self._pressed, self._released, self._bound = pressed, released, bound
        # A connection of its own: telling the portal who we are must be the
        # first portal call on it, and GTK uses the shared one.
        flags = Gio.DBusConnectionFlags
        address = Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION)
        self._bus = Gio.DBusConnection.new_for_address_sync(
            address, flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION, None, None
        )
        self._session = ""
        self._count = 0
        for name, told in (("Activated", self._on_pressed), ("Deactivated", self._on_released)):
            self._bus.signal_subscribe(PORTAL, IFACE, name, PATH, None, Gio.DBusSignalFlags.NONE, told)

    def bind(self) -> None:
        who = GLib.Variant("(sa{sv})", (portal_app_id(os.environ), {}))
        registry = "org.freedesktop.host.portal.Registry"
        # Best effort, as in the client (portal_dbus.rs): older portals have none.
        self._bus.call(PORTAL, PATH, registry, "Register", who, None, Gio.DBusCallFlags.NONE, -1, None, None)
        token = f"freefall{os.getpid()}"
        options = {"session_handle_token": GLib.Variant("s", token)}
        self._request("CreateSession", "(a{sv})", (), options, self._created)

    def _created(self, results: dict) -> None:
        self._session = results["session_handle"]
        wanted = [
            (name, {"description": GLib.Variant("s", what), "preferred_trigger": GLib.Variant("s", keys)})
            for name, (what, keys) in WANTED.items()
        ]
        self._request("BindShortcuts", "(oa(sa{sv})sa{sv})", (self._session, wanted, ""), {}, self._done)

    def _done(self, results: dict) -> None:
        keys = {name: props.get("trigger_description", "") for name, props in results.get("shortcuts", [])}
        keys = {name: text for name, text in keys.items() if text}
        self._bound(keys, "" if keys else "The desktop bound no keys. Pick them in its shortcut settings.")

    def _request(self, method: str, signature: str, args: tuple, options: dict, then: Callable[[dict], None]) -> None:
        """One portal call: its answer comes as a Response signal on a path
        made from our token, subscribed before the call so it cannot be missed."""
        self._count += 1
        token = f"freefall{os.getpid()}_{self._count}"
        sender = self._bus.get_unique_name()[1:].replace(".", "_")
        path = f"{PATH}/request/{sender}/{token}"

        def answered(_bus, _sender, _path, _iface, _signal, params):
            self._bus.signal_unsubscribe(watch)
            code, results = params.unpack()
            if code:
                self._bound({}, "The shortcuts were not accepted. You can try again.")
            else:
                then(results)

        def called(bus, result):
            try:
                bus.call_finish(result)
            except GLib.Error:
                self._bus.signal_unsubscribe(watch)
                self._bound({}, "This desktop has no shortcut portal. Bind freefall app --talk in its settings.")

        watch = self._bus.signal_subscribe(
            PORTAL, "org.freedesktop.portal.Request", "Response", path, None, Gio.DBusSignalFlags.NONE, answered
        )
        options = options | {"handle_token": GLib.Variant("s", token)}
        body = GLib.Variant(signature, (*args, options))
        self._bus.call(PORTAL, PATH, IFACE, method, body, None, Gio.DBusCallFlags.NONE, -1, None, called)

    def _on_pressed(self, _bus, _sender, _path, _iface, _signal, params) -> None:
        session, name = params.unpack()[:2]
        if session == self._session:
            self._pressed(name)

    def _on_released(self, _bus, _sender, _path, _iface, _signal, params) -> None:
        session, name = params.unpack()[:2]
        if session == self._session:
            self._released(name)
