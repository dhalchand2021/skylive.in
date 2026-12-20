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


def test_only_the_second_client_failing_closes_the_first(monkeypatch):
    # The pair is built one client at a time. When only the second build fails,
    # the first one is already open and is closed before the report: a doctor
    # run must not leave a pool behind on the way to saying what is wrong.
    closed: list[str] = []

    class First:
        async def aclose(self):
            closed.append("local")

    calls = {"n": 0}

    def build(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return First()
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(httpx, "AsyncClient", build)
    status = dict(asyncio.run(_local_servers(Config())))
    assert all(value == "cannot check (No such file or directory)" for value in status.values())
    assert closed == ["local"]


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


def test_local_servers_reports_a_client_that_cannot_be_built(monkeypatch):
    # SSL_CERT_FILE (or SSL_CERT_DIR, or a proxy URL) naming a path that does
    # not exist raises while the client is built, before any request. doctor is
    # the command that explains a broken environment, so it reports this
    # instead of ending in a traceback.
    def boom(*args, **kwargs):
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(httpx, "AsyncClient", boom)
    status = dict(asyncio.run(_local_servers(Config())))
    assert sorted(status) == ["lmstudio", "ollama", "vllm"]
    assert all(value == "cannot check (No such file or directory)" for value in status.values())


def test_local_servers_reports_a_build_failure_without_strerror(monkeypatch):
    # An exception that carries no strerror still reads as a sentence, never a
    # bare type in the middle of the doctor report.
    def boom(*args, **kwargs):
        raise OSError()

    monkeypatch.setattr(httpx, "AsyncClient", boom)
    status = dict(asyncio.run(_local_servers(Config())))
    assert all(value == "cannot check (OSError)" for value in status.values())
