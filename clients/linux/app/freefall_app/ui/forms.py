"""The model and voice choices, used by both onboarding and Settings."""

from __future__ import annotations

import os
from collections.abc import Callable

from gi.repository import Adw, Gtk

from ..keys import UNAVAILABLE
from ..settings import PROVIDERS, provider, speech_choices


class KeyRow:
    """One API key: saved in the keyring, and never shown again."""

    def __init__(self, controller, changed: Callable[[], None]):
        self.row = Adw.PasswordEntryRow(show_apply_button=True)  # a final type: held, not subclassed
        self._keys, self._changed = controller.keys, changed
        self._account: str | None = None
        self.row.connect("apply", self._save)

    def show_for(self, account: str | None) -> None:
        """The key saved under `account`; None hides the row."""
        self._account = account
        self.row.set_visible(account is not None)
        self.row.set_text("")
        self.row.set_sensitive(self._keys.available)
        self.row.set_title("API key" if self._keys.available else UNAVAILABLE)
        if account:
            self._keys.lookup([account], lambda found: self._account in found and self._saved())

    def _saved(self) -> None:
        self.row.set_title("API key (saved in your keyring)")

    def _save(self, _row) -> None:
        def done(problem: str) -> None:
            self.row.set_text("")
            if problem:
                self.row.set_title(problem)
            else:
                self._saved()
                self._changed()

        if self._account and self.row.get_text().strip():
            self._keys.save(self._account, self.row.get_text().strip(), done)


def model_form(controller, changed: Callable[[], None]) -> Adw.PreferencesGroup:
    """Provider, model and key. `changed` runs after any of them is saved."""
    settings = controller.settings
    group = Adw.PreferencesGroup()
    vendor = Adw.ComboRow(title="Provider", model=Gtk.StringList.new([p.name for p in PROVIDERS]))
    model = Adw.EntryRow(show_apply_button=True)
    key = KeyRow(controller, changed)
    for row in (vendor, model, key.row):
        group.add(row)

    def show() -> None:
        p = provider(settings.provider)
        group.set_description(p.hint if p.key is None else f"Get a key at {p.hint}")
        model.set_title(f"Model (empty: {p.model})")
        model.set_text(settings.model)
        model.set_visible(p.vendor != "fake")
        key.show_for(p.key)

    def picked(*_args) -> None:
        name = PROVIDERS[vendor.get_selected()].name
        if name != settings.provider:
            settings.provider, settings.model = name, ""
            show()
            changed()

    def renamed(_row) -> None:
        settings.model = model.get_text().strip()
        changed()

    vendor.set_selected(PROVIDERS.index(provider(settings.provider)))
    show()
    vendor.connect("notify::selected", picked)
    model.connect("apply", renamed)
    return group


def voice_form(controller, changed: Callable[[], None]) -> Adw.PreferencesGroup:
    settings = controller.settings
    group = Adw.PreferencesGroup()
    key = KeyRow(controller, changed)
    first = None
    for spec, title, note in speech_choices(os.environ):
        check = Gtk.CheckButton(valign=Gtk.Align.CENTER, active=settings.speech == spec)
        check.set_group(first)
        first = first or check
        row = Adw.ActionRow(title=title, subtitle=note, activatable_widget=check)
        row.add_prefix(check)
        group.add(row)

        def picked(button, spec=spec) -> None:
            if button.get_active() and settings.speech != spec:
                settings.speech = spec
                key.show_for(settings.speech_key)
                changed()

        check.connect("toggled", picked)
    group.add(key.row)
    key.show_for(settings.speech_key)
    return group
