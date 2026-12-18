"""An MCP observation keeps its JPEG but can reuse a nearby table of the same size."""

import asyncio
import json
from base64 import b64decode

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from freefall.config import Config
from freefall.mcp import build
from freefall.server.session import HEADER, Session
from test_protocol_spec import FakeWS, jpeg


@pytest.mark.parametrize(
    "table_seq, width, expected",
    [
        pytest.param(21, 128, ['#4 button "Row 21" @44,23'], id="same-frame"),
        pytest.param(20, 128, ['#7 button "Row 20" @24,23'], id="previous-frame"),
        pytest.param(22, 128, ['#9 button "Row 22" @64,23'], id="newer-frame"),
        pytest.param(22, 96, [], id="newer-frame-resized"),
    ],
)
def test_observe_keeps_the_image_while_waiting_for_elements(monkeypatch, table_seq, width, expected):
    image = jpeg(color="blue")

    async def run():
        session = Session(Config(provider="fake"), ws=FakeWS())

        def publish(seq, n, x, frame_width=128):
            # The SDK reports the image sequence. Distinct rows identify each table.
            button = dict(n=n, role="AXButton", title=f"Row {seq}", x=x, y=20, w=9, h=7)
            session.elements.receive(dict(table=f"t{seq}", frame_seq=seq, frame=[frame_width, 96], elements=[button]))

        async with create_connected_server_and_client_session(build(session)) as client:
            await session.create(dict(target_app="FixtureApp", capture="app"))
            session.media(HEADER.pack(1, 0, 20) + jpeg(color="red"))
            publish(20, n=7, x=20)
            session.media(HEADER.pack(1, 1, 21) + image)
            if table_seq == 21:
                publish(21, n=4, x=40)
            elif table_seq == 22:
                wait = session.elements.wait_for

                def advance():
                    session.media(HEADER.pack(1, 2, 22) + jpeg(width, 96, color="green"))
                    publish(22, n=9, x=60, frame_width=width)

                async def wait_for_elements(*args, **kwargs):
                    # Publish after observe has picked frame 21, without replacing the real wait.
                    asyncio.get_running_loop().call_soon(advance)
                    return await wait(*args, **kwargs)

                monkeypatch.setattr(session.elements, "wait_for", wait_for_elements)
            return await client.call_tool("freefall_observe", {})

    result = asyncio.run(run())
    assert not result.isError
    text, picture = result.content
    assert picture.mimeType == "image/jpeg" and b64decode(picture.data) == image
    snapshot = json.loads(text.text)
    assert snapshot["seq"] == 21
    assert snapshot.get("elements") == expected
