"""100%-offline unit tests for Custom OpenAI-compatible Live Realtime (vLLM-Omni / private servers)."""

from __future__ import annotations

import asyncio
import json
from collections import deque

import pytest
from websockets.exceptions import ConnectionClosed
from websockets.frames import Close

from freefall.audio.local_speech import sanitized_subprocess_env
from freefall.config import CWD_CONFIG_UNTRUSTED, Config, load_config, realtime_ws_url
from freefall.live import LIVE_VENDORS, make_backend
from freefall.live.openai import CustomRealtimeBackend, OpenAIRealtimeBackend
from freefall.providers.base import ProviderError
from freefall.safety import egress
from freefall.types import Frame, ToolSpec


class _FakeSocket:
    def __init__(self, incoming: list[str | bytes]) -> None:
        self.sent: list[dict] = []
        self._incoming: deque[str | bytes] = deque(incoming)
        self.closed = False

    async def send(self, payload: str) -> None:
        self.sent.append(json.loads(payload))

    async def recv(self) -> str | bytes:
        if self._incoming:
            return self._incoming.popleft()
        raise ConnectionClosed(Close(1000, "normal"), None)


def test_live_base_url_is_untrusted_in_cwd_config_and_key_is_scrubbed(monkeypatch):
    assert "live_base_url" in CWD_CONFIG_UNTRUSTED
    assert "custom-realtime" in LIVE_VENDORS
    assert "openai-compatible" in LIVE_VENDORS

    monkeypatch.setenv("FREEFALL_LIVE_BASE_URL", "ws://127.0.0.1:8091/v1/realtime?duplex=1")
    monkeypatch.setenv("FREEFALL_LIVE_API_KEY", "sk-live-secret-123456")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-official-openai-never-leak")
    cfg = load_config()
    assert cfg.has_live_base_url_override() is True
    assert cfg.live_base_url_for("custom-realtime") == "ws://127.0.0.1:8091/v1/realtime?duplex=1"
    assert cfg.live_api_key("custom-realtime") == "sk-live-secret-123456"

    # Local speech subprocesses must never inherit FREEFALL_LIVE_API_KEY.
    scrubbed = sanitized_subprocess_env()
    assert "FREEFALL_LIVE_API_KEY" not in scrubbed

    # Reject non-ASCII / control chars in FREEFALL_LIVE_API_KEY.
    monkeypatch.setenv("FREEFALL_LIVE_API_KEY", "bad\nkey")
    with pytest.raises(ValueError, match="printable ASCII"):
        cfg.live_api_key("custom-realtime")


def test_custom_realtime_never_leaks_official_openai_key_and_requires_explicit_url(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-official-openai-secret")
    monkeypatch.delenv("FREEFALL_LIVE_API_KEY", raising=False)
    monkeypatch.delenv("CUSTOM_OPENAPI_KEY", raising=False)
    monkeypatch.delenv("OPENAI_COMPATIBLE_API_KEY", raising=False)
    monkeypatch.delenv("FREEFALL_LIVE_BASE_URL", raising=False)
    monkeypatch.delenv("FREEFALL_CUSTOM_REALTIME_BASE_URL", raising=False)

    cfg = Config()
    # Missing URL refuses cleanly rather than dialing api.openai.com.
    with pytest.raises(ProviderError, match="no base URL for custom-realtime"):
        make_backend("custom-realtime:openbmb/MiniCPM-o-4_5", cfg)

    # Loopback URL works without any API key (unauthenticated vLLM-Omni), and never grabs OPENAI_API_KEY.
    cfg.live_base_url = "http://127.0.0.1:8091"
    backend = make_backend("custom-realtime:openbmb/MiniCPM-o-4_5", cfg)
    assert isinstance(backend, CustomRealtimeBackend)
    assert backend.name == "custom-realtime:openbmb/MiniCPM-o-4_5"
    assert backend._key is None
    assert backend.url() == "ws://127.0.0.1:8091/v1/realtime?model=openbmb%2FMiniCPM-o-4_5"

    # Official OpenAI Realtime still requires OPENAI_API_KEY.
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="no openai API key"):
        OpenAIRealtimeBackend("gpt-realtime-2.1", api_key=None)


def test_custom_realtime_url_normalization_duplex_and_cleartext_guards(monkeypatch):
    monkeypatch.delenv("FREEFALL_ALLOW_CLEARTEXT_BASE_URL", raising=False)

    # Preserves duplex=1 and updates model cleanly without duplicating /realtime.
    assert (
        realtime_ws_url("ws://127.0.0.1:8091/v1/realtime?duplex=1&model=old", "openbmb/MiniCPM-o-4_5")
        == "ws://127.0.0.1:8091/v1/realtime?duplex=1&model=openbmb%2FMiniCPM-o-4_5"
    )

    # Strips accidental /chat/completions and drops accidental credential query params.
    b = CustomRealtimeBackend(
        "Qwen/Qwen3-Omni-30B-A3B-Instruct",
        base_url="https://omni.internal.corp/v1/chat/completions?duplex=1&api_key=leak",
    )
    assert b.url() == "wss://omni.internal.corp/v1/realtime?duplex=1&model=Qwen%2FQwen3-Omni-30B-A3B-Instruct"
    assert "leak" not in b.url()

    # Remote cleartext ws:// is blocked unless FREEFALL_ALLOW_CLEARTEXT_BASE_URL=1.
    with pytest.raises(ValueError, match="cleartext ws://"):
        CustomRealtimeBackend("openbmb/MiniCPM-o-4_5", base_url="ws://192.168.1.50:8091/v1/realtime")

    monkeypatch.setenv("FREEFALL_ALLOW_CLEARTEXT_BASE_URL", "1")
    b_lan = CustomRealtimeBackend(
        "openbmb/MiniCPM-o-4_5",
        base_url="ws://192.168.1.50:8091/v1/realtime?duplex=1",
    )
    assert b_lan.url() == "ws://192.168.1.50:8091/v1/realtime?duplex=1&model=openbmb%2FMiniCPM-o-4_5"

    # Missing model name fails loudly.
    with pytest.raises(ProviderError, match="requires a model name"):
        CustomRealtimeBackend("", base_url="ws://127.0.0.1:8091/v1/realtime")


def test_custom_realtime_session_connect_headers_frames_and_events(monkeypatch):
    seen_connect: list[dict] = []
    fake_ws = _FakeSocket(
        [
            b"\x00\x01\x02",  # binary stray frame ignored safely
            "not-json",  # malformed frame ignored safely
            json.dumps({"type": "response.text.delta", "delta": "hi "}),
            json.dumps({"type": "response.output_audio_transcript.delta", "delta": "there"}),
            json.dumps({"type": "response.audio.delta", "delta": "AAAA"}),
            # Duplicate tool call emitted under BOTH beta & GA event shapes must execute only once!
            json.dumps(
                {
                    "type": "response.function_call_arguments.done",
                    "call_id": "call_42",
                    "name": "act",
                    "arguments": json.dumps({"lines": ["press ctrl+n"]}),
                }
            ),
            json.dumps(
                {
                    "type": "response.output_item.done",
                    "item": {
                        "type": "function_call",
                        "call_id": "call_42",
                        "name": "act",
                        "arguments": json.dumps({"lines": ["press ctrl+n"]}),
                        "status": "completed",
                    },
                }
            ),
            # Second distinct call with omitted status (beta server style) is accepted on custom-realtime.
            json.dumps(
                {
                    "type": "response.output_item.done",
                    "item": {
                        "type": "function_call",
                        "call_id": "call_43",
                        "name": "say",
                        "arguments": json.dumps({"text": "done"}),
                    },
                }
            ),
            # Missing status on response.done is tolerated gracefully on custom-realtime.
            json.dumps({"type": "response.done", "response": {}}),
        ]
    )

    class _FakeCM:
        async def __aenter__(self):
            return fake_ws

        async def __aexit__(self, *exc):
            fake_ws.closed = True

    def fake_connect(url, **kwargs):
        seen_connect.append({"url": url, **kwargs})
        return _FakeCM()

    monkeypatch.setattr("freefall.live.openai.connect", fake_connect)

    async def run():
        backend = CustomRealtimeBackend("openbmb/MiniCPM-o-4_5", api_key=None, base_url="ws://127.0.0.1:8091/v1")
        tools = [ToolSpec("act", "run lines", {"type": "object", "properties": {}})]
        await backend.connect("You are Freefall.", tools)

        # Unauthenticated loopback connect omits Authorization header and disables SSL context for ws://.
        assert seen_connect[0]["additional_headers"] is None
        assert seen_connect[0]["ssl"] is None

        # session.update omits OpenAI's proprietary gpt-4o-mini-transcribe.
        assert fake_ws.sent[0]["type"] == "session.update"
        assert "transcription" not in fake_ws.sent[0]["session"]["audio"]["input"]

        # Full frames accepted; crop frames rejected cleanly so private servers always see full context.
        f1 = Frame(b"\xff\xd8f1", 640, 360, 1.0, seq=1)
        f_crop = Frame(b"\xff\xd8crop", 100, 100, 1.5, seq=2, meta={"crop": [0, 0, 100, 100]})
        assert await backend.send_frame(f1) is True
        assert backend.prefers_crops is False
        assert await backend.send_frame(f_crop) is False

        received = [ev async for ev in backend.events()]
        await backend.close()
        return received

    events = asyncio.run(run())
    texts = [e.text for e in events if e.kind == "transcript_out"]
    assert texts == ["hi ", "there"]
    assert any(e.kind == "audio_out" and e.audio == b"\x00\x00\x00" for e in events)
    tool_calls = [(e.call_id, e.name, e.args) for e in events if e.kind == "tool_call"]
    assert tool_calls == [
        ("call_42", "act", {"lines": ["press ctrl+n"]}),
        ("call_43", "say", {"text": "done"}),
    ]
    # No spurious "Realtime response missing status" error on custom-realtime!
    assert not any(e.kind == "error" and "missing status" in e.text for e in events)
    assert any(e.kind == "turn_complete" for e in events)


def test_egress_treats_loopback_custom_realtime_as_local_and_remote_as_nonlocal():
    cfg_local = Config(live_provider="gemini-live:gemini-4-live", live_base_url="ws://127.0.0.1:8091/v1/realtime")
    assert egress.is_local("live provider", "custom-realtime:openbmb/MiniCPM-o-4_5", cfg_local) is True
    assert (
        egress.check("live provider", "custom-realtime:openbmb/MiniCPM-o-4_5", cfg_local)
        == "custom-realtime:openbmb/MiniCPM-o-4_5"
    )

    cfg_remote = Config(live_provider="gemini-live:gemini-4-live", live_base_url="wss://omni.internal.corp/v1/realtime")
    assert egress.is_local("live provider", "custom-realtime:openbmb/MiniCPM-o-4_5", cfg_remote) is False
    with pytest.raises(ValueError, match="not allowed"):
        egress.check("live provider", "custom-realtime:openbmb/MiniCPM-o-4_5", cfg_remote)
