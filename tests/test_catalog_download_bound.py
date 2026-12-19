"""MAX_BYTES has to bound what is allocated, not just what is parsed.

`fetch` read the whole body with `c.get(url)` and only then asked
`len(resp.content) > MAX_BYTES`, so the 16 MB cap was checked after the
bytes were already in memory. `base_url` is configurable, so the endpoint is
not always the vendor's, and a redirect is refused but a large body was not.
"""

from __future__ import annotations

import json
import tracemalloc

import httpx
import pytest

from freefall.catalog import MAX_BYTES, CatalogError, fetch

CHUNK = 64 * 1024
OVERSIZE = 64 * 1024 * 1024  # four times the cap
URL = "https://example.invalid/models"


class _Lazy(httpx.SyncByteStream):
    """Generates the body a chunk at a time, so the test holds 64 KB of it."""

    def __init__(self, total: int) -> None:
        self.total = total

    def __iter__(self):
        block = b"a" * CHUNK
        sent = 0
        while sent < self.total:
            sent += CHUNK
            yield block


class _Transport(httpx.BaseTransport):
    def __init__(self, total: int, status: int = 200) -> None:
        self.total, self.status = total, status

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            self.status, headers={"content-type": "application/json"}, stream=_Lazy(self.total)
        )


def _peak_mb(fn) -> float:
    tracemalloc.start()
    try:
        base = tracemalloc.get_traced_memory()[0]
        fn()
        return (tracemalloc.get_traced_memory()[1] - base) / 2**20
    finally:
        tracemalloc.stop()


def test_an_oversized_body_is_not_read_into_memory() -> None:
    def call() -> None:
        with pytest.raises(CatalogError, match="larger than 16 MB"):
            fetch(URL, transport=_Transport(OVERSIZE))

    peak = _peak_mb(call)
    # The cap plus a chunk or two, not the whole body. Generous bound so this
    # is not a timing test: the point is 16 MB versus 64 MB.
    assert peak < (MAX_BYTES / 2**20) * 2, f"read {peak:.1f} MB of a {OVERSIZE // 2**20} MB body"


def test_the_oversize_message_is_unchanged() -> None:
    with pytest.raises(CatalogError) as caught:
        fetch(URL, transport=_Transport(OVERSIZE))
    assert str(caught.value) == "catalog from example.invalid is larger than 16 MB"


def test_a_body_under_the_cap_still_parses() -> None:
    # The control: an ordinary catalog comes back as before.
    payload = {"data": [{"id": "a/b", "name": "B"}]}
    body = json.dumps(payload).encode()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body, headers={"content-type": "application/json"})

    assert fetch(URL, transport=httpx.MockTransport(handler)) == payload


def test_an_error_status_is_still_reported_without_reading_the_body() -> None:
    # The control, and the reason the status check stays above the read.
    def call() -> None:
        with pytest.raises(CatalogError, match="HTTP 500 from example.invalid"):
            fetch(URL, transport=_Transport(OVERSIZE, status=500))

    assert _peak_mb(call) < (MAX_BYTES / 2**20) * 2


def test_a_body_that_is_not_json_is_still_reported() -> None:
    # The control: the parse failure keeps its own message.
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>nope</html>")

    with pytest.raises(CatalogError, match="is not JSON"):
        fetch(URL, transport=httpx.MockTransport(handler))
