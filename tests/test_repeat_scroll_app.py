"""A scroll is repeated only in the app it ran in.

`instant.match` already refuses "again" when the app that has input is not the
one the scroll ran in. The app it compares against is taken when the scroll is
sent: the reply can come back after the user switched apps, or from a client
that stopped reporting the frontmost app, and neither may leave a repeat
pointing at another app's scroll. A client that reports no app at all keeps the
plain 15 s window, as before.
"""

from __future__ import annotations

import asyncio

from freefall.commands import parse_line
from freefall.config import Config
from freefall.server.dispatch import WireSink
from freefall.server.session import Session
from freefall.types import Frame


def scroll_session(front: str | None = None, on_reply=None) -> Session:
    """A session with no socket: the reply is answered here, and `on_reply`
    runs in the middle of the round trip, the way the user would switch apps."""
    s = Session(Config(provider="fake", decider="fake"))
    s.mode = "background"
    s.modes = {"dry-run", "background"}  # a connected client, so the line goes over the wire
    s.local = False
    s.cmd_id = "c_000000000001"  # what the brain sets for one line
    if front is not None:
        s.state["frontmost_app"] = front

    async def request(key, kind, timeout, **data):
        if on_reply is not None:
            on_reply(s)
        return {"ok": True}

    s.request = request
    return s


def send_scroll(s: Session):
    s.ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, s.clock.now(), display=0))
    return asyncio.run(WireSink(s).execute(parse_line("scroll 1 1 0 120"), s.ring.newest()))


def test_a_scroll_in_the_same_app_is_recorded_with_that_app():
    s = scroll_session(front="Safari")
    assert send_scroll(s).error is None
    assert s.last_scroll is not None
    assert s.last_scroll[1:] == (0, 120, "Safari")


def test_an_app_switch_during_the_reply_leaves_nothing_to_repeat():
    s = scroll_session(front="Safari", on_reply=lambda s: s.state.update(frontmost_app="Notes"))
    assert send_scroll(s).error is None
    assert s.last_scroll is None


def test_a_missing_report_after_a_known_app_leaves_nothing_to_repeat():
    s = scroll_session(front="Safari", on_reply=lambda s: s.state.pop("frontmost_app"))
    assert send_scroll(s).error is None
    assert s.last_scroll is None


def test_a_client_that_never_reports_an_app_keeps_the_plain_window():
    s = scroll_session()
    assert send_scroll(s).error is None
    assert s.last_scroll is not None and s.last_scroll[3] is None
