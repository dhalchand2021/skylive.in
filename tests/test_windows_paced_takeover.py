"""Paced Windows typing stops before the next key when a takeover lands in the pause."""

import asyncio

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.cli import watch_user_input
from freefall.clock import SessionClock
from freefall.commands import Command


def test_windows_paced_crlf_takeover_during_pause_stops_before_return():
    class StubBrain:
        takeovers = 0

        def interrupt(self, *args):
            self.takeovers += 1

    class PacedOneChar(DryRunBackend):
        type_chunk = 1

        def __init__(self):
            super().__init__()
            self.gaps = 0

        def pace_type(self, last):
            self.gaps += 1
            if self.gaps == 1:
                holder["hook"]("mouse_down")

    brain = StubBrain()
    backend = PacedOneChar()
    holder = {}

    async def go():
        executor = Executor(backend, SessionClock(), live=True)
        holder["hook"] = watch_user_input(brain, executor, asyncio.get_running_loop())
        return await executor.execute(Command("type", {"text": "a\r\nb"}, 'type "a\\r\\nb"', 0), None)

    result = asyncio.run(go())
    assert result.error == "typing interrupted by user input" and not result.injected
    assert [(e.kind, e.text) for e in backend.posted] == [("unicode", "a")]
    assert result.events == backend.posted
