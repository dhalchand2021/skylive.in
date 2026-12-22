"""Windows task panel, tray and voice controls."""

import asyncio
import ctypes
import json
import os
import sys
import time

import win32api
import win32gui
import win32process
from PySide6.QtCore import QThread, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication, QShortcut, QTextCursor
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QMenu, QMessageBox, QSystemTrayIcon, QTextBrowser

from freefall.audio.stt import make_stt, missing_key, voice_stays_local
from freefall.config import load_config
from freefall.providers._http import aclose_all
from freefall.safety.egress import stt_is_local
from freefall.server import routines

from .companion import Companion, Mark, exclude_window, logical_point
from .confirmation import Confirmation
from .onboarding import Onboarding
from .popover import MODES, Popover
from .runtime import ROOT, Request, run_client
from .settings import MODELS, Settings, preferences, use_keys
from .timeline import Step


def running_apps():
    apps = set()

    def visit(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd) or not win32gui.GetWindowTextLength(hwnd):
            return
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        if pid == os.getpid():
            return
        try:
            process = win32api.OpenProcess(0x1000, False, pid)
            try:
                name = os.path.basename(win32process.GetModuleFileNameEx(process, 0))
                if name:
                    apps.add(name)
            finally:
                process.Close()
        except win32api.error:
            pass

    win32gui.EnumWindows(visit, None)
    return sorted(apps, key=str.lower)


class Worker(QThread):
    event = Signal(str, object)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.job = None
        self.cancelled = False
        self.result = "Finished"

    def notify(self, kind: str, data: object) -> None:
        self.event.emit(kind, data)

    async def work(self):
        self.job = asyncio.current_task()
        if self.cancelled:
            raise asyncio.CancelledError
        await self.fn(self.notify)

    def run(self):
        try:
            asyncio.run(self.work())
        except asyncio.CancelledError:
            self.result = "Stopped"
        except Exception as exc:
            self.result = "Failed"
            self.notify("error", {"message": str(exc) or type(exc).__name__})

    def stop(self):
        if self.cancelled:
            return
        self.cancelled = True
        if self.job and not self.job.done():
            self.job.get_loop().call_soon_threadsafe(self.job.cancel)


class Panel(Popover):
    def __init__(self):
        super().__init__()
        self.prefs = preferences()
        self.worker = self.recording = self.prompt = self.speaker = self.audio = None
        self.quitting = self.hot_down = self.live = self.failed = False
        self.target = ""
        self.marks = {}
        self.history = []
        self.candidate = None
        self.companion = Companion()
        self.companion.clicked.connect(self.toggle)
        self.companion.stop_requested.connect(self.stop)
        self.menu = QMenu(self)
        self.menu.aboutToShow.connect(self.controls)
        self.companion.menu_requested.connect(self.menu.popup)
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip("Freefall")
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.tray_click)
        self.tray.show()
        self.build()
        self.refresh()
        exclude_window(self)
        self.companion.show()
        self.poll = QTimer(self)
        self.poll.timeout.connect(self.shortcuts)
        self.poll.start(60)
        self.limit = QTimer(self)
        self.limit.setSingleShot(True)
        self.limit.timeout.connect(self.dictate)
        self.escape_down = False
        self.escape_time = 0

    def build(self) -> None:
        self.options.clicked.connect(
            lambda: self.menu.popup(self.options.mapToGlobal(self.options.rect().bottomLeft()))
        )
        self.talk.clicked.connect(self.dictate)
        self.keycap.clicked.connect(self.dictate)
        self.editor.returnPressed.connect(self.primary)
        self.run_button.clicked.connect(self.primary)
        QShortcut("Escape", self, activated=self.hide)
        for key, button in self.modes.items():
            button.clicked.connect(lambda checked=False, mode=key: self.choose(mode))
        self.log = QTextBrowser(self)
        self.log.setWindowFlags(Qt.Window)
        self.log.setWindowTitle("Freefall activity")
        self.log.resize(530, 390)
        self.log.setOpenLinks(False)
        self.log.document().setMaximumBlockCount(400)
        exclude_window(self.log)
        self.timeline.clicked.connect(self.show_activity)
        QApplication.styleHints().colorSchemeChanged.connect(self.appearance)

    def show_activity(self) -> None:
        self.log.showNormal()
        self.log.raise_()
        self.log.activateWindow()

    def controls(self) -> None:
        menu = self.menu
        menu.clear()
        menu.addAction("Show Freefall", self.reveal)
        if self.worker or self.recording:
            menu.addAction("Stop", self.stop)
        else:
            menu.addAction("Settings…", self.settings)
            menu.addAction("Pick a model…", lambda: self.onboard())
            menu.addAction("Setup tour…", lambda: self.onboard(1))
            menu.addSeparator()
            if not self.demo:
                share = menu.addMenu("Share")
                self.app_choices(share)
                menu.addAction(
                    "Exit Guide" if self.mode == "guide" else "Guide",
                    lambda: self.choose("dry-run" if self.mode == "guide" else "guide"),
                )
                menu.addAction("Live voice", lambda: self.submit(True))
            menu.addAction("Routines…", self.routine_menu)
            if self.history:
                recent = menu.addMenu("Recent tasks")
                for task in self.history:
                    recent.addAction(task[:48].replace("&", "&&"), lambda checked=False, task=task: self.reuse(task))
            menu.addAction("Clear history", self.clear)
        menu.addAction("Activity…", self.show_activity)
        menu.addSeparator()
        themes = menu.addMenu("Appearance")
        for choice in ("System", "Light", "Dark"):
            action = themes.addAction(choice, lambda checked=False, choice=choice: self.select_theme(choice))
            action.setCheckable(True)
            action.setChecked(self.prefs.value("appearance", "System") == choice)
        menu.addAction("Hide companion" if self.companion.isVisible() else "Show companion", self.toggle_companion)
        menu.addAction("Hide Freefall", self.hide)
        menu.addAction("Quit Freefall", self.quit)

    def app_choices(self, menu: QMenu) -> None:
        for target in dict.fromkeys(["", self.target, *running_apps()]):
            action = menu.addAction(
                target.replace("&", "&&") or "Entire first display",
                lambda checked=False, target=target: self.select_target(target),
            )
            action.setCheckable(True)
            action.setChecked(target == self.target)
        menu.addAction("Other app…", self.custom_target)

    def custom_target(self) -> None:
        name, ok = QInputDialog.getText(self, "Share one app", "Executable name (for example notepad.exe)")
        if ok and name.strip():
            self.select_target(name.strip())

    def select_target(self, target: str) -> None:
        self.target = target
        if not target and self.mode == "background":
            self.choose("dry-run")
        self.idle()

    def scope(self) -> str:
        return self.target

    def select_theme(self, choice: str) -> None:
        self.prefs.setValue("appearance", choice)
        self.appearance()

    def appearance(self) -> None:
        selection = self.prefs.value("appearance", "System")
        self.set_theme(
            selection == "Dark"
            or (selection == "System" and QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark)
        )
        self.companion.theme = self.theme
        self.companion.update()
        self.update_actions(self.active, self.recording is not None, self.demo)
        self.log.setStyleSheet(
            f"background:{self.theme.card};color:{self.theme.ink};padding:12px;border:none;font:13px 'Segoe UI'"
        )

    def refresh(self) -> None:
        self.provider = self.prefs.value("provider", MODELS[0])
        self.demo = self.provider.partition(":")[0] == "fake"
        if self.demo:
            self.mode = "dry-run"
            self.target = ""
        self.appearance()
        self.idle()

    def idle(self) -> None:
        self.set_status("Ready")
        self.section.setText("Now")
        self.timeline.reset(
            "Offline demo" if self.demo else self.provider,
            (
                Step("Simulated display" if self.demo else self.scope() or "Entire first display"),
                Step("Preview a scripted task" if self.demo else "Type a task or use the microphone", "active"),
                Step("Click Run demo" if self.demo else "Press Enter to start", "pending"),
                Step("Press Esc twice to stop", "pending"),
                Step("Click here for full activity", "pending"),
            ),
        )

    def choose(self, mode: str) -> None:
        if self.demo and mode != "dry-run":
            self.update_modes()
            self.onboard()
            if self.demo:
                return
        self.mode = mode
        self.update_modes()
        self.idle()
        if mode == "background" and not self.target:
            choices = QMenu(self)
            self.app_choices(choices)
            choices.exec(self.modes[mode].mapToGlobal(self.modes[mode].rect().bottomLeft()))
            choices.deleteLater()
            if not self.target:
                self.choose("dry-run")

    def onboard(self, step: int = 4) -> None:
        if self.worker or self.recording:
            return
        self.reveal()
        dialog = Onboarding(self, step=step)
        if dialog.exec():
            self.refresh()
            if dialog.run_demo and self.demo:
                self.editor.clear()
                self.submit()
        dialog.deleteLater()

    def set_status(self, value: str) -> None:
        self.status.setText(self.status.fontMetrics().elidedText(value, Qt.ElideRight, 178))
        self.companion.set_status(value)
        self.update()

    def settings(self):
        if self.worker or self.recording:
            return
        self.reveal()
        try:
            dialog = Settings(self, self.scope())
            if dialog.exec():
                self.refresh()
            dialog.deleteLater()
        except Exception as exc:
            self.report(str(exc), True)

    def report(self, message: str, error: bool = False, *, step: bool = True) -> None:
        from PySide6.QtGui import QColor, QTextCharFormat

        cursor = self.log.textCursor()
        cursor.movePosition(QTextCursor.End)
        if not self.log.document().isEmpty():
            cursor.insertBlock()
        fmt = QTextCharFormat()
        fmt.setForeground(QColor("#888e98"))
        cursor.insertText(time.strftime("%H:%M:%S   "), fmt)
        fmt = QTextCharFormat()
        if error:
            fmt.setForeground(QColor(self.theme.error))
        cursor.insertText(message, fmt)
        self.log.setTextCursor(cursor)
        self.log.ensureCursorVisible()

        if step:
            if not self.active:
                self.timeline.reset("Attention" if error else "Activity")
            self.timeline.add(message, "error" if error else "done")
            self.timeline.setToolTip(message + "\nClick for full activity")

    def reuse(self, text: str) -> None:
        self.reveal()
        self.editor.setText(text)
        self.editor.setFocus()

    def routine_menu(self):
        try:
            rows = json.loads(self.prefs.value("routines", "[]"))
            routines.catalog({"routines": rows})
            menu = QMenu(self)
            save = menu.addAction("Save last routine…")
            save.setEnabled(bool(self.candidate))
            choices = {}
            for row in rows:
                sub = menu.addMenu(row["name"])
                choices[sub.addAction("Load task")] = (row, False)
                choices[sub.addAction("Remove")] = (row, True)
            if not rows and not self.candidate:
                self.report("Run a task in a private app first. Reusable steps can then be saved here.")
                return
            selected = menu.exec(self.options.mapToGlobal(self.options.rect().bottomLeft()))
            if selected == save:
                name, ok = QInputDialog.getText(self, "Save routine", "Routine name")
                if not ok:
                    return
                rows.append(dict(name=name.strip(), plan=self.candidate))
            elif selected in choices:
                row, remove = choices[selected]
                if not remove:
                    if self.demo:
                        self.report("Select a real planner to use saved routines.", True)
                        return
                    self.select_target(row["plan"]["target"])
                    self.editor.setText("run " + row["name"])
                    return
                if not self.ask("Remove this routine?"):
                    return
                rows.remove(row)
            else:
                return
            routines.catalog({"routines": rows})
            self.prefs.setValue("routines", json.dumps(rows))
        except ValueError as exc:
            self.report(str(exc), True)

    def clear(self):
        self.candidate = None
        self.log.clear()
        self.history.clear()
        self.timeline.setToolTip("Open full activity")
        self.idle()

    def primary(self):
        if self.worker or self.recording:
            self.stop()
        else:
            self.submit()

    def submit(self, live=False):
        if self.worker or self.recording:
            return
        text = "Live voice" if live else self.editor.text().strip() or ("hi" if self.demo else "")
        try:
            request = Request(
                text,
                self.provider,
                self.mode,
                self.scope(),
                self.prefs.value("decider", "local"),
                self.prefs.value("stt", "whisper-local"),
                self.prefs.value("language", ""),
                self.prefs.value("live", "gemini-live:gemini-live-1") if live else "",
                self.prefs.value("speak", False, type=bool),
                self.prefs.value("memory", "") if not self.demo else "",
                self.prefs.value("routines", "[]") if self.scope() else "[]",
            )
            if live and not request.live:
                raise ValueError("Select a Live model in Settings.")
            cfg = request.config()
            if not request.demo:
                cfg = use_keys(cfg)
            if live:
                if voice_stays_local(cfg):
                    raise ValueError(
                        "Live requires streaming audio. Select a hosted transcription option in Voice settings first."
                    )
                if not self.ask(
                    f"Stream microphone audio and screen frames to {request.live}? "
                    f"Delegated tasks use {request.provider} and {request.decider}. Stop ends the session."
                ):
                    return
        except Exception as exc:
            self.report(str(exc), True)
            return
        self.live = live
        self.candidate = None
        if not live:
            self.history.insert(0, text)
            if len(self.history) > 25:
                self.history.pop()
        self.timeline.begin("Offline demo" if self.demo else text)
        self.timeline.setToolTip("Open full activity")
        self.timeline.add(f'Heard "{text}"' if not self.demo else "Simulated display")
        self.report(f"{MODES[self.mode][0]}   ·   {text}", step=False)
        if not live:
            self.editor.clear()
        binary = ROOT / "clients" / "target" / "debug" / "freefall-windows.exe"
        if not binary.is_file():
            binary = ROOT / "clients" / "target" / "release" / "freefall-windows.exe"
        if self.mode == "drive":
            self.showMinimized()
        self.start_worker(lambda notify: run_client(binary, request, cfg, notify))

    def ask(self, text):
        box = QMessageBox(QMessageBox.Question, "Freefall", "", QMessageBox.Yes | QMessageBox.No, self)
        box.setTextFormat(Qt.PlainText)
        box.setText(text)
        box.setDefaultButton(QMessageBox.No)
        return box.exec() == QMessageBox.Yes

    def start_worker(self, fn):
        self.failed = False
        self.busy(True)
        self.worker = Worker(fn)
        self.worker.event.connect(self.handle)
        self.worker.finished.connect(self.finished)
        self.worker.start()

    def busy(self, active: bool) -> None:
        self.update_actions(active, self.recording is not None, self.demo)
        self.companion.active = active
        self.companion.set_passive(active and self.mode == "drive" and self.recording is None)
        self.set_status("Thinking" if active else "Ready")

    def handle(self, kind, value):
        if kind == "target":
            point = QGuiApplication.primaryScreen().availableGeometry().center() if self.demo else logical_point(*value)
            if point is not None:
                self.companion.point(point)
                self.mark("point", point, point)
        elif kind == "clear":
            for mark in self.marks.values():
                mark.clear()
        elif kind == "shape" and not self.demo:
            shape, a, b = value
            self.mark(shape, logical_point(*a), logical_point(*b))
        elif kind == "activity":
            self.set_status("Working")
            self.timeline.add(value["line"][:1].upper() + value["line"][1:], "active", value["cmd_id"])
        elif kind == "result":
            self.timeline.result(value["cmd_id"], value["ok"])
            if value["error"]:
                self.report(value["error"], True)
        elif kind == "action":
            if not value.startswith("say "):
                self.report(value, step=False)
        elif kind == "say":
            self.report(value["text"])
            if self.prefs.value("speak", False, type=bool) and not self.live:
                try:
                    if self.speaker is None:
                        from win32com.client import Dispatch

                        self.speaker = Dispatch("SAPI.SpVoice")
                    self.speaker.Speak(value["text"], 17)
                except Exception as exc:
                    self.report(str(exc), True)
        elif kind == "computer.label.updated":
            self.set_status(value["label"][:24])
        elif kind == "confirm":
            self.confirm(*value)
        elif kind == "dismiss" and self.prompt and self.prompt[1] is value:
            self.prompt[0].reject()
        elif kind == "error":
            self.failed = True
            self.report(value["message"], True)
        elif kind == "task.updated" and value.get("routine"):
            self.candidate = value["routine"]
            self.report("Reusable steps available in Routines.")
        elif kind == "task.updated" and value["state"] == "stopped":
            for note in value.get("notes", [])[-2:]:
                self.report(str(note), True)
        elif kind == "dictation":
            self.reveal()
            self.editor.setText(value)
            self.timeline.add(value)
        elif kind == "live.transcript" and value.get("final"):
            self.report(value["role"].title() + "   " + value["text"])
        elif kind == "live.state":
            if value.get("error"):
                self.handle("error", {"message": value["error"]})
            elif value["on"]:
                self.set_status("Live")
        elif kind == "audio":
            self.play(value)
        elif kind == "live.activity" and value.get("interrupted"):
            self.silence()

    def mark(self, kind, a, b):
        if a is None or b is None or not self.companion.isVisible():
            return
        screen = QGuiApplication.screenAt(a)
        if screen:
            if screen not in self.marks:
                self.marks[screen] = Mark(screen)
            self.marks[screen].add(kind, a, b)

    def confirm(self, text: str, future: asyncio.Future, seconds: float = 60) -> None:
        if future.done() or not self.worker or self.worker.cancelled:
            return
        if self.prompt:
            self.prompt[0].reject()
        self.set_status("Waiting for you")
        self.timeline.add(text, "active", "confirmation")
        anchor = self.companion.anchor() if self.companion.isVisible() else self.mapToGlobal(self.rect().center())
        box = Confirmation(text, anchor, dark=self.dark, seconds=seconds)
        self.prompt = (box, future)
        step = self.timeline.steps[-1]

        def count(remaining: int) -> None:
            step.duration = f"in {remaining} s"
            self.timeline.update()

        box.countdown.connect(count)
        count(int(seconds))

        def reply(result):
            self.prompt = None
            self.timeline.result("confirmation", result == QDialog.Accepted)
            if self.worker and not self.worker.cancelled:
                self.set_status("Working")
            if not future.done():
                future.get_loop().call_soon_threadsafe(
                    lambda: None if future.done() else future.set_result(result == QDialog.Accepted)
                )

        box.finished.connect(reply)
        box.finished.connect(box.deleteLater)
        box.show()

    def finished(self):
        result = "Failed" if self.failed else self.worker.result
        self.worker.deleteLater()
        self.worker = None
        self.busy(False)
        self.timeline.finish(result)
        self.set_status(result)
        self.live = False
        QTimer.singleShot(1500, self.companion_return)
        if self.audio:
            self.silence()
        if self.prompt:
            self.prompt[0].reject()
        if self.quitting:
            QApplication.quit()
        elif self.isMinimized() or not self.isVisible():
            self.reveal()

    def companion_return(self):
        if not self.worker:
            self.companion.fly(self.companion.home)

    def shortcuts(self):
        if self.recording:
            self.companion.level = getattr(self, "level", 0)
        pressed = ctypes.windll.user32.GetAsyncKeyState
        esc = bool(pressed(0x1B) & 0x8000)
        if esc and not self.escape_down:
            self.silence()
            now = time.monotonic()
            if now - self.escape_time < 1:
                self.stop()
            self.escape_time = now
        self.escape_down = esc
        hot = self.prefs.value("hotkey", False, type=bool) and all(pressed(k) & 0x8000 for k in (17, 18, 32))
        if (
            hot
            and not self.hot_down
            and not self.worker
            and not self.recording
            and not QApplication.activeModalWidget()
        ):
            self.dictate()
        elif not hot and self.hot_down and self.recording:
            self.dictate()
        self.hot_down = hot

    def dictate(self):
        if self.worker:
            return
        try:
            import sounddevice as sd

            if self.recording is None:
                cfg = use_keys(
                    load_config(
                        overrides=dict(
                            stt=self.prefs.value("stt", "whisper-local"), stt_language=self.prefs.value("language", "")
                        )
                    )
                )
                if not stt_is_local(cfg.stt, cfg) and not self.ask(
                    f"Send this recording to {cfg.stt} for transcription?"
                ):
                    return
                transcriber = make_stt(cfg.stt, cfg)
                if missing_key(transcriber):
                    raise ValueError(f"Store a key for {cfg.stt} in Settings before recording.")
                self.silence()
                chunks = []

                def collect(data, frames, timing, status):
                    chunks.append(bytes(data))
                    self.level = min(1, max(map(abs, memoryview(chunks[-1]).cast("h")), default=0) / 8000)

                stream = sd.RawInputStream(samplerate=24000, channels=1, dtype="int16", callback=collect)
                stream.start()
                self.recording = (stream, chunks, transcriber)
                self.busy(True)
                self.timeline.begin("Dictation")
                self.set_status("Listening")
                self.limit.start(120000)
                return
            self.limit.stop()
            stream, chunks, transcriber = self.recording
            self.recording = None
            stream.close()

            async def transcribe(notify):
                try:
                    text = await transcriber.transcribe(b"".join(chunks), 24000)
                    if not text.strip():
                        raise ValueError("No speech detected.")
                    notify("dictation", text)
                finally:
                    await aclose_all()

            self.start_worker(transcribe)
            self.set_status("Transcribing")
        except Exception as exc:
            self.stop()
            self.report(str(exc), True)
            self.reveal()

    def play(self, chunk):
        import sounddevice as sd

        if not self.audio:
            pending = bytearray()

            def write(data, frames, timing, status):
                count = min(len(data), len(pending))
                data[:] = bytes(pending[:count]) + bytes(len(data) - count)
                del pending[:count]

            try:
                stream = sd.RawOutputStream(samplerate=24000, channels=1, dtype="int16", callback=write)
                stream.start()
                self.audio = stream, pending
            except Exception as exc:
                self.report(str(exc), True)
                self.stop()
                return
        self.audio[1].extend(chunk)

    def silence(self):
        if self.speaker:
            self.speaker.Speak("", 3)
        if self.audio:
            self.audio[0].close()
            self.audio = None

    def stop(self):
        self.silence()
        if self.recording:
            self.limit.stop()
            self.recording[0].close()
            self.recording = None
            self.busy(False)
            self.timeline.finish("Stopped")
            self.set_status("Stopped")
        if self.worker:
            self.worker.stop()
            self.set_status("Stopping")
        if self.prompt:
            self.prompt[0].reject()

    def toggle_companion(self):
        visible = self.companion.isVisible()
        self.companion.setVisible(not visible)
        if visible:
            for mark in self.marks.values():
                mark.clear()

    def tray_click(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.toggle()

    def toggle(self):
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.reveal()

    def reveal(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        event.ignore()
        if self.tray.isSystemTrayAvailable() or self.companion.isVisible():
            self.hide()
        else:
            self.quit()

    def quit(self):
        self.quitting = True
        self.stop()
        if not self.worker:
            QApplication.quit()


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    panel = Panel()
    panel.show()
    return app.exec()
