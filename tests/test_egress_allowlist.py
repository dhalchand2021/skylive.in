"""A caller picks a provider or decider only within what the user configured
(public #957): MCP freefall_run_task and the client's live.start."""

import asyncio

import pytest
from test_firstrun import _session

from freefall import config as config_mod
from freefall.config import Config
from freefall.safety import egress
from freefall.server.session import LiveStartError


def _cfg(**kw):
    base = dict(provider="fake:demo", decider="local", live_provider="gemini-live:gemini-4-live")
    base.update(kw)
    return Config(**base)


@pytest.mark.parametrize(
    "kind, spec",
    [
        ("provider", "fake:demo"),  # the configured one
        ("provider", "fake:other"),  # scripted: sends nothing
        ("decider", "local"),
        ("decider", "heuristic"),
        ("decider", "none"),
        ("provider", "ollama:llama3"),  # the default address is loopback
        ("provider", "lmstudio:x"),
        ("decider", "nemotron"),  # its default server is 127.0.0.1
        ("decider", "structured:ollama:llama3"),
        ("live provider", "gemini-live:gemini-4-live"),
    ],
)
def test_configured_and_local_choices_are_allowed(kind, spec):
    assert egress.check(kind, spec, _cfg()) == spec


@pytest.mark.parametrize(
    "kind, spec",
    [
        ("provider", "openrouter:google/gemini-3.1-flash-lite"),
        ("provider", "openai:gpt-5"),
        ("provider", "anthropic:claude"),
        ("provider", "gemini:x"),
        ("provider", "deepseek:x"),
        ("decider", "jev"),
        ("decider", "typesafe"),
        ("decider", "jev:openrouter:typesafe/jev-1.14"),
        ("decider", "openai:gpt-6-luna"),
        ("decider", "structured:openrouter:google/gemini-2.5-flash"),
        ("live provider", "openai-realtime:gpt-realtime"),
        ("live provider", "gemini-live:another-model"),
    ],
)
def test_a_cloud_backend_the_user_did_not_configure_is_refused(kind, spec):
    with pytest.raises(ValueError, match="not allowed"):
        egress.check(kind, spec, _cfg())


def test_a_self_hosted_server_off_this_computer_is_not_local():
    cfg = _cfg(base_urls={**Config().base_urls, "ollama": "http://10.0.0.5:11434/v1"})
    with pytest.raises(ValueError, match="not allowed"):
        egress.check("provider", "ollama:llama3", cfg)
    cfg.base_urls["nemotron"] = "https://decide.example.com/v1"
    with pytest.raises(ValueError, match="not allowed"):
        egress.check("decider", "nemotron", cfg)


def test_the_users_allowlist_widens_the_choice():
    cfg = _cfg(allowed_providers=["openrouter", "anthropic:claude-x"], allowed_deciders=["jev"])
    assert egress.check("provider", "openrouter:any/model", cfg)  # a vendor alone: any model
    assert egress.check("provider", "anthropic:claude-x", cfg)
    with pytest.raises(ValueError):
        egress.check("provider", "anthropic:claude-y", cfg)  # a spec with a model: that model only
    assert egress.check("decider", "jev:typesafe/jev-1.14", cfg)
    assert egress.check("live provider", "openrouter:x", cfg)
    anything = _cfg(allowed_providers=["*"], allowed_deciders=["*"])  # the user opts out
    assert egress.check("provider", "openai:gpt-5", anything)
    assert egress.check("decider", "jev", anything)


@pytest.mark.parametrize("bad", [None, 5, "", "   ", "x" * 300, ["fake"]])
def test_a_malformed_choice_is_refused(bad):
    with pytest.raises(ValueError, match="invalid"):
        egress.check("provider", bad, _cfg())


def test_an_mcp_caller_cannot_route_a_task_to_an_unconfigured_cloud():
    async def run():
        async with _session(_cfg(), "dry-run") as (_, s):
            for args in (
                {"provider": "openrouter:google/gemini-3.1-flash-lite"},
                {"decider": "jev"},
                {"provider": "fake:demo", "decider": "openai:gpt-6-luna"},
            ):
                with pytest.raises(ValueError, match="not allowed"):
                    await s.call("run_task", text="open notes", **args)
                assert s.job is None  # refused before any work, not downgraded
            # The configured and local ones still run.
            out = await s.call("run_task", text="open notes", provider="fake:demo", decider="heuristic")
            assert out is not None

    asyncio.run(run())


def test_live_start_refuses_a_provider_the_user_did_not_configure():
    async def run():
        async with _session(_cfg(), "dry-run") as (_, s):
            s.owner = False  # any client but the app that started the brain
            sent = []
            emit = s.emit

            async def record(kind, **data):
                sent.append((kind, data))
                await emit(kind, **data)

            s.emit = record
            with pytest.raises(LiveStartError, match="not allowed"):
                await s.live_start("openai-realtime:gpt-realtime")
            assert s.live is None
            states = [d for t, d in sent if t == "live.state"]
            assert states and states[-1]["on"] is False and "not allowed" in states[-1]["error"]

    asyncio.run(run())


def test_a_cloned_repos_config_cannot_widen_the_allowlist(tmp_path, monkeypatch):
    (tmp_path / "freefall.toml").write_text('allowed_providers = ["openrouter"]\nallowed_deciders = ["jev"]\n')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [config_mod.CWD_CONFIG])
    monkeypatch.delenv("FREEFALL_ALLOWED_PROVIDERS", raising=False)
    monkeypatch.delenv("FREEFALL_ALLOWED_DECIDERS", raising=False)
    cfg = config_mod.load_config()
    assert cfg.allowed_providers == [] and cfg.allowed_deciders == []


def test_the_allowlist_comes_from_the_environment(monkeypatch):
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [])
    monkeypatch.setenv("FREEFALL_ALLOWED_PROVIDERS", "openrouter,anthropic:claude-x")
    cfg = config_mod.load_config()
    assert cfg.allowed_providers == ["openrouter", "anthropic:claude-x"]


@pytest.mark.parametrize(
    "cfg_kw, spec",
    [
        # Direct TypeSafe config/allowlist must not divert to OpenRouter.
        ({"decider": "jev"}, "jev:openrouter:typesafe/jev-1.14"),
        ({"decider": "jev"}, "jev:openrouter:any/model"),
        ({"decider": "jev"}, "jev:OPENROUTER:typesafe/jev-1.14"),
        ({"decider": "jev"}, "jev: openrouter:typesafe/jev-1.14"),
        ({"decider": "jev"}, "jev:openrouter : typesafe/jev-1.14"),
        ({"decider": "jev"}, "jev:openrouter"),
        ({"decider": "jev"}, "jev:openrouter:"),
        ({"decider": "jev"}, "JEV:openrouter:typesafe/jev-1.14"),
        ({"allowed_deciders": ["jev"]}, "jev:openrouter:typesafe/jev-1.14"),
        ({"decider": "typesafe"}, "typesafe:openrouter:typesafe/jev-1.14"),
        ({"allowed_deciders": ["typesafe"]}, "typesafe:openrouter:typesafe/jev-1.14"),
        # OpenRouter Jev allowlist must not divert to direct TypeSafe or another model.
        ({"allowed_deciders": ["jev:openrouter"]}, "jev"),
        ({"allowed_deciders": ["jev:openrouter"]}, "jev:typesafe/jev-1.14"),
        ({"allowed_deciders": ["jev:openrouter"]}, "jev:openrouter"),
        ({"allowed_deciders": ["jev:openrouter"]}, "jev:openrouter:"),
        ({"allowed_deciders": ["jev:openrouter"]}, "jev:OPENROUTER:typesafe/jev-1.14"),
        ({"allowed_deciders": ["jev:openrouter"]}, "jev:openrouter : typesafe/jev-1.14"),
        ({"allowed_deciders": ["jev:openrouter:typesafe/jev-1.14"]}, "jev:openrouter:other/model"),
        ({"allowed_deciders": ["jev:openrouter:typesafe/jev-1.14"]}, "jev:openrouter:typesafe/jev-1.14:free"),
        # Malformed or non-exact OpenRouter allowlist entries must not divert to OpenRouter.
        ({"allowed_deciders": ["jev:OPENROUTER:typesafe/jev-1.14"]}, "jev:openrouter:typesafe/jev-1.14"),
        ({"allowed_deciders": ["jev:openrouter : typesafe/jev-1.14"]}, "jev:openrouter:typesafe/jev-1.14"),
        ({"allowed_deciders": ["jev:openrouter:"]}, "jev:openrouter:typesafe/jev-1.14"),
        # Bare structured names no provider vendor and must never act like "*".
        ({"allowed_deciders": ["structured"]}, "structured:openai:gpt-6-luna"),
        ({"allowed_deciders": ["structured"]}, "structured:openrouter:google/gemini-2.5-flash"),
        ({"allowed_deciders": ["structured"]}, "structured"),
        ({"allowed_deciders": ["structured:"]}, "structured:openai:gpt-6-luna"),
        ({"allowed_deciders": ["structured: "]}, "structured:openai:gpt-6-luna"),
        ({"allowed_deciders": ["structured:*"]}, "structured:openai:gpt-6-luna"),
        ({"allowed_deciders": ["structured:openai"]}, "structured:anthropic:claude-haiku-5-5"),
        ({"allowed_deciders": ["structured:openai"]}, "structured: "),
        ({"allowed_deciders": ["structured:openai:gpt-6-luna"]}, "structured:openai:gpt-5"),
        ({"allowed_deciders": ["structured:structured"]}, "structured:structured:openai:gpt-5"),
    ],
)
def test_wrapping_decider_specs_cannot_bypass_allowlist(cfg_kw, spec):
    with pytest.raises(ValueError, match="not allowed"):
        egress.check("decider", spec, _cfg(**cfg_kw))


@pytest.mark.parametrize(
    "cfg_kw, spec",
    [
        # Direct TypeSafe still allows bare jev/typesafe and direct TypeSafe models.
        ({"decider": "jev"}, "jev"),
        ({"decider": "jev"}, "jev:typesafe/jev-1.14"),
        ({"allowed_deciders": ["jev"]}, "jev:typesafe/jev-1.14"),
        ({"allowed_deciders": ["typesafe"]}, "typesafe:typesafe/jev-1.14"),
        # Explicit jev:openrouter / typesafe:openrouter allow OpenRouter models.
        ({"allowed_deciders": ["jev:openrouter"]}, "jev:openrouter:typesafe/jev-1.14"),
        ({"allowed_deciders": ["jev:openrouter"]}, "jev:openrouter:foo/bar"),
        ({"allowed_deciders": ["jev:openrouter"]}, "jev:openrouter:typesafe/jev-1.14:free"),
        ({"allowed_deciders": ["jev:openrouter"]}, "jev: openrouter:foo/bar"),
        ({"allowed_deciders": ["typesafe:openrouter"]}, "typesafe:openrouter:typesafe/jev-1.14"),
        ({"allowed_deciders": ["jev:openrouter:typesafe/jev-1.14"]}, "jev:openrouter:typesafe/jev-1.14"),
        # Structured allowlists with an inner vendor or model still match within that scope.
        ({"allowed_deciders": ["structured:openai"]}, "structured:openai:gpt-5"),
        ({"allowed_deciders": ["structured:openrouter"]}, "structured:openrouter:google/gemini-2.5-flash"),
        ({"allowed_deciders": ["structured:openai:gpt-6-luna"]}, "structured:openai:gpt-6-luna"),
        # Local structured and top-level wildcard opt-out remain allowed.
        ({"allowed_deciders": ["structured"]}, "structured:ollama:llama3"),
        ({"allowed_deciders": ["*"]}, "jev:openrouter:typesafe/jev-1.14"),
        ({"allowed_deciders": ["*"]}, "structured:openai:gpt-5"),
    ],
)
def test_wrapping_decider_allowlist_preserves_valid_choices(cfg_kw, spec):
    assert egress.check("decider", spec, _cfg(**cfg_kw)) == spec


def test_mcp_run_task_refuses_jev_openrouter_and_bare_structured_bypass():
    async def run():
        async with _session(_cfg(decider="jev", allowed_deciders=["structured"]), "dry-run") as (_, s):
            for decider in (
                "jev:openrouter:typesafe/jev-1.14",
                "structured:openai:gpt-6-luna",
            ):
                with pytest.raises(ValueError, match="not allowed"):
                    await s.call("run_task", text="open notes", decider=decider)
                assert s.job is None

    asyncio.run(run())
