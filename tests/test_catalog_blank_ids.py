"""A blank model id in a vendor answer survives parse(), lands in the cache, then
fails the cache reader's stricter strip() check — invalidating the whole cached
catalog on the next read."""

import json

import httpx

from freefall import catalog
from freefall.config import Config


def test_parse_drops_blank_ids_like_the_cache_reader_does():
    body = {
        "data": [
            {"id": "valid-model", "name": "V", "vision": True, "tools": False, "context": 8},
            {"id": "   ", "name": "Blank", "vision": False, "tools": False, "context": 4},
        ]
    }
    models = catalog.parse("openrouter", body)
    assert [m.id for m in models] == ["valid-model"]


def test_blank_id_does_not_reach_cache_rows(tmp_path):
    body = {
        "data": [
            {"id": "keep", "name": "K", "vision": True, "tools": True, "context": 128},
            {"id": "", "name": "Empty", "vision": False, "tools": False, "context": 0},
        ]
    }
    models = catalog.parse("openrouter", body)
    rows = [{"id": m.id, "name": m.name, "vision": m.vision, "tools": m.tools, "context": m.context} for m in models]
    assert all(catalog._valid_cached_model(row) for row in rows)


def _mock_answer(body):
    return httpx.MockTransport(lambda _: httpx.Response(200, json=body))


ALL_MALFORMED = {"data": [{"id": ""}, {"id": "   "}, "not-a-dict", {"no_id": True}]}


def test_all_malformed_refresh_keeps_the_last_good_cache(tmp_path):
    cfg = Config(data_dir=str(tmp_path))
    good = catalog.load("openrouter", cfg, refresh=True, transport=_mock_answer({"data": [{"id": "good"}]}))
    assert good.models[0].id == "good"

    # A later refresh whose every entry is malformed parses to []: the cache
    # must keep the last good copy instead of being replaced with nothing.
    stale = catalog.load("openrouter", cfg, refresh=True, transport=_mock_answer(ALL_MALFORMED))
    assert [m.id for m in stale.models] == ["good"]
    assert stale.source.startswith("stale cache")
    assert json.loads(catalog.cache_path(cfg, "openrouter").read_text())["models"][0]["id"] == "good"


def test_all_malformed_refresh_with_no_cache_propagates_the_failure(tmp_path):
    # Without a cache there is nothing to protect: the empty parse surfaces
    # as-is (main's behaviour — a first look at a fully malformed answer
    # yields an empty catalog rather than an error).
    cfg = Config(data_dir=str(tmp_path))
    cat = catalog.load("openrouter", cfg, refresh=True, transport=_mock_answer(ALL_MALFORMED))
    assert cat.models == [] and cat.source == "network"


def test_legitimate_empty_catalog_still_writes_through(tmp_path):
    cfg = Config(data_dir=str(tmp_path))
    fresh = catalog.load("openrouter", cfg, refresh=True, transport=_mock_answer({"data": []}))
    assert fresh.models == [] and fresh.source == "network"
    # The empty catalog is cached and reads back as a valid empty catalog.
    again = catalog.load("openrouter", cfg, transport=httpx.MockTransport(lambda _: httpx.Response(500)))
    assert again.models == []
