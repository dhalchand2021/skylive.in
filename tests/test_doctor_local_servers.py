import asyncio

import httpx

from freefall.cli import _local_servers
from freefall.config import Config


def test_local_servers_requires_200_openai_json_and_skips_loopback_proxy(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")

    def handler(request: httpx.Request) -> httpx.Response:
        port = request.url.port
        if port == 11434:
            return httpx.Response(200, json={"object": "list", "data": [{"id": "llama3"}]})
        if port == 1234:
            return httpx.Response(403, text="proxy denied")
        if port == 8000:
            return httpx.Response(200, text="<html>not an openai server</html>")
        raise AssertionError(f"unexpected port {port}")

    cfg = Config()
    status = dict(asyncio.run(_local_servers(cfg, transport=httpx.MockTransport(handler))))
    assert status["ollama"] == f"reachable at {cfg.base_url('ollama')} (1 models)"
    assert status["lmstudio"] == f"HTTP 403 ({cfg.base_url('lmstudio')})"
    assert status["vllm"] == f"unexpected response ({cfg.base_url('vllm')})"


def test_local_servers_loopback_does_not_hit_proxy(monkeypatch):
    seen_trust_env = []
    real_client = httpx.AsyncClient

    class SpyClient(real_client):
        def __init__(self, *args, **kwargs):
            seen_trust_env.append(kwargs.get("trust_env", True))
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", SpyClient)
    status = dict(
        asyncio.run(
            _local_servers(
                Config(), transport=httpx.MockTransport(lambda request: httpx.Response(503, text="Service Unavailable"))
            )
        )
    )
    assert seen_trust_env == [False, True]
    assert all(not msg.startswith("reachable") for msg in status.values())


def test_local_servers_sends_bearer_auth_when_ollama_api_key_is_set(monkeypatch):
    # public #1276, #1283: Ollama's key goes to Ollama's address only.
    token = "-".join(["synthetic", "ollama", "doctor"])
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    seen_headers: dict[int, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        port = request.url.port
        seen_headers[port] = request.headers.get("authorization")
        if port == 11434:
            if request.headers.get("authorization") != f"Bearer {token}":
                return httpx.Response(401, json={"error": "API key required"})
            return httpx.Response(200, json={"object": "list", "data": [{"id": "qwen"}]})
        return httpx.Response(503, text="down")

    cfg = Config()
    status_no_key = dict(asyncio.run(_local_servers(cfg, transport=httpx.MockTransport(handler))))
    assert seen_headers[11434] is None
    assert status_no_key["ollama"] == f"HTTP 401 ({cfg.base_url('ollama')})"

    monkeypatch.setenv("OLLAMA_API_KEY", token)
    seen_headers.clear()
    status_with_key = dict(asyncio.run(_local_servers(cfg, transport=httpx.MockTransport(handler))))
    assert seen_headers[11434] == f"Bearer {token}"
    assert seen_headers[1234] is None and seen_headers[8000] is None
    assert status_with_key["ollama"] == f"reachable at {cfg.base_url('ollama')} (1 models)"


def test_probe_maps_localhost_to_ipv4_and_reads_big_lists(monkeypatch):
    """`localhost` probes go to 127.0.0.1 (Windows ::1 delay) and the read
    budget is larger than the old flat 0.5 s (#1838)."""
    import asyncio

    from freefall import cli
    from freefall.config import Config

    seen = []

    class Resp:
        status_code = 200

        @property
        def text(self):
            return '{"data": [{"id": "m"}]}'

        def json(self):
            return {"data": [{"id": "m"}]}

    class FakeClient:
        def __init__(self, *a, **kw):
            seen.append(kw.get("timeout"))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, headers=None):
            seen.append(url)
            return Resp()

    monkeypatch.setattr(cli, "_is_loopback", lambda h: True)
    import freefall.cli as c

    real_httpx = __import__("httpx")
    monkeypatch.setattr(real_httpx, "AsyncClient", FakeClient)
    cfg = Config(provider="ollama:m")
    monkeypatch.setattr(cfg, "base_url", lambda v: "http://localhost:11434/v1")
    out = asyncio.run(cli._local_servers(cfg))
    assert out and out[0][1].startswith("reachable"), out
    assert any("127.0.0.1:11434" in u for u in seen if isinstance(u, str)), seen
    timeouts = [t for t in seen if not isinstance(t, str)]
    assert timeouts and getattr(timeouts[0], "read", None) == 5.0, timeouts


def test_local_servers_probe_the_openai_compatible_server():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"object": "list", "data": [{"id": "m"}]})

    cfg = Config()
    status = dict(asyncio.run(_local_servers(cfg, transport=httpx.MockTransport(handler))))
    assert status["openai-compatible"].startswith(f"reachable at {cfg.base_url('openai-compatible')}")


def test_doctor_does_not_demand_a_key_for_a_keyless_local_server():
    from freefall.cli import _ping_specs, doctor_fixes

    cfg = Config(provider="openai-compatible:qwen", decider="local")
    fixes = doctor_fixes([], set(), set(), cfg)
    assert len(fixes) == 1
    assert "no API key" in fixes[0] and "OpenAI-compatible" in fixes[0]
    assert "No model is reachable" not in fixes[0]
    # The keyless selected model is reached: its base URL is the probe.
    assert _ping_specs(cfg) == ["openai-compatible:qwen"]
