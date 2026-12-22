"""Optional local vision smoke test. Set FREEFALL_TEST_LOCAL_VISION=1 to run."""

import asyncio
import io
import os

import pytest

from freefall.providers.openai_compatible import OpenAICompatibleProvider
from freefall.types import Frame, Message


@pytest.mark.skipif(
    os.environ.get("FREEFALL_TEST_LOCAL_VISION") != "1",
    reason="Requires the local qwen2.5vl:7b Ollama model",
)
def test_local_ollama_describes_synthetic_shapes():
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (640, 360), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((40, 80, 290, 280), fill="red")
    draw.ellipse((360, 80, 580, 280), fill="blue")
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=90)

    async def describe():
        provider = OpenAICompatibleProvider(
            model="qwen2.5vl:7b", api_key=None,
            base_url="http://localhost:11434/v1", vendor="ollama", think_off=True,
        )
        return "".join([
            str(chunk) async for chunk in provider.stream(
                [Message("user", "Describe the visible shapes and their colors in one sentence.")],
                images=[Frame(buffer.getvalue(), 640, 360, 0.0)],
                max_tokens=100,
            )
        ])

    response = asyncio.run(describe()).lower()
    assert all(word in response for word in ("red", "blue", "rectangle"))
    assert "circle" in response or "ellipse" in response or "oval" in response

    assert _describes_expected_shapes(response)


def _describes_expected_shapes(response):
    import re

    red_rectangle = r"\bred\s+rectangle\b|\brectangle\s+(?:is\s+)?red\b"
    blue_round = r"\bblue\s+(?:circle|ellipse|oval)\b|\b(?:circle|ellipse|oval)\s+(?:is\s+)?blue\b"
    return bool(re.search(red_rectangle, response, re.I) and re.search(blue_round, response, re.I))


@pytest.mark.parametrize(
    "description,expected",
    [
        ("A red rectangle and a blue circle.", True),
        ("The rectangle is blue and the circle is red.", False),
        ("The image has red and blue shapes.", False),
    ],
)
def test_expected_shape_color_associations(description, expected):
    assert _describes_expected_shapes(description) is expected
