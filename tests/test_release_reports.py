"""A direct batch that ends with the mouse held generates two lines no model wrote (#2023)."""

import asyncio

import pytest

from freefall.server.session import NoModel
from test_routines import app


@pytest.mark.parametrize("explicit", [False, True], ids=["automatic", "explicit"])
def test_release_reports_at_the_end_of_a_direct_batch(tmp_path, monkeypatch, explicit):
    async def run():
        async with app(tmp_path, monkeypatch) as client:
            drag = ["move 10 12", "hold mouse", "move 70 74"]
            lines = drag + ["release mouse"] if explicit else drag
            await client.session.brain(model=NoModel()).raw(lines)
            if explicit:
                assert client.lines == lines
                return

            assert client.lines == drag + [drag[0], "release mouse"]
            # The move back has the same text as the first move. Match by command ID.
            ids = [cmd["cmd_id"] for cmd in client.commands]
            assert len(set(ids)) == len(ids)
            for cmd_id in ids[-2:]:
                reports = [r for r in client.data("clock.report") if r["cmd_id"] == cmd_id]
                assert reports
                for report in reports:
                    assert all(report[k] is None for k in ("net", "inf", "line"))
                    assert all(type(report[k]) in (int, float) for k in ("obs", "disp"))

    asyncio.run(run())
