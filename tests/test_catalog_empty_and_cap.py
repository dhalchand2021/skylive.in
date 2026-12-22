"""What a broken or oversized catalog answer is allowed to do to the cache.

An answer with no models is a hiccup, not a catalog, so it must not be saved:
saved, it hides every model from the picker until the 24 h date. And the size
cap has to hold while the body arrives, not after it is all in memory.
"""

from __future__ import annotations

import json
import tracemalloc

import httpx
import pytest

from freefall import catalog
from freefall.config import Config

MODEL = {
    "id": "fresh",
    "name": "Fresh",
    "architecture": {"input_modalities": ["image"]},
    "supported_parameters": ["tools"],
    "context_length": 4096,
}


def cfg_for(tmp_path) -> Config:
    return Config(data_dir=str(tmp_path))


def transport_answering(*answers):
    calls = []

    def handler(request):
        calls.append(request)
        return answers[min(len(calls) - 1, len(answers) - 1)]

    return httpx.MockTransport(handler), calls


def test_an_answer_with_no_models_is_not_saved(tmp_path):
    cfg = cfg_for(tmp_path)
    transport, calls = transport_answering(
        httpx.Response(200, json={"data": []}),
        httpx.Response(200, json={"data": [MODEL]}),
    )
    with pytest.raises(catalog.CatalogError, match="no models"):
        catalog.load("openrouter", cfg, now=lambda: 100, transport=transport)
    assert not catalog.cache_path(cfg, "openrouter").exists(), "an empty answer must not reach the cache"

    # The next call asks again instead of serving an empty list for a day.
    cat = catalog.load("openrouter", cfg, now=lambda: 200, transport=transport)
    assert cat.source == "network" and [m.id for m in cat.models] == ["fresh"]
    assert len(calls) == 2


def test_an_empty_answer_keeps_the_saved_models_and_says_why(tmp_path):
    cfg = cfg_for(tmp_path)
    path = catalog.cache_path(cfg, "openrouter")
    path.parent.mkdir(parents=True)
    saved = {"id": "saved", "name": "Saved", "vision": True, "tools": True, "context": 4096}
    path.write_text(json.dumps({"fetched_at": 100, "models": [saved]}), encoding="utf-8")

    transport, _ = transport_answering(httpx.Response(200, json={"data": []}))
    cat = catalog.load("openrouter", cfg, now=lambda: 101 + catalog.TTL_S, transport=transport)
    assert [m.id for m in cat.models] == ["saved"]
    assert "no models" in cat.source and "stale cache" in cat.source
    assert json.loads(path.read_text())["models"] == [saved], "the saved copy is left as it was"


def test_a_body_over_the_cap_is_refused_while_it_arrives(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog, "MAX_BYTES", 64)
    sent = []

    class OneChunkPastTheCap(httpx.SyncByteStream):
        """Two 48-byte chunks pass a 64-byte cap; a third means the reader kept
        going after the cap was passed, which is the bug this pins."""

        def __iter__(self):
            for _ in range(2):
                sent.append(1)
                yield b"x" * 48
            raise AssertionError("the body was read past the cap")

    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=OneChunkPastTheCap()))
    with pytest.raises(catalog.CatalogError, match="larger than"):
        catalog.load("openrouter", cfg_for(tmp_path), now=lambda: 100, transport=transport)
    assert len(sent) == 2, f"read {len(sent)} chunks: the second one already passed the cap"


def test_a_chunk_larger_than_the_cap_is_never_buffered(tmp_path, monkeypatch):
    """The cap bounds the buffer, not just the answer: a chunk that would take
    the buffer past it is refused before it is copied in. The chunk object is
    built before the measurement, so what the peak counts is the buffer."""
    monkeypatch.setattr(catalog, "MAX_BYTES", 64)
    chunk = b"x" * (1 << 20)

    class OneBigChunk(httpx.SyncByteStream):
        def __iter__(self):
            yield chunk
            yield chunk

    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=OneBigChunk()))
    tracemalloc.start()
    try:
        with pytest.raises(catalog.CatalogError, match="larger than"):
            catalog.load("openrouter", cfg_for(tmp_path), now=lambda: 100, transport=transport)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 256 * 1024, f"peak was {peak} bytes: the over-cap chunk was copied into the buffer"


def test_a_declared_length_over_the_cap_is_refused_before_the_body(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog, "MAX_BYTES", 64)
    read = []

    class NeverRead(httpx.SyncByteStream):
        """The header already says the body is too large, so reading any of it
        would be the waste the check exists to avoid."""

        def __iter__(self):
            read.append(1)
            raise AssertionError("the body was read although its declared length was over the cap")

    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, headers={"content-length": "65"}, stream=NeverRead())
    )
    with pytest.raises(catalog.CatalogError, match="larger than"):
        catalog.load("openrouter", cfg_for(tmp_path), now=lambda: 100, transport=transport)
    assert not read, "the declared length was over the cap, so none of the body should have been read"


def test_a_body_under_the_cap_still_parses(tmp_path):
    cfg = cfg_for(tmp_path)
    transport, _ = transport_answering(httpx.Response(200, json={"data": [MODEL]}))
    cat = catalog.load("openrouter", cfg, now=lambda: 100, transport=transport)
    assert [m.id for m in cat.models] == ["fresh"]
    assert catalog.cache_path(cfg, "openrouter").is_file()
