"""Canary needs an explicit language even when the user relies on the Linux locale."""

from __future__ import annotations

import pytest

from freefall.audio import local_speech


@pytest.mark.parametrize(
    ("override", "lc_all", "lc_messages", "lang", "expected"),
    [
        ("es-MX", "de_DE.UTF-8", "fr_FR.UTF-8", "en_US.UTF-8", "es"),
        ("", "de_DE.UTF-8", "fr_FR.UTF-8", "en_US.UTF-8", "de"),
        ("", "", "fr_FR.UTF-8", "en_US.UTF-8", "fr"),
        ("", "", "", "es.UTF-8", "es"),
        ("", "C", "fr_FR.UTF-8", "es_ES.UTF-8", "en"),
    ],
)
def test_canary_uses_effective_linux_locale(monkeypatch, override, lc_all, lc_messages, lang, expected):
    monkeypatch.setattr(local_speech.sys, "platform", "linux")
    monkeypatch.setenv("FREEFALL_SPEECH_LANGUAGE", override)
    monkeypatch.setenv("LC_ALL", lc_all)
    monkeypatch.setenv("LC_MESSAGES", lc_messages)
    monkeypatch.setenv("LANG", lang)

    assert local_speech.language(local_speech.MODELS["canary:180m-flash"].languages) == expected
