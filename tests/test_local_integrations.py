import asyncio
import json

import httpx
import pytest

from freefall.audio import stt
from freefall.audio.local_speech import LocalSpeechError
from freefall.cli import voice_check
from freefall.config import Config
from freefall.providers import get_provider
from freefall.safety.egress import is_local, stt_is_local
from freefall.types import Frame, Message


def test_omlx_uses_its_own_endpoint_model_id_and_key(monkeypatch):
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "other-server")
    monkeypatch.setenv("OMLX_API_KEY", "synthetic-omlx")
    cfg = Config()
    provider = get_provider("omlx:mlx-community/example-vlm", cfg)
    assert provider.vendor == "omlx"
    assert provider.base_url == "http://127.0.0.1:8000/v1"
    assert provider.model == "mlx-community/example-vlm"
    assert provider.headers()["authorization"] == "Bearer synthetic-omlx"
    assert is_local("planner", "omlx:mlx-community/example-vlm", cfg)
    monkeypatch.delenv("OMLX_API_KEY")
    assert "authorization" not in get_provider(provider.name, cfg).headers()


def test_omlx_streams_replies_to_text_and_image(monkeypatch):
    monkeypatch.setenv("FREEFALL_OMLX_BASE_URL", "http://127.0.0.1:8012/v1")
    provider = get_provider("omlx:example-vlm")

    def respond(request):
        assert str(request.url) == "http://127.0.0.1:8012/v1/chat/completions"
        body = json.loads(request.content)
        assert body["model"] == "example-vlm"
        assert body["stream"] is True
        parts = body["messages"][0]["content"]
        assert parts[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        assert parts[1]["text"] == "What is on my screen?"
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"A window"}}]}\n\ndata: [DONE]\n\n')

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            monkeypatch.setattr("freefall.providers._http.client", lambda base_url: client)
            return [
                part async for part in provider.stream(
                    [Message("user", "What is on my screen?")],
                    images=[Frame(b"fixture", width=1, height=1, t=0)],
                )
            ]

    assert asyncio.run(run()) == ["A window"]


def test_fluidvoice_transcribes_loopback_wav_without_cloud_credentials(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "other-server")
    cfg = Config(stt="fluidvoice", stt_language="en")
    backend = stt.make_stt(cfg.stt, cfg)
    assert stt.voice_stays_local(cfg)
    assert stt_is_local(cfg.stt, cfg)

    def respond(request):
        assert request.method == "POST"
        assert str(request.url) == "http://127.0.0.1:47733/v1/audio/transcriptions"
        assert "authorization" not in request.headers
        assert b'name="file"; filename="audio.wav"' in request.content
        assert b'WAVE' in request.content
        assert b'name="response_format"' in request.content
        assert b'name="stream"' not in request.content
        assert b'name="language"' not in request.content
        return httpx.Response(200, json={"text": " Hello "})

    original = httpx.AsyncClient

    def client(**kwargs):
        assert kwargs["trust_env"] is False
        assert kwargs["follow_redirects"] is False
        return original(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    assert asyncio.run(backend.transcribe(b"\0\0" * 480, 24000)) == "Hello"


@pytest.mark.parametrize("text", ["", "   \t\n"])
def test_fluidvoice_accepts_empty_text_as_silence(monkeypatch, text):
    def respond(request):
        return httpx.Response(200, json={"text": text})

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(respond), **kwargs))
    backend = stt.make_stt("fluidvoice", Config())

    assert asyncio.run(backend.transcribe(b"\0\0" * 480, 24000)) == ""


@pytest.mark.parametrize("payload", [{}, {"text": None}, {"text": False}, {"text": 42}, {"text": []}])
def test_fluidvoice_rejects_malformed_text_response(monkeypatch, payload):
    def respond(request):
        return httpx.Response(200, json=payload)

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(respond), **kwargs))
    backend = stt.make_stt("fluidvoice", Config())

    with pytest.raises(LocalSpeechError, match="answer unreadable"):
        asyncio.run(backend.transcribe(b"\0\0" * 480, 24000))


def test_fluidvoice_connection_error_points_to_local_api(monkeypatch):
    original = httpx.AsyncClient

    def refuse(request):
        raise httpx.ConnectError("Connection refused", request=request)

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(refuse), **kwargs))
    backend = stt.make_stt("fluidvoice", Config())

    with pytest.raises(LocalSpeechError, match="Enable Local API in FluidVoice"):
        asyncio.run(backend.transcribe(b"\0\0" * 480, 24000))


def test_fluidvoice_refuses_nonloopback_even_with_cleartext_override(monkeypatch):
    monkeypatch.setenv("FREEFALL_FLUIDVOICE_BASE_URL", "http://192.0.2.1:47733/v1")
    monkeypatch.setenv("FREEFALL_ALLOW_CLEARTEXT", "1")
    with pytest.raises(stt.LocalURLError):
        stt.make_stt("fluidvoice", Config())


def test_fluidvoice_doctor_uses_health_endpoint_without_audio(monkeypatch):
    def respond(request):
        assert request.method == "GET"
        assert str(request.url) == "http://127.0.0.1:47733/v1/health"
        assert not request.content
        return httpx.Response(200, json={"status": "ok"})

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(respond), **kwargs))
    status, fix = voice_check(Config(stt="fluidvoice"))
    assert "audio stays on this Mac: answers" in status
    assert fix is None
