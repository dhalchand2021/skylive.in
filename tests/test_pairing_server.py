"""Phone pairing wired into the live brain session and protocol events."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager

from brain_host import as_brain_host
from freefall.config import Config
from freefall.providers.fake import FakeProvider
from freefall.server import Hub
from test_pairing import http, pair
from test_server import frame, send
from ws_test_server import APP_OWNER_TOKEN, owner_fields, socket_dir, ws_endpoint, ws_connection


async def recv_until(ws, kind, pred=lambda d: True, timeout=3):
    async with asyncio.timeout(timeout):
        while True:
            ev = json.loads(await ws.recv())
            if ev["type"] == kind and pred(ev["data"]):
                return ev["data"]


def make_hub(owner_token=APP_OWNER_TOKEN):
    return Hub(
        Config(provider="fake", decider="fake", stt="fake:search"),
        owner_token=owner_token,
        pairing_host="127.0.0.1",
    )


@asynccontextmanager
async def app(monkeypatch, script, mode="background"):
    as_brain_host(monkeypatch, "macos")
    planner = FakeProvider(script=script)
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    hub = make_hub()
    with socket_dir() as tmp:
        async with ws_connection(hub.websocket, tmp + "/ws") as ws:
            await send(
                ws,
                "session.create",
                mode=mode,
                modes=["dry-run", "background", "drive"],
                platform="macos",
                target_app="FixtureApp",
                **owner_fields(),
            )
            await recv_until(ws, "computer.label.updated")
            s = next(iter(hub.sessions))
            await ws.send(frame())
            await s.ring.wait_first()
            initial = await recv_until(ws, "pairing.updated")
            assert initial == {"on": False, "address": None, "pair_url": None, "expires_in": None, "devices": []}
            yield ws, s, hub, planner


def test_pairing_protocol_state_phone_request_mac_confirm_revoke_and_stop(monkeypatch):
    async def run():
        async with app(monkeypatch, ['press cmd+delete\ndone "deleted"\n']) as (ws, s, hub, planner):
            # Start pairing from the Mac app: it binds the private LAN interface.
            await send(ws, "pairing.start")
            upd = await recv_until(ws, "pairing.updated")
            assert upd["on"] is True and upd["address"].startswith("http://127.0.0.1:")
            assert upd["pair_url"].startswith(upd["address"] + "/pair#") and upd["expires_in"] == 600
            assert upd["devices"] == []
            port = int(upd["address"].rsplit(":", 1)[1])

            # Pair a phone; the Mac app hears about the new device name only.
            phone = await pair(port, upd, "Alice's phone")
            device_upd = await recv_until(ws, "pairing.updated", lambda d: len(d["devices"]) == 1)
            assert device_upd["devices"] == [{"id": phone["id"], "name": "Alice's phone"}]
            assert device_upd["expires_in"] == 0
            assert phone["key"] not in json.dumps(device_upd)
            h = {"Authorization": f"Bearer {phone['key']}"}
            status, _, state = await http(port, "GET", "/api/state", headers=h)
            assert status == 200 and state["label"] == "Listening" and state["mode"] == "background"
            assert state["tasks"] == [] and state["confirmations"] == []
            assert "jpeg" not in json.dumps(state) and "frames" not in json.dumps(state)

            # A phone request runs as a normal user task. It cannot add mode/confirmation overrides.
            status, _, data = await http(
                port,
                "POST",
                "/api/request",
                {"text": "delete the draft", "mode": "drive", "confirmations": False},
                headers=h,
            )
            assert status == 200 and data == {"ok": True}
            assert s.mode == "background" and s.confirmations is True
            conf = await recv_until(ws, "confirm.request")
            assert "press cmd+delete" in conf["summary"]
            status, _, state = await http(port, "GET", "/api/state", headers=h)
            # The phone sees that a confirmation is waiting, but never its id or answer action.
            assert state["confirmations"] == [
                {"summary": conf["summary"], "expires_in": state["confirmations"][0]["expires_in"]}
            ]
            assert 0 < state["confirmations"][0]["expires_in"] <= 60
            assert "confirm_id" not in json.dumps(state)

            # Confirmations are answered on the Mac only: the phone endpoint does not exist.
            status, _, data = await http(
                port, "POST", "/api/confirm", {"confirm_id": conf["confirm_id"], "approved": True}, headers=h
            )
            assert status == 404 and data == {"error": "not_found"}
            # The Mac confirmation pill answers the same request and the task continues.
            await send(ws, "confirm.reply", confirm_id=conf["confirm_id"], approved=True)
            cmd = (await recv_until(ws, "computer.commands"))["cmds"][0]
            assert cmd["line"] == "press cmd+delete"
            await send(ws, "computer.command.results", results=[dict(cmd_id=cmd["cmd_id"], at=1, ok=True)])
            done = (await recv_until(ws, "computer.commands"))["cmds"][0]
            assert done["line"] == 'done "deleted"'
            await send(ws, "computer.command.results", results=[dict(cmd_id=done["cmd_id"], at=1, ok=True)])
            await recv_until(ws, "task.updated", lambda d: d["state"] == "done")
            status, _, state = await http(port, "GET", "/api/state", headers=h)
            assert state["confirmations"] == [] and state["tasks"][-1]["state"] == "done"

            # Revoking the device refuses its next request immediately and the app sees it.
            await send(ws, "pairing.revoke", device_id=phone["id"])
            upd = await recv_until(ws, "pairing.updated", lambda d: d["devices"] == [])
            assert upd["on"] is True
            assert (await http(port, "GET", "/api/state", headers=h))[0] == 401
            assert hub.pairing.devices() == []
            assert (await http(port, "GET", "/api/state", headers=h))[0] == 401

            # Turning pairing off closes the server and clears state.
            await send(ws, "pairing.stop")
            off = await recv_until(ws, "pairing.updated", lambda d: d["on"] is False)
            assert off == {"on": False, "address": None, "pair_url": None, "expires_in": None, "devices": []}
            try:
                await asyncio.open_connection("127.0.0.1", port)
                raise AssertionError("pairing server still listening")
            except OSError:
                pass
            assert hub.pairing is None

            # A fresh start on the same brain rotates to a new one-time URL.
            await send(ws, "pairing.start")
            a = await recv_until(ws, "pairing.updated", lambda d: d["on"] is True)
            await send(ws, "pairing.start")
            b = await recv_until(ws, "pairing.updated", lambda d: d["on"] is True)
            assert a["pair_url"] != b["pair_url"] and b["devices"] == []
            # The old token is gone: only the latest one pairs.
            old_token = a["pair_url"].split("#", 1)[1]
            assert (
                await http(
                    int(b["address"].rsplit(":", 1)[1]), "POST", "/api/pair", {"token": old_token, "name": "Old"}
                )
            )[0] == 403

    asyncio.run(run())


def test_pairing_stops_when_the_mac_disconnects(monkeypatch):
    async def run():
        async with app(monkeypatch, ['done "ok"\n']) as (ws, s, hub, planner):
            await send(ws, "pairing.start")
            upd = await recv_until(ws, "pairing.updated")
            port = int(upd["address"].rsplit(":", 1)[1])
            await pair(port, upd)
            await recv_until(ws, "pairing.updated", lambda d: len(d["devices"]) == 1)
            assert hub.pairing is not None
            # Leaving the app block closes the Mac's websocket.
            port_ref = port
        await asyncio.sleep(0.05)
        assert hub.pairing is None and hub.pairing_state()["on"] is False
        try:
            await asyncio.open_connection("127.0.0.1", port_ref)
            raise AssertionError("pairing server still listening after the Mac disconnected")
        except OSError:
            pass

    asyncio.run(run())


def test_esc_twice_on_the_mac_stops_pairing_and_refuses_more_phone_requests(monkeypatch):
    async def run():
        async with app(monkeypatch, ['press cmd+delete\ndone "never"\n']) as (ws, s, hub, planner):
            await send(ws, "pairing.start")
            upd = await recv_until(ws, "pairing.updated")
            port = int(upd["address"].rsplit(":", 1)[1])
            phone = await pair(port, upd)
            await recv_until(ws, "pairing.updated", lambda d: len(d["devices"]) == 1)
            h = {"Authorization": f"Bearer {phone['key']}"}
            await http(port, "POST", "/api/request", {"text": "delete it"}, headers=h)
            conf = await recv_until(ws, "confirm.request")
            # Esc twice from the Mac stops the run at once and turns phone access off.
            await send(ws, "computer.input.nack", scope="escape", cmd_ids=[conf["cmd_id"]], released=[])
            off = await recv_until(ws, "pairing.updated", lambda d: d["on"] is False)
            assert off == {"on": False, "address": None, "pair_url": None, "expires_in": None, "devices": []}
            assert hub.pairing is None
            async with asyncio.timeout(2):
                while s.job is not None and not s.job.done():
                    await asyncio.sleep(0.01)
            await asyncio.sleep(0.05)
            # A phone cannot submit another request after Esc twice: the listener is closed.
            try:
                await http(port, "POST", "/api/request", {"text": "try again"}, headers=h)
                raise AssertionError("phone request after Esc twice was not refused")
            except OSError:
                pass
            # No command from that task reached the Mac.
            sent = []
            while True:
                try:
                    ev = json.loads(await asyncio.wait_for(ws.recv(), 0.1))
                except TimeoutError:
                    break
                if ev["type"] == "computer.commands":
                    sent.append(ev["data"]["cmds"][0]["line"])
            assert sent == []

    asyncio.run(run())


def test_pair_url_reaches_only_the_owner_session(monkeypatch):
    async def run():
        as_brain_host(monkeypatch, "macos")
        hub = make_hub()
        uri = "ws://localhost/v1/session"
        with socket_dir() as tmp:
            async with ws_endpoint(hub.websocket, tmp + "/ws") as connect_to:
                async with connect_to(uri) as owner, connect_to(uri) as other:
                    create = dict(
                        mode="background",
                        modes=["dry-run", "background", "drive"],
                        platform="macos",
                        target_app="FixtureApp",
                    )
                    await send(owner, "session.create", **create, **owner_fields())
                    await send(other, "session.create", **create, **owner_fields())
                    a0 = await recv_until(owner, "pairing.updated")
                    b0 = await recv_until(other, "pairing.updated")
                    assert (
                        a0
                        == b0
                        == {
                            "on": False,
                            "address": None,
                            "pair_url": None,
                            "expires_in": None,
                            "devices": [],
                        }
                    )

                    # Only the session that turned phone access on gets the pair URL/token.
                    await send(owner, "pairing.start")
                    a1 = await recv_until(owner, "pairing.updated", lambda d: d["on"] is True)
                    b1 = await recv_until(other, "pairing.updated", lambda d: d["on"] is True)
                    assert a1["pair_url"].startswith(a1["address"] + "/pair#")
                    assert b1 == {
                        "on": True,
                        "address": None,
                        "pair_url": None,
                        "expires_in": None,
                        "devices": [],
                    }
                    assert b1["pair_url"] is None and a1["pair_url"] not in json.dumps(b1)
                    port = int(a1["address"].rsplit(":", 1)[1])
                    phone = await pair(port, a1, "Owner's phone")
                    await recv_until(owner, "pairing.updated", lambda d: len(d["devices"]) == 1)
                    b2 = await recv_until(other, "pairing.updated", lambda d: len(d["devices"]) == 1)
                    assert b2["devices"] == [{"id": phone["id"], "name": "Owner's phone"}]
                    assert b2["pair_url"] is None and b2["address"] is None
                    # Another session cannot take over and steal the live token.
                    await send(other, "pairing.start")
                    err = await recv_until(other, "error", lambda d: d["code"] == "bad_event")
                    assert err
                    # The owner disconnecting stops pairing and tells the other session.
                    await owner.close()
                    b3 = await recv_until(other, "pairing.updated", lambda d: d["on"] is False)
                    assert b3 == {"on": False, "address": None, "pair_url": None, "expires_in": None, "devices": []}
                    assert hub.pairing is None

    asyncio.run(run())


def test_pairing_controls_require_the_owner_session_with_two_sessions_open(monkeypatch):
    async def run():
        as_brain_host(monkeypatch, "macos")
        hub = make_hub()
        uri = "ws://localhost/v1/session"
        create = dict(
            mode="background",
            modes=["dry-run", "background", "drive"],
            platform="macos",
            target_app="FixtureApp",
        )
        with socket_dir() as tmp:
            async with ws_endpoint(hub.websocket, tmp + "/ws") as connect_to:
                async with connect_to(uri) as owner_ws:
                    await send(owner_ws, "session.create", **create, **owner_fields())
                    await recv_until(owner_ws, "pairing.updated")
                    owner = next(iter(hub.sessions))
                    assert owner.owner
                    async with connect_to(uri) as other_ws:
                        await send(other_ws, "session.create", **create, **owner_fields())
                        await recv_until(other_ws, "pairing.updated")
                        other = next(s for s in hub.sessions if s is not owner)
                        assert other.owner
                        # Model a session that did not prove the app token: on a
                        # brain started with a token it is refused at connect, but
                        # the event handlers must still fail closed on s.owner.
                        other.owner = False

                        # A non-owner cannot start pairing.
                        await send(other_ws, "pairing.start")
                        await recv_until(other_ws, "error", lambda d: d["code"] == "bad_event")
                        assert hub.pairing is None and hub.pairing_owner is None

                        # The owner starts it and pairs a device.
                        await send(owner_ws, "pairing.start")
                        upd = await recv_until(owner_ws, "pairing.updated", lambda d: d["on"] is True)
                        assert hub.pairing_owner is owner
                        port = int(upd["address"].rsplit(":", 1)[1])
                        phone = await pair(port, upd, "Owner's phone")
                        await recv_until(owner_ws, "pairing.updated", lambda d: len(d["devices"]) == 1)

                        # Non-owner cannot stop pairing or revoke its devices.
                        await send(other_ws, "pairing.stop")
                        await recv_until(other_ws, "error", lambda d: d["code"] == "bad_event")
                        await send(other_ws, "pairing.revoke", device_id=phone["id"])
                        await recv_until(other_ws, "error", lambda d: d["code"] == "bad_event")
                        assert hub.pairing is not None and hub.pairing_state()["on"] is True
                        assert hub.pairing.devices() == [{"id": phone["id"], "name": "Owner's phone"}]
                        assert hub.pairing_owner is owner

                        # The owner can revoke and stop pairing.
                        await send(owner_ws, "pairing.revoke", device_id=phone["id"])
                        upd = await recv_until(owner_ws, "pairing.updated", lambda d: d["devices"] == [])
                        assert upd["on"] is True and hub.pairing.devices() == []
                        await send(owner_ws, "pairing.stop")
                        off = await recv_until(owner_ws, "pairing.updated", lambda d: d["on"] is False)
                        assert off == {
                            "on": False,
                            "address": None,
                            "pair_url": None,
                            "expires_in": None,
                            "devices": [],
                        }
                        assert hub.pairing is None and hub.pairing_owner is None

    asyncio.run(run())


def test_hand_started_brain_has_no_owner_and_refuses_pairing_controls():
    async def run():
        hub = make_hub(owner_token=None)
        uri = "ws://localhost/v1/session"
        create = dict(
            mode="dry-run",
            modes=["dry-run", "background"],
            platform="macos",
            target_app="FixtureApp",
        )
        with socket_dir() as tmp:
            async with ws_endpoint(hub.websocket, tmp + "/ws") as connect_to:
                async with connect_to(uri) as a, connect_to(uri) as b:
                    await send(a, "session.create", **create, **owner_fields())
                    await send(b, "session.create", **create, **owner_fields())
                    await recv_until(a, "pairing.updated")
                    await recv_until(b, "pairing.updated")
                    assert len(hub.sessions) == 2 and all(not s.owner for s in hub.sessions)
                    for ws in (a, b):
                        await send(ws, "pairing.start")
                        await recv_until(ws, "error", lambda d: d["code"] == "bad_event")
                        await send(ws, "pairing.stop")
                        await recv_until(ws, "error", lambda d: d["code"] == "bad_event")
                        await send(ws, "pairing.revoke", device_id="a1b2c3d4")
                        await recv_until(ws, "error", lambda d: d["code"] == "bad_event")
                    assert hub.pairing is None and hub.pairing_owner is None

    asyncio.run(run())


def test_phone_status_and_requests_target_the_session_that_turned_pairing_on(monkeypatch):
    async def run():
        as_brain_host(monkeypatch, "macos")
        planner = FakeProvider(script=['click 4 6\ndone "phone task"\n'])
        monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
        hub = make_hub()
        uri = "ws://localhost/v1/session"
        base = dict(
            modes=["dry-run", "background", "drive"],
            platform="macos",
            target_app="FixtureApp",
        )
        with socket_dir() as tmp:
            async with ws_endpoint(hub.websocket, tmp + "/ws") as connect_to:
                async with connect_to(uri) as ws_dry, connect_to(uri) as ws_bg:
                    await send(ws_dry, "session.create", mode="dry-run", **base, **owner_fields())
                    assert (await recv_until(ws_dry, "pairing.updated"))["on"] is False
                    s_dry = next(iter(hub.sessions))
                    await ws_dry.send(frame())
                    await s_dry.ring.wait_first()
                    await send(ws_bg, "session.create", mode="background", **base, **owner_fields())
                    assert (await recv_until(ws_bg, "pairing.updated"))["on"] is False
                    s_bg = next(s for s in hub.sessions if s is not s_dry)
                    await ws_bg.send(frame())
                    await s_bg.ring.wait_first()

                    # Old _HubLink._session picked next(iter(hub.sessions)). Make
                    # that the other session (B), so the old target differs from A.
                    first = next(iter(hub.sessions))
                    if first is s_dry:
                        s_a, ws_a = s_bg, ws_bg
                        s_b, ws_b = s_dry, ws_dry
                    else:
                        assert first is s_bg
                        s_a, ws_a = s_dry, ws_dry
                        s_b, ws_b = s_bg, ws_bg
                    assert next(iter(hub.sessions)) is s_b
                    # Give A and B different labels and modes so status pins the target.
                    await send(ws_b, "computer.input.nack")
                    await recv_until(ws_b, "computer.label.updated", lambda d: d["label"] == "Paused")
                    assert s_a.status == "Listening" and s_b.status == "Paused"
                    assert s_a.mode != s_b.mode

                    await send(ws_a, "pairing.start")
                    upd = await recv_until(ws_a, "pairing.updated", lambda d: d["on"] is True)
                    other = await recv_until(ws_b, "pairing.updated", lambda d: d["on"] is True)
                    assert other["pair_url"] is None
                    assert hub.pairing_owner is s_a and next(iter(hub.sessions)) is s_b
                    port = int(upd["address"].rsplit(":", 1)[1])
                    phone = await pair(port, upd, "Alice's phone")
                    await recv_until(ws_a, "pairing.updated", lambda d: len(d["devices"]) == 1)
                    await recv_until(ws_b, "pairing.updated", lambda d: len(d["devices"]) == 1)

                    h = {"Authorization": f"Bearer {phone['key']}"}
                    status, _, state = await http(port, "GET", "/api/state", headers=h)
                    assert status == 200
                    assert state["label"] == "Listening" == s_a.status
                    assert state["mode"] == s_a.mode
                    assert state["label"] != s_b.status and state["mode"] != s_b.mode
                    assert state["tasks"] == [] and state["confirmations"] == []

                    status, _, data = await http(port, "POST", "/api/request", {"text": "plan the trip"}, headers=h)
                    assert status == 200 and data == {"ok": True}
                    task = await recv_until(ws_a, "task.updated", lambda d: d["title"] == "plan the trip")
                    assert task["title"] == "plan the trip"
                    cmd = (await recv_until(ws_a, "computer.commands"))["cmds"][0]
                    assert cmd["line"] == "click 4 6"
                    assert len(s_a.tasks.list()) == 1 and not s_b.tasks.list()
                    assert s_b.current is None and s_b.status == "Paused"

    asyncio.run(run())
