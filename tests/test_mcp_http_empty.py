"""Check which transport the MCP CLI starts without opening a listener."""

from unittest.mock import AsyncMock, Mock

import pytest

from freefall import cli, mcp


@pytest.fixture
def build(monkeypatch):
    factory = Mock()
    factory.return_value.run.return_value = None
    factory.return_value.run_streamable_http_async = AsyncMock(return_value=None)
    monkeypatch.setattr(mcp, "build", factory)
    return factory


def test_mcp_without_http_starts_only_stdio(build):
    assert cli.main(["mcp"]) == 0
    build.return_value.run.assert_called_once_with()
    build.return_value.run_streamable_http_async.assert_not_called()


def test_mcp_with_an_address_starts_only_http(build):
    assert cli.main(["mcp", "--http", "127.0.0.1:8766"]) == 0
    build.return_value.run.assert_not_called()
    build.return_value.run_streamable_http_async.assert_awaited_once_with()


@pytest.mark.parametrize("args", [("--http", ""), ("--http=",)], ids=["empty-argument", "empty-assignment"])
def test_mcp_with_an_empty_http_address_builds_neither_transport(build, args):
    try:
        status = cli.main(["mcp", *args])
    except SystemExit as exc:  # argparse reports argument errors directly.
        status = exc.code

    build.assert_not_called()
    assert status == 2
