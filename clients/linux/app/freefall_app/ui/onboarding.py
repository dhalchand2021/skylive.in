"""First run: pick a model, agree to what is sent, pick a voice. The Mac app's
three steps; on Linux the desktop itself asks for the screen and microphone.

Nothing is captured or sent before the second step is accepted: the client
refuses on its own (clients/core/src/ui.rs), this window only asks.
"""

from __future__ import annotations

from collections.abc import Callable

from gi.repository import Gtk

from ..model import Model
from .forms import model_form, voice_form
from .panel import disclosure
from .widgets import Section, box, button, label, mark

STEPS = (
    ("Agent", "Pick your agent", "It plans every step. Use a model on this computer, or one you have a key for."),
    ("Sharing", "What is sent, and to whom", "Nothing leaves your computer until you agree."),
    ("Voice", "Talk to it", "Optional. Your voice goes nowhere unless you pick where here."),
)
DESKTOP_ASKS = (
    "On Wayland your desktop also asks which screen to share, the first time Freefall looks. "
    "Dry-run is on from the start: it shows what it would do and clicks nothing. "
    "Press Esc twice to stop it at any time (Super+Esc on Wayland, when your desktop offers shortcuts)."
)


class Onboarding(Gtk.Window):
    def __init__(self, app: Gtk.Application, controller, finished: Callable[[], None]):
        super().__init__(application=app, title="Welcome to Freefall", resizable=False, css_classes=["freefall"])
        self.set_default_size(640, 620)
        self._controller, self._finished = controller, finished
        self._step = 0
        self._tabs = box(spacing=2, classes=("steps",))
        for number, (name, _, _) in enumerate(STEPS, start=1):
            self._tabs.append(Gtk.Label(label=f"{number}  {name}"))
        self._tabs.set_halign(Gtk.Align.END)
        self._tabs.set_hexpand(True)
        self._share = Section()
        self._pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, vexpand=True)
        # The brain starts when the step is left, with the final choice.
        bodies = (model_form(controller, lambda: None), self._share, voice_form(controller, lambda: None))
        for i, ((_, title, subtitle), body) in enumerate(zip(STEPS, bodies)):
            page = box(label(title, "big"), label(subtitle, wrap=True), body, vertical=True, spacing=12)
            page.set_margin_start(40)
            page.set_margin_end(40)
            page.set_margin_top(22)
            self._pages.add_named(page, str(i))
        sky = box(mark(72), classes=("sky",))
        sky.set_size_request(-1, 130)
        sky.get_first_child().set_hexpand(True)
        sky.get_first_child().set_halign(Gtk.Align.CENTER)
        self._back = button("Back", "quiet", self._previous)
        self.next = button("Continue", "primary", self._advance)
        foot = box(self._back, Gtk.Box(hexpand=True), self.next)
        top = box(mark(20), label("Freefall", "brand"), self._tabs)
        for bar in (top, foot):
            bar.set_margin_start(28)
            bar.set_margin_end(28)
            bar.set_margin_top(14)
            bar.set_margin_bottom(14)
        self.set_child(box(top, sky, self._pages, Gtk.Separator(), foot, vertical=True, spacing=0))
        self._show()

    def _show(self) -> None:
        self._pages.set_visible_child_name(str(self._step))
        tab = self._tabs.get_first_child()
        for i in range(len(STEPS)):
            tab.set_css_classes(["current"] if i == self._step else [])
            tab = tab.get_next_sibling()
        self._back.set_visible(self._step > 0)
        self.update(self._controller.model)

    def _previous(self) -> None:
        self._step -= 1
        self._show()

    def _advance(self) -> None:
        if self._step == 0:
            self._controller.restart()  # who receives data depends on the model
        elif self._step == 1:
            self._controller.accept_consent()
        elif self._step == 2:
            self._controller.settings.onboarded = True
            self._controller.restart()  # with the speech model
            self._finished()
            self.close()
            return
        self._step += 1
        self._show()

    def update(self, model: Model) -> None:
        sharing = self._step == 1
        ready = model.status == "connected"
        self.next.set_label("I understand" if sharing else "Done" if self._step == 2 else "Continue")
        self.next.set_sensitive(ready or not sharing)
        self._share.render((model.status, model.problem, *model.recipients), lambda: self._build_share(model))

    def _build_share(self, model: Model) -> Gtk.Widget:
        if model.status == "connected":
            words = label(disclosure(model.recipients), "headline", wrap=True)
            return box(
                box(words, classes=("tile",)), label(DESKTOP_ASKS, "callout", wrap=True), vertical=True, spacing=12
            )
        if model.problem:
            retry = button("Retry", "secondary", self._controller.start)
            retry.set_halign(Gtk.Align.START)
            return box(label(model.problem, wrap=True), retry, vertical=True, classes=("tile",))
        return box(Gtk.Spinner(spinning=True), label("Starting Freefall's brain"))
