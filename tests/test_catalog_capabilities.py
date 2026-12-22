"""Capability lists in vendor responses, before cache serialization."""

import httpx
import pytest

from freefall import catalog
from freefall.config import Config


def row(vendor, inputs, params, outputs):
    entry = {"id": "a", "supported_parameters": params}
    if vendor == "openrouter":
        entry["architecture"] = {"input_modalities": inputs, "output_modalities": outputs}
    else:
        entry["modalities"] = {"input": inputs, "output": outputs}
    return entry


@pytest.mark.parametrize("vendor", ["openrouter", "vercel"])
@pytest.mark.parametrize(
    "inputs,params,outputs,enabled",
    [
        (["image"], ["tools"], ["text"], True),
        (["text"], ["temperature"], ["text"], False),
        (["image"], ["tools"], [], True),
        (["text"], [], [], False),
        ({"image": False}, {"tools": False}, None, False),
        ("no-image", "tools-disabled", None, False),
        (1, True, None, False),
        (["image", 1], [False, "tools"], [None, "text"], True),
    ],
)
def test_capabilities(vendor, inputs, params, outputs, enabled):
    data = [row(vendor, inputs, params, outputs), {"id": "b"}]
    assert catalog.parse(vendor, {"data": data}) == [
        catalog.Model("a", "a", enabled, enabled),
        catalog.Model("b", "b", False, False),
    ]


@pytest.mark.parametrize(
    "tags,enabled",
    [({"vision": False, "tool-use": False}, False), ("no-vision-tool-use", False), (["vision", 1, "tool-use"], True)],
)
def test_vercel_tags(tags, enabled):
    assert catalog.parse("vercel", {"data": [{"id": "a", "tags": tags}]}) == [catalog.Model("a", "a", enabled, enabled)]


@pytest.mark.parametrize("vendor", ["openrouter", "vercel"])
@pytest.mark.parametrize("outputs", [{"text": False}, "no-text", False, 0, ["image"]])
def test_invalid_output_skips_only_that_row(vendor, outputs):
    data = [row(vendor, ["image"], ["tools"], outputs), {"id": "b"}]
    assert catalog.parse(vendor, {"data": data}) == [catalog.Model("b", "b", False, False)]


@pytest.mark.parametrize("vendor,section", [("openrouter", "architecture"), ("vercel", "modalities")])
@pytest.mark.parametrize("value", ["invalid", ["image"], False, []])
def test_malformed_vendor_section_skips_only_that_row(vendor, section, value):
    data = [{"id": "bad", section: value}, row(vendor, ["image"], ["tools"], ["text"])]
    assert catalog.parse(vendor, {"data": data}) == [catalog.Model("a", "a", True, True)]


def test_filtered_catalog_from_network_and_cache(tmp_path):
    cfg = Config(data_dir=str(tmp_path))
    data = [
        row("openrouter", ["image"], ["tools"], ["text"]),
        {"id": "bad", "architecture": {"input_modalities": "no-image"}, "supported_parameters": {"tools": False}},
    ]
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"data": data}))
    for source in ("network", "cache"):
        result = catalog.load("openrouter", cfg, transport=transport)
        assert result.source == source
        assert [m.id for m in result.filtered(vision=True, tools=True)] == ["a"]
