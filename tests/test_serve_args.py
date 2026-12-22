"""A listening address the user typed wrong is reported, not a traceback.

`serve --port -1` and `--port 99999` reached bind() as an OverflowError, and a
host that cannot be resolved reached it as socket.gaierror: both ended the
command in a Python stack instead of naming the value that was wrong.
"""

import socket
from unittest.mock import AsyncMock

import pytest

from freefall.cli import main


@pytest.mark.parametrize("port", ["-1", "99999", "65536"])
def test_a_port_outside_the_range_is_refused(port, capsys, tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path / "data"))
    rc = main(["serve", "--port", port])
    err = capsys.readouterr().err
    assert rc == 2
    assert f"port must be 0-65535, got {port}" in err
    assert "Traceback" not in err


@pytest.mark.parametrize("host", ["127..0.1", "a" * 64 + ".local"])
def test_invalid_host_label_is_refused_before_listening(host, capsys, tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path / "data"))
    serve = AsyncMock()
    monkeypatch.setattr("freefall.server.serve", serve)
    rc = main(["serve", "--host", host, "--port", "8765"])
    captured = capsys.readouterr()
    assert rc == 2
    assert f"cannot listen on {host}:8765" in captured.err
    assert "brain listening" not in captured.out
    serve.assert_not_called()


@pytest.mark.parametrize("host", ["::1", "café.local."])
def test_valid_host_reaches_the_server_unchanged(host, tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path / "data"))
    serve = AsyncMock()
    monkeypatch.setattr("freefall.server.serve", serve)
    assert main(["serve", "--host", host]) == 0
    assert serve.await_args.args[0] == host


def test_a_host_that_cannot_be_resolved_is_refused(capsys, tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path / "data"))
    # Some resolvers return an address even for an unknown name. Stay offline.
    serve = AsyncMock(side_effect=socket.gaierror(socket.EAI_NONAME, "unknown host"))
    monkeypatch.setattr("freefall.server.serve", serve)
    rc = main(["serve", "--host", "missing.invalid", "--port", "8765"])
    err = capsys.readouterr().err
    assert rc == 2
    assert "cannot listen on missing.invalid:8765: unknown host" in err
    assert "Traceback" not in err
