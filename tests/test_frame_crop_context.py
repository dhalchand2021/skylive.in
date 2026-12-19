"""A frame cropped to one app (Private mode, or Background following an app it
opened behind other windows) says so, so the model does not take the crop for
the whole screen and the app for the one in front."""

from freefall.brain.prompt import build_context
from freefall.types import Frame

NOTE = "it shows only the windows of the app your input goes to"


def ctx(meta):
    f = Frame(jpeg=b"", width=640, height=400, t=1.0)
    f.meta.update(meta)
    return build_context(task="x", frame=f, turn=1, max_turns=2, held="none", confirmed=[], feedback=[])


def test_a_cropped_frame_says_it_shows_one_app():
    assert NOTE in ctx({"region": [100, 50, 640, 400], "windows": 1})


def test_a_whole_screen_frame_says_nothing():
    assert NOTE not in ctx({})
    assert NOTE not in ctx({"region": [100, 50, 640, 400]})  # no window count: not a one-app crop
