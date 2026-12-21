"""Kilo Code gateway: `kilo:<model>` on the OpenAI-compatible gateway, with
the Auto Kilo routes (`kilo-auto/efficient`, ...) as its default.

Every network peer here is a fake HTTP server on 127.0.0.1; any other
connection fails the test (`offline`).
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from freefall import catalog, first_model
from freefall.cli import _key_vendor, _vendor_has_key
from freefall.config import Config, _service
from freefall.providers import get_provider
from freefall.providers.base import Message, ProviderError
from freefall.server.dispatch import VENDOR_NAMES

KEY = "kilo-test0000secret0000value0000"  # synthetic, built for the test


def _loopback(address) -> bool:
    host = address[0] if isinstance(address, tuple) else address
    return host in ("127.0.0.1", "::1", "localhost")


@pytest.fixture
def offline(monkeypatch):
    """Block every connection and name lookup that is not loopback."""
    real_connect, real_gai = socket.socket.connect, socket.getaddrinfo
    blocked: list = []

    def connect(self, address):
        if not _loopback(address):
            blocked.append(address)
            raise OSError(f"network blocked in test: {address}")
        return real_connect(self, address)

    def getaddrinfo(host, *a, **kw):
        h = host.decode() if isinstance(host, bytes) else host
        if h is not None and not _loopback((h,)):
            blocked.append(h)
            raise socket.gaierror(f"name lookup blocked in test: {h}")
        return real_gai(host, *a, **kw)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return blocked


class FakeServer:
    """Loopback HTTP server that records every request and replays `routes`."""

    def __init__(self):
        self.requests: list[dict] = []
        self.routes: dict = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self, method):
                n = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(n) if n else b""
                body = json.loads(raw) if raw else None
                outer.requests.append(
                    {"method": method, "path": self.path, "headers": dict(self.headers), "body": body}
                )
                route = outer.routes.get((method, self.path))
                status, ctype, data = route(body) if route else (404, "application/json", b'{"error":"nope"}')
                self.send_response(status)
                self.send_header("content-type", ctype)
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._serve("GET")

            def do_POST(self):
                self._serve("POST")

            def log_message(self, *a):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def server():
    s = FakeServer()
    yield s
    s.close()


def sse(*events) -> tuple[int, str, bytes]:
    text = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    return 200, "text/event-stream", text.encode()


def collect(provider, **kw) -> str:
    async def go():
        return "".join([t async for t in provider.stream([Message("user", "click Apply")], **kw)])

    return asyncio.run(go())


def _only_kilo_key(monkeypatch):
    for name in ("KILO_API_KEY", "KILOCODE_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KILO_API_KEY", KEY)


# ------------------------------------------------------------------ the vendor
def test_the_kilo_vendor_reads_the_kilo_key_and_its_own_gateway(monkeypatch):
    _only_kilo_key(monkeypatch)
    p = get_provider("kilo:kilo-auto/efficient", Config())
    assert p.vendor == "kilo" and p.name == "kilo:kilo-auto/efficient"
    assert p.base_url == "https://api.kilo.ai/api/gateway"
    assert p.headers()["authorization"] == f"Bearer {KEY}"
    assert _key_vendor("kilo:kilo-auto/efficient") == "kilo"
    assert _vendor_has_key(Config(), "kilo:kilo-auto/efficient")
    # Hermes' spelling of the same key, and the vendor aliases.
    for alias in ("kilocode", "kilo-code", "kilo-gateway"):
        assert _key_vendor(f"{alias}:kilo-auto/efficient") == "kilo"


def test_the_kilocode_variable_works_when_kilo_api_key_is_unset(monkeypatch):
    _only_kilo_key(monkeypatch)
    monkeypatch.delenv("KILO_API_KEY")
    monkeypatch.setenv("KILOCODE_API_KEY", KEY)
    p = get_provider("kilo:kilo-auto/efficient", Config())
    assert p.headers()["authorization"] == f"Bearer {KEY}"


def test_the_gateway_url_can_be_pointed_elsewhere(monkeypatch, server):
    _only_kilo_key(monkeypatch)
    monkeypatch.setenv("FREEFALL_KILO_BASE_URL", server.url + "/api/gateway")
    p = get_provider("kilo:kilo-auto/efficient", Config())
    assert p.base_url == server.url + "/api/gateway"


def test_no_kilo_key_is_refused_before_any_request(monkeypatch):
    _only_kilo_key(monkeypatch)
    monkeypatch.delenv("KILO_API_KEY")
    p = get_provider("kilo:kilo-auto/efficient", Config())
    with pytest.raises(ProviderError, match="no Kilo Code API key"):
        collect(p)


# -------------------------------------------------------------------- streaming
def test_kilo_streams_content_and_drops_reasoning(monkeypatch, offline, server):
    _only_kilo_key(monkeypatch)
    monkeypatch.setenv("FREEFALL_KILO_BASE_URL", server.url)
    server.routes[("POST", "/chat/completions")] = lambda body: sse(
        {"model": "deepseek/deepseek-v4.1-flash", "choices": [{"delta": {"role": "assistant"}}]},
        {"choices": [{"delta": {"reasoning": "The button is at 120 340."}}]},
        {"choices": [{"delta": {"content": "click 120 340"}}]},
        {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 40, "completion_tokens": 9}},
    )
    p = get_provider("kilo:kilo-auto/efficient", Config())
    assert collect(p, max_tokens=120) == "click 120 340"
    req = server.requests[0]
    assert req["path"] == "/chat/completions"
    assert req["headers"]["authorization"] == f"Bearer {KEY}"
    assert req["body"]["model"] == "kilo-auto/efficient"
    assert req["body"]["stream"] is True
    assert "reasoning_effort" not in req["body"], "the gateway takes no reasoning_effort"
    assert p.timing.input_tokens == 40 and p.timing.output_tokens == 9


def test_a_gateway_error_is_reported_without_the_key(monkeypatch, offline, server, caplog):
    _only_kilo_key(monkeypatch)
    monkeypatch.setenv("FREEFALL_KILO_BASE_URL", server.url)

    def bad(_):
        return sse({"error": {"code": "INVALID_TOKEN", "message": f"bad key {KEY}"}})

    server.routes[("POST", "/chat/completions")] = bad
    p = get_provider("kilo:kilo-auto/efficient", Config())
    with pytest.raises(ProviderError) as exc:
        collect(p)
    assert "kilo error" in str(exc.value) and KEY not in str(exc.value)
    assert KEY not in caplog.text


# ---------------------------------------------------------------------- catalog
def test_kilo_has_a_public_catalog_in_the_openrouter_shape():
    assert "kilo" in catalog.CATALOG_VENDORS
    assert catalog.catalog_url("kilo", Config()) == "https://api.kilo.ai/api/gateway/models"
    body = {
        "data": [
            {
                "id": "kilo-auto/efficient",
                "name": "Auto Efficient",
                "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
                "supported_parameters": ["max_tokens", "temperature", "tools"],
                "context_length": 1000000,
            },
            {
                "id": "deepseek/deepseek-v4.1-flash",
                "name": "DeepSeek V4.1 Flash",
                "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                "supported_parameters": ["max_tokens"],
                "context_length": 128000,
            },
        ]
    }
    models = {m.id: m for m in catalog.parse("kilo", body)}
    auto = models["kilo-auto/efficient"]
    assert auto.vision and auto.tools and auto.context == 1000000 and auto.name == "Auto Efficient"
    assert not models["deepseek/deepseek-v4.1-flash"].vision
    assert [
        m.id for m in catalog.Catalog("kilo", list(models.values()), 0.0, "test").filtered(vision=True, tools=True)
    ] == ["kilo-auto/efficient"]


# ------------------------------------------------------------- defaults and names
def test_a_kilo_key_alone_picks_auto_efficient(monkeypatch):
    assert ("kilo", "kilo-auto/efficient") in first_model.STATIC_DEFAULTS
    assert first_model.default_model("kilo") == "kilo-auto/efficient"
    assert first_model.pick(lambda v: v == "kilo", lambda: False, lambda: []) == "kilo:kilo-auto/efficient"


def test_kilo_routes_to_the_models_company_as_a_router():
    # Like OpenRouter and Vercel: a vendor-prefixed model is that company's.
    assert "kilo" in Config().base_urls
    assert _service("kilo:anthropic/claude-sonnet-4.6") == ("kilo", "anthropic")
    assert _service("kilo:kilo-auto/efficient") == ("kilo", "kilo-auto")
    assert VENDOR_NAMES["kilo"] == "Kilo Code"
