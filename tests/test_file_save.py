"""The model's done line never substitutes for the requested file and text."""

import asyncio
import codecs
import re

import pytest

from freefall.brain.file_save import FileSaveCheck
from freefall.providers.fake import FakeProvider
from freefall.server import Hub

from brain_host import as_brain_host
from test_server import ack, client, frame, send, until

REQUEST = "Save the test note."


def test_a_brain_open_to_other_clients_cannot_check_files(tmp_path):
    with pytest.raises(ValueError, match="requires an owner"):
        Hub(None, file_save=(REQUEST, FileSaveCheck(tmp_path / "note.txt", "test")))


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16-le", "utf-16-be"])
def test_exact_text_in_supported_encodings(tmp_path, encoding):
    path = tmp_path / "note.txt"
    text = "Olá\r\nFreefall"
    bom = {"utf-16-le": codecs.BOM_UTF16_LE, "utf-16-be": codecs.BOM_UTF16_BE}
    raw = bom.get(encoding, b"") + text.encode(encoding)
    path.write_bytes(raw)
    check = FileSaveCheck(path, text)
    assert check.failure() is None
    path.write_bytes(raw + "\n".encode(encoding.removesuffix("-sig")))
    assert "exact requested text" in check.failure()


@pytest.mark.parametrize(
    "contents, expected_state, reason",
    [
        (None, "stopped", "not found"),
        ("wrong", "stopped", "exact requested text"),
        ("match", "done", ""),
    ],
)
def test_saved_task_uses_the_disk_instead_of_model_done(monkeypatch, tmp_path, contents, expected_state, reason):
    as_brain_host(monkeypatch, "windows")

    class Planner(FakeProvider):
        async def stream(self, messages, **kwargs):
            # Neither the task-list command nor a done line is disk evidence.
            task_id = re.search(r"#(\d+) \[active\]", messages[-1].content)[1]
            yield f'click 10 10\ntask done {task_id}\ndone "Saved successfully"\n'

    planner = Planner()
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    check = FileSaveCheck(tmp_path / "note.txt", "match")

    async def run():
        async with client("background", platform="windows", target_app="Notepad") as (ws, session):
            session.cfg.provider = "openrouter:test/planner"
            session.cfg.decider = "local"
            session.file_save = (REQUEST, check)
            await send(ws, "input.text.append", text=REQUEST)
            click = (await until(ws, "computer.commands"))["cmds"][0]
            assert click["line"].startswith("click ")
            if contents is not None:
                check.path.write_text(contents, encoding="utf-8")
            await ack(ws, click)
            await ws.send(frame(18, "red"))
            # An acknowledgement of the model's claim must not alter the disk.
            command = (await until(ws, "computer.commands"))["cmds"][0]
            assert command["line"].startswith("done ")
            await ack(ws, command)
            if reason:
                error = await until(ws, "error", code="unverified")
                assert reason in error["message"]
            event = await until(ws, "task.updated", state=expected_state)
            assert any(("verified on disk" if not reason else reason) in note for note in event["notes"])

    asyncio.run(run())


@pytest.mark.parametrize("contents, state", [("match", "done"), ("wrong", "stopped")])
def test_a_written_file_prevents_another_queued_click(monkeypatch, tmp_path, contents, state):
    as_brain_host(monkeypatch, "windows")
    planner = FakeProvider(script=["click 10 10\nclick 20 20\n"])
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    check = FileSaveCheck(tmp_path / "note.txt", "match")

    async def run():
        async with client("background", platform="windows", target_app="Notepad") as (ws, session):
            session.cfg.provider = "openrouter:test/planner"
            session.file_save = (REQUEST, check)
            await send(ws, "input.text.append", text=REQUEST)
            first = (await until(ws, "computer.commands"))["cmds"][0]
            check.path.write_text(contents, encoding="utf-8")
            await ack(ws, first)
            await until(ws, "task.updated", state=state)
            assert session.serial == 1

    asyncio.run(run())
