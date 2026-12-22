"""post_json wraps non-JSON 2xx replies in ProviderError (public #2073)."""

import asyncio

import httpx
import pytest

from freefall.providers import _http
from freefall.providers.base import ProviderError

URL = "https://api.example.invalid/v1/chat"


def call_post(monkeypatch, response: httpx.Response):
    async def go():
        transport = httpx.MockTransport(lambda _: response)
        async with httpx.AsyncClient(transport=transport) as c:
            monkeypatch.setattr(_http, "client", lambda base_url="": c)
            return await _http.post_json(URL, headers={}, payload={"ok": True})

    return asyncio.run(go())


@pytest.mark.parametrize(
    ("status", "content", "content_type", "expected_type"),
    [
        (200, b"<html><body>Sign in</body></html>", "text/html; charset=utf-8", "text/html"),
        (200, b'{"partial": ', "application/json", "application/json"),
        (204, b"", None, "no content type"),
        (200, b"\xff\x80", "application/octet-stream", "application/octet-stream"),
    ],
)
def test_non_json_2xx_raises_provider_error_with_host_and_status(
    monkeypatch, status, content, content_type, expected_type
):
    headers = {"content-type": content_type} if content_type is not None else {}
    with pytest.raises(ProviderError) as exc_info:
        call_post(monkeypatch, httpx.Response(status, content=content, headers=headers))
    exc = exc_info.value
    assert exc.status == status
    assert f"HTTP {status}" in str(exc)
    assert "api.example.invalid" in str(exc)
    assert expected_type in str(exc)


def test_valid_json_object_and_429_retry_after_still_work(monkeypatch):
    assert call_post(monkeypatch, httpx.Response(200, json={"ok": 1})) == {"ok": 1}

    with pytest.raises(ProviderError) as exc_info:
        call_post(
            monkeypatch,
            httpx.Response(429, json={"error": {"message": "slow down"}}, headers={"retry-after": "2"}),
        )
    assert exc_info.value.status == 429
    assert exc_info.value.retry_after == 2.0
