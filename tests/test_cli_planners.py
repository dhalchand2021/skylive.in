"""CLI planners run offline against a fake Pi peer and the existing app-server stub."""

import pytest
from test_chatgpt_provider import FRAME, MSGS, codex, collect  # noqa: F401

from freefall import config
from freefall.cli import _key_vendor, doctor_fixes
from freefall.config import Config
from freefall.providers import ProviderError, chatgpt, get_provider, pi
from freefall.safety import egress


@pytest.mark.parametrize("vendor", ["pi", "traecli"])
def test_cli_requires_trusted_config_and_explicit_egress(vendor, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATHS", [config.CWD_CONFIG])
    monkeypatch.delenv(f"FREEFALL_{vendor.upper()}_BIN", raising=False)
    config.CWD_CONFIG.write_text(f'{vendor}_bin = "/untrusted/binary"\n')
    assert not getattr(config.load_config(), f"{vendor}_bin")
    spec = f"{vendor}:default"
    cfg = Config(provider=spec, **{f"{vendor}_bin": "./relative"})
    assert _key_vendor(spec) is None
    assert any(f"FREEFALL_{vendor.upper()}_BIN" in f for f in doctor_fixes([], set(), set(), cfg))
    with pytest.raises(ProviderError, match="trusted"):
        collect(get_provider(spec, cfg))
    with pytest.raises(ValueError, match="not allowed"):
        egress.check("provider", spec, Config(provider="fake:demo"))


def test_trae_app_server(codex):  # noqa: F811
    cfg = Config(traecli_bin=codex.exe, codex_bin="/missing", data_dir=str(codex.home))
    provider = get_provider("traecli:vision/test", cfg)
    assert provider.name == "traecli:vision/test"
    codex.mode("signed-out")
    with pytest.raises(ProviderError, match="traecli login"):
        collect(provider)
    codex.mode("lines")
    assert collect(provider).startswith("press cmd+t\n")
    calls = {e["in"].get("method"): e["in"].get("params") for e in codex.entries() if "in" in e}
    assert calls["thread/start"]["model"] == "vision/test"
    assert "effort" not in calls["turn/start"]
    assert calls["turn/start"]["input"][0]["url"] == FRAME.data_url()
    codex.mode("shell")
    with pytest.raises(ProviderError, match="Trae started a commandExecution"):
        collect(provider)


def test_trae_model_error_points_to_trae():
    error = chatgpt.codex_error("Trae error", {"message": "model_not_found"}, "missing", "Trae")
    assert "traecli models" in error and "ChatGPT" not in error


@pytest.fixture
def peer(monkeypatch):
    class Peer:
        closed = False
        sent = []
        replies = []

        def __init__(self, argv, cwd, env):
            assert {"--no-session", "--no-tools", "--no-mcp", "--no-extensions", "--no-context-files"} <= set(argv)
            assert "OPENAI_API_KEY" not in env

        async def start(self):
            pass

        async def send(self, msg):
            self.sent.append(msg)

        async def recv(self):
            return self.replies.pop(0)

        async def close(self):
            Peer.closed = True

    monkeypatch.setattr(pi, "ProcessTransport", Peer)
    monkeypatch.setattr(pi, "find_cli", lambda *a: "/usr/bin/pi")
    monkeypatch.setenv("OPENAI_API_KEY", "never-pass-this")
    return Peer


MODEL = {"provider": "local", "id": "org/vision", "input": ["text", "image"]}


def test_pi_stream_and_image(peer):
    peer.replies.extend(
        [
            {"type": "response", "success": True, "data": MODEL},
            {"type": "response", "success": True},
            {"type": "message_update", "assistantMessageEvent": {"type": "thinking_delta", "delta": "ignore"}},
            {"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": "done "}},
            {"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": '"ok"'}},
            {"type": "message_end", "message": {"role": "assistant", "stopReason": "stop", "usage": {"output": 4}}},
        ]
    )
    p = get_provider("pi:local/org/vision")
    assert collect(p) == 'done "ok"'
    assert peer.sent[0] == {"type": "set_model", "provider": "local", "modelId": "org/vision"}
    assert MSGS[0].content in peer.sent[1]["message"]
    assert peer.sent[1]["images"] == [{"type": "image", "mimeType": FRAME.mime, "data": FRAME.b64()}]
    assert p.timing.output_tokens == 4 and peer.closed


@pytest.mark.parametrize(
    "event",
    [
        None,
        {"type": "tool_execution_start"},
        {"type": "auto_retry_start"},
        {"type": "response", "success": False},
        {"type": "message_update"},
        {"type": "message_end", "message": {"role": "assistant", "stopReason": "error"}},
    ],
)
def test_pi_stops_on_failure(peer, event):
    peer.replies.extend([{"type": "response", "success": True, "data": {"model": MODEL}}, event])
    with pytest.raises(ProviderError):
        collect(get_provider("pi:"))
    assert peer.sent[0] == {"type": "get_state"} and peer.closed


def test_pi_checks_vision_before_sending(peer):
    peer.replies.append({"type": "response", "success": True, "data": {"model": dict(MODEL, input=["text"])}})
    with pytest.raises(ProviderError, match="does not accept images"):
        collect(get_provider("pi:default"))
    assert peer.sent == [{"type": "get_state"}] and peer.closed


def test_pi_rejects_unexpected_model_before_sending(peer):
    peer.replies.append({"type": "response", "success": True, "data": MODEL})
    with pytest.raises(ProviderError, match="different model"):
        collect(get_provider("pi:other/vision"))
    assert len(peer.sent) == 1 and peer.closed
