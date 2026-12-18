"""`freefall mcp --http` says what is wrong with the address it was given."""

from __future__ import annotations

import pytest

from freefall import mcp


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
