"""A prompt is drawn on the terminal, not into a log.

`ask_line` wrote the prompt through `input(prompt)`, which writes to stdout.
With stdout redirected (`freefall run --live | tee log`) the question landed
in the pipe: the person at the terminal saw nothing, had nothing to answer,
and the line was refused once its deadline passed. The prompt now goes to the
terminal that is actually attached to the person, and to stdout only when
nothing else is a terminal.

Pseudo-terminals stand in for the user's terminal; no real app is touched.
"""

from __future__ import annotations

import asyncio
import io
import os
import select
import subprocess
import sys
import threading
import time

import pytest

from freefall.commands import parse_line
from freefall.safety import terminal, terminal_confirm
from freefall.safety.gate import Verdict

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="pseudo-terminals are POSIX")


@pytest.fixture
def tty(monkeypatch):
    """stdin and stdout on the slave side of a pty; yields a function the test
    calls to attach them, returning the master fd, the keyboard side the test
    types on."""
    master, slave = os.openpty()
    stdin = os.fdopen(slave, "r")
    stdout = os.fdopen(os.dup(slave), "w")

    def attach() -> int:
        monkeypatch.setattr(sys, "stdin", stdin)
        monkeypatch.setattr(sys, "stdout", stdout)
        return master

    yield attach
    monkeypatch.undo()
    stdin.close()
    stdout.close()
    os.close(master)


def answer_when_prompted(master: int, marker: bytes, reply: bytes, wait_s: float = 3.0) -> threading.Thread:
    """Type `reply` on the terminal once `marker` (the prompt) is on screen,
    and type it anyway if the prompt never shows up: a prompt nobody can see
    must fail the assertion, not hang the test."""

    def run() -> None:
        seen = b""
        deadline = time.monotonic() + wait_s
        try:
            while marker not in seen and time.monotonic() < deadline:
                ready, _, _ = select.select([master], [], [], 0.1)
                if ready:
                    seen += os.read(master, 1024)
            os.write(master, reply)
        except (OSError, ValueError):
            return  # the test ended and closed the terminal

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def redirect_stdout(monkeypatch) -> io.StringIO:
    """Send the log to a pipe-like sink and leave the terminal on stderr, the
    way `freefall run --live | tee log` looks to the prompt."""
    terminal = sys.stdout
    log = io.StringIO()
    monkeypatch.setattr(sys, "stdout", log)
    monkeypatch.setattr(sys, "stderr", terminal)
    return log


def confirm_send() -> bool:
    cmd = parse_line("press return")
    assert cmd.verb == "press"
    return asyncio.run(terminal_confirm(cmd, Verdict("confirm", reason="sends a message")))


def test_a_prompt_with_no_terminal_still_goes_to_stdout(monkeypatch):
    stdin = io.StringIO("y\n")
    log = io.StringIO()
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "stdout", log)
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    assert confirm_send() is True
    assert "[y/N] " in log.getvalue()


def test_the_prompt_choice_never_raises_on_a_stream_without_isatty(monkeypatch):
    class Bare:
        def write(self, text: str) -> int:
            return len(text)

        def flush(self) -> None:
            return None

    bare = Bare()
    monkeypatch.setattr(sys, "stdout", bare)
    monkeypatch.setattr(sys, "stderr", bare)
    assert terminal.prompt_stream() is bare


@posix_only
def test_a_prompt_does_not_go_into_a_redirected_stdout():
    """The shape of `freefall run --live | tee log`: stdout is a pipe, the
    terminal is on stderr, and the question has to reach the person answering
    it rather than the pipe."""
    in_master, in_slave = os.openpty()
    err_master, err_slave = os.openpty()
    out_read, out_write = os.pipe()
    script = "import sys\nfrom freefall.safety import terminal\nprint(terminal.ask_line('q? '), file=sys.stderr)\n"
    child = subprocess.Popen(
        [sys.executable, "-c", script], stdin=in_slave, stdout=out_write, stderr=err_slave, close_fds=True
    )
    os.close(in_slave)
    os.close(err_slave)
    os.close(out_write)
    seen = b""
    deadline = time.monotonic() + 10
    try:
        while b"q? " not in seen and time.monotonic() < deadline:
            ready, _, _ = select.select([err_master], [], [], 0.1)
            if ready:
                seen += os.read(err_master, 1024)
        os.write(in_master, b"y\n")
        child.wait(timeout=20)
        pipe = b""
        while select.select([out_read], [], [], 0)[0]:
            chunk = os.read(out_read, 4096)
            if not chunk:
                break
            pipe += chunk
    finally:
        os.close(in_master)
        os.close(err_master)
        os.close(out_read)
    assert b"q? " in seen, "the prompt never reached the terminal"
    assert b"q? " not in pipe, "the prompt went into the redirected stdout"
