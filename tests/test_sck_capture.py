"""Decode synthetic ScreenCaptureKit pixels without a display or screen permission."""

import sys
from types import SimpleNamespace

from freefall.capture.backends import _cgimage_to_pil


def test_sck_decodes_padded_bgra_rows_without_copying_the_provider_to_bytes(monkeypatch):
    class Pixels(bytearray):
        def __bytes__(self):
            raise AssertionError("bytes(data) copies the whole frame before decoding")

    # Two pixels per row, different alpha bytes and four bytes of row padding.
    pixels = Pixels([3, 2, 1, 255, 6, 5, 4, 128, 99, 99, 99, 99, 9, 8, 7, 64, 0, 0, 0, 0, 99, 99, 99, 99])
    quartz = SimpleNamespace(
        CGImageGetWidth=lambda _: 2,
        CGImageGetHeight=lambda _: 2,
        CGImageGetBytesPerRow=lambda _: 12,
        CGImageGetDataProvider=lambda image: image,
        CGDataProviderCopyData=lambda provider: provider,
    )
    monkeypatch.setitem(sys.modules, "Quartz", quartz)

    image = _cgimage_to_pil(pixels)
    pixels[:] = bytes(len(pixels))
    assert image.mode == "RGB" and image.size == (2, 2)
    assert image.tobytes() == bytes([1, 2, 3, 4, 5, 6, 7, 8, 9, 0, 0, 0])
