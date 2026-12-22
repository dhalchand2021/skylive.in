import asyncio
import json

import httpx
import pytest

from freefall.providers import _http
from freefall.providers.base import Message, ProviderError
from freefall.providers.openai_compatible import OpenAICompatibleProvider
from freefall.types import Frame


def collect(monkeypatch, events):
    async def run():
        body = "".join("data: " + json.dumps(event) + "\n\n" for event in events)
        body += "data: [DONE]\n\n"
        transport = httpx.MockTransport(lambda _: httpx.Response(200, text=body))
        async with httpx.AsyncClient(transport=transport) as client:
            monkeypatch.setattr(_http, "client", lambda _: client)
            provider = OpenAICompatibleProvider("test", None, "http://example.invalid/v1")
            return [
                chunk async for chunk in provider.stream(
                    [Message("user", "Describe the image as JSON")],
                    images=[Frame(b"synthetic", 1, 1, 0.0)],
                )
            ]

    return asyncio.run(run())


def test_vision_json_text_is_preserved_across_chunks(monkeypatch):
    events = [
        {"choices": [{"delta": {"content": "```json\n{\"objects\":"}}]},
        {"choices": [{"delta": {"content": " []}\n```"}}]},
        {"choices": [], "usage": {"prompt_tokens": 2, "completion_tokens": 3}},
    ]
    assert "".join(collect(monkeypatch, events)) == "```json\n{\"objects\": []}\n```"


@pytest.mark.parametrize(
    "event",
    [
        {"choices": {}},
        {"choices": [None]},
        {"choices": [{"delta": []}]},
        {"choices": [{"delta": {"content": ["unexpected"]}}]},
        {"usage": []},
    ],
)
def test_invalid_stream_shapes_raise_provider_error(monkeypatch, event):
    with pytest.raises(ProviderError, match="invalid stream"):
        collect(monkeypatch, [event])


def test_ollama_cuda_crash_reports_cpu_fallback_hint(monkeypatch):
    async def run():
        err_body = b'{"error":{"message":"llama-server process has terminated: CUDA error: shared object initialization failed"}}'
        transport = httpx.MockTransport(lambda _: httpx.Response(500, content=err_body))
        async with httpx.AsyncClient(transport=transport) as client:
            monkeypatch.setattr(_http, "client", lambda _: client)
            provider = OpenAICompatibleProvider(
                "qwen2.5vl:7b", None, "http://localhost:11434/v1", vendor="ollama"
            )
            with pytest.raises(ProviderError, match="OLLAMA_NUM_GPU=0"):
                async for _ in provider.stream([Message("user", "hi")]):
                    pass

    asyncio.run(run())


def test_ollama_text_only_models_disable_screen_images():
    text = OpenAICompatibleProvider("qwen2.5:7b", None, "http://localhost:11434/v1", vendor="ollama")
    vision = OpenAICompatibleProvider("qwen2.5vl:7b", None, "http://localhost:11434/v1", vendor="ollama")
    remote = OpenAICompatibleProvider("text-model", None, "http://example.invalid/v1")

    assert text.supports_images is False
    assert vision.supports_images is True
    assert remote.supports_images is True
