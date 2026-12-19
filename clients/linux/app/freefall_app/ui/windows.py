"""Settings and History."""

from __future__ import annotations

import time

from gi.repository import Adw, Gtk

from .. import __version__
from ..model import Task, ago, duration
from . import place
from .forms import model_form, voice_form
from .widgets import glyph, label

ABOUT = "https://github.com/walidboulanouar/freefall"


def _page(title: str, icon: str, *groups: Adw.PreferencesGroup) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage(title=title, icon_name=icon)
    for group in groups:
        page.add(group)
    return page


def _switch(title: str, note: str, active: bool, changed) -> Adw.SwitchRow:
    row = Adw.SwitchRow(title=title, subtitle=note, active=active)
    row.connect("notify::active", lambda r, _p: changed(r.get_active()))
    return row


def settings_window(app: Gtk.Application, controller, bind_shortcuts) -> Gtk.Window:
    """`bind_shortcuts(done)` opens the desktop's dialog; `done` gets the keys in words or why not."""
    settings = controller.settings

    general = Adw.PreferencesGroup(title="General")
    can_overlay = place.can_overlay(app.get_active_window().get_display())

    def companion(on: bool) -> None:
        settings.companion = on
        controller.save()

    note = "The Drop shows where Freefall acts and what it is doing." if can_overlay else place.NO_OVERLAY
    drop = _switch("Show the Drop on the desktop", note, settings.companion and can_overlay, companion)
    drop.set_sensitive(can_overlay)
    general.add(drop)

    keys = Adw.PreferencesGroup(
        title="Shortcuts", description="Your desktop shows its own dialog and you pick the keys."
    )
    bind = Adw.ActionRow(title="Hold to talk, and open Freefall", subtitle="Not set")
    pick = Gtk.Button(label="Set up", valign=Gtk.Align.CENTER)

    def bound(text: str) -> None:
        bind.set_subtitle(text)

    pick.connect("clicked", lambda _b: bind_shortcuts(bound))
    bind.add_suffix(pick)
    keys.add(bind)
    stop = Adw.ActionRow(title="Stop everything", subtitle="Esc twice on X11, Super+Esc on Wayland")
    keys.add(stop)

    privacy = Adw.PreferencesGroup(
        title="Private mode", description="Share one app instead of the whole screen. Background mode always does."
    )

    def private(on: bool) -> None:
        settings.private = on
        controller.reopen()

    privacy.add(_switch("Share only one app", "Pick it in the panel.", settings.private, private))

    about = Adw.PreferencesGroup(title="About")
    about.add(Adw.ActionRow(title="Freefall for Linux", subtitle=f"{__version__}, preview"))
    link = Adw.ActionRow(title="Source code and help", subtitle=ABOUT, activatable=True)
    link.connect("activated", lambda _r: Gtk.UriLauncher.new(ABOUT).launch(None, None, None))
    about.add(link)

    window = Adw.PreferencesWindow(application=app, title="Settings", search_enabled=False)
    window.set_default_size(700, 560)
    window.add(_page("General", "emblem-system-symbolic", general, keys))
    window.add(_page("Models", "computer-symbolic", model_form(controller, controller.restart)))
    window.add(_page("Voice", "audio-input-microphone-symbolic", voice_form(controller, controller.restart)))
    window.add(_page("Privacy", "security-high-symbolic", privacy))
    window.add(_page("About", "help-about-symbolic", about))
    return window


def history_window(app: Gtk.Application, controller) -> Gtk.Window:
    tasks = [t for t in controller.model.tasks if not t.running]
    window = Adw.Window(application=app, title="History")
    window.set_default_size(780, 520)
    clear = Gtk.Button(label="Clear", sensitive=bool(tasks))
    bar = Adw.HeaderBar()
    bar.pack_end(clear)
    view = Adw.ToolbarView()
    view.add_top_bar(bar)
    window.set_content(view)

    def empty() -> Gtk.Widget:
        return Adw.StatusPage(
            title="Nothing yet", description="What you ask Freefall shows up here, on this computer only."
        )

    def cleared(_button) -> None:
        controller.clear_history()
        clear.set_sensitive(False)
        view.set_content(empty())

    clear.connect("clicked", cleared)
    if not tasks:
        view.set_content(empty())
        return window
    group = Adw.PreferencesGroup()
    for task in tasks:
        group.add(_task(task))
    page = Adw.PreferencesPage()
    page.add(group)
    view.set_content(page)
    return window


def _task(task: Task) -> Adw.ExpanderRow:
    now = time.time()
    end = "finished" if task.landed else "stopped"
    facts = f"{ago(now - task.started)} ago, {end} after {duration(task.seconds(now))}, {task.mode}"
    row = Adw.ExpanderRow(title=task.title, subtitle=facts, use_markup=False)
    row.add_prefix(glyph("done" if task.landed else "failed"))
    for step in task.steps:
        line = Adw.ActionRow(title=step.text, use_markup=False)
        line.add_prefix(glyph(step.status))
        line.add_suffix(label(duration(step.seconds()), "mono"))
        row.add_row(line)
    return row
