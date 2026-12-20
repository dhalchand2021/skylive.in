"""Pooled HTTP clients pick up a changed proxy route (#980)."""

from __future__ import annotations

import asyncio

from freefall.providers import _http


def test_remote_pool_follows_proxy_env_changes(monkeypatch):
    """Same base URL, new http_proxy -> a fresh client on the new route; the
    route is part of the pool key, so the stale pool is never reused."""
    async def main():
        _http._clients.clear()
        base = "https://api.example.invalid/v1"
        monkeypatch.delenv("http_proxy", raising=False)
        monkeypatch.delenv("HTTP_PROXY", raising=False)
        first = _http.client(base)
        assert _http.client(base) is first  # stable while settings are stable
        monkeypatch.setenv("http_proxy", "http://proxy-a.invalid:8080")
        second = _http.client(base)
        assert second is not first
        assert _http.client(base) is second
        monkeypatch.setenv("http_proxy", "http://proxy-b.invalid:8080")
        third = _http.client(base)
        assert third is not second and third is not first
        await _http.aclose_all()
        for stale in (first, second, third):
            assert stale.is_closed

    asyncio.run(main())


def test_loopback_pool_ignores_proxy_env(monkeypatch):
    """Loopback clients pass trust_env=False, so their route stays empty and
    one pool is reused across proxy changes (no churn for local models)."""
    async def main():
        _http._clients.clear()
        base = "http://127.0.0.1:11434/v1"
        monkeypatch.delenv("http_proxy", raising=False)
        first = _http.client(base)
        monkeypatch.setenv("http_proxy", "http://proxy-a.invalid:8080")
        assert _http.client(base) is first
        assert _http._proxy_route(base) == ()
        await _http.aclose_all()

    asyncio.run(main())
