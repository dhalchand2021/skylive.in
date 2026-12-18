"""Gemini Live fallback lookup normalizes models/ prefix and empty model names (#1734)."""

import pytest

from freefall.live import FALLBACKS, fallbacks


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("gemini-live:gemini-live-1", ("gemini-live:gemini-4-live",)),
        ("gemini-live:models/gemini-live-1", ("gemini-live:gemini-4-live",)),
        ("gemini:models/gemini-live-1", ("gemini-live:gemini-4-live",)),
        ("gemini-live:", ("gemini-live:gemini-4-live",)),
        ("gemini-live", ("gemini-live:gemini-4-live",)),
        ("gemini:", ("gemini-live:gemini-4-live",)),
        ("gemini", ("gemini-live:gemini-4-live",)),
        ("gemini-live:models/", ()),
        ("gemini-live:models/gemini-4-live", ()),
        ("openai-realtime:models/gpt-realtime-2.1", ()),
    ],
)
def test_fallbacks_normalize_gemini_models_prefix_and_defaults(spec, expected):
    assert fallbacks(spec) == expected
    for alts in FALLBACKS.values():
        assert all(a.startswith("gemini-") for a in alts)
