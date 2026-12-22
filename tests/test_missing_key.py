"""A model that needs an API key says so up front, as the `missing_key` error."""

import asyncio

import pytest
from test_firstrun import _session

from freefall.config import Config
from freefall.server.dispatch import MissingKey


def test_missing_key_is_raised_before_any_work(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    async def run():
        async with _session(Config(provider="openai:gpt-4o", decider="local"), "dry-run") as (_, s):
            with pytest.raises(MissingKey) as e:
                await s.call("run_task", text="write a long poem about my cat")
            assert "OPENAI_API_KEY" in str(e.value)
            assert s.job is None

    asyncio.run(run())


def test_a_keyless_provider_is_not_blocked(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    async def run():
        async with _session(Config(provider="fake:demo", decider="local"), "dry-run") as (_, s):
            s.require_key("fake:demo")  # no key needed: must not raise

    asyncio.run(run())


def test_a_custom_endpoint_is_not_blocked(monkeypatch):
    """A custom base URL (a gateway) may hold its own credentials or need
    none; the brain sends the request and the gateway's 401 is the answer."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    async def run():
        gateway = Config(provider="openai:gpt-4o", decider="local",
                         base_urls={"openai": "http://127.0.0.1:9/v1"})
        async with _session(gateway, "dry-run") as (_, s):
            s.require_key("openai:gpt-4o")  # must not raise
        # The company's own API still refuses before anything is sent.
        stock = Config(provider="openai:gpt-4o", decider="local")
        async with _session(stock, "dry-run") as (_, s):
            with pytest.raises(MissingKey):
                s.require_key("openai:gpt-4o")

    asyncio.run(run())
