"""What Freefall prints has to survive the terminal it is printed to.

Three things a terminal can do to a plain `print`: a code page that cannot
encode the character, a reader that goes away (`freefall doctor | head -3`),
and Ctrl-C in the middle of the output. Each of them used to end the command
in a traceback, which is the one thing a person asking for a status report
did not ask for. The CLI now prepares its streams once, at the entry point,
and answers all three the way a shell program should.
"""

from __future__ import annotations

import asyncio
import io
import os
import subprocess
import sys

import pytest

from freefall import cli


def run_cli(
    *argv: str, stdout=None, stderr=None, env_extra: dict[str, str] | None = None
) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, "-m", "freefall.cli", *argv],
        stdout=stdout if stdout is not None else subprocess.PIPE,
        stderr=stderr if stderr is not None else subprocess.PIPE,
        text=False,
        env=env,
        timeout=120,
    )


def test_a_character_the_code_page_cannot_encode_does_not_end_in_a_traceback():
    """`freefall run --live --provider fake:→` names the provider back to the
    user. On a cp1252 console that name has no byte, and the message used to
    die on the way out."""
    done = run_cli(
        "run", "--live", "--provider", "fake:\u2192", "--text", "hi", env_extra={"PYTHONIOENCODING": "cp1252"}
    )
    assert b"Traceback" not in done.stderr, done.stderr.decode("utf-8", "replace")
    assert done.returncode == 2, done.stderr.decode("utf-8", "replace")
    printed = done.stdout + done.stderr
    assert b"scripted model" in printed
    assert b"\\u2192" in printed  # escaped, not dropped, and not a crash


def test_a_reader_that_goes_away_does_not_end_in_a_traceback():
    """The shape of `freefall doctor | head -3`: the reader is gone before the
    command has finished printing."""
    read_fd, write_fd = os.pipe()
    os.close(read_fd)
    try:
        done = run_cli("--help", stdout=write_fd)
    finally:
        os.close(write_fd)
    assert b"Traceback" not in done.stderr, done.stderr.decode("utf-8", "replace")
    assert b"Exception ignored" not in done.stderr, done.stderr.decode("utf-8", "replace")
    assert done.returncode in (0, 141), done.stderr.decode("utf-8", "replace")


def test_ctrl_c_while_a_command_runs_stops_with_130(monkeypatch, capsys):
    def interrupted(_args):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "cmd_doctor", interrupted)
    assert cli.main(["doctor"]) == 130
    assert "Ctrl-C" in capsys.readouterr().err


@pytest.mark.skipif(sys.platform == "win32", reason="SIGPIPE and pipes are POSIX")
def test_the_pipe_case_really_writes_more_than_a_pipe_holds():
    """Guard for the test above: `--help` is long enough that a closed reader
    is reached, so the case cannot pass just by printing nothing."""
    done = run_cli("--help")
    assert done.returncode == 0
    assert len(done.stdout) > 512


def test_the_brain_log_survives_a_code_page_that_cannot_encode_the_line(monkeypatch):
    """The app starts the brain as `-m freefall.cli serve`, so the brain prints
    through the same entry point. A log line carrying text the console cannot
    encode used to end the run with a UnicodeEncodeError instead of logging it.
    """
    from freefall.act.executor import Executor
    from freefall.act.quartz import DryRunBackend
    from freefall.brain import Brain, BrainConfig
    from freefall.capture.ring import FrameRing
    from freefall.clock import SessionClock
    from freefall.decide.fake import FakeDecider
    from freefall.providers.fake import FakeProvider
    from freefall.safety.gate import SafetyGate
    from freefall.safety.killswitch import KillSwitch
    from freefall.types import DisplayGeometry, Frame

    raw = io.BytesIO()
    console = io.TextIOWrapper(raw, encoding="cp1252", errors="strict", write_through=True)
    monkeypatch.setattr(sys, "stdout", console)
    monkeypatch.setattr(sys, "stderr", console)
    if hasattr(cli, "_prepare_output"):
        cli._prepare_output()  # the same preparation the entry point does for the brain

    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, clock.now(), display=DisplayGeometry(1, 0, 0, 1512, 982, 2.0)))
    killswitch = KillSwitch()
    brain = Brain(
        provider=FakeProvider(script='say "\U0001fae5 ready"\ndone "ok"\n', chunk=5),
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        ring=ring,
        executor=Executor(DryRunBackend(), clock, killswitch),
        gate=SafetyGate(FakeDecider({"risk": 0})),
        clock=clock,
        killswitch=killswitch,
        config=BrainConfig(max_turns=2),
        printer=print,
    )
    asyncio.run(brain.run("t"))

    logged = raw.getvalue().decode("cp1252")
    # Unprepared, the print raised inside the brain's turn and the run logged
    # "provider error: UnicodeEncodeError", losing the line it was printing.
    assert "provider error" not in logged
    assert 'say: "' in logged  # the line was logged
    assert "\\U0001fae5" in logged  # escaped, not dropped


class ReaderGone(io.StringIO):
    """A stream whose reader is gone: `when` says where the pipe breaks."""

    def __init__(self, when: str):
        super().__init__()
        self.when = when

    def write(self, text):
        if self.when == "write":
            raise BrokenPipeError(32, "Broken pipe")
        return super().write(text)

    def flush(self):
        if self.when == "flush":
            raise BrokenPipeError(32, "Broken pipe")
        return super().flush()


def test_a_pipe_that_breaks_at_the_flush_ends_the_way_a_break_at_the_write_does(monkeypatch):
    """Where a broken pipe shows up depends on the buffer, not on the command:
    the write fails when the line is long enough or the stream unbuffered, the
    flush on the way out when it was still buffered. Both end at 141."""

    def echo(_args):
        print("a line the terminal takes")
        return 0

    monkeypatch.setattr(cli, "cmd_doctor", echo)
    monkeypatch.setattr(sys, "stdout", ReaderGone("write"))
    at_the_write = cli.main(["doctor"])
    monkeypatch.setattr(sys, "stdout", ReaderGone("flush"))
    at_the_flush = cli.main(["doctor"])
    assert at_the_write == at_the_flush == 141


def test_a_closed_stderr_leaves_stdout_open_and_ends_the_same_way(monkeypatch):
    """The error message cannot be written because stderr's reader is gone;
    what the command already printed on stdout is still there, and the status
    is the one a broken stdout gives."""
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", ReaderGone("write"))

    def prints_then_fails(_args):
        print("checked the keys")
        raise cli.ConfigError("no key for anthropic")

    monkeypatch.setattr(cli, "cmd_doctor", prints_then_fails)
    assert cli.main(["doctor"]) == 141
    assert "checked the keys" in out.getvalue()


def test_a_closed_stderr_pipe_ends_the_command_the_same_way():
    """The same case through the entry point: `freefall --nonsense` writes its
    usage to stderr, whose reader is gone, and nothing raises."""
    read_fd, write_fd = os.pipe()
    os.close(read_fd)
    try:
        done = run_cli("--nonsense", stderr=write_fd)
    finally:
        os.close(write_fd)
    assert done.returncode == 141, done.returncode
