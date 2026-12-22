"""The desktop app, for real: its windows, the Linux client and a brain with the
scripted Demo model. e2e.sh runs it on its own display, D-Bus session and home
folder, with the distribution's Python (GTK 4, libadwaita).

Each step waits for what it needs, never for a fixed time.
"""

import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "clients/linux/app"))

from freefall_app.application import Application  # noqa: E402
from freefall_app.ui import theme  # noqa: E402
from gi.repository import Gio, GLib, Gtk  # noqa: E402

LOOP = GLib.MainContext.default()
WATCHER = """<node><interface name="org.kde.StatusNotifierWatcher">
<method name="RegisterStatusNotifierItem"><arg type="s" direction="in"/></method></interface></node>"""


def until(what, test, limit=20.0):
    end = time.monotonic() + limit
    while not test():
        if time.monotonic() > end:
            sys.exit(f"app e2e: timed out waiting for {what}: {vars(app.controller.model)}")
        if not LOOP.iteration(False):
            time.sleep(0.002)


def passed(what):
    print(f"app e2e: {what} ok", flush=True)


def call(service, path, method, *args):
    """gdbus, from outside the app, as a tray host would."""
    command = ["gdbus", "call", "--session", "-d", service, "-o", path, "-m", method, "--", *args]
    child = subprocess.Popen(command, stdout=subprocess.PIPE, text=True)
    until(method, lambda: child.poll() is not None)
    assert child.returncode == 0, method
    return child.stdout.read()


def tray_host():
    """A desktop's tray on its own connection: it records who registers."""
    items = []
    flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
    bus = Gio.DBusConnection.new_for_address_sync(os.environ["DBUS_SESSION_BUS_ADDRESS"], flags, None, None)

    def register(_bus, _sender, _path, _iface, _method, args, reply):
        items.append(args.unpack()[0])
        reply.return_value(None)

    interface = Gio.DBusNodeInfo.new_for_xml(WATCHER).interfaces[0]
    bus.register_object("/StatusNotifierWatcher", interface, register, None, None)
    Gio.bus_own_name_on_connection(bus, "org.kde.StatusNotifierWatcher", Gio.BusNameOwnerFlags.NONE, None, None)
    return items, bus


class Portal:
    """The desktop portal's shortcuts, as far as the app uses them. It also
    keeps the real portals from starting on this bus."""

    XML = """<node><interface name="org.freedesktop.host.portal.Registry">
    <method name="Register"><arg type="s" direction="in"/><arg type="a{sv}" direction="in"/></method></interface>
    <interface name="org.freedesktop.portal.GlobalShortcuts">
    <method name="CreateSession"><arg type="a{sv}" direction="in"/><arg type="o" direction="out"/></method>
    <method name="BindShortcuts"><arg type="o" direction="in"/><arg type="a(sa{sv})" direction="in"/>
    <arg type="s" direction="in"/><arg type="a{sv}" direction="in"/><arg type="o" direction="out"/></method>
    </interface></node>"""
    PATH, SESSION = "/org/freedesktop/portal/desktop", "/org/freedesktop/portal/desktop/session/e2e"

    def __init__(self, bus):
        self.bus, self.calls = bus, {}  # by connection: GTK talks to the portal too
        for interface in Gio.DBusNodeInfo.new_for_xml(self.XML).interfaces:
            bus.register_object(self.PATH, interface, self.called, None, None)
        Gio.bus_own_name_on_connection(bus, "org.freedesktop.portal.Desktop", Gio.BusNameOwnerFlags.NONE, None, None)

    def called(self, _bus, sender, _path, _iface, method, args, reply):
        args = args.unpack()
        self.calls.setdefault(sender, []).append(f"Register {args[0]}" if method == "Register" else method)
        if method == "Register":
            reply.return_value(None)
            return
        request = f"{self.PATH}/request/{sender[1:].replace('.', '_')}/{args[-1]['handle_token']}"
        reply.return_value(GLib.Variant("(o)", (request,)))
        results = {"session_handle": GLib.Variant("s", self.SESSION)}
        if method == "BindShortcuts":
            bound = [(name, {"trigger_description": GLib.Variant("s", "Ctrl+Space")}) for name, _ in args[1]]
            results = {"shortcuts": GLib.Variant("a(sa{sv})", bound)}
        response = GLib.Variant("(ua{sv})", (0, results))
        self.bus.emit_signal(None, request, "org.freedesktop.portal.Request", "Response", response)

    def key(self, signal, name):
        pressed = GLib.Variant("(osta{sv})", (self.SESSION, name, 0, {}))
        self.bus.emit_signal(None, self.PATH, "org.freedesktop.portal.GlobalShortcuts", signal, pressed)


def style_sheet():
    """GTK warns about each rule it cannot read; which ones depends on its version."""
    wrong = []
    for is_dark in (False, True):
        sheet = Gtk.CssProvider()
        sheet.connect("parsing-error", lambda _sheet, _section, error: wrong.append(error.message))
        sheet.load_from_string(theme.style(is_dark))
    assert not wrong, wrong
    passed("style sheet")


def onboarding():
    app.open_panel()
    window = app.onboarding
    until("onboarding", window.get_mapped)
    assert model.status == "off", "nothing runs before the user picked a model"
    window.next.emit("clicked")
    until("the disclosure", lambda: model.status == "connected" and window.next.get_sensitive())
    assert model.consent_needed and not consent_file.exists()
    app.controller.ask("show me a dry run")
    assert not model.session, "no session, so no frame, before the user agreed"
    app.controller.stop()
    window.next.emit("clicked")
    until("consent", lambda: not model.consent_needed)
    assert consent_file.exists()
    window.next.emit("clicked")
    until("the panel", lambda: app.panel.get_mapped() and model.status == "connected")
    passed("onboarding")


def dry_run():
    app.panel.ask.emit("activate")  # onboarding left a first request in the field
    until("the task", lambda: model.tasks and not model.tasks[0].running)
    task = model.tasks[0]
    assert task.landed and task.mode == "dry-run", task
    assert [s.status for s in task.steps] == ["done"] * len(task.steps) and len(task.steps) >= 3, task.steps
    assert not any(s.text.startswith(("Clicked", "Typed")) for s in task.steps), "a dry run did nothing"
    until("the answer on screen", lambda: app.panel.answer.get_visible())
    passed("dry run")


def confirmation():
    """The rules on screen; the client's side is tested in clients/core/src/ui.rs."""
    app.panel.set_visible(False)
    model.apply({"event": "confirm", "id": "k1", "summary": "Send the mail", "seconds": 60}, time.time())
    app.redraw()
    bar = app.panel.confirm
    until("the question on screen", lambda: app.panel.get_mapped() and bar.get_mapped())
    assert not bar.allow.get_sensitive(), "it settles first"
    assert app.panel.get_default_widget() is None and not bar.allow.is_focus(), "Return approves nothing"
    until("Allow", bar.allow.get_sensitive)
    app.controller.stop()
    until("the question closed", lambda: not bar.get_visible())
    passed("confirmation")


def tray(items):
    until("the tray item", lambda: bool(items))
    item, menu = "org.kde.StatusNotifierItem", "com.canonical.dbusmenu"
    assert "Open Freefall" in call(items[0], "/MenuBar", f"{menu}.GetLayout", "0", "-1", "[]")
    shown = app.panel.get_visible()
    call(items[0], "/StatusNotifierItem", f"{item}.Activate", "0", "0")
    until("the panel toggled", lambda: app.panel.get_visible() != shown)
    passed("tray")


def windows():
    app.panel.open()
    app.open_settings()
    app.open_history()
    for window in (app.settings, app.history):
        until("the windows", window.get_mapped)
        window.close()
    app.controller.talk()
    assert "Voice is off" in model.answer and not model.listening
    passed("settings, history, voice off")


def switch(provider, speech):
    """Another model and speech model: a new brain, as from Settings."""
    app.controller.settings.provider, app.controller.settings.speech = provider, speech
    app.controller.restart()
    until("the new brain", lambda: model.status == "connected")


def push_to_talk(portal):
    """Hold the shortcut, speak, let go. The recorder is a stand-in on PATH and
    the brain's speech model is scripted, so nothing leaves this computer."""
    told = []
    with patch.dict(os.environ, FREEFALL_APP_ID="  io.example.Freefall\t"):
        app.bind_shortcuts(told.append)
        until("the shortcuts", lambda: bool(told))
    assert ["Register io.example.Freefall", "CreateSession", "BindShortcuts"] in portal.calls.values(), portal.calls
    assert told == ["talk: Ctrl+Space, open: Ctrl+Space"], told

    switch("OpenAI", "openai:gpt-4o-mini-transcribe")
    assert model.recipients == ["OpenAI"] and model.consent_needed, "a new receiver is asked about again"
    portal.key("Activated", "talk")
    until("the refusal", lambda: "Accept what is sent" in model.answer)
    app.controller.accept_consent()
    until("consent", lambda: not model.consent_needed)
    portal.key("Activated", "talk")
    until("the missing key", lambda: "OpenAI API key" in model.answer)
    assert not model.listening, "the microphone never opened"

    switch("Demo", "fake:search")
    before = len(model.tasks)
    portal.key("Activated", "talk")
    until("the microphone", lambda: model.listening and app.controller.mic_level > 0.2)
    app.controller.stop()
    assert not model.listening, "Stop closes the microphone"
    portal.key("Deactivated", "talk")
    portal.key("Activated", "talk")
    until("the microphone again", lambda: model.listening and app.controller.mic_level > 0.2)
    portal.key("Deactivated", "talk")
    until("the spoken task", lambda: len(model.tasks) > before and not model.current)
    assert len(model.tasks) == before + 1, "what was said before Stop is not a task"
    assert {t.state for t in model.tasks} == {"done"}, model.tasks
    passed("shortcuts and push to talk")


def ends_with_the_app():
    """The brain and the client never outlive the app."""
    mine = Path(f"/proc/{os.getpid()}/task/{os.getpid()}/children")
    assert mine.read_text().split(), "the brain and the client are running"
    app.controller.close()
    until("the brain and the client to quit", lambda: not mine.read_text().split())
    passed("nothing left running")


consent_file = Path.home() / ".freefall/client-consent.json"
assert "FREEFALL_APPRUN" in os.environ, "run clients/linux/scripts/e2e.sh"
items, host_bus = tray_host()
portal = Portal(host_bus)
app = Application()
app.register(None)
Gtk.Settings.get_default().set_property("gtk-enable-animations", False)
model = app.controller.model
style_sheet()
onboarding()
dry_run()
confirmation()
tray(items)
windows()
push_to_talk(portal)
ends_with_the_app()
