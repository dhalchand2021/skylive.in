"""Local OpenAI-compatible vendors (lmstudio, vllm) never inherit OPENAI_COMPATIBLE_API_KEY."""

import asyncio
import json

import httpx
import pytest

from freefall.config import Config, load_config
from freefall.providers import _http, get_provider
from freefall.providers.base import Message

MSGS = [Message("user", "ping")]
ENV_VARS = (
    "OPENAI_COMPATIBLE_API_KEY",
    "OLLAMA_API_KEY",
    "CUSTOM_LOCAL_KEY",
    "FREEFALL_LMSTUDIO_BASE_URL",
    "FREEFALL_VLLM_BASE_URL",
    "FREEFALL_OLLAMA_BASE_URL",
    "FREEFALL_OPENAI_COMPATIBLE_BASE_URL",
)


def _sse_ok() -> httpx.Response:
    event = json.dumps({"choices": [{"delta": {"content": "wait 1\n"}}]})
    body = f"data: {event}\n\ndata: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


def _collect(provider) -> list[str]:
    async def go() -> list[str]:
        return [chunk async for chunk in provider.stream(MSGS, images=(), max_tokens=20)]

    return asyncio.run(go())


@pytest.fixture
def clean_env(monkeypatch):
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


@pytest.fixture
def capture_http(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _sse_ok()

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(_http, "client", lambda base_url="": client)
    return seen


@pytest.mark.parametrize(("vendor", "port"), [("lmstudio", 1234), ("vllm", 8000)])
def test_openai_compatible_key_never_goes_to_lmstudio_or_vllm(clean_env, capture_http, vendor, port):
    compat_token = "-".join(["synthetic", "compat", "gateway"])
    ollama_token = "-".join(["synthetic", "ollama", "gateway"])
    clean_env.setenv("OPENAI_COMPATIBLE_API_KEY", compat_token)
    clean_env.setenv("OLLAMA_API_KEY", ollama_token)

    cfg = Config()
    provider = get_provider(f"{vendor}:qwen3-vl", cfg)
    assert "authorization" not in provider.headers()
    assert cfg.api_key_source(vendor) is None

    assert _collect(provider) == ["wait 1\n"]
    assert len(capture_http) == 1
    assert capture_http[0].url.port == port
    assert "authorization" not in capture_http[0].headers


@pytest.mark.parametrize(("vendor", "other"), [("lmstudio", "vllm"), ("vllm", "lmstudio")])
def test_explicit_keys_mapping_reaches_only_named_local_vendor(clean_env, capture_http, tmp_path, vendor, other):
    compat_token = "-".join(["synthetic", "compat", "gateway"])
    custom_token = "-".join(["synthetic", vendor, "override"])
    clean_env.setenv("OPENAI_COMPATIBLE_API_KEY", compat_token)
    clean_env.setenv("CUSTOM_LOCAL_KEY", custom_token)

    path = tmp_path / "freefall.toml"
    path.write_text(f'[keys]\n{vendor} = "CUSTOM_LOCAL_KEY"\n', encoding="utf-8")
    cfg = load_config(path)

    assert _collect(get_provider(f"{vendor}:m", cfg)) == ["wait 1\n"]
    assert _collect(get_provider(f"{other}:m", cfg)) == ["wait 1\n"]
    assert capture_http[0].headers["authorization"] == f"Bearer {custom_token}"
    assert "authorization" not in capture_http[1].headers


def test_explicit_keys_mapping_can_opt_in_to_openai_compatible_key(clean_env, capture_http, tmp_path):
    compat_token = "-".join(["synthetic", "compat", "optin"])
    clean_env.setenv("OPENAI_COMPATIBLE_API_KEY", compat_token)

    path = tmp_path / "freefall.toml"
    path.write_text('[keys]\nlmstudio = "OPENAI_COMPATIBLE_API_KEY"\n', encoding="utf-8")
    cfg = load_config(path)

    assert _collect(get_provider("lmstudio:m", cfg)) == ["wait 1\n"]
    assert _collect(get_provider("vllm:m", cfg)) == ["wait 1\n"]
    assert capture_http[0].headers["authorization"] == f"Bearer {compat_token}"
    assert "authorization" not in capture_http[1].headers


def test_openai_compatible_and_ollama_keep_their_own_keys(clean_env, capture_http):
    compat_token = "-".join(["synthetic", "compat", "own"])
    ollama_token = "-".join(["synthetic", "ollama", "own"])
    clean_env.setenv("OPENAI_COMPATIBLE_API_KEY", compat_token)
    clean_env.setenv("OLLAMA_API_KEY", ollama_token)

    cfg = Config()
    for spec in ("openai-compatible:m", "ollama:m", "lmstudio:m", "vllm:m"):
        assert _collect(get_provider(spec, cfg)) == ["wait 1\n"]

    assert capture_http[0].headers["authorization"] == f"Bearer {compat_token}"
    assert capture_http[1].headers["authorization"] == f"Bearer {ollama_token}"
    assert "authorization" not in capture_http[2].headers
    assert "authorization" not in capture_http[3].headers
