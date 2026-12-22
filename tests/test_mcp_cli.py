"""`freefall mcp --http` reports configuration mistakes as CLI errors, not tracebacks."""
import pytest

from freefall.cli import main


@pytest.mark.parametrize(
    ("value", "words"),
    [
        ("8766", "127.0.0.1:PORT"),  # no host:port
        ("127.0.0.1:port", "port must be a number"),
        ("127.0.0.1:70000", "1-65535"),
        ("0.0.0.0:8766", "127.0.0.1"),  # not loopback: the server must stay local
        ("127.0.0.1:8766", "FREEFALL_MCP_TOKEN"),  # the token check also raises ValueError
    ],
)
def test_mcp_http_configuration_errors_are_reported_cleanly(value, words, monkeypatch, capsys):
    monkeypatch.delenv("FREEFALL_MCP_TOKEN", raising=False)
    assert main(["mcp", "--http", value]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error: ") and words in err
