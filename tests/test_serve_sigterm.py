"""SIGTERM shuts `freefall serve` down like Ctrl+C (#1931).

The app's quit sends SIGTERM first; the brain must run its cleanup -
Session.close, the control socket removal - instead of dying at once with
exit 143 and leaving control-<port>.sock behind.
"""

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_sigterm_runs_serve_cleanup_and_removes_the_control_socket(tmp_path):
    port = _free_port()
    env = dict(os.environ, HOME=str(tmp_path))
    env.pop("FREEFALL_EXIT_WITH_APP", None)
    proc = subprocess.Popen(
        [sys.executable, "-m", "freefall", "serve", "--host", "127.0.0.1", "--port", str(port),
         "--provider", "fake:demo", "--decider", "fake"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        deadline = time.monotonic() + 30
        line = ""
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if not line:
                break
            if "brain listening" in line:
                break
        assert "brain listening" in line, line
        sock = Path(tmp_path) / ".freefall" / f"control-{port}.sock"
        assert sock.exists(), "control socket should exist while serving"
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=30) == 0, "SIGTERM must exit through the cleanup with 0"
        deadline = time.monotonic() + 5
        while sock.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not sock.exists(), "the control socket must be removed on shutdown"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
