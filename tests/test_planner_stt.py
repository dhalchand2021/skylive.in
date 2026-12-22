"""#423: with a Gemini planner and only a Gemini key, push to talk used the
OpenAI default and could not transcribe anything.

One rule, cli.planner_stt, for both entry points that transcribe on the
brain (`serve` for the app, `run --voice` for the terminal): a default
speech-to-text with no key moves to the planner's own (DeepSeek or Gemini),
whose company already gets the screen. A speech-to-text the user named, one
on this computer and `off` are kept, and push-to-talk diagnostics are as
before.
"""

from unittest.mock import AsyncMock

import pytest
from test_firstrun import _clear_keys
from test_ptt_overlay_fits import _listen, _Raises

from freefall import cli, config
from freefall.cli import serve_notes
from freefall.config import Config

GEMINI_PLANNER = "gemini:gemini-3.1-flash-lite"
GEMINI_STT = "gemini:gemini-3.5-flash-lite"


@pytest.fixture(autouse=True)
def _only_a_gemini_key(monkeypatch):
    _clear_keys(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setattr(config, "CONFIG_PATHS", [])  # never this computer's config.toml
    monkeypatch.delenv("FREEFALL_STT", raising=False)


def test_serve_dictates_with_gemini_when_it_is_the_planner():
    cfg = Config(provider=GEMINI_PLANNER, decider="local")
    notes = serve_notes(cfg)
    assert cfg.stt == GEMINI_STT
    assert f"speech-to-text openai:gpt-4o-mini-transcribe has no key, using {GEMINI_STT}" in notes


def test_run_voice_dictates_with_gemini_when_it_is_the_planner(monkeypatch, capsys):
    start = AsyncMock(return_value=0)
    monkeypatch.setattr(cli, "_run_async", start)
    assert cli.main(["run", "--provider", GEMINI_PLANNER, "--decider", "local", "--voice"]) == 0
    assert start.await_args.args[1].stt == GEMINI_STT
    assert f"using {GEMINI_STT}" in capsys.readouterr().out


def test_typed_run_leaves_speech_alone(monkeypatch):
    start = AsyncMock(return_value=0)
    monkeypatch.setattr(cli, "_run_async", start)
    assert cli.main(["run", "--provider", GEMINI_PLANNER, "--decider", "local", "--text", "hi"]) == 0
    assert start.await_args.args[1].stt == Config().stt


@pytest.mark.parametrize("planner, key", [("anthropic:claude-haiku-5-5", "ANTHROPIC_API_KEY"), ("fake:demo", None)])
def test_another_planner_never_sends_voice_to_google(monkeypatch, planner, key):
    if key:
        monkeypatch.setenv(key, "x")
    cfg = Config(provider=planner, decider="local")
    serve_notes(cfg)
    assert cfg.stt == "off"  # as before: no OpenAI key, push to talk is off (public #1250)


def test_gemini_planner_without_its_key_changes_nothing(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    cfg = Config(provider=GEMINI_PLANNER, decider="local")
    serve_notes(cfg)
    assert cfg.stt == "off"


@pytest.mark.parametrize("stt", ["whisper-local", "parakeet:v3", "off"])
def test_speech_on_this_computer_and_off_are_kept(stt):
    cfg = Config(provider=GEMINI_PLANNER, decider="local", stt=stt)
    notes = serve_notes(cfg)
    assert cfg.stt == stt and not any(GEMINI_STT in n for n in notes)


def test_a_speech_to_text_the_user_named_is_kept(monkeypatch):
    """Named in config.toml, FREEFALL_STT or --stt: never swapped for Gemini,
    even without its key (serve then turns it off, as before)."""
    cfg = Config(provider=GEMINI_PLANNER, decider="local", stt="openai:gpt-4o-mini-transcribe", named=frozenset({"stt"}))
    serve_notes(cfg)
    assert cfg.stt == "off"
    start = AsyncMock(return_value=0)
    monkeypatch.setattr(cli, "_run_async", start)
    assert cli.main(["run", "--provider", GEMINI_PLANNER, "--stt", "groq:whisper-large-v3-turbo", "--voice"]) == 0
    assert start.await_args.args[1].stt == "groq:whisper-large-v3-turbo"


def test_unavailable_gemini_speech_keeps_push_to_talk_diagnostics(monkeypatch):
    """Gemini's speech model fails (unknown model, outage): the same overlay
    line, reason for brain.log and on-device fallback as any other failure."""
    cfg = Config(provider=GEMINI_PLANNER, decider="local")
    serve_notes(cfg)
    err, detail = _listen(cfg, monkeypatch, stt=_Raises(RuntimeError("STT HTTP 404: model not found")))
    assert err["code"] == "audio" and len(err["message"]) <= 40
    assert err.get("speech_fallback") is True
    assert "STT HTTP 404" in detail
