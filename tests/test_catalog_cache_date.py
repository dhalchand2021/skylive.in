"""A corrupt catalog cache must not take `freefall models` down with it.

`_read_cache` checks every model row through `_valid_cached_model`, then reads
the date with a bare `float(data["fetched_at"])`. float() accepts NaN,
Infinity and a millisecond timestamp, and all three reach `Catalog.date`,
where `datetime.fromtimestamp` raises: OverflowError, ValueError or OSError
depending on the platform. `cmd_models` catches `CatalogError` and
`ValueError` around `catalog.load` only, and reads `cat.date` outside it, so
the exception leaves the CLI as a traceback.
"""

from __future__ import annotations

import json

import httpx
import pytest

from freefall.catalog import Catalog, CatalogError, Model, _read_cache, load
from freefall.config import Config

ROWS = [{"id": "a/b", "name": "B", "vision": True, "tools": True, "context": 8000}]
BAD = [
    pytest.param(1.7e12, id="milliseconds"),
    pytest.param(float("inf"), id="infinity"),
    pytest.param(float("-inf"), id="negative-infinity"),
    pytest.param(float("nan"), id="nan"),
    pytest.param(1e20, id="far-future"),
    pytest.param(-1e20, id="far-past"),
]


def _cache(path, fetched_at) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"fetched_at": "PLACEHOLDER", "models": ROWS})
    path.write_text(text.replace('"PLACEHOLDER"', repr(fetched_at).replace("inf", "Infinity").replace("nan", "NaN")))


@pytest.mark.parametrize("fetched_at", BAD)
def test_a_date_the_catalog_cannot_print_is_not_a_cache(tmp_path, fetched_at) -> None:
    path = tmp_path / "catalog" / "openrouter.json"
    _cache(path, fetched_at)
    assert _read_cache(path) is None


@pytest.mark.parametrize("fetched_at", BAD)
def test_the_cli_path_reports_instead_of_crashing(tmp_path, fetched_at) -> None:
    # The reachable shape: a cache the date cannot be read from, and a network
    # that is down, which is the one path that carries a cached date forward.
    cfg = Config(data_dir=str(tmp_path))
    _cache(tmp_path / "catalog" / "openrouter.json", fetched_at)

    def offline(url, transport=None):
        raise httpx.ConnectError("offline")

    import freefall.catalog as catalog

    real, catalog.fetch = catalog.fetch, offline
    try:
        with pytest.raises(CatalogError) as caught:
            load("openrouter", cfg, tested_path=tmp_path / "none.json")
    finally:
        catalog.fetch = real
    assert "no cached copy" in str(caught.value)


def test_a_good_cache_is_still_read(tmp_path) -> None:
    # The control: an ordinary date goes through untouched.
    path = tmp_path / "catalog" / "openrouter.json"
    _cache(path, 1700000000.0)
    found = _read_cache(path)
    assert found is not None
    assert found[0] == 1700000000.0
    assert found[1] == [Model(**{k: ROWS[0][k] for k in ("id", "name", "vision", "tools", "context")})]
    assert Catalog("openrouter", found[1], found[0], "cache").date == "2023-11-14 22:13 UTC"
