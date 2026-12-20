"""`open "gmail.com"`: a site said without https:// opens in the browser the
last `open` brought up. Only a client that says so (capability
`open.recent_browser`) gets the prompt line, and a page never counts as the
app that should be in front."""

from __future__ import annotations

import asyncio
import json

import pytest

from brain_host import as_brain_host
from freefall.brain.prompt import OPEN_WEB_LINE, system_prompt
from freefall.config import Config
from freefall.server import Hub
from freefall.server.session import HEADER
from test_background_open_note import Planner, jpeg, send
from ws_test_server import APP_OWNER_TOKEN, owner_fields, socket_dir, ws_connection


def test_the_prompt_line_is_only_for_clients_that_support_it():
    with_line = system_prompt("norm1000", platform="macos", app_client=True, open_web=True)
    assert OPEN_WEB_LINE in with_line
    assert with_line.index('open "https://') < with_line.index(OPEN_WEB_LINE) < with_line.index('open "Name"')
    for kwargs in (
        dict(platform="macos", app_client=True),  # an app without the capability
        dict(platform="macos", app_client=False, open_web=True),  # the terminal runner has no open
        dict(platform="macos", app_client=True, open_web=True, guide=True),
        dict(platform="windows", app_client=True, open_web=True),
    ):
        assert OPEN_WEB_LINE not in system_prompt("norm1000", **kwargs), kwargs


async def task(monkeypatch, *, mode, capabilities, observed):
    """One task: the model opens gmail.com, then says done. The client
    answers the open with `observed`. Returns what the model was told."""
    as_brain_host(monkeypatch, "macos")
    planner = Planner(['open "gmail.com"\n', 'done "ok"\n'])
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *a, **k: planner)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")  # never used: the stub plans
    hub = Hub(
        Config(provider="openai:test-planner", decider="local", stt="fake:search", app_response_timeout_s=0.3),
        owner_token=APP_OWNER_TOKEN,
    )
    seq = 0

    async def frame(ws):
        nonlocal seq
        seq += 1
        await ws.send(HEADER.pack(1, float(seq), seq) + jpeg("white"))
        await send(ws, "media.frame.meta", seq=seq, display=7)
        await send(ws, "client.state", held=[], frontmost_app="Google Chrome")

    with socket_dir() as tmp:
        async with ws_connection(hub.websocket, tmp + "/ws") as ws:
            await send(
                ws,
                "session.create",
                mode=mode,
                modes=["dry-run", "background", "drive"],
                drive_consent=True,
                capabilities=capabilities,
                **owner_fields(),
                displays=[dict(id=7, width_pt=64, height_pt=48, scale=2, origin=[0, 0])],
            )
            async with asyncio.timeout(3):
                while not hub.sessions:
                    await asyncio.sleep(0.01)
            await frame(ws)
            s = next(iter(hub.sessions))
            await s.ring.wait_first()
            await send(ws, "input.text.append", text="show me my mail on the web")
            async with asyncio.timeout(10):
                while s.job is None:
                    await asyncio.sleep(0.01)
                while not s.job.done():
                    try:
                        event = json.loads(await asyncio.wait_for(ws.recv(), 0.05))
                    except TimeoutError:
                        continue
                    if event["type"] != "computer.commands":
                        continue
                    for c in event["data"]["cmds"]:
                        obs = observed if c["line"].startswith("open") else {"via": "noop"}
                        result = dict(cmd_id=c["cmd_id"], at=float(seq) + 0.5, ok=True, observed=obs)
                        await send(ws, "computer.command.results", results=[result])
                        await frame(ws)
                await s.job
    return planner.told


@pytest.mark.parametrize("capabilities", [["open.recent_browser"], []])
def test_the_session_passes_the_capability_to_the_prompt(monkeypatch, capabilities):
    told = asyncio.run(task(monkeypatch, mode="background", capabilities=capabilities, observed={"open": "url"}))
    assert (OPEN_WEB_LINE.strip() in told[0]) == bool(capabilities)


def test_a_page_is_never_the_app_expected_in_front(monkeypatch):
    """Drive: after open "gmail.com" Chrome is in front, as asked. The
    client said it opened a url, so no app called gmail.com is missing."""
    told = asyncio.run(
        task(monkeypatch, mode="drive", capabilities=["open.recent_browser"], observed={"open": "url"})
    )
    assert len(told) == 2  # done was accepted: no turn about a missing app
    assert not any('"gmail.com" is not in front' in t for t in told)
