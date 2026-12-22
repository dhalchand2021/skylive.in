"""Exercise doctor pings through real adapters with stubbed provider streams."""

import base64
import random
from io import BytesIO
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from freefall import cli, providers
from freefall.config import Config
from freefall.providers import gemini, openai_compatible
from freefall.providers.base import ProviderError


@pytest.fixture
def doctor(monkeypatch, capsys):
    cfg = Config(provider="gemini:selected", decider="local", key_envs={"gemini": ["TEST_GEMINI_KEY"]})
    monkeypatch.setenv("TEST_GEMINI_KEY", "fixture")
    monkeypatch.setattr(cli, "_config_from_args", lambda args: cfg)
    monkeypatch.setattr(cli, "_perm_checks", lambda: [])
    monkeypatch.setattr(cli, "_local_servers", AsyncMock(return_value=[]))
    monkeypatch.setattr(cli, "_port_open", lambda *args: True)
    monkeypatch.setattr(cli, "app_selection", lambda: (None, None))
    for check in ("pointer_check", "voice_check", "chatgpt_plan_check"):
        monkeypatch.setattr(cli, check, lambda cfg: ("ok", None))
    monkeypatch.setattr(cli, "agent_accounts_check", lambda: [])

    from freefall.capture import displays

    monkeypatch.setattr(displays, "list_displays", lambda: [])
    monkeypatch.setattr(displays, "cursor_position", lambda: (0, 0))

    def run(*args, parts=None, provider="gemini:selected", fail=False):
        cfg.provider = provider
        calls = []

        async def stream(url, **kwargs):
            calls.append(url.split("/models/")[-1].split(":")[0])
            if fail:
                raise ProviderError("model unavailable")
            yield {"candidates": [{"content": {"parts": parts if parts is not None else [{"text": "ok"}]}}]}

        monkeypatch.setattr(gemini, "sse_json", stream)
        assert cli.main(["doctor", *args]) == 0
        return calls, capsys.readouterr().out

    return run


@pytest.mark.parametrize("provider", ["gemini:selected", "google:selected"])
def test_ping_uses_configured_model_even_with_alias(doctor, provider):
    calls, output = doctor("--ping", provider=provider)
    assert calls == ["selected"]
    assert "All good" in output


@pytest.mark.parametrize("parts", [[], [{"text": "  "}], [{"thought": True, "text": "internal"}]])
def test_empty_or_thought_only_reply_is_not_a_success(doctor, parts):
    _, output = doctor("--ping", parts=parts)
    # The adapter may raise its own empty-reply error instead (Gemini does when
    # nothing came back); either way the ping must fail and reach the summary.
    assert "  gemini:selected" in output and "FAIL" in output
    assert "To fix" in output and "All good" not in output


def test_explicit_pings_replace_defaults_and_failures_reach_summary(doctor):
    calls, output = doctor("--ping", "--ping-spec", "gemini:first", "--ping-spec", "google:second", fail=True)
    assert calls == ["first", "second"]
    assert "model unavailable" in output
    assert "To fix" in output and "All good" not in output


def test_plain_doctor_does_not_ping(doctor):
    assert doctor()[0] == []


def test_ping_spec_alone_runs_only_the_requested_model(doctor):
    calls, _ = doctor("--ping-spec", "gemini:first")
    assert calls == ["first"]


def test_image_ping_requires_an_explicit_model(monkeypatch, capsys):
    def unexpected_config(_args):
        pytest.fail("an image ping without a model must stop before running doctor")

    monkeypatch.setattr(cli, "_config_from_args", unexpected_config)
    assert cli.main(["doctor", "--ping", "--ping-image"]) == 2
    assert "--ping-image requires at least one --ping-spec" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("reply", "matches"),
    [
        ("Red, green, blue, yellow.", True),
        ("I can answer text, but I can't see the image.", False),
        ('say "red green blue yellow"\ndone', False),
    ],
)
def test_image_ping_checks_synthetic_jpeg_through_custom_adapter(doctor, monkeypatch, reply, matches):
    colors = ["red", "green", "blue", "yellow"]
    monkeypatch.setattr(random, "sample", lambda population, k: colors)
    requests = []

    async def stream(url, *, payload, **kwargs):
        requests.append(url)
        image_part, prompt = payload["messages"][0]["content"]
        assert "red green blue yellow" not in prompt["text"]
        header, encoded = image_part["image_url"]["url"].split(",", 1)
        assert header == "data:image/jpeg;base64"
        with Image.open(BytesIO(base64.b64decode(encoded))) as image:
            assert image.format == "JPEG" and image.size == (256, 256)
            centers = (image.getpixel((x, 128)) for x in (32, 96, 160, 224))
            assert [tuple(channel > 80 for channel in pixel) for pixel in centers] == [
                (True, False, False),
                (False, True, False),
                (False, False, True),
                (True, True, False),
            ]
        yield {"choices": [{"delta": {"content": reply}}]}

    monkeypatch.setattr(openai_compatible, "sse_json", stream)
    spec = "openai-compatible:group/vision"
    gemini_calls, output = doctor("--ping-image", "--ping-spec", spec, provider=spec)
    assert not gemini_calls
    assert requests == ["http://localhost:8000/v1/chat/completions"]
    assert "synthetic JPEG requests" in output
    if matches:
        assert f"{spec:<40} ok" in output
    else:
        assert "FAIL reply did not identify the colors" in output
        assert "Check the ping results above" in output


@pytest.mark.parametrize(
    "spec", ["chatgpt:", "codex:", "gemini-computer-use:vision", "gemini-live:voice", "realtime:voice", "fake:demo"]
)
def test_image_ping_reports_unsupported_before_constructing_an_adapter(doctor, monkeypatch, spec):
    def unexpected_provider(*_args):
        pytest.fail("an unsupported image ping must stop before constructing the adapter")

    monkeypatch.setattr(providers, "get_provider", unexpected_provider)
    calls, output = doctor("--ping-image", "--ping-spec", spec)
    assert calls == []
    assert "FAIL image ping is unsupported for this adapter" in output


def test_shared_key_does_not_turn_a_text_ping_into_a_live_session(monkeypatch):
    cfg = Config(provider="gemini-live:voice", key_envs={"gemini": ["TEST_GEMINI_KEY"]})
    monkeypatch.setenv("TEST_GEMINI_KEY", "fixture")
    assert cli._ping_specs(cfg) == [cli.DEFAULT_PING_MODELS["gemini"]]


def test_only_selected_adapter_replaces_its_default(monkeypatch):
    cfg = Config(provider="claude:chosen", key_envs={"anthropic": ["TEST_A"], "gemini": ["TEST_G"]})
    monkeypatch.setenv("TEST_A", "fixture")
    monkeypatch.setenv("TEST_G", "fixture")
    assert cli._ping_specs(cfg) == ["claude:chosen", cli.DEFAULT_PING_MODELS["gemini"]]
    monkeypatch.delenv("TEST_A")
    assert cli._ping_specs(cfg) == [cli.DEFAULT_PING_MODELS["gemini"]]
