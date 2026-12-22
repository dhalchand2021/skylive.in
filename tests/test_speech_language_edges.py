"""Offline edge cases for local speech language selection."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from freefall.audio import local_speech
from freefall.audio.stt import normalize_language
from freefall.config import Config
from freefall.server import session as session_mod
from freefall.server.session import Session


@pytest.mark.parametrize(
    "raw,expected",
    [(None, ""), (" detect ", ""), (" DE_de ", "de"), ("zh-Hant-TW", "zh")],
)
def test_language_normalizes_whitespace_and_multisegment_regions(raw, expected):
    assert normalize_language(raw) == expected


@pytest.mark.parametrize("raw", ["English", "français", "en US", "en!"])
def test_language_rejects_malformed_values(raw):
    with pytest.raises(ValueError):
        normalize_language(raw)


@pytest.fixture
def french_preference(monkeypatch):
    # Keep OS locale discovery deterministic on Windows and macOS.
    monkeypatch.setattr(local_speech, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setenv("FREEFALL_SPEECH_LANGUAGE", "fr-FR")
    monkeypatch.delenv("LANG", raising=False)


def test_explicit_english_overrides_french_preference(french_preference):
    model = local_speech.Model.__new__(local_speech.Model)
    model.spec = "canary:180m-flash"
    model.np = MagicMock()
    model.np.frombuffer.return_value.astype.return_value.__truediv__.return_value.__len__.return_value = 3200
    model.asr = MagicMock()
    model.options = {"language": local_speech.language(local_speech.MODELS[model.spec].languages)}
    model.transcribe(bytes(6400), local_speech.RATE, "en")
    model.asr.recognize.assert_called_once()
    assert model.asr.recognize.call_args.kwargs["language"] == "en"


def test_unsupported_hint_uses_french_preference(french_preference):
    model = local_speech.Model.__new__(local_speech.Model)
    model.spec = "canary:180m-flash"
    model.np = MagicMock()
    model.np.frombuffer.return_value.astype.return_value.__truediv__.return_value.__len__.return_value = 3200
    model.asr = MagicMock()
    model.options = {"language": local_speech.language(local_speech.MODELS[model.spec].languages)}
    model.transcribe(bytes(6400), local_speech.RATE, "ja")
    assert model.asr.recognize.call_args.kwargs["language"] == "fr"


@pytest.mark.parametrize("preference", ["ja-JP", ""])
def test_canary_defaults_to_english_without_supported_preferences(monkeypatch, preference):
    monkeypatch.setattr(local_speech, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setenv("FREEFALL_SPEECH_LANGUAGE", preference)
    monkeypatch.delenv("LANG", raising=False)
    assert local_speech.language(local_speech.MODELS["canary:180m-flash"].languages) == "en"


def test_fallback_model_becoming_unavailable_preserves_original_error(monkeypatch):
    original = RuntimeError("configured transcription failed")
    unavailable = local_speech.LocalSpeechError("fallback model unavailable")
    configured = SimpleNamespace(transcribe=AsyncMock(side_effect=original))
    fallback = SimpleNamespace(transcribe=AsyncMock(side_effect=unavailable))
    make = MagicMock(side_effect=[configured, fallback])
    monkeypatch.setattr(session_mod, "make_stt", make)
    downloaded = MagicMock(return_value="canary:180m-flash")
    monkeypatch.setattr(local_speech, "downloaded", downloaded)

    async def run():
        session = Session(Config(stt="off"))
        try:
            with pytest.raises(RuntimeError) as caught:
                await session.transcribe(bytes(6400))
            assert caught.value is original
        finally:
            await session.close()

    asyncio.run(run())
    downloaded.assert_called_once_with(exclude="off")
    assert [call.args[0] for call in make.call_args_list] == ["off", "canary:180m-flash"]
    fallback.transcribe.assert_awaited_once()
