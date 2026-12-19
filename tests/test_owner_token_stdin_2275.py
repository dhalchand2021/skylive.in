"""#2275 (candidate 1): pass launch owner token over stdin instead of process env."""

from __future__ import annotations

import io
import os

import pytest

from freefall import cli
from freefall import config as config_mod
from freefall import server as server_mod
from freefall.server import OWNER_TOKEN_ENV, take_owner_token

VALID_TOKEN = "a" * 64


def test_take_owner_token_from_stdin_reads_one_line_and_clears_env(monkeypatch):
    monkeypatch.setenv(OWNER_TOKEN_ENV, "b" * 64)
    pipe = io.BytesIO(f"{VALID_TOKEN}\r\ntrailing".encode("ascii"))
    got = take_owner_token(stdin=pipe, from_stdin=True)
    assert got == VALID_TOKEN
    assert OWNER_TOKEN_ENV not in os.environ
    # Remaining stream stays open and unread for exit_with_app EOF watching.
    assert pipe.read() == b"trailing"


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"\n",
        b"short\n",
        b"\xff\xfe" + b"a" * 40 + b"\n",
        b"a" * 31 + b"\t\n",
        b"a" * 257 + b"\n",
    ],
)
def test_take_owner_token_from_stdin_fails_closed_on_missing_or_invalid_token(monkeypatch, raw):
    monkeypatch.setenv(OWNER_TOKEN_ENV, VALID_TOKEN)
    with pytest.raises(ValueError, match="owner token on stdin"):
        take_owner_token(stdin=io.BytesIO(raw), from_stdin=True)
    assert OWNER_TOKEN_ENV not in os.environ


def test_take_owner_token_legacy_env_path_still_works(monkeypatch):
    monkeypatch.setenv(OWNER_TOKEN_ENV, VALID_TOKEN)
    assert take_owner_token() == VALID_TOKEN
    assert OWNER_TOKEN_ENV not in os.environ
    assert take_owner_token() is None


def test_cmd_serve_owner_token_stdin_forwards_token_and_fails_closed(monkeypatch, tmp_path):
    seen = {}

    async def fake_serve(host, port, cfg, on_ready=None, owner_token=None):
        seen["owner_token"] = owner_token

    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [tmp_path / "none.toml"])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(server_mod, "serve", fake_serve)
    monkeypatch.delenv("FREEFALL_EXIT_WITH_APP", raising=False)
    monkeypatch.setattr(
        cli.sys,
        "stdin",
        type("_FakeStdin", (), {"buffer": io.BytesIO(f"{VALID_TOKEN}\n".encode("ascii"))})(),
    )
    args = cli.build_parser().parse_args(["serve", "--provider", "fake:demo", "--owner-token-stdin"])
    assert args.func(args) in (None, 0)
    assert seen["owner_token"] == VALID_TOKEN

    # Empty stdin fails closed with exit code 2 without starting the server.
    seen.clear()
    monkeypatch.setattr(
        cli.sys,
        "stdin",
        type("_FakeStdin", (), {"buffer": io.BytesIO(b"")})(),
    )
    args_bad = cli.build_parser().parse_args(["serve", "--provider", "fake:demo", "--owner-token-stdin"])
    assert args_bad.func(args_bad) == 2
    assert "owner_token" not in seen
