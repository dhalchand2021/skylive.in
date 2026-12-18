import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from freefall.config import Config
from freefall.server.session import Session


def test_session_timeout_reports_a_stopped_task_with_a_timeout_reason():
    async def run():
        session = Session(Config(max_seconds=0))
        session.emit = AsyncMock()
        task = session.tasks.add("offline test", activate=True)
        session.current = task.id

        async def wait_for_model(_):
            await asyncio.Event().wait()

        try:
            await session.plan(SimpleNamespace(run=wait_for_model), task)
            session.emit.assert_any_await(
                "error", code="timeout", message="Task exceeded its time limit"
            )
            assert session.describe(session.tasks.get(task.id))["state"] == "stopped"
            assert session.tasks.notes(task.id) == ["Task exceeded its time limit"]
            assert session.current is None
            assert session.status == "Listening"
        finally:
            await session.close()

    asyncio.run(run())


def test_session_stop_cancellation_still_cancels_jobs_and_clears_state():
    async def run():
        session = Session(Config())
        session.emit = AsyncMock()
        task = session.tasks.add("offline test", activate=True)
        session.current = task.id
        cancelled = {"transcription": asyncio.Event(), "job": asyncio.Event()}
        release = asyncio.Event()

        async def lingering(kind):
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled[kind].set()
                await release.wait()

        transcription = asyncio.create_task(lingering("transcription"))
        job = asyncio.create_task(lingering("job"))
        session.transcription = transcription
        session.job = job
        stopping = asyncio.create_task(session.stop(False))
        try:
            for kind in ("transcription", "job"):
                await asyncio.wait_for(cancelled[kind].wait(), 1)
            stopping.cancel()
            with pytest.raises(asyncio.CancelledError):
                await stopping
            assert session.stopping is False
            assert session.current is None
            assert session.describe(session.tasks.get(task.id))["state"] == "stopped"
        finally:
            release.set()
            for pending in (transcription, job):
                if not pending.done():
                    pending.cancel()
            await asyncio.gather(transcription, job, return_exceptions=True)
            session.tasks.close()

    asyncio.run(run())
