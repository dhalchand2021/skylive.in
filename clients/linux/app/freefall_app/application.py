"""The application: one instance, its tray icon and its windows.

`freefall app` shows the panel of the running instance. `--talk` starts or ends
talking and `--stop` stops the task, for desktops where the user binds keys to
commands.
"""

from __future__ import annotations

import time

from gi.repository import Gio, GLib

from .controller import Controller
from .launch import APP_ID
from .shortcuts import Shortcuts
from .tray import Tray
from .ui import Adw, drop, theme
from .ui.companion import Companion
from .ui.onboarding import Onboarding
from .ui.panel import Panel
from .ui.windows import history_window, settings_window

FLAGS = (
    ("background", "Start in the tray without opening the panel"),
    ("talk", "Start talking, or end it and send"),
    ("stop", "Stop what Freefall is doing"),
    ("quit", "Quit Freefall"),
)


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        for name, what in FLAGS:
            self.add_main_option(name, 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, what, None)
        self.panel: Panel | None = None
        self.onboarding: Onboarding | None = None
        self.settings = self.history = None
        self._has_tray: bool | None = None  # not known yet
        self._in_background = False
        self._drawing = False

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        self.hold()  # the tray and the shortcuts outlive the windows
        self.controller = Controller(self.redraw)
        self.panel = Panel(self, self.controller, self.open_settings, self.open_history)
        theme.install(self.panel.get_display())
        self._companion = Companion(self, self.controller)
        menu = [
            ("Open Freefall", self.open_panel),
            ("Stop", self.controller.stop),
            ("Settings", self.open_settings),
            ("Quit", self.quit),
        ]
        pixmaps = [drop.pixmap(size) for size in (22, 44)]
        self._tray = Tray(pixmaps, lambda x, y: self.open_panel((x, y), toggle=True), menu, self._tray_changed)
        self._shortcuts = Shortcuts(self._pressed, self._released, self._bound)
        self._told = None
        if self.controller.settings.onboarded:
            self.controller.start()
            if self.controller.settings.shortcuts:
                self._shortcuts.bind()
        GLib.timeout_add(250, self._tick)

    def do_command_line(self, line: Gio.ApplicationCommandLine) -> int:
        asked = line.get_options_dict().end().unpack()
        if asked.get("quit"):
            self.quit()
        elif asked.get("stop"):
            self.controller.stop()
        elif asked.get("talk"):
            (self.controller.end_talk if self.controller.model.listening else self.controller.talk)()
        elif asked.get("background") and self._has_tray is not False:
            self._in_background = True  # until a missing tray says otherwise
        else:
            self.open_panel()
        return 0

    def do_shutdown(self) -> None:
        self.controller.save_history()
        self.controller.close()
        Adw.Application.do_shutdown(self)

    # ---- windows

    def open_panel(self, at: tuple[int, int] = (0, 0), toggle: bool = False) -> None:
        if not self.controller.settings.onboarded:
            if self.onboarding is None:
                self.onboarding = Onboarding(self, self.controller, self._onboarded)
                self.onboarding.connect("close-request", self._onboarding_closed)
            self.onboarding.present()
        elif toggle:
            self.panel.toggle(at)
        else:
            self.panel.open(at)

    def _onboarding_closed(self, _window) -> bool:
        self.onboarding = None
        return False

    def _onboarded(self) -> None:
        self.panel.open()
        self.panel.ask.set_text("show me a dry run")

    def open_settings(self) -> None:
        if self.settings is None:
            self.settings = settings_window(self, self.controller, self.bind_shortcuts)
            self.settings.connect("close-request", self._closed, "settings")
        self.settings.present()

    def open_history(self) -> None:
        if self.history is None:
            self.history = history_window(self, self.controller)
            self.history.connect("close-request", self._closed, "history")
        self.history.present()

    def _closed(self, _window, name: str) -> bool:
        setattr(self, name, None)
        return False

    # ---- what changed

    def redraw(self) -> None:
        """Draw once per main loop turn, however many events arrived in it."""
        if not self._drawing and self.panel:
            self._drawing = True
            GLib.idle_add(self._draw)

    def _draw(self) -> bool:
        self._drawing = False
        model = self.controller.model
        if self.panel.get_visible():
            self.panel.update(model)
        if self.onboarding:
            self.onboarding.update(model)
        self._companion.update(model)
        self._tray.set_status(model.headline())
        # A question must be on screen even without the overlay.
        asks = model.confirm is not None and not self._companion.visible
        if asks and not self.panel.get_visible():
            self.panel.open()
        return GLib.SOURCE_REMOVE

    def _tick(self) -> bool:
        model = self.controller.model
        if model.tick(time.time()) or model.confirm or model.current:
            self.redraw()
        return GLib.SOURCE_CONTINUE

    def _tray_changed(self, there: bool) -> None:
        self._has_tray = there
        if self._in_background and not there:
            self._in_background = False
            self.open_panel()  # nothing else on screen would lead to Freefall

    # ---- shortcuts

    def bind_shortcuts(self, told) -> None:
        self._told = told
        self._shortcuts.bind()

    def _bound(self, keys: dict[str, str], problem: str) -> None:
        self.controller.settings.shortcuts = bool(keys)
        self.controller.save()
        if self._told:
            self._told(problem or ", ".join(f"{name}: {text}" for name, text in keys.items()))

    def _pressed(self, name: str) -> None:
        self.controller.talk() if name == "talk" else self.open_panel(toggle=True)

    def _released(self, name: str) -> None:
        if name == "talk":
            self.controller.end_talk()
