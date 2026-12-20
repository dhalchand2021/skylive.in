"""A probe that cannot run is unknown, and the diagnostic never decides that.

The probes are stubbed here, so nothing runs a real CLI and nothing needs a
shell script or a POSIX ownership check: this file runs on Windows too.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

from freefall import accounts


def only(*ids: str) -> tuple[accounts.AgentCLI, ...]:
    return tuple(next(c for c in accounts.CLIS if c.id == i) for i in ids)


def stub_check(monkeypatch, failing: str) -> None:
    def check(cli, env=None, home=None, timeout=0):
        if cli.id == failing:
            raise RuntimeError("cannot determine the home folder")
        return accounts.SIGNED_OUT

    monkeypatch.setattr(accounts, "check", check)


def test_a_probe_that_cannot_run_is_unknown_not_a_timeout(tmp_path: Path, monkeypatch, capsys):
    stub_check(monkeypatch, "codex")
    found = accounts.detect(only("codex", "claude"), env={}, home=tmp_path, timeout=1)
    assert found == {"codex": accounts.UNKNOWN, "claude": accounts.SIGNED_OUT}
    err = capsys.readouterr().err
    assert "accounts: the codex check could not run (RuntimeError)" in err
    assert "Traceback" not in err


def test_an_error_stream_that_cannot_be_written_keeps_the_unknown(tmp_path: Path, monkeypatch):
    class Broken(io.TextIOBase):
        def write(self, text):  # a closed or broken stderr
            raise OSError("stderr is gone")

    stub_check(monkeypatch, "codex")
    monkeypatch.setattr(sys, "stderr", Broken())
    found = accounts.detect(only("codex", "claude"), env={}, home=tmp_path, timeout=1)
    assert found == {"codex": accounts.UNKNOWN, "claude": accounts.SIGNED_OUT}
