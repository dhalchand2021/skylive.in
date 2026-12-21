"""`client.state` keeps only the keys the protocol declares.

$defs/ClientState in protocol/freefall-protocol.v1.json is
`additionalProperties: false` with eight properties, but nothing validates an
inbound event against the schema at runtime (jsonschema appears nowhere in
src/), and session.py merged the whole payload into Session.state, which is
never pruned for the life of the session.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from test_server import client, send

SCHEMA = json.loads((Path(__file__).resolve().parent.parent / "protocol" / "freefall-protocol.v1.json").read_text(encoding="utf-8"))
DECLARED = set(SCHEMA["$defs"]["ClientState"]["properties"])


async def state(ws, **fields):
    """Send one report and let the session handle it, as test_frames_held does."""
    await send(ws, "client.state", **fields)
    await asyncio.sleep(0.05)


def test_the_kept_keys_are_exactly_the_declared_ones() -> None:
    # If the schema gains a field, this fails until the brain keeps it too.
    from freefall.server.session import CLIENT_STATE_KEYS

    assert CLIENT_STATE_KEYS == DECLARED
    assert SCHEMA["$defs"]["ClientState"]["additionalProperties"] is False


def test_an_undeclared_key_is_not_retained() -> None:
    async def run():
        async with client() as (ws, s):
            await state(ws, held=[], frontmost_app="Mail", junk="x", other=1)
            assert "junk" not in s.state and "other" not in s.state
            assert s.state.get("frontmost_app") == "Mail"

    asyncio.run(run())


def test_many_undeclared_keys_do_not_accumulate() -> None:
    async def run():
        async with client() as (ws, s):
            for batch in range(3):
                await state(ws, held=[], **{f"k_{batch}_{i}": 0 for i in range(2000)})
            # Only declared keys survive, so the dict cannot grow with traffic.
            assert set(s.state) <= DECLARED, sorted(set(s.state) - DECLARED)[:5]
            assert len(s.state) <= len(DECLARED)

    asyncio.run(run())


def test_the_planner_hint_stays_small() -> None:
    async def run():
        async with client() as (ws, s):
            await state(ws, held=["cmd"], frontmost_app="Mail", **{f"k_{i}": 0 for i in range(5000)})
            hints = [h for h in s.brain(planning=True).hints if h.startswith("Client state")]
            # Assert there is a hint and that the real state is in it before
            # looking for what should not be: a loop over an empty list
            # passes for the wrong reason, and so does a hint with nothing
            # left in it (reported on the PR).
            assert len(hints) == 1, hints
            hint = hints[0]
            assert '"frontmost_app": "Mail"' in hint and '"held": ["cmd"]' in hint, hint[:200]
            # The hint was built by json.dumps of the whole dict and then cut
            # to 1024, so junk could push the real state out of it.
            assert "k_0" not in hint, hint[:200]
            assert len(hint) < 1024, len(hint)

    asyncio.run(run())


def test_a_declared_key_still_works() -> None:
    # The control: every field the protocol declares is still honoured.
    async def run():
        async with client() as (ws, s):
            await state(
                ws,
                held=["cmd"],
                frontmost_app="Mail",
                frontmost_bundle="com.apple.mail",
                pointer={"x": 3, "y": 4},
                ax_focus={"role": "AXTextArea", "title": "Notes"},
            )
            assert s.state.get("held") == ["cmd"]
            assert s.state.get("frontmost_app") == "Mail"
            assert s.state.get("frontmost_bundle") == "com.apple.mail"
            assert s.state.get("pointer") == {"x": 3, "y": 4}
            assert s.state.get("ax_focus", {}).get("role") == "AXTextArea"

    asyncio.run(run())
