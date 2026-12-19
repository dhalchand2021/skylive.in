"""The tray icon: a StatusNotifierItem with a small menu, over D-Bus.

KDE, COSMIC, Cinnamon, XFCE and most bars show it; GNOME needs the
AppIndicator extension. Without a tray the panel opens as a window instead
(application.py), so nothing depends on it.
"""

from __future__ import annotations

from collections.abc import Callable

from gi.repository import Gio, GLib

WATCHER = "org.kde.StatusNotifierWatcher"
ITEM_PATH, MENU_PATH = "/StatusNotifierItem", "/MenuBar"

ITEM_XML = """<node><interface name="org.kde.StatusNotifierItem">
<method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<property name="Category" type="s" access="read"/><property name="Id" type="s" access="read"/>
<property name="Title" type="s" access="read"/><property name="Status" type="s" access="read"/>
<property name="IconName" type="s" access="read"/><property name="IconPixmap" type="a(iiay)" access="read"/>
<property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
<property name="ItemIsMenu" type="b" access="read"/><property name="Menu" type="o" access="read"/>
<signal name="NewToolTip"/>
</interface></node>"""

MENU_XML = """<node><interface name="com.canonical.dbusmenu">
<method name="GetLayout"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/>
<arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/></method>
<method name="GetGroupProperties"><arg type="ai" direction="in"/><arg type="as" direction="in"/>
<arg type="a(ia{sv})" direction="out"/></method>
<method name="Event"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="in"/>
<arg type="u" direction="in"/></method>
<method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
<property name="Version" type="u" access="read"/><property name="Status" type="s" access="read"/>
</interface></node>"""


def menu_layout(labels: list[str]) -> tuple:
    """The dbusmenu tree: item 0 holds one entry per label, numbered from 1."""
    children = [
        GLib.Variant("(ia{sv}av)", (i, {"label": GLib.Variant("s", label)}, []))
        for i, label in enumerate(labels, start=1)
    ]
    return (0, {"children-display": GLib.Variant("s", "submenu")}, children)


class Tray:
    def __init__(
        self,
        pixmaps: list[tuple[int, int, bytes]],
        activate: Callable[[int, int], None],
        menu: list[tuple[str, Callable[[], None]]],
        available: Callable[[bool], None],
    ):
        self._activate, self._menu, self._available = activate, menu, available
        self._pixmaps, self._status = pixmaps, "Ready"
        self._bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        for path, xml, call, get in (
            (ITEM_PATH, ITEM_XML, self._item_call, self._item_get),
            (MENU_PATH, MENU_XML, self._menu_call, self._menu_get),
        ):
            info = Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0]
            self._bus.register_object(path, info, call, get, None)
        Gio.bus_watch_name_on_connection(
            self._bus, WATCHER, Gio.BusNameWatcherFlags.NONE, self._register, lambda *_: available(False)
        )

    def _register(self, *_args) -> None:
        def done(bus, result):
            try:
                bus.call_finish(result)
                self._available(True)
            except GLib.Error:
                self._available(False)

        self._bus.call(
            WATCHER,
            "/StatusNotifierWatcher",
            WATCHER,
            "RegisterStatusNotifierItem",
            GLib.Variant("(s)", (self._bus.get_unique_name(),)),
            None,
            Gio.DBusCallFlags.NONE,
            -1,
            None,
            done,
        )

    def set_status(self, text: str) -> None:
        if text != self._status:
            self._status = text
            self._bus.emit_signal(None, ITEM_PATH, "org.kde.StatusNotifierItem", "NewToolTip", None)

    def _item_call(self, _bus, _sender, _path, _iface, method, args, call) -> None:
        call.return_value(None)
        if method in ("Activate", "SecondaryActivate"):
            self._activate(*args.unpack())

    def _item_get(self, _bus, _sender, _path, _iface, name) -> GLib.Variant:
        return {
            "Category": GLib.Variant("s", "ApplicationStatus"),
            "Id": GLib.Variant("s", "ai.freefall.app"),
            "Title": GLib.Variant("s", "Freefall"),
            "Status": GLib.Variant("s", "Active"),
            "IconName": GLib.Variant("s", ""),
            "IconPixmap": GLib.Variant("a(iiay)", self._pixmaps),
            "ToolTip": GLib.Variant("(sa(iiay)ss)", ("", [], "Freefall", self._status)),
            "ItemIsMenu": GLib.Variant("b", False),
            "Menu": GLib.Variant("o", MENU_PATH),
        }[name]

    def _menu_call(self, _bus, _sender, _path, _iface, method, args, call) -> None:
        labels = [label for label, _ in self._menu]
        if method == "GetLayout":
            call.return_value(GLib.Variant("(u(ia{sv}av))", (1, menu_layout(labels))))
        elif method == "GetGroupProperties":
            props = [(i, {"label": GLib.Variant("s", label)}) for i, label in enumerate(labels, start=1)]
            call.return_value(GLib.Variant("(a(ia{sv}))", (props,)))
        elif method == "AboutToShow":
            call.return_value(GLib.Variant("(b)", (False,)))
        else:
            call.return_value(None)
            item, kind = args.unpack()[:2]
            if kind == "clicked" and 1 <= item <= len(self._menu):
                self._menu[item - 1][1]()

    def _menu_get(self, _bus, _sender, _path, _iface, name) -> GLib.Variant:
        return GLib.Variant("u", 3) if name == "Version" else GLib.Variant("s", "normal")
