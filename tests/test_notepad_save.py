"""A verified Notepad save uses the newly observed control at each step."""

import asyncio

import pytest

from freefall.brain.file_save import FileSaveCheck
from freefall.brain.notepad_save import NotepadSave
from freefall.commands import parse_line
from freefall.elements import ElementTable
from freefall.providers.fake import FakeProvider

from brain_host import as_brain_host
from test_server import client, send, until


def control(role, title, x, y=5, **other):
    return dict(role=role, title=title, x=x, y=y, w=40, h=20, **other)


def table(seq, *controls):
    return ElementTable(f"t{seq}", seq, 320, 240, dict(enumerate(controls, 1)))


def press(n, t):
    return parse_line(f"press #{n}", elements=t)


@pytest.mark.parametrize("conflict_step", ["fill", "save"])
@pytest.mark.parametrize("requested_first", [True, False], ids=["requested-first", "old-first"])
def test_use_the_actual_filename_editor_and_confirm_value_before_clicking(tmp_path, conflict_step, requested_first):
    check = FileSaveCheck(tmp_path / "test note.txt", "Olá mundo")
    save = NotepadSave(check)
    file_menu = control("menuitem", "Arquivo", 52)
    blank = table(
        1,
        control("tab", "Sem título. Não modificado.", 10),
        file_menu,
        control("document", "Editor de texto", 35, y=80),
    )
    assert "press #3" in save.prompt(blank)
    assert save.bind(press(2, blank), blank) is None
    write = save.bind(press(3, blank), blank)
    assert write.args["replace"] and write.args["text"] == check.text
    assert save.bind(press(2, blank), blank) is None  # a planned write is not an acknowledgement
    save.acknowledge(write)
    assert "press #2" in save.prompt(blank)
    save.acknowledge(save.bind(press(2, blank), blank))
    open_menu = table(2, file_menu, control("menuitem", "Salvar como", 22, y=75))
    assert "press #2" in save.prompt(open_menu)
    save.acknowledge(save.bind(press(2, open_menu), open_menu))

    dialog = "Salvar como Nome: Tipo: Codificação:"
    row = control("field", "Nome", 10, value="other file", id="System.ItemNameDisplay", dialog=dialog)
    name = control("field", "Nome:", 30, y=70, value="nome sugerido", id="1001", dialog=dialog)
    button = control("button", "Salvar", 65, y=110, id="1", dialog=dialog)
    updated = dict(name, value=str(check.path))
    left, right = (updated, name) if requested_first else (name, updated)
    if conflict_step == "fill":
        conflict = table(3, row, left, right, button, dict(button))
        hint = save.prompt(conflict)
        assert save.bind(press(2, conflict), conflict) is None
        assert "wait 200" in hint

    picker = table(4, row, name, dict(name), button, dict(button))
    assert "press #2" in save.prompt(picker)
    assert save.bind(press(1, picker), picker) is None
    fill = save.bind(press(2, picker), picker)
    assert fill.args["replace"] and fill.args["text"] == str(check.path)
    save.acknowledge(fill)

    picker = table(5, row, name, dict(name), button, dict(button))
    assert "not confirmed" in save.prompt(picker)
    assert save.bind(press(4, picker), picker) is None
    if conflict_step == "save":
        conflict = table(6, row, left, right, button, dict(button))
        hint = save.prompt(conflict)
        assert save.bind(press(4, conflict), conflict) is None
        assert "not confirmed" in hint

    picker = table(7, row, updated, dict(updated), button, dict(button))
    assert "press #4" in save.prompt(picker)
    click = save.bind(press(4, picker), picker)
    assert click.verb == "click"
    save.acknowledge(click)
    assert save.finished


def test_does_not_replace_an_existing_document(tmp_path):
    save = NotepadSave(FileSaveCheck(tmp_path / "test.txt", "new text"))
    existing = table(1, control("tab", "Existing notes.txt", 5), control("document", "Text editor", 15, y=52))
    assert "blank" in save.prompt(existing)
    assert save.bind(press(2, existing), existing) is None


@pytest.mark.parametrize("partial_dialog", [False, True], ids=["open-dialog", "only-disabled-save-visible"])
def test_initial_save_as_dialog_stops_before_any_command(monkeypatch, tmp_path, partial_dialog):
    as_brain_host(monkeypatch, "windows")
    planner = FakeProvider(script=["press #1\npress #2\n"])
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    destination = tmp_path / "note.txt"
    request = "Save the exact requested text in a new note."
    check = FileSaveCheck(destination, "new text")

    async def run():
        async with client(
            "background", platform="windows", target_app="Notepad", capabilities=["ax.elements", "ax.replace"]
        ) as (ws, session):
            session.cfg.provider = "openrouter:test/planner"
            session.file_save = (request, check)
            if partial_dialog:
                controls = [control("button", "Save", 20, id="1", enabled=False, dialog="Save As File name:")]
            else:
                dialog = "Salvar como Nome: Tipo: Codificação:"
                controls = [
                    control("field", "Nome:", 20, value=str(destination), id="1001", dialog=dialog),
                    control("button", "Salvar", 20, y=50, id="1", dialog=dialog),
                ]
            await send(
                ws,
                "ax.elements",
                table="initial",
                frame_seq=17,
                frame=[128, 96],
                elements=[dict(el, n=n) for n, el in enumerate(controls, 1)],
            )
            await send(ws, "input.text.append", text=request)
            # until() fails if a computer.commands event arrives first.
            error = await until(ws, "error", code="unverified")
            stopped = await until(ws, "task.updated", state="stopped")
            assert "Close the open Save As dialog" in error["message"]
            assert stopped["notes"] == [error["message"]]
            assert not planner.calls
            assert session.serial == 0
            assert not destination.exists()

    asyncio.run(run())
