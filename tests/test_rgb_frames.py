"""A decoded JPEG is already RGB: the frame paths must not copy it.

`convert("RGB")` on an RGB image copies every pixel (5.4 ms on a 1600x1000
frame here). These tests pin that each path that turns a frame into a working
image copies only when the image is in another mode.
"""

from io import BytesIO

from PIL import Image

from freefall.capture.gate import as_rgb
from freefall.point.dexter import DexterPointer
from freefall.server.dispatch import crop_png
from freefall.types import Frame

W, H = 320, 200


def _jpeg(mode: str = "RGB") -> bytes:
    img = Image.new(mode, (W, H), "white" if mode == "RGB" else 128)
    buf = BytesIO()
    img.save(buf, "JPEG")
    return buf.getvalue()


def _frame(mode: str = "RGB") -> Frame:
    return Frame(jpeg=_jpeg(mode), width=W, height=H, t=1.0)


def _no_copy(monkeypatch) -> list[str]:
    """Record every convert() call, so a copy of an RGB image shows up."""
    calls: list[str] = []
    real = Image.Image.convert

    def counting(self, mode=None, *args, **kwargs):
        calls.append(str(mode))
        return real(self, mode, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "convert", counting)
    return calls


def test_as_rgb_does_not_copy_an_rgb_image():
    img = Image.new("RGB", (4, 4))
    assert as_rgb(img) is img


def test_as_rgb_converts_another_mode():
    out = as_rgb(Image.new("L", (4, 4)))
    assert out.mode == "RGB"


def test_the_pointer_lane_does_not_copy_a_decoded_frame(monkeypatch):
    calls = _no_copy(monkeypatch)
    lane = DexterPointer("ws://127.0.0.1:1/ws", max_seconds=0.1)
    img = lane._source(_frame())
    assert img.mode == "RGB" and img.size == (W, H)
    assert calls == []


def test_the_pointer_lane_converts_a_frame_that_is_not_rgb(monkeypatch):
    calls = _no_copy(monkeypatch)
    lane = DexterPointer("ws://127.0.0.1:1/ws", max_seconds=0.1)
    assert lane._source(_frame("L")).mode == "RGB"
    assert calls == ["RGB"]


def test_copy_does_not_copy_an_rgb_frame(monkeypatch):
    calls = _no_copy(monkeypatch)
    out = crop_png(_frame(), dict(x=10, y=10, w=40, h=40))
    assert out is not None and (out["width"], out["height"]) == (40, 40)
    assert calls == []


def test_a_live_frame_still_reads_its_pixels_after_the_image_closes():
    """Live's diff loop opens a frame inside `with Image.open(...)` and uses the
    image after the block, so the data has to be loaded before the file closes:
    `as_rgb` hands back the decoded image itself, not a copy of it."""
    with Image.open(BytesIO(_jpeg())) as im:
        im.load()
        img = as_rgb(im)
    assert img.getpixel((0, 0)) == (255, 255, 255)
    assert len(img.tobytes()) == W * H * 3
