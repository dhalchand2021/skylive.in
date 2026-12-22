"""A status probe that runs past its deadline is stopped, also where os.killpg does not exist (Windows)."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import time

import pytest

from freefall import accounts


@pytest.mark.parametrize("size", [accounts.LIMIT, accounts.LIMIT + 1, 1024**2])
def test_output_prefix(tmp_path, size):
    code = f"import sys; sys.stdout.buffer.write(b'x'*{size})"
    assert accounts.run_status([sys.executable, "-c", code], dict(os.environ), str(tmp_path)) == (
        0,
        "x" * accounts.LIMIT,
    )


def test_continuous_output(tmp_path):
    start = time.monotonic()
    code = "import sys\nwhile True: sys.stdout.buffer.write(b'x'*8192)"
    assert accounts.run_status([sys.executable, "-c", code], dict(os.environ), str(tmp_path), timeout=0.2) is None
    assert time.monotonic() - start < 5


def test_drains_bounded_prefix():
    out = bytearray()
    reads = []

    class Stream(io.BytesIO):
        def read(self, size=-1):
            assert 0 < size <= accounts.LIMIT
            assert len(out) <= accounts.LIMIT
            chunk = super().read(size)
            reads.append(len(chunk))
            return chunk

    accounts._read_bounded(Stream(b"x" * 2**20), out)
    assert sum(reads) == 2**20 and reads[-1] == 0
    assert out == b"x" * accounts.LIMIT


def _sleeper(tmp_path, timeout=0.1):
    start = time.monotonic()
    result = accounts.run_status(
        [sys.executable, "-c", "import time; time.sleep(10)"], dict(os.environ), str(tmp_path), timeout=timeout
    )
    return result, time.monotonic() - start


def test_run_status_stops_a_timed_out_child(tmp_path):
    result, elapsed = _sleeper(tmp_path)
    assert result is None
    assert elapsed < 5.0


def test_run_status_falls_back_to_kill_without_killpg(tmp_path, monkeypatch):
    monkeypatch.delattr(os, "killpg", raising=False)
    result, elapsed = _sleeper(tmp_path)
    assert result is None
    assert elapsed < 5.0


@pytest.mark.parametrize("broken", [False, True])
def test_run_status_kills_the_process_when_killpg_is_unavailable(monkeypatch, broken):
    killed = []

    class FakeProc:
        pid = 12345
        returncode = 1

        stdout = io.BytesIO()

        def wait(self, timeout=None):
            if not killed:
                raise subprocess.TimeoutExpired("probe", timeout)
            return 1

        def kill(self):
            killed.append(True)

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: FakeProc())
    if broken:

        def fail(*args):
            raise OSError

        monkeypatch.setattr(accounts.os, "killpg", fail, raising=False)
        monkeypatch.setattr(accounts.signal, "SIGKILL", 9, raising=False)
    else:
        monkeypatch.delattr(accounts.os, "killpg", raising=False)
    assert accounts.run_status(["probe"], {}, ".") is None
    assert killed == [True]
