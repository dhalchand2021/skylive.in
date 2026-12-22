import httpx
import pytest

from freefall import catalog


@pytest.mark.parametrize(
    "headers", [{}, {"content-length": "2"}, {"content-length": "invalid"}, {"content-length": "4"}]
)
def test_oversized_catalog_stops_reading(monkeypatch, headers):
    monkeypatch.setattr(catalog, "MAX_BYTES", 3)

    def chunks():
        if headers.get("content-length") == "4":
            pytest.fail("oversized content-length should reject before reading")
        yield b"[]"
        yield b"  "
        pytest.fail("continued reading after exceeding the limit")

    response = httpx.Response(200, headers=headers, content=chunks())
    transport = httpx.MockTransport(lambda request: response)
    with pytest.raises(catalog.CatalogError, match="larger than"):
        catalog.fetch("https://example.org/models", transport)
    assert response.is_closed


def test_catalog_accepts_exact_limit(monkeypatch):
    monkeypatch.setattr(catalog, "MAX_BYTES", 2)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"[]"))
    assert catalog.fetch("https://example.org/models", transport) == []
