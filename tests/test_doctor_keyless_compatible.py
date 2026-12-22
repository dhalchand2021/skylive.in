"""Doctor must count a configured keyless openai-compatible server as usable (public #2453)."""

import asyncio

import httpx

from freefall import cli
from freefall.cli import _local_servers, _model_fixes, _ping_specs
from freefall.config import Config

CONFIGURED_URL = "http://127.0.0.1:8081/v1"


def _set_configured(monkeypatch):
    monkeypatch.setenv("FREEFALL_OPENAI_COMPATIBLE_BASE_URL", CONFIGURED_URL)


def _models_response():
    return httpx.Response(200, json={"object": "list", "data": [{"id": "Qwen4-35B-A3B"}]})


def test_local_servers_probes_a_configured_openai_compatible_server(monkeypatch):
    _set_configured(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.port == 8081:
            return _models_response()
        return httpx.Response(503, text="down")

    status = dict(asyncio.run(_local_servers(Config(), transport=httpx.MockTransport(handler))))
    assert status["openai-compatible"] == f"reachable at {CONFIGURED_URL} (1 models)"


def test_local_servers_skips_the_shipped_default_openai_compatible_url(monkeypatch):
    monkeypatch.delenv("FREEFALL_OPENAI_COMPATIBLE_BASE_URL", raising=False)

    status = dict(
        asyncio.run(_local_servers(Config(), transport=httpx.MockTransport(lambda request: _models_response())))
    )
    assert set(status) == {"ollama", "lmstudio", "vllm"}


def test_ping_specs_pings_the_selected_keyless_openai_compatible_planner(monkeypatch):
    _set_configured(monkeypatch)
    cfg = Config(provider="openai-compatible:Qwen4-35B-A3B", decider="local")
    assert _ping_specs(cfg) == ["openai-compatible:Qwen4-35B-A3B"]


def test_ping_specs_leaves_a_remote_custom_gateway_explicit(monkeypatch):
    # Pinging a remote custom server can cost money (#864): only a loopback
    # planner is pinged without asking.
    monkeypatch.setenv("FREEFALL_OPENAI_COMPATIBLE_BASE_URL", "https://gateway.example.com/v1")
    cfg = Config(provider="openai-compatible:Qwen4-35B-A3B", decider="local")
    assert _ping_specs(cfg) == []


def test_ping_specs_ignores_openai_compatible_with_no_server_of_its_own(monkeypatch):
    monkeypatch.delenv("FREEFALL_OPENAI_COMPATIBLE_BASE_URL", raising=False)
    cfg = Config(provider="openai-compatible:any", decider="local")
    assert _ping_specs(cfg) == []


def test_probing_clears_the_generic_no_model_reachable_fix(monkeypatch):
    # #864 carries the verdict plumbing; probing the configured server removes the
    # blind spot that forced the generic fix when no key vendors were set.
    _set_configured(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.port == 8081:
            return _models_response()
        return httpx.Response(503, text="down")

    cfg = Config(provider="openai-compatible:Qwen4-35B-A3B", decider="local")
    up = cli._local_up(asyncio.run(_local_servers(cfg, transport=httpx.MockTransport(handler))))
    assert up == {"openai-compatible"}
    fixes: list[str] = []
    _model_fixes(fixes, key_vendors=set(), local_up=up, cfg=cfg, app=(None, None))
    assert fixes == []


def test_a_down_configured_openai_compatible_server_still_gets_the_generic_fix(monkeypatch):
    # #864's verdict plumbing is the owner of this path (public #2453 discussion);
    # probing only reports what answered.
    _set_configured(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="down")

    cfg = Config(provider="openai-compatible:Qwen4-35B-A3B", decider="local")
    up = cli._local_up(asyncio.run(_local_servers(cfg, transport=httpx.MockTransport(handler))))
    assert up == set()
    fixes: list[str] = []
    _model_fixes(fixes, key_vendors=set(), local_up=up, cfg=cfg, app=(None, None))
    assert any("No model is reachable" in f for f in fixes)
