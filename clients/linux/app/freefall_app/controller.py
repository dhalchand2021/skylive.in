"""Runs the brain and the client, and turns what the user does into requests.

One brain per app start, on its own loopback port, proven by an owner token.
One client per mode and target: changing either ends the session, as on the
Mac, and the next request opens a new one.
"""

from __future__ import annotations

import json
import os
import socket
import time
from collections.abc import Callable

from gi.repository import Gio, GLib

from . import launch, settings
from .keys import Keyring
from .mic import Recorder, level
from .model import Model
from .process import LineProcess

BRAIN_START_S = 20
PICK_APP = "Pick the app Freefall may use first."


class Controller:
    def __init__(self, changed: Callable[[], None]):
        self.settings = settings.load()
        self.model = Model(settings.load_history())
        self.keys = Keyring()
        self.app: tuple[str, int] | None = None  # the bound app: its name and pid
        self.mic_level = 0.0
        self._changed = changed
        self._brain: LineProcess | None = None
        self._client: LineProcess | None = None
        self._recorder: Recorder | None = None
        self._url = self._token = ""
        self._start = 0  # each brain start; late answers to an older one are dropped
        self._queue: list[dict] = []  # asked before the client was ready
        self._has: set[str] = set()  # names of what the brain's environment holds, keys included

    # ---- what the user does

    def ask(self, text: str) -> None:
        text = text.strip()
        if not text or self._no_app():
            return
        self.end_talk()
        self.model.asked()
        self._send({"cmd": "ask", "text": text})

    def talk(self) -> None:
        if self._recorder or self._no_app():
            return
        if self.settings.speech == "off":
            self._say_problem("Voice is off. Pick a speech model in Settings > Voice.")
            return
        if self.model.consent_needed:
            self._say_problem("Accept what is sent, and to whom, first.")
            return
        if self.settings.speech_key and self.settings.speech_key not in self._has:
            self._say_problem("Voice needs your OpenAI API key. Save it in Settings > Voice.")
            return
        recorder = Recorder(self._audio, self._say_problem)
        if recorder.open:
            self._recorder = recorder
            self.model.listening = True
            self._changed()

    def end_talk(self) -> None:
        if self._drop_recording():
            self.model.asked()
            self._send({"cmd": "audio_end"})

    def _drop_recording(self) -> bool:
        """Close the microphone. Whether it was open."""
        if not self._recorder:
            return False
        self._recorder.close()
        self._recorder = None
        self.model.listening, self.mic_level = False, 0.0
        return True

    def stop(self) -> None:
        self._drop_recording()  # the brain drops what it already heard
        self._queue.clear()
        self._send({"cmd": "stop"}, start=False)
        self.model.apply({"event": "stopped"}, time.time())
        self._changed()

    def answer(self, confirm_id: str, approved: bool) -> None:
        """A no always counts. A yes only for the question on screen, and not
        in its first half second."""
        if approved and not self.model.may_approve(confirm_id, time.time()):
            return
        self._send({"cmd": "confirm", "id": confirm_id, "approved": approved}, start=False)

    def accept_consent(self) -> None:
        self._send({"cmd": "consent", "accepted": True}, start=False)

    def set_mode(self, mode: str) -> None:
        if mode != "drive" and mode != self.settings.mode:
            self.settings.mode = mode
            self.reopen()

    def set_app(self, app: tuple[str, int] | None) -> None:
        if app != self.app:
            self.app = app
            self.reopen()

    def list_apps(self, done: Callable[[list[tuple[str, int]]], None]) -> None:
        def finished(child, result):
            try:
                _, out, _ = child.communicate_utf8_finish(result)
                done([(a["name"], a["pid"]) for a in json.loads(out or "[]")])
            except (GLib.Error, ValueError, KeyError):
                done([])

        command = [*launch.client_command(os.environ), "apps"]
        flags = Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE
        try:
            Gio.Subprocess.new(command, flags).communicate_utf8_async(None, None, finished)
        except GLib.Error:
            done([])

    # ---- the brain and the client

    def start(self) -> None:
        """Start a brain with the current model and keys; ends the one before."""
        self.close()
        self._start += 1
        start = self._start
        self.model.status, self.model.problem = "connecting", ""
        self._changed()
        for command in (launch.brain_command(os.environ), launch.client_command(os.environ)):
            if why := launch.missing(command):
                self._lost(why)
                return
        self.keys.lookup(self.settings.key_names(), lambda keys: self._spawn_brain(keys, start))

    def _spawn_brain(self, keys: dict[str, str], start: int) -> None:
        if start != self._start:
            return
        port = launch.free_port()
        self._url, self._token = launch.brain_url(port), launch.new_token()
        argv = [*launch.brain_command(os.environ), *launch.brain_args(self.settings, port)]
        env = launch.brain_env(os.environ, keys, self._token)
        self._has = {name for name, value in env.items() if value}
        try:
            self._brain = LineProcess(argv, env, lambda _line: None, self._brain_ended)
        except GLib.Error as e:
            self._lost(f"The brain did not start: {e.message}")
            return
        give_up = time.monotonic() + BRAIN_START_S

        def poll() -> bool:
            if start != self._start or self._brain is None:
                return False
            with socket.socket() as s:
                s.settimeout(0.05)
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    self._spawn_client()
                    return False
            if time.monotonic() > give_up:
                self._lost("The brain took too long to start.")
                return False
            return True

        GLib.timeout_add(100, poll)

    def _spawn_client(self) -> None:
        try:
            args = launch.client_args(self.settings, self._url, self.app)
        except ValueError:
            # Nothing to bind yet: the connection itself is fine.
            self.model.status, self.model.problem = "connected", ""
            self._changed()
            return
        argv = [*launch.client_command(os.environ), *args]
        env = launch.client_env(os.environ, self._url, self._token)
        try:
            self._client = LineProcess(argv, env, self._event, self._client_ended)
        except GLib.Error as e:
            self._lost(f"The Linux client did not start: {e.message}")

    def reopen(self) -> None:
        """A new session for a new mode or app, on the same brain."""
        settings.save(self.settings)
        self._drop_recording()
        self._queue.clear()
        self._drop_client()
        self.model.apply({"event": "stopped"}, time.time())
        if self._brain:
            self._spawn_client()
        self._changed()

    def restart(self) -> None:
        """The model, a key or the speech model changed: only a new brain has it."""
        settings.save(self.settings)
        self.start()

    def close(self) -> None:
        self._drop_recording()
        self._start += 1
        self._drop_client()
        if self._brain:
            self._brain.stop()
            self._brain = None

    def _drop_client(self) -> None:
        if self._client:
            self._client.stop()
            self._client = None

    def _brain_ended(self, tail: str) -> None:
        self._brain = None
        self._drop_client()
        self._lost(f"The brain stopped. {tail}".strip())

    def _client_ended(self, tail: str) -> None:
        self._client = None
        # `closed` already said why; a client that died without it says it here.
        self._lost(self.model.problem or tail or "The Linux client stopped.")

    def _lost(self, why: str) -> None:
        self._drop_recording()
        self._queue.clear()
        self.model.lost(why, time.time())
        self._changed()

    # ---- messages

    def _send(self, message: dict, start: bool = True) -> None:
        ready = self._client and self.model.status == "connected" and not self.model.consent_needed
        if self._client and (ready or message["cmd"] == "consent"):
            self._client.send(message)
        elif start:
            self._queue.append(message)
            if self.model.status in ("off", "unreachable"):
                self.start()
        self._changed()

    def _audio(self, pcm: bytes) -> None:
        self.mic_level = level(pcm)
        self._send({"cmd": "audio", "pcm": pcm.hex()})

    def _event(self, line: str) -> None:
        try:
            event = json.loads(line)
        except ValueError:
            return
        self.model.apply(event, time.time())
        if self.model.status == "connected" and not self.model.consent_needed and self._client:
            waiting, self._queue = self._queue, []
            for message in waiting:
                self._client.send(message)
        if event.get("code") == "open" and self._drop_recording():
            self._client.send({"cmd": "stop"})  # no screen was shared: this recording goes nowhere
        if event.get("event") == "task" and event.get("state") in ("done", "stopped"):
            self.save_history()
        self._changed()

    def save(self) -> None:
        settings.save(self.settings)

    def clear_history(self) -> None:
        self.model.tasks = [t for t in self.model.tasks if t.running]
        self.save_history()
        self._changed()

    def save_history(self) -> None:
        try:
            settings.save_history(self.model.tasks)
        except OSError:
            pass  # a full or read-only disk must not stop a task

    def _no_app(self) -> bool:
        if self.settings.needs_app and self.app is None:
            self._say_problem(PICK_APP)
            return True
        return False

    def _say_problem(self, text: str) -> None:
        self.model.apply({"event": "error", "message": text}, time.time())
        self._changed()
