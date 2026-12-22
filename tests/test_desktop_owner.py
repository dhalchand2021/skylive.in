"""Windows desktop brain, with loopback transport and no desktop I/O."""

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosedError
from ws_test_server import owner_fields

from freefall.desktop import DesktopHub, desktop_config


def test_desktop_provider_is_also_the_only_possible_speech_service(monkeypatch):
    monkeypatch.setenv("FREEFALL_DECIDER", "openai:other")
    monkeypatch.setenv("FREEFALL_CONFIRMATIONS", "false")
    for spec in ("fake:demo", "ollama:local", "lmstudio:local", "openrouter:a/b", "anthropic:example"):
        cfg = desktop_config(spec)
        assert cfg.stt == "fake:" and cfg.decider == "local"
        assert cfg.confirmations and not cfg.drive_allowed and not cfg.log_sessions
    for vendor in ("openai", "gemini", "deepseek"):
        assert desktop_config(f"{vendor}:example").stt.startswith(vendor + ":")
    for spec in ("fake:scripted", "fake", "unlisted:example"):
        with pytest.raises(ValueError):
            desktop_config(spec)


def test_confirmation_cannot_be_disabled_by_the_window():
    token = "test-only" * 8
    hub = DesktopHub(desktop_config("fake:demo"), owner_token=token)
    assert not hub.is_owner({"owner_token": token})
    assert hub.owner_only
    data = {**owner_fields(token), "confirmations": False}
    assert hub.is_owner(data)
    assert data == {"confirmations": True}
    assert hub.owner_only
    assert not hub.is_owner(owner_fields(token))


def test_desktop_private_handshake_and_drive_consent():
    async def run():
        src = str(Path(__file__).resolve().parents[1] / "src")
        # The provider is fake and no commands or frames are sent. The
        # handshake alone demonstrates that Drive requires owner and grant.
        child = await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            "-m",
            "freefall.desktop",
            "--provider",
            "fake:demo",
            env={**os.environ, "PYTHONPATH": src},
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        try:
            port, secret = (await asyncio.wait_for(child.stdout.readline(), 15)).decode().split()
            assert 0 < int(port) <= 65535 and len(secret) == 64

            async def create(token):
                async with connect(f"ws://127.0.0.1:{port}/v1/session", proxy=None) as ws:
                    data = {"mode": "drive", "modes": ["drive"], "drive_consent": True, **owner_fields(token)}
                    await ws.send(json.dumps({"type": "session.create", "data": data}))
                    return json.loads(await asyncio.wait_for(ws.recv(), 3))

            with pytest.raises(ConnectionClosedError):
                await create("invalid")
            created = await create(secret)
            assert created["type"] == "session.created"
            assert created["data"]["provider"] == "fake:demo"
            assert created["data"]["decider"] == "local"
            assert secret not in json.dumps(created)
            with pytest.raises(ConnectionClosedError):
                await create(secret)
            child.stdin.close()
            assert await asyncio.wait_for(child.wait(), 10) == 0
        finally:
            if child.returncode is None:
                child.kill()
                await child.wait()

    asyncio.run(run())
