"""OpenCode Console inference provider: OpenCode Models, Go and provider links.

One OPENCODE_API_KEY reaches three OpenAI Chat Completions endpoints:
opencode:<model> (pay-as-you-go), opencode-go:<model> (Go / Go Plus / Go Teams)
and opencode-provider:<model> (a Console provider connection with its own URL).
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from freefall import cli
from freefall.config import DEFAULT_BASE_URLS, DEFAULT_KEY_ENVS, Config, load_config
from freefall.providers import VENDORS, _http, get_provider
from freefall.providers.base import Message, ProviderError
from freefall.safety import egress
from freefall.types import Frame

FRAME = Frame(b"jpg", 4, 2, 0.0)
MSGS = [Message("system", "sys"), Message("user", "do it")]


def sse(events):
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


@pytest.fixture
def mock(monkeypatch):
    seen = []

    def install(handler):
        def wrapped(request):
            seen.append(request)
            return handler(request)

        c = httpx.AsyncClient(transport=httpx.MockTransport(wrapped))
        monkeypatch.setattr(_http, "client", lambda base_url="": c)
        return seen

    return install


def collect(provider, images=(FRAME,)):
    async def go():
        return [c async for c in provider.stream(MSGS, images=images, max_tokens=50)]

    return asyncio.run(go())


def test_opencode_plans_and_key_defaults():
    assert VENDORS["opencode"] == VENDORS["opencode-go"] == VENDORS["opencode-provider"] == "opencode"
    assert DEFAULT_KEY_ENVS["opencode"] == ["OPENCODE_API_KEY"]
    assert DEFAULT_BASE_URLS["opencode"] == "https://opencode.ai/inference/openai/v1"
    assert DEFAULT_BASE_URLS["opencode-go"] == "https://opencode.ai/inference/go/openai/v1"
    assert cli._key_vendor("opencode:claude-haiku-5-5") == "opencode"
    assert cli._key_vendor("opencode-go:kimi-k3") == "opencode"
    assert cli._key_vendor("opencode-provider:m") == "opencode"
    assert cli.APP_PROVIDERS["opencode"] == "opencode"
    assert cli.KEY_ENV_FOR["opencode"] == "OPENCODE_API_KEY"


@pytest.mark.parametrize(
    "spec, url",
    [
        ("opencode:claude-haiku-5-5", "https://opencode.ai/inference/openai/v1/chat/completions"),
        ("opencode-go:kimi-k3", "https://opencode.ai/inference/go/openai/v1/chat/completions"),
    ],
)
def test_opencode_models_and_go_stream_through_chat_completions(mock, monkeypatch, spec, url):
    seen = mock(lambda r: sse([{"choices": [{"delta": {"content": "click 1 2\n"}}]}]))
    monkeypatch.setenv("OPENCODE_API_KEY", "fixture-opencode-key")
    cfg = Config()
    p = get_provider(spec, cfg)
    assert p.vendor == spec.split(":")[0] and p.name == spec
    assert collect(p) == ["click 1 2\n"]
    req = seen[0]
    assert str(req.url) == url
    assert req.headers["authorization"] == "Bearer fixture-opencode-key"
    assert req.headers["x-opencode-session"].startswith("ses_")
    body = json.loads(req.content)
    assert body["model"] == spec.split(":", 1)[1] and body["stream"] is True
    assert body["messages"][-1]["content"][0]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_session_header_is_stable_for_one_provider_and_fresh_for_the_next(mock, monkeypatch):
    seen = mock(lambda r: sse([{"choices": [{"delta": {"content": "ok"}}]}]))
    monkeypatch.setenv("OPENCODE_API_KEY", "fixture-opencode-key")
    p = get_provider("opencode-go:kimi-k3", Config())
    collect(p, images=())
    collect(p, images=())
    assert seen[0].headers["x-opencode-session"] == seen[1].headers["x-opencode-session"]
    other = get_provider("opencode-go:kimi-k3", Config())
    collect(other, images=())
    assert seen[2].headers["x-opencode-session"] != seen[0].headers["x-opencode-session"]


def test_opencode_provider_connection_uses_its_own_base_url(mock, monkeypatch, tmp_path):
    seen = mock(lambda r: sse([{"choices": [{"delta": {"content": "ok"}}]}]))
    monkeypatch.setenv("OPENCODE_API_KEY", "fixture-opencode-key")
    monkeypatch.setenv("FREEFALL_OPENCODE_PROVIDER_BASE_URL", "https://opencode.ai/inference/custom/conn_fixture/")
    p = get_provider("opencode-provider:deepseek-v4.1-flash", Config())
    assert collect(p, images=()) == ["ok"]
    assert str(seen[0].url) == "https://opencode.ai/inference/custom/conn_fixture/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer fixture-opencode-key"

    # The same from the config file ([base_urls] opencode-provider).
    monkeypatch.delenv("FREEFALL_OPENCODE_PROVIDER_BASE_URL")
    conf = tmp_path / "c.toml"
    conf.write_text(
        '[base_urls]\nopencode-provider = "https://opencode.ai/inference/custom/conn_toml"\n',
        encoding="utf-8",
    )
    collect(get_provider("opencode-provider:m", load_config(conf)), images=())
    assert str(seen[1].url) == "https://opencode.ai/inference/custom/conn_toml/chat/completions"


def test_opencode_requires_a_key_and_a_provider_url(monkeypatch):
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    monkeypatch.delenv("FREEFALL_OPENCODE_PROVIDER_BASE_URL", raising=False)
    monkeypatch.delenv("OPENCODE_COMPATIBLE_API_KEY", raising=False)
    p = get_provider("opencode:claude-haiku-5-5", Config())
    with pytest.raises(ProviderError, match=r"no OpenCode API key \(set OPENCODE_API_KEY\)"):
        collect(p)
    with pytest.raises(ProviderError, match=r"no base URL for opencode-provider.*FREEFALL_OPENCODE_PROVIDER_BASE_URL"):
        get_provider("opencode-provider:m", Config())
    # The key is OpenAI's only when OPENCODE_API_KEY is set, never another vendor's.
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-openai-key")
    with pytest.raises(ProviderError, match="no OpenCode API key"):
        collect(get_provider("opencode:claude-haiku-5-5", Config()))


def test_opencode_base_url_overrides_and_safety(monkeypatch):
    monkeypatch.delenv("FREEFALL_ALLOW_CLEARTEXT_BASE_URL", raising=False)
    cfg = Config()
    cfg.base_urls["opencode"] = "http://gateway.example/v1"
    with pytest.raises(ValueError, match="cleartext"):
        get_provider("opencode:m", cfg)
    cfg.base_urls["opencode"] = "https://user:s3cret-value@example.com/v1"
    with pytest.raises(ValueError, match="credentials"):
        get_provider("opencode:m", cfg)


def test_opencode_is_remote_and_egress_uses_the_configured_spec(monkeypatch):
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    cfg = Config(provider="opencode-go:kimi-k3", decider="local", stt="off")
    assert not egress.is_local("provider", "opencode-go:kimi-k3", cfg)
    assert egress.check("provider", "opencode-go:kimi-k3", cfg) == "opencode-go:kimi-k3"
    with pytest.raises(ValueError, match="not allowed"):
        egress.check("provider", "opencode-go:other-model", cfg)


def test_opencode_notes_doctor_and_ping(monkeypatch):
    monkeypatch.setenv("OPENCODE_API_KEY", "fixture-opencode-key-not-real")
    cfg = Config(provider="opencode-go:kimi-k3", decider="local", stt="off")
    assert cli.serve_notes(cfg) == ["model opencode-go:kimi-k3 uses OPENCODE_API_KEY, from this environment"]
    report = cli.selected_key_report(cfg, "OpenCode", True)
    assert "Its key OPENCODE_API_KEY is available here" in report[0]
    assert "saved in the Keychain" in report[1]
    specs = cli._ping_specs(cfg)
    assert "opencode-go:kimi-k3" in specs
    assert "opencode:claude-haiku-5-5" not in specs
    # With the default OpenCode Models provider selected, the default ping uses it.
    assert "opencode:claude-haiku-5-5" in cli._ping_specs(Config(provider="opencode:claude-haiku-5-5"))


def test_doctor_asks_for_the_provider_connection_url(monkeypatch):
    monkeypatch.setenv("OPENCODE_API_KEY", "fixture-opencode-key-not-real")
    monkeypatch.delenv("FREEFALL_OPENCODE_PROVIDER_BASE_URL", raising=False)
    cfg = Config(provider="opencode-provider:deepseek-v4.1-flash", decider="local", stt="off")
    fixes = cli.doctor_fixes([], {"opencode"}, set(), cfg)
    assert any("FREEFALL_OPENCODE_PROVIDER_BASE_URL" in f and "Console > Providers" in f for f in fixes)


def test_opencode_key_shape_is_redacted():
    from freefall.redact import redact

    assert redact("bad key oc_sk_AbCdEf0123456789xyz here") == "bad key [redacted] here"
