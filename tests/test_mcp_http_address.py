"""`freefall mcp --http` says what is wrong with the address it was given.

Saying it is two halves: the message has to name what a good address looks
like, and it has to reach the person as an error rather than as the last line
of a traceback. `cli.main` catches `ConfigError` and nothing else, so a bare
`ValueError` from `run` escaped the function, printed a stack and exited 1 as
though the program had crashed rather than been handed something it does not
take. `ConfigError` subclasses `ValueError`, so nothing that caught the old
exception stops catching it.
"""

from __future__ import annotations

import pytest

from freefall import cli, mcp
from freefall.config import ConfigError


@pytest.mark.parametrize(
    "value",
    [
        "8766",  # the port alone, which is what the metavar's second half looks like
        "127.0.0.1",  # the host alone
        "localhost",
        ":",
        "127.0.0.1:",
        ":8766",
        "127.0.0.1:http",
        "127.0.0.1:0",
        "127.0.0.1:70000",
        "127.0.0.1:-1",
    ],
)
def test_a_bad_address_explains_itself(value: str) -> None:
    with pytest.raises(ValueError) as e:
        mcp.run(value)
    message = str(e.value)
    assert "unpack" not in message, f"{value!r} raised the raw unpack error: {message}"
    assert "127.0.0.1" in message, f"{value!r} does not say what is wanted: {message}"


def test_a_non_loopback_host_is_still_refused() -> None:
    # The control: this was always refused and the wording is unchanged.
    with pytest.raises(ValueError, match="127.0.0.1"):
        mcp.run("0.0.0.0:8766")


def _no_server(monkeypatch):
    """A stub for everything `run` reaches after the address is accepted, so
    no test here can bind a port or touch the network. It fails the test if it
    is called, which is what makes the exit code mean the address was refused
    and not that the server failed to come up."""
    started: list[str] = []

    def no_build(*args, **kwargs):
        started.append("build")
        raise AssertionError("the server was started for an address that should have been refused")

    def no_run(coro=None, *args, **kwargs):
        # Close the coroutine `run` already built, or the stub trades a bound
        # port for a "coroutine was never awaited" warning.
        if coro is not None and hasattr(coro, "close"):
            coro.close()
        started.append("run")
        raise AssertionError("the server was started for an address that should have been refused")

    monkeypatch.setattr(mcp, "build", no_build)
    monkeypatch.setattr(mcp.asyncio, "run", no_run)
    return started


BAD = [
    ("8766", "the port alone"),
    ("127.0.0.1", "the host alone"),
    ("localhost:8766", "a name rather than the address"),
    ("0.0.0.0:8766", "a host that is not loopback"),
    ("127.0.0.1:", "a colon and no port"),
    ("127.0.0.1:http", "a service name"),
    ("127.0.0.1: 8766", "a space before the port"),
    ("127.0.0.1:8766 ", "a space after it"),
    ("127.0.0.1:87_66", "an underscore int would accept"),
    ("127.0.0.1:0x20", "hex"),
    ("127.0.0.1:+8766", "a sign int would accept"),
    ("127.0.0.1:0", "port zero"),
    ("127.0.0.1:-1", "a negative port"),
    ("127.0.0.1:70000", "past the port range"),
    ("127.0.0.1:99999999999999999999", "a port longer than any int"),
]


@pytest.mark.parametrize("value,why", BAD, ids=[why for _, why in BAD])
def test_the_cli_refuses_a_bad_address_with_one_message_and_exit_2(monkeypatch, capsys, value, why) -> None:
    _no_server(monkeypatch)
    assert cli.main(["mcp", "--http", value]) == 2
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 1, f"{why}: {err}"
    assert err[0].startswith("error: MCP HTTP requires 127.0.0.1:<port>"), err[0]
    assert repr(value) in err[0], err[0]
    assert "Traceback" not in err[0] and "unpack" not in err[0], err[0]


@pytest.mark.parametrize("value,why", BAD, ids=[why for _, why in BAD])
def test_no_bad_address_reaches_int(value, why) -> None:
    """Every one of those is refused before `int(port)` is reached. Two
    reasons, and `isdigit` covers both. A port `int` rejects, such as `http`,
    would have raised "invalid literal for int() with base 10", which says
    nothing about what the flag wants. A port `int` quietly accepts is worse:
    `int("87_66")`, `int("+8766")` and `int(" 8766")` are all 8766, so the
    server would have bound a port the person did not type and reported
    success."""
    with pytest.raises(ConfigError, match="MCP HTTP requires 127.0.0.1:<port>"):
        mcp.run(value)


def test_a_good_address_gets_past_the_check(monkeypatch) -> None:
    """The control for the stub itself: with the server stubbed out, a valid
    address raises the stub's own AssertionError, so the tests above prove the
    address was refused rather than that nothing ever starts."""
    _no_server(monkeypatch)
    with pytest.raises(AssertionError, match="the server was started"):
        mcp.run("127.0.0.1:8766")


def test_no_flag_at_all_is_still_stdio(monkeypatch) -> None:
    """The other control: an omitted `--http` takes the stdio path, which is
    separate from everything here. The empty-string spellings belong to the
    parser proposals, so nothing about them is asserted."""
    taken: list[str] = []
    monkeypatch.setattr(mcp, "build", lambda *a, **k: type("S", (), {"run": lambda self: taken.append("stdio")})())
    monkeypatch.setattr(mcp.asyncio, "run", lambda *a, **k: taken.append("http"))
    assert cli.main(["mcp"]) == 0
    assert taken == ["stdio"]
