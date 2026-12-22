"""Freefall Linux Desktop App entry point. Port of FreefallApp/main.swift."""

from __future__ import annotations

import argparse
import os
import signal
import sys
from PyQt6.QtCore import QPoint, QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QBrush, QColor, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .history_window import HistoryWindow
from .onboarding_window import OnboardingWindow
from .overlay_window import OverlayWindow, build_drop_path
from .popover_window import PopoverWindow
from .settings_window import SettingsWindow
from .state import AppState
from .theme import BuddyState, Gradient, Palette, is_dark_mode
from .x11_native import GlobalHotkeyMonitor


class _HotkeyBridge(QObject):
    stopTriggered = pyqtSignal()
    talkDown = pyqtSignal()
    talkUp = pyqtSignal()


def make_tray_icon(active: bool = False) -> QIcon:
    px = QPixmap(32, 32)
    px.fill(Qt.GlobalColor.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.translate(2, 2)
    drop = build_drop_path(28.0)
    dark = is_dark_mode()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(Gradient.body(BuddyState.IDLE, 0, 0, 28, 28, dark)))
    p.drawPath(drop)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 230), 1.4))
    p.drawPath(drop)
    if active:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(Palette.landed.qcolor(dark))
        p.drawEllipse(20, 20, 8, 8)
    p.end()
    return QIcon(px)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="freefall-app", description="Freefall Linux Desktop App")
    ap.add_argument(
        "--shot", choices=["popover", "onboarding", "settings", "history"], help="Open one window for preview"
    )
    ap.add_argument("--demo-overlay", action="store_true", help="Run companion overlay demo flight")
    args = ap.parse_args(argv)

    signal.signal(signal.SIGINT, signal.SIG_DFL)

    app = QApplication(sys.argv)
    app.setApplicationName("Freefall")
    app.setQuitOnLastWindowClosed(False)

    state = AppState()

    if args.shot:
        if args.shot == "popover":
            w = PopoverWindow(state)
            w.show()
        elif args.shot == "onboarding":
            w = OnboardingWindow(state)
            w.show()
        elif args.shot == "settings":
            w = SettingsWindow(state)
            w.show()
        else:
            w = HistoryWindow(state)
            w.show()
        return app.exec()

    overlay = OverlayWindow(model=state.buddy, drawing=state.drawing)
    overlay.start()

    popover = PopoverWindow(state)
    onboarding = OnboardingWindow(state)
    settings = SettingsWindow(state)
    history = HistoryWindow(state)

    def toggle_popover() -> None:
        if popover.isVisible():
            popover.hide()
            return
        screen = app.primaryScreen()
        visible_header = any(
            display.availableGeometry().contains(popover.frameGeometry().topLeft() + QPoint(24, 20))
            for display in app.screens()
        )
        if screen and (not popover.property("placed") or not visible_header):
            popover.setProperty("placed", True)
            geo = screen.availableGeometry()
            popover.adjustSize()
            x = geo.right() - popover.width() - 12
            y = geo.top() + 36
            popover.move(x, y)
        popover.show()
        popover.raise_()
        popover.activateWindow()
        popover.focus_input()

    def show_onboarding() -> None:
        onboarding.show()
        onboarding.raise_()
        onboarding.activateWindow()

    def show_settings() -> None:
        settings.show()
        settings.raise_()
        settings.activateWindow()

    def show_history() -> None:
        history.show()
        history.raise_()
        history.activateWindow()

    state.openOnboardingRequested.connect(show_onboarding)
    state.openSettingsRequested.connect(show_settings)
    state.openHistoryRequested.connect(show_history)
    onboarding.finished.connect(lambda: (state.restart_brain(), toggle_popover()))

    def quit_app() -> None:
        try:
            monitor.stop()
        except Exception:
            pass
        try:
            overlay.stop()
            popover.hide()
            settings.hide()
            history.hide()
            onboarding.hide()
            tray.hide()
        except Exception:
            pass
        state.disconnect()
        state.stop_brain()
        app.quit()
        QTimer.singleShot(250, lambda: os._exit(0))

    # System tray icon
    tray = QSystemTrayIcon(make_tray_icon(False), app)
    tray.setToolTip("Freefall")
    menu = QMenu()
    act_open = QAction("Open Freefall", menu)
    act_open.triggered.connect(toggle_popover)
    act_set = QAction("Settings…", menu)
    act_set.triggered.connect(show_settings)
    act_hist = QAction("History…", menu)
    act_hist.triggered.connect(show_history)
    act_quit = QAction("Quit Freefall", menu)
    act_quit.triggered.connect(quit_app)
    menu.addAction(act_open)
    menu.addSeparator()
    menu.addAction(act_set)
    menu.addAction(act_hist)
    menu.addSeparator()
    menu.addAction(act_quit)
    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: toggle_popover() if reason == QSystemTrayIcon.ActivationReason.Trigger else None
    )
    tray.show()

    def _refresh_tray() -> None:
        tray.setIcon(make_tray_icon(state.status == "connected"))

    state.changed.connect(_refresh_tray)

    # Global hotkeys: Esc twice -> stop, Ctrl+Space -> talk
    bridge = _HotkeyBridge()
    bridge.stopTriggered.connect(state.stop)
    bridge.talkDown.connect(state.start_listening)
    bridge.talkUp.connect(state.stop_listening)

    monitor = GlobalHotkeyMonitor(
        on_stop=bridge.stopTriggered.emit,
        on_talk_down=bridge.talkDown.emit,
        on_talk_up=bridge.talkUp.emit,
    )
    monitor.start()

    app.aboutToQuit.connect(quit_app)

    if args.demo_overlay:
        state.buddy.set(BuddyState.WORKING, "Demo flight")
        state.buddy.fly((700.0, 420.0), then=lambda: state.buddy.say("Landed right on target!"))
    elif not state.onboarded:
        show_onboarding()
    else:
        state.connect()
        toggle_popover()

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
