"""The panel: ask, pick a mode, watch the steps. 360 wide, as the Mac popover
(PopoverView.swift), and in the same order."""

from __future__ import annotations

import time
from collections.abc import Callable

from gi.repository import Gdk, Gtk

from ..model import Model, Task, ago, duration
from ..settings import MODES, provider
from . import place
from .widgets import DOTS, ConfirmBar, Section, box, button, dot, glyph, label, mark, task_row

DEMO_NOTE = "The Demo model always runs as a dry run (or Guide): it plans and clicks nothing."


class Panel(Gtk.ApplicationWindow):
    def __init__(self, app: Gtk.Application, controller, open_settings: Callable, open_history: Callable):
        super().__init__(application=app, title="Freefall", decorated=False, resizable=False, hide_on_close=True)
        self.add_css_class("popover")
        self._controller = controller
        self._open_settings, self._open_history = open_settings, open_history
        self._apps: list[tuple[str, int]] = []
        self._popover = False

        self._problem, self._consent, self.answer = Section(), Section(), Section()
        self._now, self._recent, self._app_row = Section(), Section(), Section()
        self.confirm = ConfirmBar(controller.answer, vertical=True)
        self.confirm.add_css_class("tile")
        self.confirm.add_css_class("hold")
        self._sending = label("", "callout", wrap=True, grow=True)
        self._sending_row = box(dot("canopy"), self._sending)

        top = box(
            self._header(), self._problem, self._sending_row, self._consent, self.confirm, vertical=True, spacing=10
        )
        top.append(self._ask_row())
        top.append(self._mode_rows())
        top.append(self._app_row)
        top.add_css_class("pad")
        activity = box(self.answer, self._now, self._recent, vertical=True, spacing=12, classes=("pad",))
        scroll = Gtk.ScrolledWindow(child=activity, propagate_natural_height=True, max_content_height=380)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        panel = box(top, Gtk.Separator(), scroll, Gtk.Separator(), self._footer(), vertical=True, spacing=0)
        panel.add_css_class("panel")
        panel.set_overflow(Gtk.Overflow.HIDDEN)
        panel.set_size_request(360, -1)
        self.set_child(panel)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._key)
        self.add_controller(keys)
        self.connect("notify::is-active", self._focus_changed)

    # ---- parts that stay

    def _header(self) -> Gtk.Widget:
        self._dot, self._status = dot(), label("", "small")
        gear = Gtk.Button(icon_name="emblem-system-symbolic", css_classes=["flat"], tooltip_text="Settings")
        gear.connect("clicked", lambda _b: self._open_settings())
        row = box(mark(18), label("Freefall", "headline", grow=True), self._dot, self._status, gear)
        return Gtk.WindowHandle(child=row)

    def _ask_row(self) -> Gtk.Widget:
        self._mic = Gtk.Button(icon_name="audio-input-microphone-symbolic", css_classes=["mic"], tooltip_text="Talk")
        self._mic.set_valign(Gtk.Align.CENTER)
        self._mic.connect("clicked", lambda _b: self._toggle_talk())
        self.ask = Gtk.Text(placeholder_text="Ask Freefall to do something", hexpand=True)
        self.ask.connect("activate", lambda _t: self._submit())
        return box(self._mic, self.ask, classes=("ask",))

    def _mode_rows(self) -> Gtk.Widget:
        self._modes: dict[str, Gtk.ToggleButton] = {}
        track = box(spacing=2, classes=("segments",))
        track.set_homogeneous(True)
        for mode, title, note in MODES:
            segment = Gtk.ToggleButton(label=title, tooltip_text=note, sensitive=mode != "drive")
            if self._modes:
                segment.set_group(self._modes["dry-run"])
            segment.set_active(mode == self._controller.settings.mode)
            segment.connect("toggled", lambda b, m=mode: b.get_active() and self._controller.set_mode(m))
            self._modes[mode] = segment
            track.append(segment)
        self._mode_note = label("", "callout", wrap=True)
        return box(track, self._mode_note, vertical=True, spacing=7)

    def _footer(self) -> Gtk.Widget:
        row = box(
            button("History", "quiet", self._open_history),
            button("Settings", "quiet", self._open_settings),
            Gtk.Box(hexpand=True),
            button("Quit", "quiet", self.get_application().quit),
            spacing=14,
        )
        row.add_css_class("pad")
        return row

    # ---- what it shows

    def update(self, model: Model) -> None:
        now, c = time.time(), self._controller
        connected = model.status == "connected"
        colour = DOTS[model.shown] if connected else {"connecting": "hold", "unreachable": "cutaway"}.get(model.status)
        self._dot.set_css_classes(["dot", colour] if colour else ["dot"])
        self._status.set_text(model.headline())
        self._problem.render(model.problem or None, lambda: self._build_problem(model.problem))
        bound = c.app[0] if c.settings.needs_app and c.app else ""
        self._sending_row.set_visible(connected and not model.consent_needed)
        self._sending.set_text(
            "Waiting for your desktop's screen-share dialog" if model.opening else model.sending(bound)
        )
        to = tuple(model.recipients)
        self._consent.render(to if connected and model.consent_needed else None, lambda: self._build_consent(to))
        self.confirm.update(model, now)
        (self._mic.add_css_class if model.listening else self._mic.remove_css_class)("on")
        self._mic.set_tooltip_text("Stop listening" if model.listening else "Talk")
        self._modes[c.settings.mode].set_active(True)
        demo = provider(c.settings.provider).vendor == "fake" and c.settings.mode != "guide"
        self._mode_note.set_text(DEMO_NOTE if demo else next(n for m, _, n in MODES if m == c.settings.mode))
        self._app_row.render((c.app, tuple(self._apps)) if c.settings.needs_app else None, self._build_apps)
        self.answer.render(
            (model.answer, model.answer_is_problem) if model.answer else None, lambda: self._build_answer(model)
        )
        task = model.current
        steps = tuple((s.text, s.status) for s in task.steps) if task else ()
        self._now.render((task.id, int(task.seconds(now)), steps) if task else None, lambda: self._build_now(task, now))
        recent = [t for t in model.tasks if not t.running][:4]
        key = tuple((t.id, ago(now - t.started)) for t in recent)
        self._recent.render((key,), lambda: self._build_recent(recent, now))

    def _build_problem(self, why: str) -> Gtk.Widget:
        text = label(why, "callout", wrap=True, grow=True)
        text.set_selectable(True)
        return box(dot("cutaway"), text, button("Retry", "quiet", self._controller.start))

    def _build_consent(self, to: tuple[str, ...]) -> Gtk.Widget:
        yes = button("I understand", "primary", self._controller.accept_consent)
        yes.set_halign(Gtk.Align.START)
        return box(label(disclosure(to), wrap=True), yes, vertical=True, classes=("tile", "hold"))

    def _build_apps(self) -> Gtk.Widget:
        names = ["Pick an app", *(name for name, _ in self._apps)]
        menu = Gtk.DropDown.new_from_strings(names)
        menu.set_hexpand(True)
        bound = self._controller.app
        menu.set_selected(self._apps.index(bound) + 1 if bound in self._apps else 0)
        menu.connect(
            "notify::selected", lambda m, _p: self._controller.set_app(([None, *self._apps])[m.get_selected()])
        )
        again = Gtk.Button(icon_name="view-refresh-symbolic", css_classes=["flat"], tooltip_text="Look for apps again")
        again.connect("clicked", lambda _b: self.refresh_apps())
        return box(label("App", "callout"), menu, again)

    def _build_answer(self, model: Model) -> Gtk.Widget:
        text = model.answer
        body = label(text, wrap=True)
        body.set_selectable(True)

        def dismiss():
            model.answer = ""
            self.update(model)

        copy = button("Copy", "secondary", lambda: self.get_clipboard().set(text))
        copy.set_halign(Gtk.Align.START)
        title = "What happened" if model.answer_is_problem else "Answer"
        head = box(label(title, "section", grow=True), button("Dismiss", "quiet", dismiss))
        return box(head, body, copy, vertical=True, classes=("tile",))

    def _build_now(self, task: Task, now: float) -> Gtk.Widget:
        elapsed = int(task.seconds(now))
        head = box(
            label(task.title, "headline", grow=True),
            label(f"{elapsed // 60}:{elapsed % 60:02d}", "mono"),
            button("Stop", "stop", self._controller.stop),
        )
        card = box(head, vertical=True, classes=("tile",))
        for step in task.steps[-8:]:
            took = label(duration(step.seconds()) if step.ended else "", "mono")
            card.append(box(glyph(step.status), label(step.text, grow=True), took))
        return box(label("Now", "section"), card, vertical=True)

    def _build_recent(self, tasks: list[Task], now: float) -> Gtk.Widget:
        head = box(label("Recent", "section", grow=True), button("See all", "quiet", self._open_history))
        out = box(head, vertical=True, spacing=6)
        if not tasks:
            out.append(label("Nothing yet. Ask for something above.", "callout"))
        for task in tasks:
            out.append(task_row(task, ago(now - task.started)))
        return out

    # ---- what the user does

    def toggle(self, at: tuple[int, int] = (0, 0)) -> None:
        if self.get_visible():
            self.set_visible(False)
        else:
            self.open(at)

    def open(self, at: tuple[int, int] = (0, 0)) -> None:
        if not self.get_visible():
            monitor = self.get_display().get_monitors()[0]
            self._popover = place.popover(self, monitor, at)
            if self._controller.settings.needs_app:
                self.refresh_apps()
        self.update(self._controller.model)
        self.present()
        self.ask.grab_focus()

    def refresh_apps(self) -> None:
        def found(apps):
            self._apps = apps
            self.update(self._controller.model)

        self._controller.list_apps(found)

    def _submit(self) -> None:
        text = self.ask.get_text()
        if text.strip():
            self.ask.set_text("")
            self._controller.ask(text)

    def _toggle_talk(self) -> None:
        (self._controller.end_talk if self._controller.model.listening else self._controller.talk)()

    def _key(self, _keys, key, _code, _state) -> bool:
        if key != Gdk.KEY_Escape:
            return False
        model = self._controller.model
        if model.confirm:
            self._controller.answer(model.confirm.id, False)
        else:
            self.set_visible(False)
        return True

    def _focus_changed(self, *_args) -> None:
        """Next to the tray it is a popover: it goes when you click elsewhere."""
        if self._popover and not self.is_active() and not self._controller.model.confirm:
            self.set_visible(False)


def disclosure(to: tuple[str, ...] | list[str]) -> str:
    """What is sent, and to whom: the words of the terminal client's line."""
    if not to:
        return (
            "While it works, Freefall looks at your screen. With this setup everything stays on this computer. "
            "Nothing is captured before you agree."
        )
    names = " and ".join([", ".join(to[:-1]), to[-1]] if len(to) > 1 else to)
    return (
        f"While it works, Freefall sends pictures of your screen, and what you type or say to it, to {names}. "
        "Nothing is captured or sent before you agree."
    )
