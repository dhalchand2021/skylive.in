"""A child process that talks in lines, on the GTK main loop."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping

from gi.repository import Gio, GLib

KILL_AFTER_MS = 3000
CHUNK = 65536


class LineProcess:
    """Starts `argv`. `on_line` gets each line of its output, `on_exit` is
    called once, with the last lines it wrote to stderr. Closing its stdin is
    how both the brain and the client are told to quit."""

    def __init__(
        self,
        argv: list[str],
        env: Mapping[str, str],
        on_line: Callable[[str], None],
        on_exit: Callable[[str], None],
    ):
        self._on_line, self._on_exit = on_line, on_exit
        self._tail: list[str] = []
        self._open = 2  # stdout and stderr; the exit is told when both ended
        flags = Gio.SubprocessFlags
        launcher = Gio.SubprocessLauncher.new(flags.STDIN_PIPE | flags.STDOUT_PIPE | flags.STDERR_PIPE)
        launcher.set_environ([f"{k}={v}" for k, v in env.items()])
        self._child = launcher.spawnv(argv)
        self._stdin = self._child.get_stdin_pipe()
        self._read(self._child.get_stdout_pipe(), self._line)
        self._read(self._child.get_stderr_pipe(), self._note)

    def _read(self, pipe: Gio.InputStream, sink: Callable[[str], None]) -> None:
        rest = b""

        def done(source, result):
            nonlocal rest
            try:
                chunk = source.read_bytes_finish(result).get_data()
            except GLib.Error:
                chunk = b""
            # Only the end gives no bytes. (PyGObject's read_line_finish
            # returns the same for the end and for an empty line.)
            if not chunk:
                self._open -= 1
                if not self._open:
                    self._child.wait_async(None, self._ended)
                return
            *lines, rest = (rest + chunk).split(b"\n")
            for line in lines:
                sink(line.decode("utf-8", "replace"))
            source.read_bytes_async(CHUNK, GLib.PRIORITY_DEFAULT, None, done)

        pipe.read_bytes_async(CHUNK, GLib.PRIORITY_DEFAULT, None, done)

    def _line(self, line: str) -> None:
        if self._on_line:
            self._on_line(line)

    def _note(self, line: str) -> None:
        self._tail = [*self._tail, line][-5:]

    def _ended(self, child, result) -> None:
        child.wait_finish(result)
        if self._on_exit:
            self._on_exit("\n".join(self._tail))

    def send(self, message: dict) -> None:
        try:
            self._stdin.write_all((json.dumps(message) + "\n").encode(), None)
        except GLib.Error:
            pass  # it has ended: on_exit says so

    def stop(self) -> None:
        """Ask it to quit, and end it if it does not. Says nothing afterwards."""
        self._on_line = self._on_exit = None
        try:
            self._stdin.close(None)
        except GLib.Error:
            pass
        child = self._child
        GLib.timeout_add(KILL_AFTER_MS, lambda: child.force_exit() if child.get_identifier() else None)
