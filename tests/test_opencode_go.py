"""OpenCode Go provider: OpenAI-compatible Chat Completions with Go's headers.

Go refuses a request without a client user agent and a stable
`x-opencode-session` header (HTTP 400), so the adapter sends both. Every
network answer here comes from httpx.MockTransport; nothing leaves the test."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from freefall import __version__
from freefall.cli import _key_vendor, _vendor_has_key
from freefall.config import Config
from freefall.providers import VENDORS, _http, get_provider
from freefall.providers.base import Frame, Message, ProviderError
from freefall.providers.opencode_go import OpenCodeGoProvider, model_id

KEY = "oc_go_test_secret_0000_not_a_real_key"
FRAME = Frame(b"\x89PNG\r\n\x1a\nsmall", 4, 2, 0.0)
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


def cfg_with(monkeypatch, **env):
    for name in ("OPENCODE_API_KEY", "OPENCODE_GO_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return Config()


def streaming_reply(events=None):
    return sse(
        events
        or [
            {"choices": [{"delta": {"content": "click 10 "}}]},
            {"choices": [{"delta": {"content": "20\n"}}]},
            {
                "choices": [{"delta": {"role": "assistant", "content": None}}],
                "usage": {"prompt_tokens": 21, "completion_tokens": 3},
            },
        ]
    )


def test_spec_resolves_to_the_go_provider_with_its_defaults(mock, monkeypatch):
    mock(lambda r: streaming_reply())
    p = get_provider("opencode-go:deepseek-v4.1-flash", cfg_with(monkeypatch, OPENCODE_API_KEY=KEY))
    assert isinstance(p, OpenCodeGoProvider) and p.vendor == "opencode-go"
    assert p.model == "deepseek-v4.1-flash"
    assert p.base_url == "https://opencode.ai/inference/go/openai/v1"
    assert VENDORS["opencode-go"] == "opencode_go"


def test_request_carries_go_headers_and_a_stable_session_id(mock, monkeypatch):
    """A server with Go's rule: no x-opencode-session -> 400, like the real API."""

    def strict(request):
        if not request.headers.get("x-opencode-session"):
            return httpx.Response(400, json={"error": {"message": "Request is missing x-opencode-session"}})
        return streaming_reply()

    seen = mock(strict)
    p = get_provider("opencode-go:deepseek-v4.1-flash", cfg_with(monkeypatch, OPENCODE_API_KEY=KEY))
    assert collect(p) == ["click 10 ", "20\n"]  # image frame included by collect()
    assert collect(p) == ["click 10 ", "20\n"]

    assert len(seen) == 2
    first, second = seen
    assert first.url == httpx.URL("https://opencode.ai/inference/go/openai/v1/chat/completions")
    assert first.headers["authorization"] == f"Bearer {KEY}"
    assert (
        first.headers["x-opencode-session"]
        and first.headers["x-opencode-session"] == second.headers["x-opencode-session"]
    )
    assert first.headers["user-agent"] == f"freefall/{__version__}"
    body = json.loads(first.content)
    assert body["model"] == "deepseek-v4.1-flash" and body["stream"] is True
    assert body["messages"][0] == {"role": "system", "content": "sys"}
    parts = body["messages"][-1]["content"]
    assert parts[0]["type"] == "image_url" and parts[0]["image_url"]["url"].startswith("data:image/")
    assert p.timing.input_tokens == 21 and p.timing.output_tokens == 3 and p.timing.first_token_at is not None

    other = get_provider("opencode-go:deepseek-v4.1-flash", cfg_with(monkeypatch, OPENCODE_API_KEY=KEY))
    assert other.session_id != p.session_id  # a new task/conversation gets its own session id


def test_a_session_id_is_never_empty_even_when_injected():
    base = "https://opencode.ai/inference/go/openai/v1"
    for blank in (None, "", "   "):
        p = OpenCodeGoProvider("deepseek-v4.1-flash", KEY, base, session_id=blank)
        sid = p.headers()["x-opencode-session"]
        assert len(sid) == 32 and sid == sid.strip()
    assert OpenCodeGoProvider("deepseek-v4.1-flash", KEY, base, session_id="  abc  ").session_id == "abc"


def test_an_unsupported_effort_does_not_suppress_thinking_off(mock, monkeypatch):
    seen = mock(lambda r: streaming_reply())
    cfg = cfg_with(monkeypatch, OPENCODE_API_KEY=KEY)
    cfg.reasoning_effort = "minimal"  # not one of Go's efforts
    collect(get_provider("opencode-go:deepseek-v4.1-flash", cfg))
    assert json.loads(seen[0].content)["reasoning_effort"] == "none"


def test_deepseek_uses_the_0_1000_grid_and_others_keep_pixels(mock, monkeypatch):
    mock(lambda r: streaming_reply())
    cfg = cfg_with(monkeypatch, OPENCODE_API_KEY=KEY)
    assert get_provider("opencode-go:deepseek-v4.1-flash", cfg).coordinate_space == "norm1000"
    assert get_provider("opencode-go:deepseek-v4.1-flash-fast", cfg).coordinate_space == "norm1000"
    assert get_provider("opencode-go:kimi-k3", cfg).coordinate_space == "pixels"


def test_a_model_that_is_only_a_variant_suffix_is_refused(mock, monkeypatch):
    seen = mock(lambda r: streaming_reply())
    with pytest.raises(ValueError, match="must not be empty"):
        get_provider("opencode-go:#low", cfg_with(monkeypatch, OPENCODE_API_KEY=KEY))
    assert seen == []


def test_the_plain_compatible_provider_would_be_refused(mock, monkeypatch):
    """Why this adapter exists: openai-compatible sends no x-opencode-session."""

    def strict(request):
        if not request.headers.get("x-opencode-session"):
            return httpx.Response(
                400,
                json={"error": {"message": "Request is missing x-opencode-session and cannot be routed efficiently"}},
            )
        return streaming_reply()

    mock(strict)
    cfg = cfg_with(monkeypatch, OPENAI_COMPATIBLE_API_KEY=KEY)
    cfg.base_urls["openai-compatible"] = "https://opencode.ai/inference/go/openai/v1"
    p = get_provider("openai-compatible:deepseek-v4.1-flash", cfg)
    with pytest.raises(ProviderError) as exc:
        collect(p)
    assert "HTTP 400" in str(exc.value) and "x-opencode-session" in str(exc.value)


def test_variant_suffix_is_dropped_and_becomes_reasoning_effort(mock, monkeypatch):
    seen = mock(lambda r: streaming_reply())
    assert model_id("deepseek-v4.1-flash#low") == "deepseek-v4.1-flash"
    assert model_id("deepseek-v4.1-flash") == "deepseek-v4.1-flash"
    p = get_provider("opencode-go:deepseek-v4.1-flash#low", cfg_with(monkeypatch, OPENCODE_API_KEY=KEY))
    collect(p)
    body = json.loads(seen[0].content)
    assert body["model"] == "deepseek-v4.1-flash" and body["reasoning_effort"] == "low"


def test_deepseek_flash_thinks_off_unless_told_otherwise(mock, monkeypatch):
    seen = mock(lambda r: streaming_reply())
    collect(get_provider("opencode-go:deepseek-v4.1-flash", cfg_with(monkeypatch, OPENCODE_API_KEY=KEY)))
    assert json.loads(seen[0].content)["reasoning_effort"] == "none"

    # A variant wins over the default and over the config.
    cfg = cfg_with(monkeypatch, OPENCODE_API_KEY=KEY)
    cfg.reasoning_effort = "high"
    collect(get_provider("opencode-go:deepseek-v4.1-flash#low", cfg))
    assert json.loads(seen[1].content)["reasoning_effort"] == "low"
    collect(get_provider("opencode-go:deepseek-v4.1-flash", cfg))
    assert json.loads(seen[2].content)["reasoning_effort"] == "high"

    # Other models get no reasoning_effort unless configured; unknown suffixes are dropped.
    p = get_provider("opencode-go:kimi-k3#weird", cfg_with(monkeypatch, OPENCODE_API_KEY=KEY))
    assert p.model == "kimi-k3" and p.reasoning_effort == ""
    collect(p)
    assert "reasoning_effort" not in json.loads(seen[3].content)


def test_keys_read_from_opencode_env_names(monkeypatch):
    cfg = cfg_with(monkeypatch)
    spec = "opencode-go:deepseek-v4.1-flash"
    assert _key_vendor(spec) == "opencode-go"
    assert not _vendor_has_key(cfg, spec)
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "go-key")
    assert _vendor_has_key(cfg, spec)
    monkeypatch.setenv("OPENCODE_API_KEY", "shared-key")
    assert cfg.api_key("opencode-go") == "shared-key"  # OPENCODE_API_KEY is tried first


def test_a_missing_key_is_refused_before_any_request(mock, monkeypatch):
    seen = mock(lambda r: streaming_reply())
    p = get_provider("opencode-go:deepseek-v4.1-flash", cfg_with(monkeypatch))
    with pytest.raises(ProviderError) as exc:
        collect(p)
    assert "OPENCODE_API_KEY" in str(exc.value) and seen == []


def test_base_url_can_be_overridden_by_env(mock, monkeypatch):
    seen = mock(lambda r: streaming_reply())
    cfg = cfg_with(monkeypatch, OPENCODE_API_KEY=KEY, FREEFALL_OPENCODE_GO_BASE_URL="http://127.0.0.1:9999/v1/")
    p = get_provider("opencode-go:deepseek-v4.1-flash", cfg)
    assert p.base_url == "http://127.0.0.1:9999/v1"
    collect(p)
    assert seen[0].url == httpx.URL("http://127.0.0.1:9999/v1/chat/completions")


def test_errors_never_carry_the_key(mock, monkeypatch):
    mock(lambda r: httpx.Response(401, json={"error": {"message": f"Invalid credential: {KEY}"}}))
    p = get_provider("opencode-go:deepseek-v4.1-flash", cfg_with(monkeypatch, OPENCODE_API_KEY=KEY))
    with pytest.raises(ProviderError) as exc:
        collect(p)
    assert "HTTP 401" in str(exc.value) and KEY not in str(exc.value)


def test_a_go_model_spec_needs_a_named_model():
    with pytest.raises(ValueError, match="needs a model"):
        get_provider("opencode-go:", Config())
