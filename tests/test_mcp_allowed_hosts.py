"""FREEFALL_MCP_ALLOWED_HOSTS widens the Host allow-list, and nothing else.

The MCP SDK switches DNS-rebinding protection on as soon as the host is a
loopback address, with the allow-list fixed to 127.0.0.1 / localhost / [::1].
A client reaching the server through a tunnel or a reverse proxy sends its
own Host header and gets 421 Misdirected Request.

FREEFALL_MCP_ALLOWED_HOSTS adds host names to that list. The point of these
tests is that it only ever *adds*: unset, the SDK's own list applies exactly
as before.
"""

from __future__ import annotations

from freefall.mcp import build

LOOPBACK_DEFAULTS = ["127.0.0.1:*", "localhost:*", "[::1]:*"]


def _security(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("FREEFALL_MCP_ALLOWED_HOSTS", raising=False)
    else:
        monkeypatch.setenv("FREEFALL_MCP_ALLOWED_HOSTS", value)
    server = build()
    return server.settings.transport_security


def test_without_the_variable_the_sdk_list_is_unchanged(monkeypatch):
    security = _security(monkeypatch, None)
    assert security is not None
    assert security.enable_dns_rebinding_protection is True
    assert security.allowed_hosts == LOOPBACK_DEFAULTS
    assert security.allowed_origins == [
        "http://127.0.0.1:*",
        "http://localhost:*",
        "http://[::1]:*",
    ]


def test_the_variable_adds_the_named_hosts(monkeypatch):
    security = _security(monkeypatch, "my-host.ts.net:8766,other.host")
    assert "my-host.ts.net:8766" in security.allowed_hosts
    assert "other.host" in security.allowed_hosts
    # The loopback defaults stay: this widens what is accepted, it does not
    # replace the list.
    for default in LOOPBACK_DEFAULTS:
        assert default in security.allowed_hosts


def test_an_empty_or_blank_value_changes_nothing(monkeypatch):
    for value in ("", "   ", " , "):
        security = _security(monkeypatch, value)
        assert security.allowed_hosts == LOOPBACK_DEFAULTS, value


def test_origins_follow_the_added_hosts(monkeypatch):
    security = _security(monkeypatch, "my-host.ts.net:8766")
    assert "https://my-host.ts.net:8766" in security.allowed_origins
