"""cc-switch provider: the local proxy Claude Code and Codex already use.

No key of its own: the proxy adds it. A route name (`claude`, `codex`) takes
the model that app uses now, so changing the provider in cc-switch changes
Freefall too. Two wires on one port (Anthropic Messages for Claude models,
OpenAI Responses for the rest), a loopback-only address, and a plain-words
error when the proxy is not running.
"""

import asyncio
import json

import httpx
import pytest

from freefall.config import Config, ConfigError, load_config
from freefall.providers import _http, get_provider
from freefall.providers import ccswitch
from freefall.providers.base import Message, ProviderError
from freefall.providers.ccswitch import (
    CLAUDE_FALLBACK,
    CODEX_FALLBACK,
    DEFAULT_BASE_URL,
    WIRE_MESSAGES,
    WIRE_RESPONSES,
    CCSwitchProvider,
    check_loopback,
    claude_model,
    codex_model,
    is_claude_model,
    route_model,
)
from freefall.types import Frame

FRAME = Frame(b"jpg", 4, 2, 0.0)
MSGS = [Message("system", "sys"), Message("user", "do it")]


def sse(events):
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


def messages_stream(*texts):
    """The events Claude Code's wire sends for a reply of `texts`."""
    return sse(
        [
            {"type": "message_start", "message": {"usage": {"input_tokens": 12}}},
            *[{"type": "content_block_delta", "delta": {"type": "text_delta", "text": t}} for t in texts],
            {"type": "message_delta", "usage": {"output_tokens": 4}},
            {"type": "message_stop"},
        ]
    )


def responses_stream(*texts):
    """The events Codex's wire sends for a reply of `texts`."""
    return sse(
        [
            {"type": "response.created", "response": {"id": "resp_1"}},
            *[{"type": "response.output_text.delta", "delta": t} for t in texts],
            {"type": "response.completed", "response": {"usage": {"input_tokens": 7, "output_tokens": 3}}},
        ]
    )


@pytest.fixture
def mock(monkeypatch):
    """One MockTransport for the proxy. `seen` holds every request it made, with
    the JSON body it carried (`seen[i].body`)."""
    seen = []
    routes = {}

    def handler(request):
        body = request.read()
        request.body = json.loads(body) if body else None
        seen.append(request)
        for path, answer in routes.items():
            if request.url.path == path:
                return answer(request) if callable(answer) else answer
        return httpx.Response(404, json={"error": "no route"})

    def install(**by_path):
        routes.update(by_path)
        c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(_http, "client", lambda base_url="": c)
        return seen

    return install


def posted(seen, path):
    """The request the provider sent to `path` (auto wire asks /v1/models first)."""
    return next(r for r in seen if r.method == "POST" and r.url.path == path)


def collect(provider, images=(FRAME,)):
    async def go():
        return [c async for c in provider.stream(MSGS, images=images, max_tokens=50)]

    return asyncio.run(go())


def cfg_with(monkeypatch, **env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return Config()


# ------------------------------------------------------------------- routing
def test_claude_models_take_the_messages_wire():
    for name in ("claude-sonnet-5", "claude-haiku-5-5", "anthropic/claude-opus-5-5", "Claude-Sonnet-5"):
        assert is_claude_model(name), name


def test_other_models_take_the_responses_wire():
    for name in ("gpt-6.2-sol", "glm-5.2", "gemini-3.1-flash-lite", "deepseek-flash"):
        assert not is_claude_model(name), name


def test_a_named_wire_wins_over_the_model_name():
    p = CCSwitchProvider("gpt-6.2-sol", DEFAULT_BASE_URL, wire=WIRE_MESSAGES)
    assert p.wire_for() == WIRE_MESSAGES


def test_the_wire_follows_the_model_name():
    """No round trip to the proxy: the name decides, and a Claude model is
    what the Messages wire serves."""
    assert CCSwitchProvider("claude-sonnet-5", DEFAULT_BASE_URL).wire_for() == WIRE_MESSAGES
    assert CCSwitchProvider("gpt-6.2-sol", DEFAULT_BASE_URL).wire_for() == WIRE_RESPONSES
    assert CCSwitchProvider("anthropic/claude-opus-5-5", DEFAULT_BASE_URL).wire_for() == WIRE_MESSAGES
    assert CCSwitchProvider("glm-5.2", DEFAULT_BASE_URL).wire_for() == WIRE_RESPONSES


# --------------------------------------------------- taking over the apps
def test_the_codex_route_reads_the_model_codex_uses(tmp_path):
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".codex" / "config.toml").write_text(
        'model = "gpt-6.2-sol"\nmodel_reasoning_effort = "high"\n', encoding="utf-8"
    )
    assert codex_model(tmp_path) == "gpt-6.2-sol"


def test_the_codex_route_falls_back_when_the_file_is_missing(tmp_path):
    assert codex_model(tmp_path) == CODEX_FALLBACK


def test_the_codex_route_survives_a_broken_file(tmp_path):
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".codex" / "config.toml").write_text("model = [unclosed", encoding="utf-8")
    assert codex_model(tmp_path) == CODEX_FALLBACK


def test_the_claude_route_prefers_the_model_claude_code_names(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(
        json.dumps(
            {
                "env": {
                    "ANTHROPIC_AUTH_TOKEN": "PROXY_MANAGED",
                    "ANTHROPIC_MODEL": "glm-5.2",
                    "ANTHROPIC_DEFAULT_SONNET_MODEL": "claude-sonnet-5",
                }
            }
        ),
        encoding="utf-8",
    )
    assert claude_model(tmp_path) == "glm-5.2"


def test_the_claude_route_falls_back_to_the_sonnet_alias(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(
        json.dumps({"env": {"ANTHROPIC_DEFAULT_SONNET_MODEL": "claude-sonnet-5"}}), encoding="utf-8"
    )
    assert claude_model(tmp_path) == "claude-sonnet-5"


def test_the_claude_route_reads_a_top_level_key_too(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(
        json.dumps({"ANTHROPIC_MODEL": "claude-opus-5-5"}), encoding="utf-8"
    )
    assert claude_model(tmp_path) == "claude-opus-5-5"


def test_the_claude_route_never_returns_a_key(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(
        json.dumps({"env": {"ANTHROPIC_AUTH_TOKEN": "sk-secret", "ANTHROPIC_MODEL": "glm-5.2"}}), encoding="utf-8"
    )
    assert claude_model(tmp_path) == "glm-5.2"
    assert "sk-secret" not in claude_model(tmp_path)


def test_the_claude_route_falls_back_when_the_file_is_missing(tmp_path):
    assert claude_model(tmp_path) == CLAUDE_FALLBACK


def test_a_route_name_is_not_sent_as_a_model_name(monkeypatch):
    """The bug this guards: `ccswitch:codex` used to go out as model "codex"."""
    p = get_provider("ccswitch:codex", Config())
    assert p.model != "codex"
    assert p.model  # a real model, from Codex's settings or the fallback
    assert p.wire_for() == WIRE_RESPONSES

    p2 = get_provider("ccswitch:claude", Config())
    assert p2.model != "claude"
    assert p2.model
    assert p2.wire_for() == WIRE_MESSAGES


def test_route_model_picks_by_name():
    assert route_model("codex") == codex_model()
    assert route_model("claude") == claude_model()


# -------------------------------------------------------------------- safety
def test_a_remote_proxy_address_is_refused():
    with pytest.raises(ProviderError) as exc:
        check_loopback("http://10.0.0.5:15721")
    assert "only talks to a proxy on this Mac" in str(exc.value)


def test_loopback_addresses_are_allowed():
    for url in ("http://127.0.0.1:15721", "http://localhost:15721", "http://[::1]:15721"):
        check_loopback(url)


def test_a_remote_address_fails_before_any_request(mock, monkeypatch):
    seen = mock()
    p = CCSwitchProvider("claude-sonnet-5", "https://example.com")
    with pytest.raises(ProviderError):
        collect(p)
    assert seen == []  # nothing was sent


def test_health_and_models_refuse_a_remote_address_too(mock, monkeypatch):
    """The bug this guards: only `stream` checked loopback, so `models()` and
    `health()` reached whatever host the base URL named."""
    seen = mock(
        **{
            "/health": httpx.Response(200, json={"status": "healthy"}),
            "/v1/models": httpx.Response(200, json={"data": [{"id": "x"}]}),
        }
    )
    p = CCSwitchProvider("claude-sonnet-5", "https://example.com")

    async def go():
        return await p.health(), await p.models()

    health, models = asyncio.run(go())
    assert health is False
    assert models == []
    assert seen == []  # no request left this Mac


# ------------------------------------------------------------------- streams
def test_messages_stream(mock, monkeypatch):
    seen = mock(**{"/v1/messages": messages_stream("click 1 ", "2\n")})
    p = CCSwitchProvider("claude-sonnet-5", DEFAULT_BASE_URL)
    assert "".join(collect(p)) == "click 1 2\n"
    req = posted(seen, "/v1/messages")
    body = req.body
    assert body["stream"] is True
    assert body["model"] == "claude-sonnet-5"
    assert body["messages"][-1]["role"] == "user"
    # The screen goes as a base64 image block, before the text.
    blocks = body["messages"][-1]["content"]
    assert blocks[0]["type"] == "image"
    assert blocks[0]["source"]["media_type"] == FRAME.mime
    # No key of any kind: the proxy adds it.
    assert "authorization" not in req.headers
    assert "x-api-key" not in req.headers
    assert req.headers["anthropic-version"] == ccswitch.ANTHROPIC_VERSION


def test_responses_stream(mock, monkeypatch):
    seen = mock(**{"/v1/responses": responses_stream("press ", "cmd+t\n")})
    p = CCSwitchProvider("gpt-6.2-sol", DEFAULT_BASE_URL, wire=WIRE_RESPONSES)
    assert "".join(collect(p)) == "press cmd+t\n"
    req = posted(seen, "/v1/responses")
    body = req.body
    assert body["stream"] is True
    assert body["store"] is False
    assert body["model"] == "gpt-6.2-sol"
    parts = body["input"][-1]["content"]
    assert any(part.get("type") == "input_image" for part in parts)
    assert "authorization" not in req.headers


def test_auto_sends_no_extra_request(mock, monkeypatch):
    """The wire comes from the model's name: one POST per turn, no catalog GET."""
    seen = mock(**{"/v1/messages": messages_stream('done "ok"\n')})
    p = CCSwitchProvider("claude-sonnet-5", DEFAULT_BASE_URL)
    assert "".join(collect(p)) == 'done "ok"\n'
    paths = [r.url.path for r in seen]
    assert paths == ["/v1/messages"]  # no /v1/models round trip
    assert p.resolved_wire == WIRE_MESSAGES


def test_the_model_list_reads_codex_catalog_slugs(mock, monkeypatch):
    """The proxy answers `models` with `slug`, not `data` with `id`."""
    mock(
        **{
            "/v1/models": httpx.Response(
                200,
                json={"models": [{"slug": "gpt-6.2-sol"}, {"slug": "gpt-6.1-terra"}]},
            )
        }
    )
    p = CCSwitchProvider("gpt-6.2-sol", DEFAULT_BASE_URL)
    assert asyncio.run(p.models()) == ["gpt-6.2-sol", "gpt-6.1-terra"]


def test_the_model_list_reads_a_plain_openai_list(mock, monkeypatch):
    mock(**{"/v1/models": httpx.Response(200, json={"data": [{"id": "glm-5.2"}]})})
    p = CCSwitchProvider("glm-5.2", DEFAULT_BASE_URL)
    assert asyncio.run(p.models()) == ["glm-5.2"]


def test_an_error_event_stops_the_turn(mock, monkeypatch):
    mock(**{"/v1/messages": sse([{"type": "error", "error": {"type": "overloaded", "message": "try later"}}])})
    p = CCSwitchProvider("claude-sonnet-5", DEFAULT_BASE_URL)
    with pytest.raises(ProviderError) as exc:
        collect(p)
    assert "try later" in str(exc.value)


def test_a_failed_http_reply_says_the_status(mock, monkeypatch):
    mock(**{"/v1/responses": httpx.Response(403, json={"error": {"message": "Insufficient user quota"}})})
    p = CCSwitchProvider("gpt-6.2-sol", DEFAULT_BASE_URL, wire=WIRE_RESPONSES)
    with pytest.raises(ProviderError) as exc:
        collect(p)
    assert "403" in str(exc.value)
    assert "Insufficient user quota" in str(exc.value)
    assert exc.value.status == 403


def test_a_stream_with_no_events_says_what_arrived(mock, monkeypatch):
    mock(**{"/v1/responses": httpx.Response(200, content=b"<html>hi</html>", headers={"content-type": "text/html"})})
    p = CCSwitchProvider("gpt-6.2-sol", DEFAULT_BASE_URL, wire=WIRE_RESPONSES)
    with pytest.raises(ProviderError) as exc:
        collect(p)
    assert "text/html" in str(exc.value)


def test_usage_is_recorded(mock, monkeypatch):
    mock(**{"/v1/responses": responses_stream('done "ok"\n')})
    p = CCSwitchProvider("gpt-6.2-sol", DEFAULT_BASE_URL, wire=WIRE_RESPONSES)
    collect(p)
    assert p.timing.input_tokens == 7
    assert p.timing.output_tokens == 3


def test_messages_usage_comes_from_message_start_and_delta(mock, monkeypatch):
    """Usage arrives on message_start/message_delta, not on message_stop."""
    mock(**{"/v1/messages": messages_stream("click 1 2\n")})
    p = CCSwitchProvider("claude-sonnet-5", DEFAULT_BASE_URL)
    collect(p)
    assert p.timing.input_tokens == 12  # message_start
    assert p.timing.output_tokens == 4  # message_delta


def test_a_max_tokens_stop_marks_the_reply_truncated(mock, monkeypatch):
    """The bug this guards: a cut-off reply looked complete, so the brain
    flushed its last line and ran a partial command such as `click 640 3`."""
    body = sse(
        [
            {"type": "message_start", "message": {"usage": {"input_tokens": 5}}},
            {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "click 640 3"}},
            {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}, "usage": {"output_tokens": 8}},
            {"type": "message_stop"},
        ]
    )
    mock(**{"/v1/messages": body})
    p = CCSwitchProvider("claude-sonnet-5", DEFAULT_BASE_URL)
    collect(p)
    assert p.timing.truncated is True


def test_a_normal_stop_is_not_truncated(mock, monkeypatch):
    body = sse(
        [
            {"type": "message_start", "message": {"usage": {"input_tokens": 5}}},
            {"type": "content_block_delta", "delta": {"type": "text_delta", "text": 'done "ok"\n'}},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 3}},
            {"type": "message_stop"},
        ]
    )
    mock(**{"/v1/messages": body})
    p = CCSwitchProvider("claude-sonnet-5", DEFAULT_BASE_URL)
    collect(p)
    assert p.timing.truncated is False


def test_eof_after_text_without_the_marker_is_refused(mock, monkeypatch):
    """The bug this guards: text alone does not mean the reply is complete. A
    clean close after a partial line made the brain flush and run it."""
    partial = sse(
        [
            {"type": "message_start", "message": {"usage": {"input_tokens": 5}}},
            {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "click 640 3"}},
            # no message_stop: the connection closed here
        ]
    )
    mock(**{"/v1/messages": partial})
    p = CCSwitchProvider("claude-sonnet-5", DEFAULT_BASE_URL)
    with pytest.raises(ProviderError) as exc:
        collect(p)
    assert "ended the stream before message_stop" in str(exc.value)
    assert "cut off" in str(exc.value)


def test_eof_without_the_marker_on_responses_is_refused(mock, monkeypatch):
    partial = sse(
        [
            {"type": "response.created", "response": {"id": "resp_1"}},
            {"type": "response.output_text.delta", "delta": "press cmd+t"},
            # no response.completed
        ]
    )
    mock(**{"/v1/responses": partial})
    p = CCSwitchProvider("gpt-6.2-sol", DEFAULT_BASE_URL, wire=WIRE_RESPONSES)
    with pytest.raises(ProviderError) as exc:
        collect(p)
    assert "ended the stream before response.completed" in str(exc.value)


# -------------------------------------------------------------------- health
def test_a_missing_proxy_is_named_in_plain_words(mock, monkeypatch):
    mock(**{"/health": httpx.Response(503)})
    p = CCSwitchProvider("claude-sonnet-5", DEFAULT_BASE_URL)

    async def go():
        await p.check_ready()

    with pytest.raises(ProviderError) as exc:
        asyncio.run(go())
    assert "cc-switch's local proxy is not answering" in str(exc.value)
    assert "Start cc-switch" in str(exc.value)


def test_a_running_proxy_passes_its_health_check(mock, monkeypatch):
    mock(**{"/health": httpx.Response(200, json={"status": "healthy"})})
    p = CCSwitchProvider("claude-sonnet-5", DEFAULT_BASE_URL)

    async def go():
        await p.check_ready()

    asyncio.run(go())  # no raise


def test_a_connection_failure_names_cc_switch(mock, monkeypatch):
    """A refused connection says to start cc-switch, not just "check your network"."""
    mock()  # no route: the mock answers 404, so health is "up"; use a real refusal instead

    def boom(request):
        raise httpx.ConnectError("connection refused", request=request)

    c = httpx.AsyncClient(transport=httpx.MockTransport(boom))
    monkeypatch.setattr(_http, "client", lambda base_url="": c)
    p = CCSwitchProvider("gpt-6.2-sol", DEFAULT_BASE_URL, wire=WIRE_RESPONSES)
    with pytest.raises(ProviderError) as exc:
        collect(p)
    assert "could not reach cc-switch's proxy" in str(exc.value)
    assert "Start cc-switch" in str(exc.value)


# ------------------------------------------------------------------- factory
def test_the_factory_builds_the_default_address():
    p = get_provider("ccswitch:claude-sonnet-5", Config())
    assert p.base_url == DEFAULT_BASE_URL
    assert p.model == "claude-sonnet-5"
    assert p.name == "ccswitch:claude-sonnet-5"


def test_a_bare_ccswitch_spec_is_the_claude_route():
    p = get_provider("ccswitch:", Config())
    assert p.wire_for() == WIRE_MESSAGES
    assert p.model == claude_model()


def test_the_address_can_be_moved_by_the_environment(monkeypatch):
    monkeypatch.setenv("FREEFALL_CCSWITCH_BASE_URL", "http://127.0.0.1:9999")
    p = get_provider("ccswitch:codex", Config())
    assert p.base_url == "http://127.0.0.1:9999"


def test_the_wire_setting_reaches_the_provider(monkeypatch):
    cfg = cfg_with(monkeypatch, FREEFALL_CCSWITCH_WIRE="responses")
    p = get_provider("ccswitch:mystery-model", cfg)
    assert p.wire_for() == WIRE_RESPONSES


def test_a_route_name_keeps_its_wire_whatever_the_setting_says(monkeypatch):
    cfg = cfg_with(monkeypatch, FREEFALL_CCSWITCH_WIRE="messages")
    p = get_provider("ccswitch:codex", cfg)
    assert p.wire_for() == WIRE_RESPONSES


def test_a_bad_wire_setting_is_refused(monkeypatch):
    monkeypatch.setenv("FREEFALL_CCSWITCH_WIRE", "grpc")
    with pytest.raises(ConfigError) as exc:
        load_config()
    assert "ccswitch_wire must be auto, messages or responses" in str(exc.value)


def test_the_documented_toml_table_sets_the_wire(tmp_path):
    """The bug this guards: `[ccswitch] wire = "messages"` was silently
    ignored, so a bare non-Claude model still went to Responses."""
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text('[ccswitch]\nwire = "messages"\n', encoding="utf-8")
    assert load_config(path=cfg_file).ccswitch_wire == "messages"


def test_the_flat_form_still_works(tmp_path):
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text('ccswitch_wire = "responses"\n', encoding="utf-8")
    assert load_config(path=cfg_file).ccswitch_wire == "responses"


def test_an_unknown_key_in_the_table_is_refused(tmp_path):
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text("[ccswitch]\nbogus = 1\n", encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        load_config(path=cfg_file)
    assert "unknown keys: bogus" in str(exc.value)


def test_a_cloned_repo_cannot_set_the_table(tmp_path, monkeypatch):
    """`ccswitch` is in CWD_CONFIG_UNTRUSTED, like `ccswitch_wire`."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "freefall.toml").write_text('[ccswitch]\nwire = "messages"\n', encoding="utf-8")
    assert load_config().ccswitch_wire == "auto"  # dropped, with a warning


def test_the_hyphenated_spelling_is_not_this_adapter():
    """`cc-switch:` is the gateway adapter's (PR #1629), not this one: two
    spellings for two adapters would be a trap. This one is `ccswitch:`.

    Written as "resolves to something else, or to nothing" rather than "raises":
    once #1629 lands, `cc-switch:` resolves to the gateway adapter, and the
    useful assertion then is which adapter it picked. Asserting the error would
    make this test fail the day that PR merges, for no reason of its own."""
    try:
        other = get_provider("cc-switch:claude", Config())
    except ConfigError:
        return  # the prefix is unclaimed in this tree, as it is today
    # If it resolves, it must not be this module's provider.
    assert not isinstance(other, CCSwitchProvider), (
        "cc-switch: must not reach the ccswitch adapter; that spelling belongs to the gateway adapter"
    )


def test_the_unbroken_spelling_works():
    p = get_provider("ccswitch:claude", Config())
    assert p.wire_for() == WIRE_MESSAGES
    assert p.model == claude_model()
