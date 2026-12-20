"""Offline tests for Qwen/Doubao/Groq STT, Qwen Live fixes (#1184, #1254, #2486, #1339, #714),
and speech setting/runtime error handling (#1459, #2533).

No network calls, no real audio devices, synthetic placeholder keys only.
"""

from __future__ import annotations

import asyncio
import base64
import json
import random
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from PIL import Image

from freefall.audio import local_speech
from freefall.audio import stt as stt_mod
from freefall.audio.stt import (
    ArkTranscription,
    AudioTooLong,
    LocalURLError,
    MissingSTTKey,
    OpenAITranscription,
    QwenTranscription,
    loopback_url,
    make_stt,
)
from freefall.cli import main, voice_check
from freefall.config import Config, realtime_ws_url
from freefall.live import make_backend
from freefall.live.agent import LiveAgent
from freefall.live.base import resample_pcm16
from freefall.live.openai import OpenAIRealtimeBackend
from freefall.live.qwen import MAX_JPEG_BYTES, QwenOmniBackend
from freefall.providers import get_provider
from freefall.providers.base import Message
from freefall.server.session import Session
from freefall.types import Frame

TEST_KEY = "test-placeholder-key"
VOICED = b"\x00\x10\x00\xf0" * 800


def _fake_http_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# ------------------------------------------------------------------ Qwen / Doubao / Groq STT


def test_qwen_asr_transcribes_with_data_uri_and_asr_options(monkeypatch):
    monkeypatch.setenv("DASHSCOPE_API_KEY", TEST_KEY)
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "  打开设置  "}}]})

    async def run():
        async with _fake_http_client(handler) as c:
            monkeypatch.setattr(stt_mod, "client", lambda _: c)
            cfg = Config(stt="qwen:qwen3-asr-flash", stt_language="zh-CN")
            rec = make_stt(cfg.stt, cfg)
            assert isinstance(rec, QwenTranscription)
            assert rec.is_asr_model
            return await rec.transcribe(VOICED, 24000)

    assert asyncio.run(run()) == "打开设置"
    assert captured["url"] == "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
    assert captured["auth"] == f"Bearer {TEST_KEY}"
    body = captured["body"]
    assert body["model"] == "qwen3-asr-flash"
    assert body["stream"] is False
    assert body["asr_options"] == {"enable_itn": True, "language": "zh"}
    part = body["messages"][0]["content"][0]
    assert part["type"] == "input_audio"
    assert part["input_audio"]["data"].startswith("data:audio/wav;base64,UklGR")


def test_qwen_omni_disables_thinking_and_handles_list_content(monkeypatch):
    monkeypatch.setenv("FREEFALL_STT_API_KEY", TEST_KEY)
    monkeypatch.setenv(
        "FREEFALL_STT_BASE_URL", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions"
    )
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": [
                                {"type": "text", "text": "hello "},
                                {"type": "text", "text": "world"},
                            ]
                        }
                    }
                ]
            },
        )

    async def run():
        async with _fake_http_client(handler) as c:
            monkeypatch.setattr(stt_mod, "client", lambda _: c)
            rec = make_stt("dashscope:qwen3-omni-flash", Config(stt_language="en"))
            assert isinstance(rec, QwenTranscription)
            assert not rec.is_asr_model
            return await rec.transcribe(VOICED, 16000)

    assert asyncio.run(run()) == "hello world"
    assert captured["url"] == "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions"
    assert captured["body"]["enable_thinking"] is False
    assert "English" in captured["body"]["messages"][0]["content"]


def test_qwen_stt_errors_and_guards(monkeypatch):
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    monkeypatch.delenv("FREEFALL_STT_API_KEY", raising=False)
    rec = make_stt("qwen:", Config())
    assert isinstance(rec, QwenTranscription)
    assert rec.model == QwenTranscription.DEFAULT_MODEL
    assert rec.key_missing
    with pytest.raises(MissingSTTKey) as exc:
        asyncio.run(rec.transcribe(VOICED, 16000))
    assert exc.value.vendor_label == "Qwen"

    monkeypatch.setenv("DASHSCOPE_API_KEY", TEST_KEY)
    rec = make_stt("qwen:qwen3-asr-flash", Config())
    # Empty / odd PCM returns "" without touching HTTP.
    assert asyncio.run(rec.transcribe(b"", 16000)) == ""
    assert asyncio.run(rec.transcribe(b"\x00", 16000)) == ""
    # Audio over MAX_SECONDS raises AudioTooLong before upload.
    too_long = b"\x00\x00" * (16000 * 181)
    with pytest.raises(AudioTooLong) as long_exc:
        asyncio.run(rec.transcribe(too_long, 16000))
    assert long_exc.value.vendor_label == "Qwen"

    # Redirect, non-JSON 200, and JSON error payloads all fail cleanly.
    for resp in (
        httpx.Response(302, headers={"location": "https://other.invalid"}),
        httpx.Response(200, content=b"<html>oops</html>"),
        httpx.Response(200, json={"error": {"message": "bad audio"}}),
    ):

        async def call(r=resp):
            async with _fake_http_client(lambda _: r) as c:
                monkeypatch.setattr(stt_mod, "client", lambda _: c)
                return await rec.transcribe(VOICED, 16000)

        with pytest.raises(RuntimeError):
            asyncio.run(call())


def test_doubao_and_ark_stt_honor_dedicated_stt_overrides(monkeypatch):
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    monkeypatch.setenv("FREEFALL_STT_API_KEY", TEST_KEY)
    monkeypatch.setenv("FREEFALL_STT_BASE_URL", "https://ark-proxy.example.com/api/v3/responses")

    rec = make_stt("doubao:", Config())
    assert isinstance(rec, ArkTranscription)
    assert rec.name == "doubao:doubao-seed-2-2-turbo-261215"
    assert not rec.key_missing
    assert rec.provider.base_url == "https://ark-proxy.example.com/api/v3"
    assert rec.provider._key == TEST_KEY

    line, fix = voice_check(Config(stt="doubao:doubao-seed-2-2-turbo-261215"))
    assert fix is None
    assert "ark-proxy.example.com" in line


def test_groq_stt_defaults_and_qwen_planner_think_off(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", TEST_KEY)
    monkeypatch.delenv("FREEFALL_STT_API_KEY", raising=False)
    monkeypatch.delenv("FREEFALL_STT_BASE_URL", raising=False)
    rec = make_stt("groq:whisper-large-v3-turbo", Config())
    assert isinstance(rec, OpenAITranscription)
    assert rec.base_url == "https://api.groq.com/openai/v1"
    assert not rec.key_missing

    monkeypatch.setenv("DASHSCOPE_API_KEY", TEST_KEY)
    planner = get_provider("qwen:qwen3.7-flash", Config())
    payload = planner.payload([Message("user", "hi")], [], 200)
    assert payload["enable_thinking"] is False


def test_custom_openapi_key_env_priority_and_redaction(monkeypatch):
    from freefall import redact

    custom_secret = "test-custom-key-" + "0" * 10
    compat_secret = "test-compat-key-" + "0" * 10
    monkeypatch.delenv("CUSTOM_OPENAPI_KEY", raising=False)
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", compat_secret)
    assert Config().api_key("openai-compatible") == compat_secret

    monkeypatch.setenv("CUSTOM_OPENAPI_KEY", custom_secret)
    assert Config().api_key("openai-compatible") == custom_secret
    assert Config().api_key_source("openai-compatible") == "CUSTOM_OPENAPI_KEY"
    assert custom_secret not in redact.redact(f"provider echoed {custom_secret}")


# ------------------------------------------------------------------ Qwen Live PRs (#1184, #1254, #2486, #1339, #714)


def test_qwen_live_decodes_qwen_delta_events_and_skips_cancelled_and_bad_b64():
    async def run():
        backend = QwenOmniBackend(api_key="fake")
        pcm = b"\x01\x02\x03\x04"
        messages = [
            json.dumps({"type": "response.text.delta", "response_id": "r1", "delta": "hi "}),
            json.dumps({"type": "response.audio_transcript.delta", "response_id": "r1", "delta": "there"}),
            json.dumps({"type": "response.audio.delta", "response_id": "r1", "delta": base64.b64encode(pcm).decode()}),
            json.dumps({"type": "response.audio.delta", "response_id": "r1", "delta": "%%%not-base64%%%"}),
            json.dumps({"type": "response.done", "response": {"id": "r2", "status": "cancelled"}}),
            json.dumps({"type": "response.text.delta", "response_id": "r2", "delta": "stale"}),
            json.dumps({"type": "response.audio.delta", "response_id": "r2", "delta": base64.b64encode(pcm).decode()}),
        ]
        it = iter(messages)

        async def recv():
            try:
                return next(it)
            except StopIteration:
                from websockets.exceptions import ConnectionClosedOK

                raise ConnectionClosedOK(None, None) from None

        backend._ws = SimpleNamespace(recv=recv)
        got = [ev async for ev in backend.events()]
        texts = [ev.text for ev in got if ev.kind == "transcript_out"]
        audios = [ev.audio for ev in got if ev.kind == "audio_out"]
        assert texts == ["hi ", "there"]
        assert audios == [pcm]
        assert any(ev.kind == "interrupted" for ev in got)

    asyncio.run(run())


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("qwen:fixture", "qwen:fixture"),
        ("dashscope:fixture", "qwen:fixture"),
        ("qwen-omni", "qwen:qwen3.8-omni-flash-realtime"),
        ("openai-realtime:fixture", "openai-realtime:fixture"),
    ],
)
def test_qwen_live_provider_name_is_reusable(spec, expected):
    cfg = SimpleNamespace(api_key=lambda _: "fixture", base_url=lambda _: "https://live.invalid")
    backend = make_backend(spec, cfg)
    restarted = make_backend(backend.name, cfg)
    assert restarted.name == backend.name == expected
    assert type(restarted) is type(backend)
    assert restarted.model == backend.model


def test_realtime_ws_url_maps_scheme_and_encodes_model():
    assert (
        realtime_ws_url("HTTP://127.0.0.1:8080/v1/", "org/my model")
        == "ws://127.0.0.1:8080/v1/realtime?model=org%2Fmy+model"
    )
    assert (
        realtime_ws_url("HTTPS://dashscope-intl.aliyuncs.com/api-ws/v1", "qwen3.8-omni-flash-realtime")
        == "wss://dashscope-intl.aliyuncs.com/api-ws/v1/realtime?model=qwen3.8-omni-flash-realtime"
    )
    b = OpenAIRealtimeBackend("a/b", api_key="fake", base_url="http://127.0.0.1:9000/v1")
    assert b.url() == "ws://127.0.0.1:9000/v1/realtime?model=a%2Fb"
    q = QwenOmniBackend("qwen/test", api_key="fake", base_url="http://127.0.0.1:9000/api-ws/v1")
    assert q.url() == "ws://127.0.0.1:9000/api-ws/v1/realtime?model=qwen%2Ftest"


def _screen(size=(1280, 720), *, busy=True) -> Frame:
    im = Image.new("RGB", size, "blue")
    if busy:
        im.frombytes(random.Random(42).randbytes(3 * size[0] * size[1]))
    data = BytesIO()
    im.save(data, format="JPEG", quality=70)
    return Frame(data.getvalue(), *size, t=0, seq=1)


def test_qwen_live_waits_for_audio_and_fits_jpeg_within_256kb(monkeypatch):
    class _End(Exception):
        pass

    async def pump(backend, frame, held=lambda f: False):
        ring = SimpleNamespace(newest=lambda: frame, wait_for=AsyncMock(side_effect=[frame, _End]))
        session = SimpleNamespace(ring=ring, clock=SimpleNamespace(now=lambda: 1.0), frame_hold=held)
        agent = LiveAgent(session, backend, None, None)
        try:
            await agent._frames()
        except _End:
            pass
        return agent

    async def run():
        b = QwenOmniBackend(api_key="fake")
        b._ws = AsyncMock()
        small = _screen((32, 24), busy=False)
        oversize_dim = _screen((1920, 1081), busy=False)
        busy = _screen((1280, 720), busy=True)
        assert len(busy.jpeg) > MAX_JPEG_BYTES

        decode = Mock(wraps=Image.open)
        monkeypatch.setattr(Image, "open", decode)

        # Before audio: frame is skipped without decoding.
        assert (await pump(b, small)).metrics.frames_skipped == 1
        decode.assert_not_called()

        # Non-empty audio enables images; oversized dimensions still skip before decode.
        await b.send_audio(bytes(960), 16000)
        assert (await pump(b, oversize_dim)).metrics.frames_skipped == 1
        decode.assert_not_called()

        # Busy 1280x720 frame is recompressed <= 256 KB base64 while keeping dimensions.
        agent = await pump(b, busy)
        assert agent.metrics.frames_sent == b.frames_sent == 1
        ev = json.loads(b._ws.send.await_args.args[0])
        assert ev["type"] == "input_image_buffer.append"
        assert len(ev["image"]) <= 256_000
        with Image.open(BytesIO(base64.b64decode(ev["image"], validate=True))) as im:
            assert im.format == "JPEG" and im.size == (1280, 720)

        # Held frame after encoding is not sent.
        b._ws.send.reset_mock()
        agent2 = await pump(b, small, held=lambda _: True)
        assert agent2.metrics.frames_skipped == 1
        b._ws.send.assert_not_awaited()

        # Close resets audio gate.
        await b.close()
        assert not b._audio_started

    asyncio.run(run())


def test_resample_24k_to_16k_matches_linear_reference():
    import array

    def reference(pcm: bytes) -> bytes:
        n = len(pcm) // 2
        a = array.array("h")
        a.frombytes(pcm[: n * 2])
        m = max(1, int(n * 16_000 / 24_000))
        out = array.array("h", [0]) * m
        ratio = 24_000 / 16_000
        for i in range(m):
            x = i * ratio
            j = int(x)
            f = x - j
            s0 = a[j] if j < n else a[-1]
            s1 = a[j + 1] if j + 1 < n else s0
            out[i] = int(s0 + (s1 - s0) * f)
        return out.tobytes()

    rng = random.Random(7)
    for count in (1, 2, 3, 4, 5, 6, 960):
        samples = array.array("h", (rng.randint(-32768, 32767) for _ in range(count)))
        raw = samples.tobytes()
        assert resample_pcm16(raw, 24_000, 16_000) == reference(raw)
    # Zero silence preserves exact length.
    assert resample_pcm16(bytes(2 * 960), 24_000, 16_000) == bytes(2 * 640)


# ------------------------------------------------------------------ Speech setting & runtime checks (#1459, #2533)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8080/v1",
        "http://192.168.1.9:8080/v1",
        "https://user:pw@127.0.0.1:8080/v1",
        "ftp://127.0.0.1:8080/v1",
    ],
)
def test_bad_local_speech_url_is_named_in_overlay(url):
    with pytest.raises(LocalURLError) as refused:
        loopback_url(url)

    async def run():
        s = Session(Config(stt="whisper-local", base_urls={"whisper-local": url}))
        s.emit = AsyncMock()
        await s.listen(VOICED)
        return s

    s = asyncio.run(run())
    s.emit.assert_awaited_once_with("error", code="audio", message="Local speech URL must be 127.0.0.1.")
    assert s.last_error == str(refused.value)


def test_unknown_speech_vendor_is_named_in_overlay():
    async def run():
        s = Session(Config(stt="opnai:whisper-1"))
        s.emit = AsyncMock()
        await s.listen(VOICED)
        return s

    s = asyncio.run(run())
    s.emit.assert_awaited_once_with("error", code="audio", message="Speech setting invalid. See Settings.")
    assert "unknown STT" in s.last_error


@pytest.mark.parametrize(
    ("module", "error"), [("numpy", ImportError), ("onnx_asr", RuntimeError), ("onnxruntime", OSError)]
)
def test_unloadable_local_speech_runtime_is_not_ready(monkeypatch, module, error, capsys):
    monkeypatch.setattr(local_speech, "python_supported", lambda: True)
    monkeypatch.setattr(local_speech, "installed", lambda spec: spec == "whisper:small")
    package = SimpleNamespace(read_text=lambda name: "pip")
    metadata = SimpleNamespace(distribution=lambda name: package)
    calls = []

    def load(name):
        calls.append(name)
        if name == module:
            raise error("private native library path")

    monkeypatch.setattr(local_speech, "importlib", SimpleNamespace(metadata=metadata, import_module=load))
    local_speech._runtime_imports.cache_clear()
    try:
        assert main(["speech-model", "status"]) == 0
        out, err = capsys.readouterr()
        assert out.startswith("needs-runtime\n")
        assert "whisper:small missing\n" in out
        assert "private native library path" not in out + err
        assert local_speech.problem("whisper:small") == local_speech.NO_RUNTIME
        assert calls.count(module) == 1
    finally:
        local_speech._runtime_imports.cache_clear()
