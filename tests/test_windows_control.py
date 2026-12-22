"""Windows control channel: loopback TCP port + per-run token.

The token server and the endpoint reader are plain asyncio TCP, so they are
tested on every platform; the end-to-end serve test runs only on Windows.
"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import struct
import sys
import wave
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from freefall import server
from freefall.config import Config
from freefall.mcp import Bridge


async def ask(port, payload):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write((json.dumps(payload) + "\n").encode())
        await writer.drain()
        return json.loads(await reader.readline())
    finally:
        writer.close()


def test_control_port_needs_the_run_token_and_removes_its_endpoint(tmp_path):
    async def run():
        path = tmp_path / "control-1.json"
        control = await server._start_windows_control(server.Hub(Config()), path)
        async with control:
            endpoint = json.loads(path.read_text(encoding="utf-8"))
            assert set(endpoint) == {"port", "token"} and len(endpoint["token"]) == 64
            port = endpoint["port"]
            assert await ask(port, {"op": "tasks"}) == {"error": "unauthorized"}
            assert await ask(port, {"op": "tasks", "token": "wrong"}) == {"error": "unauthorized"}
            assert await ask(port, {"op": "tasks", "token": endpoint["token"]}) == {"offline": True}
        assert not path.exists()

    asyncio.run(run())


def _sample_pcm16(rate: int = 24000, seconds: float = 0.5) -> bytes:
    n = int(rate * seconds)
    return struct.pack(f"<{n}h", *(int(12000 * math.sin(2 * math.pi * 440 * i / rate)) for i in range(n)))


def test_control_transcribe_test_reuses_warm_brain_and_validates(tmp_path, monkeypatch):
    from freefall.audio import stt as stt_mod

    seen = []

    class WarmFakeSTT:
        def __init__(self, spec, cfg):
            self.spec = spec
            self.lang = cfg.stt_language

        async def transcribe(self, pcm: bytes, rate: int) -> str:
            seen.append((self.spec, self.lang, rate, len(pcm)))
            return "打开记事本"

    monkeypatch.setattr(stt_mod, "make_stt", lambda spec, cfg: WarmFakeSTT(spec, cfg))
    pcm = _sample_pcm16(24000, 0.5)
    b64 = base64.b64encode(pcm).decode("ascii")

    async def run():
        path = tmp_path / "control-8765.json"
        hub = server.Hub(Config(stt="qwen3-asr:1.7b", stt_language="zh"))
        control = await server._start_windows_control(hub, path)
        async with control:
            endpoint = json.loads(path.read_text(encoding="utf-8"))
            port, token = endpoint["port"], endpoint["token"]

            # Token required even for transcribe_test.
            assert await ask(port, {"op": "transcribe_test", "audio_b64": b64, "rate": 24000}) == {
                "error": "unauthorized"
            }
            # Matching local model reuses the warm brain even with zero active sessions.
            resp = await ask(
                port,
                {
                    "op": "transcribe_test",
                    "token": token,
                    "audio_b64": b64,
                    "rate": 24000,
                    "stt": "qwen3-asr:1.7b",
                    "language": "zh",
                },
            )
            assert resp["value"]["text"] == "打开记事本"
            assert resp["value"]["reused_brain"] is True
            assert isinstance(resp["value"]["ms"], int) and resp["value"]["ms"] >= 0
            assert seen == [("qwen3-asr:1.7b", "zh", 24000, len(pcm))]

            # Mismatched local model or cloud model signals fallback instead of running the wrong model.
            assert await ask(
                port,
                {"op": "transcribe_test", "token": token, "audio_b64": b64, "rate": 24000, "stt": "parakeet:v3"},
            ) == {"fallback": True, "reason": "stt_mismatch"}
            assert await ask(
                port,
                {"op": "transcribe_test", "token": token, "audio_b64": b64, "rate": 24000, "stt": "openai:whisper-1"},
            ) == {"fallback": True, "reason": "non_local"}

            # Malformed inputs fail closed.
            bad_rate = await ask(
                port,
                {"op": "transcribe_test", "token": token, "audio_b64": b64, "rate": True, "stt": "qwen3-asr:1.7b"},
            )
            assert "error" in bad_rate
            bad_b64 = await ask(
                port,
                {"op": "transcribe_test", "token": token, "audio_b64": "!!!", "rate": 24000, "stt": "qwen3-asr:1.7b"},
            )
            assert "error" in bad_b64

    asyncio.run(run())


def test_cli_speech_transcribe_prefers_warm_brain_and_falls_back(tmp_path, monkeypatch, capsys):
    from freefall import cli
    from freefall.audio import stt as stt_mod

    wav_path = tmp_path / "sample.wav"
    pcm = _sample_pcm16(24000, 0.5)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(pcm)

    args = SimpleNamespace(
        source=str(wav_path),
        stt="qwen3-asr:1.7b",
        config=None,
        stt_language="zh",
    )

    # 1) When the warm brain answers, CLI never loads the model in-process.
    monkeypatch.setattr(cli, "_try_brain_transcribe", lambda *a, **k: ("测试麦克风", 312))
    monkeypatch.setattr(
        stt_mod,
        "make_stt",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("should reuse warm brain instead of cold loading")),
    )
    assert cli._cmd_speech_transcribe(args) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == ["ms 312", "text 测试麦克风"]

    # 2) When no warm brain is available, CLI falls back cleanly to local make_stt.
    class FallbackSTT:
        async def transcribe(self, raw: bytes, rate: int) -> str:
            assert rate == 24000 and len(raw) == len(pcm)
            return "本地兜底"

    monkeypatch.setattr(cli, "_try_brain_transcribe", lambda *a, **k: None)
    monkeypatch.setattr(stt_mod, "make_stt", lambda spec, cfg: FallbackSTT())
    assert cli._cmd_speech_transcribe(args) == 0
    out2 = capsys.readouterr().out.splitlines()
    assert out2[0].startswith("ms ") and out2[1] == "text 本地兜底"


def test_locked_endpoint_still_closes_the_listener():
    listener = Mock(wait_closed=AsyncMock())
    path = Mock(unlink=Mock(side_effect=PermissionError("endpoint in use")))

    async def run():
        async with server._WindowsControl(listener, path):
            pass

    with pytest.raises(PermissionError, match="endpoint in use"):
        asyncio.run(run())
    listener.close.assert_called_once_with()
    listener.wait_closed.assert_awaited_once_with()


def test_locked_temporary_file_still_closes_the_listener_on_startup_failure(tmp_path, monkeypatch):
    listener = Mock(sockets=[Mock(getsockname=lambda: ("127.0.0.1", 12345))], wait_closed=AsyncMock())
    monkeypatch.setattr(asyncio, "start_server", AsyncMock(return_value=listener))
    monkeypatch.setattr(server.os, "replace", Mock(side_effect=PermissionError("cannot publish")))
    monkeypatch.setattr(server.Path, "unlink", Mock(side_effect=PermissionError("temporary file in use")))

    with pytest.raises(PermissionError, match="temporary file in use"):
        asyncio.run(server._start_windows_control(server.Hub(Config()), tmp_path / "control.json"))
    listener.close.assert_called_once_with()
    listener.wait_closed.assert_awaited_once_with()


def test_bridge_reads_the_endpoint_or_falls_back(tmp_path):
    async def run():
        async def handler(reader, writer):
            writer.close()

        listener = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = listener.sockets[0].getsockname()[1]
        good = tmp_path / "good.json"
        good.write_text(json.dumps({"port": port, "token": "tok-123"}), encoding="utf-8")
        reader, writer, token = await Bridge._open_windows(good)
        assert token == "tok-123"
        writer.close()
        for bad in ({"port": port}, {"port": "x", "token": "t"}, {"port": port, "token": 5}, []):
            (tmp_path / "bad.json").write_text(json.dumps(bad), encoding="utf-8")
            assert await Bridge._open_windows(tmp_path / "bad.json") is None, bad
        assert await Bridge._open_windows(tmp_path / "missing.json") is None
        listener.close()
        await asyncio.wait_for(listener.wait_closed(), 5)

    asyncio.run(run())


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only end to end")
def test_windows_serve_and_bridge_end_to_end(monkeypatch, tmp_path):
    import freefall.mcp as mcp

    async def run():
        ready = asyncio.get_running_loop().create_future()

        @asynccontextmanager
        async def capture_port(*args, **kwargs):
            async with server.listen(*args, **kwargs) as listener:
                ready.set_result(listener.sockets[0].getsockname()[1])
                yield listener

        control = tmp_path / "control.json"
        monkeypatch.setattr(server, "listen", capture_port)
        monkeypatch.setattr(server, "socket_path", lambda port: control)
        monkeypatch.setattr(mcp, "socket_path", lambda port: control)
        task = asyncio.create_task(server.serve("127.0.0.1", 0, Config()))
        try:
            await asyncio.wait_for(ready, 5)
            for _ in range(100):
                if control.exists():
                    break
                await asyncio.sleep(0.01)
            bridge = Bridge()
            # No app connected: the brain answers offline and the bridge uses
            # its local dry-run session.
            assert isinstance(await bridge.call("tasks"), list)
            await bridge.close()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        assert not control.exists()

    asyncio.run(run())
