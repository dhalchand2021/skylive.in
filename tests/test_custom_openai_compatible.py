"""Custom OpenAI-compatible providers.

Any vendor name the brain does not know is an OpenAI-compatible server once
it has a base URL configured (`[base_urls] my-gateway = "..."` or
`FREEFALL_MY_GATEWAY_BASE_URL`). It speaks `/chat/completions` with a Bearer
key from its own `<VENDOR>_API_KEY` variable (or `[keys]`), so two providers
never share a key. The app's "Custom provider" slot is the vendor `custom`:
`FREEFALL_CUSTOM_BASE_URL` and `CUSTOM_API_KEY`.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from freefall import cli
from freefall.config import Config, ConfigError, custom_key_env, load_config
from freefall.providers import _http, get_provider
from freefall.providers.base import Message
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


def test_custom_key_env_name():
    assert custom_key_env("custom") == "CUSTOM_API_KEY"
    assert custom_key_env("my-gateway") == "MY_GATEWAY_API_KEY"
    assert custom_key_env("Custom.Gateway") == "CUSTOM_GATEWAY_API_KEY"


def test_custom_vendor_from_base_urls_streams_chat_completions(mock, monkeypatch, tmp_path):
    seen = mock(lambda r: sse([{"choices": [{"delta": {"content": "click 1 2\n"}}]}]))
    monkeypatch.delenv("MY_GATEWAY_API_KEY", raising=False)
    monkeypatch.setenv("MY_GATEWAY_API_KEY", "fixture-custom-key")
    conf = tmp_path / "c.toml"
    conf.write_text('[base_urls]\nmy-gateway = "https://gateway.example/v1"\n', encoding="utf-8")
    cfg = load_config(conf)

    p = get_provider("my-gateway:vision-model", cfg)
    assert p.vendor == "my-gateway" and p.name == "my-gateway:vision-model"
    assert collect(p) == ["click 1 2\n"]
    req = seen[0]
    assert str(req.url) == "https://gateway.example/v1/chat/completions"
    assert req.headers["authorization"] == "Bearer fixture-custom-key"
    body = json.loads(req.content)
    assert body["model"] == "vision-model" and body["stream"] is True
    assert body["messages"][-1]["content"][0]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_the_app_slots_env_vars_resolve_to_the_custom_adapter(mock, monkeypatch):
    # What Freefall.app passes to the brain it starts: base URL as an env var
    # and the Keychain key as CUSTOM_API_KEY.
    seen = mock(lambda r: sse([{"choices": [{"delta": {"content": "wait 5\n"}}]}]))
    monkeypatch.setenv("FREEFALL_CUSTOM_BASE_URL", "https://api.groq.com/openai/v1/")
    monkeypatch.setenv("CUSTOM_API_KEY", "fixture-app-key")
    cfg = Config()

    p = get_provider("custom:llama-3.3-70b-versatile", cfg)
    assert collect(p, images=()) == ["wait 5\n"]
    assert str(seen[0].url) == "https://api.groq.com/openai/v1/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer fixture-app-key"


def test_keys_do_not_leak_between_custom_and_builtin_vendors(mock, monkeypatch):
    seen = mock(lambda r: sse([{"choices": [{"delta": {"content": "ok"}}]}]))
    for name in ("OPENAI_COMPATIBLE_API_KEY", "FIRST_API_KEY", "SECOND_API_KEY", "OLLAMA_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FIRST_API_KEY", "fixture-first")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "fixture-compatible")
    cfg = Config(
        base_urls={
            **Config().base_urls,
            "first": "https://first.example/v1",
            "second": "https://second.example/v1",
            "local-custom": "http://127.0.0.1:9100/v1",
        }
    )

    collect(get_provider("first:m", cfg), images=())
    assert seen[0].headers["authorization"] == "Bearer fixture-first"
    # No SECOND_API_KEY: the openai-compatible key is not sent to another host.
    collect(get_provider("second:m", cfg), images=())
    assert "authorization" not in seen[1].headers
    # A loopback custom server is keyless unless its own key is set.
    collect(get_provider("local-custom:m", cfg), images=())
    assert "authorization" not in seen[2].headers
    # And a custom key never goes to Ollama or back.
    collect(get_provider("ollama:m", cfg), images=())
    assert "authorization" not in seen[3].headers


def test_a_keys_table_entry_overrides_the_custom_key_env(mock, monkeypatch, tmp_path):
    seen = mock(lambda r: sse([{"choices": [{"delta": {"content": "ok"}}]}]))
    monkeypatch.delenv("MY_GATEWAY_API_KEY", raising=False)
    monkeypatch.setenv("GATEWAY_TOKEN", "fixture-table-key")
    conf = tmp_path / "c.toml"
    conf.write_text(
        '[base_urls]\nmy-gateway = "https://gateway.example/v1"\n[keys]\nmy-gateway = "GATEWAY_TOKEN"\n',
        encoding="utf-8",
    )
    cfg = load_config(conf)
    assert cfg.key_env_names("my-gateway") == ["GATEWAY_TOKEN"]
    assert cfg.api_key_source("my-gateway") == "GATEWAY_TOKEN"
    collect(get_provider("my-gateway:m", cfg), images=())
    assert seen[0].headers["authorization"] == "Bearer fixture-table-key"


def test_unknown_vendor_without_a_base_url_is_refused_with_a_hint():
    cfg = Config(base_urls={k: v for k, v in Config().base_urls.items()})
    with pytest.raises(ConfigError, match="custom OpenAI-compatible vendor") as exc:
        get_provider("my-gateway:m", cfg)
    assert "FREEFALL_<VENDOR>_BASE_URL" in str(exc.value) and "base_urls" in str(exc.value)


@pytest.mark.parametrize("vendor", ["bad vendor", "/etc/passwd", "x" * 65, "-leading", ""])
def test_invalid_custom_vendor_names_are_refused(vendor):
    cfg = Config(base_urls={**Config().base_urls, vendor: "https://gateway.example/v1"})
    with pytest.raises(ConfigError):
        get_provider(f"{vendor}:m", cfg)


def test_custom_base_url_still_obeys_the_brain_url_rules(monkeypatch):
    monkeypatch.delenv("FREEFALL_ALLOW_CLEARTEXT_BASE_URL", raising=False)
    cfg = Config(base_urls={**Config().base_urls, "custom": "http://gateway.example/v1"})
    with pytest.raises(ValueError, match="cleartext"):
        get_provider("custom:m", cfg)
    cfg.base_urls["custom"] = "https://user:s3cret-value@example.com/v1"
    with pytest.raises(ValueError, match="credentials"):
        get_provider("custom:m", cfg)


def test_custom_loopback_servers_are_local_and_remote_ones_are_not(monkeypatch):
    monkeypatch.delenv("FREEFALL_CUSTOM_BASE_URL", raising=False)
    local = Config(
        provider="local-custom:m",
        decider="local",
        base_urls={**Config().base_urls, "local-custom": "http://127.0.0.1:9100/v1"},
    )
    assert egress.is_local("provider", "local-custom:m", local)
    assert egress.check("provider", "local-custom:m", local) == "local-custom:m"
    assert egress.check("decider", "structured:local-custom:m", local) == "structured:local-custom:m"

    cfg = Config(
        provider="local-custom:m",
        decider="local",
        base_urls={**Config().base_urls, "local-custom": "https://gateway.example/v1"},
    )
    assert not egress.is_local("provider", "local-custom:m", cfg)
    assert egress.check("provider", "local-custom:m", cfg) == "local-custom:m"  # the configured planner
    with pytest.raises(ValueError, match="not allowed"):
        egress.check("provider", "local-custom:other", cfg)
    cfg.allowed_providers = ["local-custom"]
    assert egress.check("provider", "local-custom:other", cfg) == "local-custom:other"


def test_notes_and_doctor_name_the_custom_key_variable(monkeypatch):
    monkeypatch.setenv("MY_GATEWAY_API_KEY", "fixture-custom-key-not-real")
    cfg = Config(
        provider="my-gateway:model",
        decider="local",
        stt="off",
        base_urls={**Config().base_urls, "my-gateway": "https://gateway.example/v1"},
    )
    assert cfg.api_key_source("my-gateway") == "MY_GATEWAY_API_KEY"
    notes = cli.serve_notes(cfg)
    assert "model my-gateway:model uses MY_GATEWAY_API_KEY, from this environment" in notes
    lines = cli.selected_key_report(cfg, None, None)
    assert "Its key MY_GATEWAY_API_KEY is available here" in lines[0]
    monkeypatch.delenv("MY_GATEWAY_API_KEY")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "fixture-other-key")
    fixes = cli.doctor_fixes([], {"openai"}, set(), cfg)
    assert any("needs MY_GATEWAY_API_KEY, which is not set" in f for f in fixes)


def test_selected_key_report_and_notes_handle_custom_app_and_local_servers(monkeypatch):
    lines = cli.selected_key_report(Config(provider="fake:demo"), "Groq", None)
    assert any("(a custom provider)" in line for line in lines)
    monkeypatch.delenv("CUSTOM_API_KEY", raising=False)
    monkeypatch.setenv("FREEFALL_CUSTOM_BASE_URL", "http://127.0.0.1:9100/v1")
    local = Config(provider="custom:m", decider="local", stt="off")
    assert "model custom:m needs no key (a server on this computer)" in cli.serve_notes(local)
    assert cli.selected_key_report(local, None, None)[0] == "Selected model: custom:m (needs no key)"


def test_app_slot_loopback_custom_server_needs_no_key(monkeypatch):
    from test_firstrun import _session

    from freefall.server.dispatch import MissingKey

    monkeypatch.delenv("CUSTOM_API_KEY", raising=False)
    monkeypatch.setenv("FREEFALL_CUSTOM_BASE_URL", "http://127.0.0.1:9100/v1")
    local = Config(provider="custom:m", decider="local", stt="off")

    async def run():
        async with _session(local, "dry-run") as (_, s):
            s.require_key("custom:m")  # local server, no key: allowed
            monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "fixture-other-key")
            s.require_key("custom:m")  # another server's key is not needed either

    asyncio.run(run())
    monkeypatch.setenv("FREEFALL_CUSTOM_BASE_URL", "https://api.example/v1")
    with pytest.raises(MissingKey) as exc:
        asyncio.run(run())
    assert exc.value.env == "CUSTOM_API_KEY"


def test_doctor_ping_includes_the_configured_custom_provider(monkeypatch):
    monkeypatch.setenv("CUSTOM_API_KEY", "fixture-key")
    cfg = Config(provider="custom:my-model", base_urls={**Config().base_urls, "custom": "https://api.example/v1"})
    monkeypatch.setattr(cli, "DEFAULT_PING_MODELS", {})
    assert cli._ping_specs(cfg) == ["custom:my-model"]
