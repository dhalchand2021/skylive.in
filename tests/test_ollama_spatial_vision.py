"""Deterministic spatial vision checks. Local Ollama inference is opt-in."""

import asyncio
import io
import json
import os

import pytest
from PIL import Image, ImageDraw

from freefall.providers.openai_compatible import OpenAICompatibleProvider
from freefall.types import Frame, Message


# Each scene is (red circle position, blue square position).
SCENES = [
    ("left", "right"),
    ("right", "left"),
    ("top", "bottom"),
    ("bottom", "top"),
]
CENTERS = {"left": (100, 240), "right": (540, 240), "top": (320, 80), "bottom": (320, 400)}


def scene_image(positions):
    image = Image.new("RGB", (640, 480), "white")
    draw = ImageDraw.Draw(image)
    red_x, red_y = CENTERS[positions[0]]
    blue_x, blue_y = CENTERS[positions[1]]
    draw.ellipse((red_x - 35, red_y - 35, red_x + 35, red_y + 35), fill="red")
    draw.rectangle((blue_x - 35, blue_y - 35, blue_x + 35, blue_y + 35), fill="blue")
    return image


def expected_objects(positions):
    return [
        {"color": "red", "shape": "circle", "position": positions[0]},
        {"color": "blue", "shape": "square", "position": positions[1]},
    ]


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def matches_scene(response, positions):
    """Compare complete object records, including their associations."""
    if not isinstance(response, str):
        return False
    response = response.strip()
    lines = response.splitlines()
    if len(lines) >= 3 and lines[0].strip().lower() in ("```", "```json") and lines[-1].strip() == "```":
        response = "\n".join(lines[1:-1])
    try:
        data = json.loads(response, object_pairs_hook=_unique_keys)
    except (TypeError, ValueError):
        return False
    if not isinstance(data, dict) or set(data) != {"objects"}:
        return False
    objects = data["objects"]
    if not isinstance(objects, list) or len(objects) != 2:
        return False
    records = []
    for obj in objects:
        if not isinstance(obj, dict) or set(obj) != {"color", "shape", "position"}:
            return False
        if not all(isinstance(value, str) for value in obj.values()):
            return False
        records.append(tuple(obj[key].strip().lower() for key in ("color", "shape", "position")))
    expected = [(obj["color"], obj["shape"], obj["position"]) for obj in expected_objects(positions)]
    return sorted(records) == sorted(expected)


@pytest.mark.parametrize("positions", SCENES)
def test_scene_and_correct_answers(positions):
    image = scene_image(positions)
    assert image.getpixel(CENTERS[positions[0]]) == (255, 0, 0)
    assert image.getpixel(CENTERS[positions[1]]) == (0, 0, 255)
    objects = expected_objects(positions)
    assert matches_scene(json.dumps({"objects": objects}), positions)
    assert matches_scene(json.dumps({"objects": objects[::-1]}), positions)


@pytest.mark.parametrize("positions", SCENES)
def test_swapped_positions_and_missing_objects_are_rejected(positions):
    objects = expected_objects(positions)
    swapped = [
        {**objects[0], "position": positions[1]},
        {**objects[1], "position": positions[0]},
    ]
    for wrong in (swapped, objects[:1], [objects[0], objects[0]], []):
        assert not matches_scene(json.dumps({"objects": wrong}), positions)


@pytest.mark.parametrize(
    "response",
    [
        "There are shapes on both sides.",
        '{"objects": [{"color": "red", "shape": "circle"}, {"color": "blue", "shape": "square"}]}',
        '{"objects": [{"color": "red", "shape": "circle", "position": "left or right"},'
        ' {"color": "blue", "shape": "square", "position": "right"}]}',
        '{"objects": [{"color": "red", "shape": "circle", "position": "right", "position": "left"},'
        ' {"color": "blue", "shape": "square", "position": "right"}]}',
        '{"objects": [{"color": "red", "shape": "circle", "position": "left", "also": "right"},'
        ' {"color": "blue", "shape": "square", "position": "right"}]}',
    ],
)
def test_vague_or_contradictory_answers_are_rejected(response):
    assert not matches_scene(response, ("left", "right"))


@pytest.mark.skipif(
    os.environ.get("FREEFALL_TEST_LOCAL_VISION") != "1",
    reason="Requires local qwen2.5vl:7b on Ollama",
)
@pytest.mark.parametrize("positions", SCENES)
def test_local_ollama_spatial_positions(positions):
    buffer = io.BytesIO()
    scene_image(positions).save(buffer, format="JPEG", quality=90)

    async def describe():
        provider = OpenAICompatibleProvider(
            model="qwen2.5vl:7b", api_key=None, base_url="http://localhost:11434/v1",
            vendor="ollama", think_off=True,
        )
        prompt = (
            'Return only JSON with an "objects" array. For each shape give "color", "shape", '
            'and "position". Use position left, right, top, or bottom relative to the image center.'
        )
        return "".join([
            str(chunk) async for chunk in provider.stream(
                [Message("user", prompt)], images=[Frame(buffer.getvalue(), 640, 480, 0.0)], max_tokens=200
            )
        ])

    response = asyncio.run(describe())
    assert matches_scene(response, positions), response


@pytest.mark.parametrize("fence", ["", "json", "JSON"])
def test_fenced_scene_json(fence):
    payload = json.dumps({"objects": expected_objects(("left", "right"))})
    ticks = chr(96) * 3
    assert matches_scene(f"{ticks}{fence}\n{payload}\n{ticks}", ("left", "right"))


@pytest.mark.parametrize("response", [
    '[{"color":"red","shape":"circle","position":"left"}]',
    '{"objects":',
    '{"objects":[{"color":"red"}]}',
    'not JSON',
    None,
])
def test_invalid_scene_json_is_rejected(response):
    assert not matches_scene(response, ("left", "right"))
