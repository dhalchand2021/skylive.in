"""Connection reuse across spoken requests (_http.KEEPALIVE_S)."""

import asyncio

from freefall.providers import _http


def test_pooled_client_keeps_idle_connections_past_a_pause():
    async def go():
        c = _http.client("https://example.invalid/v1")
        try:
            return c._transport._pool._keepalive_expiry
        finally:
            await _http.aclose_all()

    assert asyncio.run(go()) == _http.KEEPALIVE_S > 5
