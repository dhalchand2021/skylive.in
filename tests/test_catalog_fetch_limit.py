"""Catalog fetch enforces its 16 MB limit while streaming (public #2072)."""

import httpx
import pytest

from freefall import catalog
from freefall.catalog import MAX_BYTES, CatalogError

URL = "https://catalog.example/models"


class CountingStream(httpx.SyncByteStream):
    def __init__(self, chunks: list[bytes]):
        self._chunks = chunks
        self.read = 0

    def __iter__(self):
        for chunk in self._chunks:
            self.read += 1
            yield chunk


def test_exact_limit_json_is_accepted():
    prefix = b'{"data": [{"id": "'
    suffix = b'"}]}'
    pad = MAX_BYTES - len(prefix) - len(suffix)
    stream = CountingStream([prefix, b"a" * pad, suffix])
    transport = httpx.MockTransport(
        lambda _: httpx.Response(200, headers={"content-length": str(MAX_BYTES)}, stream=stream)
    )
    body = catalog.fetch(URL, transport=transport)
    assert len(body["data"][0]["id"]) == pad
    assert stream.read == 3


def test_streaming_body_past_limit_aborts_before_reading_tail():
    meg = b"a" * (1024 * 1024)
    chunks = [meg] * 16 + [b"x", b"tail-never-read" * 10]
    stream = CountingStream(chunks)
    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=stream))
    with pytest.raises(CatalogError, match="larger than 16 MB"):
        catalog.fetch(URL, transport=transport)
    assert stream.read == 17  # stopped on the 1-byte overflow; tail chunk never read


def test_declared_content_length_over_limit_rejects_without_reading_body():
    stream = CountingStream([b"never-read"])
    transport = httpx.MockTransport(
        lambda _: httpx.Response(200, headers={"content-length": str(MAX_BYTES + 1)}, stream=stream)
    )
    with pytest.raises(CatalogError, match="larger than 16 MB"):
        catalog.fetch(URL, transport=transport)
    assert stream.read == 0


@pytest.mark.parametrize("bad_cl", ["not-a-number", "-5", "10, 10", ""])
def test_malformed_content_length_falls_back_to_streaming_check(bad_cl):
    stream = CountingStream([b'{"data": []}'])
    transport = httpx.MockTransport(lambda _: httpx.Response(200, headers={"content-length": bad_cl}, stream=stream))
    assert catalog.fetch(URL, transport=transport) == {"data": []}
    assert stream.read == 1


def test_http_error_does_not_read_body():
    stream = CountingStream([b"one", b"two", b"three"])
    transport = httpx.MockTransport(lambda _: httpx.Response(503, stream=stream))
    with pytest.raises(CatalogError, match="HTTP 503 from catalog.example"):
        catalog.fetch(URL, transport=transport)
    assert stream.read == 0


@pytest.mark.parametrize("raw", [b"<html>login</html>", b"\xff\x80"])
def test_non_json_or_bad_utf8_raises_catalog_error(raw):
    transport = httpx.MockTransport(lambda _: httpx.Response(200, content=raw))
    with pytest.raises(CatalogError, match="is not JSON"):
        catalog.fetch(URL, transport=transport)
