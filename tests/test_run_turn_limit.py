"""A turn limit of zero used to report a successful run with no commands."""

from unittest.mock import AsyncMock

import pytest

from freefall import cli


@pytest.fixture
def run(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text("max_turns = 0\n", encoding="utf-8")
    monkeypatch.delenv("FREEFALL_MAX_TURNS", raising=False)
    start = AsyncMock(return_value=0)
    monkeypatch.setattr(cli, "_run_async", start)
    return ["run", "--config", str(path), "--text", "demo", "--provider", "fake:demo"], start


@pytest.mark.parametrize("limit", [0, -1])
def test_invalid_flag_stops_before_session_setup(run, monkeypatch, capsys, limit):
    args, start = run
    monkeypatch.setenv("FREEFALL_MAX_TURNS", "3")
    assert cli.main([*args, "--max-turns", str(limit)]) == 2
    output = capsys.readouterr()
    assert "--max-turns" in output.err and not output.out
    start.assert_not_awaited()


def test_turn_limit_applies_after_config_and_environment_overrides(run, monkeypatch, capsys):
    args, start = run
    assert cli.main(args) == 2
    assert "max_turns" in capsys.readouterr().err
    monkeypatch.setenv("FREEFALL_MAX_TURNS", "-1")
    assert cli.main(args) == 2
    assert "FREEFALL_MAX_TURNS" in capsys.readouterr().err
    start.assert_not_awaited()
    assert cli.main([*args, "--max-turns", "1"]) == 0
    start.assert_awaited_once()
    assert start.await_args.args[1].max_turns == 1
