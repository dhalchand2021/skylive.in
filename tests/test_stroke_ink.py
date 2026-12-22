"""Freehand drawing: a stroke's own ink changes the screen under its next
point. Moves made with the button down are not refused as stale; the start of
a stroke and every click still are."""


def _frames():
    from io import BytesIO
    from types import SimpleNamespace

    from PIL import Image

    def jpeg(color):
        buf = BytesIO()
        Image.new("RGB", (200, 200), color).save(buf, "JPEG")
        return buf.getvalue()

    def frame(t, color, display=1):
        return SimpleNamespace(t=t, width=200, height=200, meta={"display": display}, jpeg=jpeg(color))

    return frame


def test_a_stroke_survives_its_own_ink():
    """Drive mode: the first points of a stroke draw ink, the screen changes
    under the next point, and every later move failed as stale_target."""
    from freefall.commands import parse_line
    from freefall.server.dispatch import stale

    frame = _frames()
    old, inked = frame(0.0, "white"), frame(3.0, "black")
    assert not stale(parse_line("move 100 100"), old, inked, 3.0, mouse_held=True)


def test_the_start_of_a_stroke_and_clicks_are_still_checked():
    from freefall.commands import parse_line
    from freefall.server.dispatch import stale

    frame = _frames()
    old, changed = frame(0.0, "white"), frame(3.0, "black")
    # No button down: the move goes to where the press will be.
    assert stale(parse_line("move 100 100"), old, changed, 3.0)
    assert stale(parse_line("click 100 100"), old, changed, 3.0, mouse_held=True)
    # Another display mid-stroke: still stale.
    assert stale(parse_line("move 100 100"), old, frame(3.0, "white", display=2), 3.0, mouse_held=True)
