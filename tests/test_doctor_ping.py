"""Exercise provider pings without sending requests."""

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest

from freefall import cli
from freefall.config import Config
from freefall.providers import gemini
from freefall.providers.base import ProviderError


@pytest.fixture
def doctor(monkeypatch, capsys):
    cfg = Config(provider="gemini:selected", decider="local", key_envs={"gemini": ["TEST_GEMINI_KEY"]})
    monkeypatch.setenv("TEST_GEMINI_KEY", "fixture")
    monkeypatch.setattr(cli, "_config_from_args", lambda args: cfg)
    monkeypatch.setattr(cli, "_perm_checks", lambda: [])
    monkeypatch.setattr(cli, "_local_servers", AsyncMock(return_value=[]))
    monkeypatch.setattr(cli, "_port_open", lambda *args: True)
    monkeypatch.setattr(cli, "app_selection", lambda: (None, None))
    for check in ("pointer_check", "voice_check", "chatgpt_plan_check"):
        monkeypatch.setattr(cli, check, lambda cfg: ("ok", None))

    from freefall.capture import displays

    monkeypatch.setattr(displays, "list_displays", lambda: [])
    monkeypatch.setattr(displays, "cursor_position", lambda: (0, 0))

    def run(*args, parts=None, provider="gemini:selected", fail=False):
        cfg.provider = provider
        calls = []

        async def stream(url, **kwargs):
            calls.append(url.split("/models/")[-1].split(":")[0])
            if fail:
                raise ProviderError("model unavailable")
            yield {"candidates": [{"content": {"parts": parts if parts is not None else [{"text": "ok"}]}}]}

        monkeypatch.setattr(gemini, "sse_json", stream)
        assert cli.main(["doctor", *args]) == 0
        return calls, capsys.readouterr().out

    return run


@pytest.mark.parametrize("provider", ["gemini:selected", "google:selected"])
def test_ping_uses_configured_model_even_with_alias(doctor, provider):
    calls, output = doctor("--ping", provider=provider)
    assert calls == ["selected"]
    assert "All good" in output


@pytest.mark.parametrize("parts", [[], [{"text": "  "}], [{"thought": True, "text": "internal"}]])
def test_empty_or_thought_only_reply_is_not_a_success(doctor, parts):
    _, output = doctor("--ping", parts=parts)
    # The adapter may raise its own empty-reply error instead (Gemini does when
    # nothing came back); either way the ping must fail and reach the summary.
    assert "  gemini:selected" in output and "FAIL" in output
    assert "To fix" in output and "All good" not in output


def test_explicit_pings_replace_defaults_and_failures_reach_summary(doctor):
    calls, output = doctor("--ping", "--ping-spec", "gemini:first", "--ping-spec", "google:second", fail=True)
    assert calls == ["first", "second"]
    assert "model unavailable" in output
    assert "To fix" in output and "All good" not in output


def test_plain_doctor_does_not_ping(doctor):
    assert doctor()[0] == []


@pytest.mark.parametrize(("status", "close_error"), [(200, False), (503, False), (503, True)])
def test_ping_closes_the_provider_client_on_its_own_loop(monkeypatch, status, close_error):
    # Both doctor and bench run each ping in a fresh asyncio.run().
    opened, closed = [], []

    def reply(request):
        opened.append(asyncio.get_running_loop())
        return httpx.Response(status, text='data: {"choices":[{"delta":{"content":"ok"}}]}\n\n')

    class Client(httpx.AsyncClient):
        def __init__(self, **kwargs):
            super().__init__(transport=httpx.MockTransport(reply), **kwargs)

        async def aclose(self):
            await super().aclose()
            closed.append(asyncio.get_running_loop())
            if close_error:
                raise httpx.CloseError("connection closed during cleanup")

    monkeypatch.setattr(httpx, "AsyncClient", Client)
    monkeypatch.delenv("FREEFALL_OPENAI_COMPATIBLE_BASE_URL", raising=False)
    cfg = Config(base_urls={"openai-compatible": "http://127.0.0.1:8080/v1"}, key_envs={})
    ok, message = asyncio.run(cli._ping("openai-compatible:fixture", cfg))
    assert ok == (status == 200)
    assert ("first token" if ok else "HTTP 503") in message
    assert len(opened) == 1
    assert closed == opened


@pytest.mark.parametrize("close_error", [None, httpx.CloseError, OSError])
def test_cancelling_a_ping_closes_the_waiting_stream_and_client_before_returning(monkeypatch, close_error):
    reading = asyncio.Event()
    closed = []

    class WaitingBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            reading.set()
            await asyncio.Event().wait()
            yield b""  # No response bytes arrive before cancellation.

        async def aclose(self):
            closed.append(("stream", asyncio.get_running_loop()))

    class Client(httpx.AsyncClient):
        def __init__(self, **kwargs):
            transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=WaitingBody()))
            super().__init__(transport=transport, **kwargs)

        async def aclose(self):
            await super().aclose()
            closed.append(("client", asyncio.get_running_loop()))
            if close_error:
                raise close_error("connection closed during cleanup")

    monkeypatch.setattr(httpx, "AsyncClient", Client)
    monkeypatch.delenv("FREEFALL_OPENAI_COMPATIBLE_BASE_URL", raising=False)
    cfg = Config(base_urls={"openai-compatible": "http://127.0.0.1:8080/v1"}, key_envs={})

    async def run():
        loop = asyncio.get_running_loop()
        ping = asyncio.create_task(cli._ping("openai-compatible:fixture", cfg))
        async with asyncio.timeout(5):
            await reading.wait()
            ping.cancel()
            with pytest.raises(asyncio.CancelledError):
                await ping
        assert closed == [("stream", loop), ("client", loop)]

    asyncio.run(run())


def test_shared_key_does_not_turn_a_text_ping_into_a_live_session(monkeypatch):
    cfg = Config(provider="gemini-live:voice", key_envs={"gemini": ["TEST_GEMINI_KEY"]})
    monkeypatch.setenv("TEST_GEMINI_KEY", "fixture")
    assert cli._ping_specs(cfg) == [cli.DEFAULT_PING_MODELS["gemini"]]


def test_only_selected_adapter_replaces_its_default(monkeypatch):
    cfg = Config(provider="claude:chosen", key_envs={"anthropic": ["TEST_A"], "gemini": ["TEST_G"]})
    monkeypatch.setenv("TEST_A", "fixture")
    monkeypatch.setenv("TEST_G", "fixture")
    assert cli._ping_specs(cfg) == ["claude:chosen", cli.DEFAULT_PING_MODELS["gemini"]]
    monkeypatch.delenv("TEST_A")
    assert cli._ping_specs(cfg) == [cli.DEFAULT_PING_MODELS["gemini"]]
