"""A file-fed frame stays identifiable after resizing and MCP serialization."""

import asyncio
import json
from base64 import b64decode
from io import BytesIO

import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from PIL import Image

from freefall.capture.backends import make_backend
from freefall.capture.capturer import Capturer
from freefall.config import Config
from freefall.mcp import build
from freefall.server.session import Session


def test_observe_marks_the_resized_file_frame_as_simulated(tmp_path, monkeypatch):
    path = tmp_path / "wide frame.png"
    colour = (220, 40, 60)
    Image.new("RGB", (400, 225), colour).save(path)

    def file_only(prefer, *args, **kwargs):
        assert prefer == "glimpse"
        return make_backend(prefer, *args, **kwargs)

    def capture_one(self):
        self.capture_once()
        return self

    monkeypatch.setattr("freefall.capture.backends.make_backend", file_only)
    monkeypatch.setattr("freefall.capture.displays.pick_display", lambda *_: pytest.fail("unexpected display lookup"))
    monkeypatch.setattr(Capturer, "start", capture_one)

    async def run():
        cfg = Config(capture_backend="glimpse", glimpse_image=str(path), max_edge=160)
        async with create_connected_server_and_client_session(build(Session(cfg))) as client:
            return await client.call_tool("freefall_observe", {})

    result = asyncio.run(run())
    assert not result.isError
    text, picture = result.content
    assert (text.type, picture.type, picture.mimeType) == ("text", "image", "image/jpeg")
    info = json.loads(text.text)
    assert info["simulated"] is True
    assert info["capture_backend"] == "glimpse" and info["mode"] == "dry-run"
    with Image.open(BytesIO(b64decode(picture.data, validate=True))) as frame:
        assert frame.format == "JPEG"
        assert frame.size == (info["width"], info["height"]) == (160, 90)
        # Allow a little JPEG rounding across the whole solid-colour frame.
        for (low, high), channel in zip(frame.getextrema(), colour, strict=True):
            assert channel - 3 <= low <= high <= channel + 3
