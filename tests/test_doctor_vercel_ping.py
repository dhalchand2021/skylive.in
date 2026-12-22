"""Doctor checks the configured gateway model through an offline adapter."""

from unittest.mock import AsyncMock

import pytest

from freefall import cli
from freefall.config import Config
from freefall.providers import vercel

MODEL = "vercel:google/fixture-model"
KEY_ENV = "FREEFALL_TEST_VERCEL_KEY"


@pytest.fixture
def doctor(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("FREEFALL_VERCEL_BASE_URL", raising=False)
    cfg = Config(
        provider=MODEL,
        decider="local",
        key_envs={"vercel": [KEY_ENV]},
        data_dir=str(tmp_path / "doctor-data"),
    )
    monkeypatch.setenv(KEY_ENV, "fixture")
    monkeypatch.setattr(cli, "_config_from_args", lambda args: cfg)
    monkeypatch.setattr(cli, "_perm_checks", lambda: [])
    monkeypatch.setattr(cli, "_local_servers", AsyncMock(return_value=[]))
    monkeypatch.setattr(cli, "_port_open", lambda *args: True)
    monkeypatch.setattr(cli, "app_selection", lambda: (None, None))
    monkeypatch.setattr(cli, "agent_accounts_check", lambda: [])
    monkeypatch.setattr(cli, "_host_app", lambda: "fixture terminal")
    for check in ("pointer_check", "voice_check", "chatgpt_plan_check"):
        monkeypatch.setattr(cli, check, lambda cfg: ("ok", None))

    from freefall.capture import displays

    monkeypatch.setattr(displays, "list_displays", lambda: [])
    monkeypatch.setattr(displays, "cursor_position", lambda: (0, 0))

    def run(*args, text="ok", error=None):
        calls = []

        async def stream(url, **kwargs):
            payload = kwargs["payload"]
            calls.append(payload["model"])
            assert url.endswith("/chat/completions")
            assert payload["max_tokens"] == 20
            assert payload["messages"] == [{"role": "user", "content": "Reply with the single word: ok"}]
            assert "tools" not in payload
            if error is not None:
                yield {"error": {"message": error}}
            else:
                yield {"choices": [{"delta": {"content": text}}]}

        monkeypatch.setattr(vercel, "sse_json", stream)
        assert cli.main(["doctor", *args]) == 0
        return calls, capsys.readouterr().out

    return run


def test_ping_checks_selected_vercel_model(doctor):
    calls, output = doctor("--ping")
    assert calls == ["google/fixture-model"]
    assert MODEL in output and "All good" in output


def test_unavailable_vercel_model_reaches_doctor_summary(doctor):
    calls, output = doctor("--ping", error="model unavailable")
    assert calls == ["google/fixture-model"]
    assert "model unavailable" in output and "FAIL" in output
    assert "To fix" in output and "All good" not in output


@pytest.mark.parametrize("text", ["", "  "])
def test_empty_vercel_reply_is_not_success(doctor, text):
    calls, output = doctor("--ping", text=text)
    assert calls == ["google/fixture-model"]
    assert "FAIL" in output and "To fix" in output and "All good" not in output


def test_explicit_vercel_ping_replaces_selected_model(doctor):
    calls, output = doctor("--ping", "--ping-spec", "vercel:fixture/explicit")
    assert calls == ["fixture/explicit"]
    assert "All good" in output


def test_plain_doctor_does_not_ping_vercel(doctor):
    assert doctor()[0] == []


@pytest.mark.parametrize("provider", ["vercel:", "fake", "gemini-live:voice"])
def test_vercel_key_alone_does_not_choose_a_gateway_model(monkeypatch, provider):
    cfg = Config(provider=provider, key_envs={"vercel": [KEY_ENV]})
    monkeypatch.setenv(KEY_ENV, "fixture")
    assert cli._ping_specs(cfg) == []


def test_missing_vercel_key_does_not_ping(monkeypatch):
    cfg = Config(provider=MODEL, key_envs={"vercel": [KEY_ENV]})
    monkeypatch.delenv(KEY_ENV, raising=False)
    assert cli._ping_specs(cfg) == []


def test_selected_vercel_model_preserves_other_keyed_defaults(monkeypatch):
    cfg = Config(provider=MODEL, key_envs={"vercel": [KEY_ENV], "gemini": ["FREEFALL_TEST_GEMINI_KEY"]})
    monkeypatch.setenv(KEY_ENV, "fixture")
    monkeypatch.setenv("FREEFALL_TEST_GEMINI_KEY", "fixture")
    assert cli._ping_specs(cfg) == [cli.DEFAULT_PING_MODELS["gemini"], MODEL]
