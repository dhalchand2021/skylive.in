"""What a Codex CLI status command can do to the caller with its output.

`_run` runs `codex login status`, `codex features list` and `codex mcp list
--json`. Its output comes from another program, so it is bytes to be bounded
and decoded leniently, never trusted text: before this, a non-UTF-8 byte raised
UnicodeDecodeError out of the caller, and a CLI that printed without end was
held whole in memory.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from freefall.providers import chatgpt


def test_status_output_that_is_not_utf8_does_not_crash_the_caller():
    r = chatgpt._run([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'chatgpt \\xff\\xfe')"])
    assert r is not None
    assert r.returncode == 0
    assert "chatgpt" in r.stdout


def test_status_output_past_the_cap_is_refused_instead_of_held():
    # About 5 MB, more than MAX_OUTPUT_BYTES, printed by a CLI that keeps going.
    r = chatgpt._run([sys.executable, "-c", "import sys; sys.stdout.write('x' * (5 * 1024 * 1024))"])
    assert r is None


def test_status_output_within_the_cap_comes_back_whole():
    r = chatgpt._run([sys.executable, "-c", "print('signed in with chatgpt')"])
    assert r is not None
    assert r.returncode == 0
    assert r.stdout.strip() == "signed in with chatgpt"
    assert r.stderr == ""


def test_stderr_stays_separate_so_a_warning_cannot_break_json():
    # `codex mcp list --json` is parsed as JSON from stdout alone.
    r = chatgpt._run(
        [sys.executable, "-c", "import sys; print('[]'); sys.stderr.write('a warning\\n')"],
    )
    assert r is not None
    assert r.stdout.strip() == "[]"
    assert "warning" in r.stderr


def test_a_cli_that_never_answers_gives_up_at_the_timeout():
    r = chatgpt._run([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.2)
    assert r is None


def test_a_valid_non_ascii_server_name_comes_back_exact():
    # The UTF-8 bytes of a name like 测试 are also valid in several code pages,
    # so a code-page decode changes the name without raising: on a cp936 Windows
    # box main returned ["娴嬭瘯"] for this entry. Only reading the output as
    # UTF-8 keeps the name, and a test that accepted any successful JSON parse
    # would miss it.
    # The child's own source stays ASCII, so the test does not depend on the
    # codec the arguments are encoded with; the name it prints is non-ASCII.
    child = (
        "import json, sys; "
        "names = ['\\u6d4b\\u8bd5', 'caf\\u00e9']; "
        "sys.stdout.buffer.write(json.dumps([{'name': n} for n in names], ensure_ascii=False).encode())"
    )
    names = chatgpt.mcp_server_names(sys.executable, flags=("-c", child))
    assert names == ["\u6d4b\u8bd5", "caf\u00e9"]


def test_the_cap_counts_stdout_and_stderr_together():
    # 3 MB on each stream is under the cap on its own and over it together,
    # because together is what the process held. 2 MB on each is exactly at it.
    over = (
        "import sys; "
        "sys.stdout.write('x' * (3 * 1024 * 1024)); sys.stdout.flush(); "
        "sys.stderr.write('y' * (3 * 1024 * 1024)); sys.stderr.flush()"
    )
    assert chatgpt._run([sys.executable, "-c", over]) is None
    at_cap = (
        "import sys; "
        "sys.stdout.write('x' * (2 * 1024 * 1024)); sys.stdout.flush(); "
        "sys.stderr.write('y' * (2 * 1024 * 1024)); sys.stderr.flush()"
    )
    r = chatgpt._run([sys.executable, "-c", at_cap])
    assert r is not None
    assert len(r.stdout) == 2 * 1024 * 1024
    assert len(r.stderr) == 2 * 1024 * 1024


LINUX = Path("/proc/self/stat").exists()


def _state(pid: int) -> str:
    """/proc state letter: "Z" for a killed process nobody has reaped, "" once
    the entry is gone. Signal 0 cannot tell those apart, and on this box a
    killed grandchild stays a zombie, so the letter is what is read."""
    try:
        text = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return ""
    return text.rsplit(")", 1)[1].split()[0]


def _until(pid: int, states: tuple[str, ...], seconds: float = 5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if _state(pid) in states:
            return True
        time.sleep(0.02)
    return False


def _reaped(pid: int) -> bool:
    return _until(pid, ("",))


def _dead(pid: int) -> bool:
    return _until(pid, ("", "Z"))


def _fake_cli(tmp_path, extra: str = "") -> tuple[Path, Path]:
    """A fake Codex CLI that records its own pid, does `extra`, then hangs."""
    pid_file = tmp_path / "pid"
    script = tmp_path / "fake_codex.py"
    script.write_text(
        "import os, pathlib, time\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
        f"{extra}"
        "time.sleep(60)\n"
    )
    return script, pid_file


def _read_pid(pid_file: Path) -> int:
    for _ in range(200):
        if pid_file.exists() and pid_file.read_text():
            return int(pid_file.read_text())
        time.sleep(0.02)
    raise AssertionError("the fake CLI never wrote its pid")


@pytest.mark.skipif(not LINUX, reason="/proc is needed to see a reaped process")
def test_a_cli_that_never_answers_is_stopped_and_reaped_at_the_deadline(tmp_path):
    script, pid_file = _fake_cli(tmp_path)
    started = time.monotonic()
    r = chatgpt._run([sys.executable, str(script)], timeout=0.3)
    elapsed = time.monotonic() - started
    assert r is None
    assert elapsed < 10
    assert _reaped(_read_pid(pid_file))


@pytest.mark.skipif(not (hasattr(os, "killpg") and LINUX), reason="process groups and /proc are POSIX only")
def test_stopping_reaches_a_child_the_cli_started(tmp_path):
    grandchild = tmp_path / "grandchild"
    extra = (
        "import subprocess, sys\n"
        f"g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"pathlib.Path({str(grandchild)!r}).write_text(str(g.pid))\n"
    )
    script, pid_file = _fake_cli(tmp_path, extra)
    p = subprocess.Popen([sys.executable, str(script)], start_new_session=True)
    try:
        grandchild_pid = _read_pid(grandchild)
        chatgpt._stop(p)
        assert _dead(grandchild_pid)
        assert _reaped(p.pid)
    finally:
        for pid in (p.pid,):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


@pytest.mark.skipif(not LINUX, reason="/proc is needed to see a reaped process")
def test_a_child_is_stopped_when_measuring_its_output_fails(tmp_path, monkeypatch):
    # The check itself can fail: a temp file that cannot be measured. That
    # used to leave the CLI running with nobody waiting for it.
    script, pid_file = _fake_cli(tmp_path)

    real = chatgpt._printed

    def broken(*files):
        if pid_file.exists():
            raise OSError("cannot measure")
        return real(*files)

    monkeypatch.setattr(chatgpt, "_printed", broken)
    r = chatgpt._run([sys.executable, str(script)], timeout=30)
    pid = _read_pid(pid_file)
    try:
        assert r is None
        assert _reaped(pid)
    finally:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
