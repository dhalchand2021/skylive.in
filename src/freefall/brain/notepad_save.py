"""Guide the planner through a verified save in Windows Notepad."""

from dataclasses import dataclass

from ..commands import Command, parse_line, quote
from ..elements import ElementTable
from .file_save import FileSaveCheck


@dataclass(frozen=True)
class _Step:
    role: str
    names: tuple[str, ...]
    label: str
    dialog_id: str | None = None


_SAVE_AS_NAMES = ("salvar como", "save as")

_STEPS = (
    _Step("document", ("editor de texto", "text editor"), "text editor"),
    _Step("menuitem", ("arquivo", "file"), "File menu"),
    _Step("menuitem", _SAVE_AS_NAMES, "Save As menu item"),
    _Step("field", ("nome", "file name"), "file name field", "1001"),
    _Step("button", ("salvar", "save"), "Save button", "1"),
)


def _name(element: dict) -> str:
    return element.get("title", "").replace("&", "").strip().rstrip(":… .").casefold()


def _in_save_as(element: dict) -> bool:
    return element.get("dialog", "").strip().casefold().startswith(_SAVE_AS_NAMES)


def _number(table: ElementTable, step: _Step) -> int | None:
    # The same native dialog is sometimes reachable from both UIA roots.
    # Duplicated entries at the same position describe the same control.
    hits = {}
    for number, element in table.elements.items():
        if step.dialog_id is not None and (element.get("id") != step.dialog_id or not _in_save_as(element)):
            continue
        if element["role"] == step.role and _name(element) in step.names and element.get("enabled") is not False:
            rect = tuple(element[k] for k in ("x", "y", "w", "h"))
            first = hits.setdefault(rect, number)
            if step == _STEPS[3] and table.elements[first].get("value") != element.get("value"):
                return None
    return next(iter(hits.values())) if len(hits) == 1 else None


def _blank_tab(table: ElementTable) -> bool:
    tabs = {(el["x"], el["y"], _name(el)) for el in table.elements.values() if el["role"] == "tab"}
    if len(tabs) != 1:
        return False
    _, _, name = next(iter(tabs))
    return name in ("sem título", "sem título. não modificado", "untitled", "untitled. not modified")


class NotepadSave:
    def __init__(self, check: FileSaveCheck):
        self.check = check
        self.step = 0
        self.number: int | None = None
        self.start_error: str | None = None

    @property
    def finished(self) -> bool:
        return self.step == len(_STEPS)

    def prompt(self, table: ElementTable | None) -> str:
        self.number = None
        if self.start_error is not None:
            return self.start_error
        if table and not self.finished:
            if self.step == 0:
                if any(_in_save_as(el) for el in table.elements.values()):
                    # The run has not established what is in the editor yet.
                    self.start_error = "Close the open Save As dialog and start again with a blank Notepad tab."
                    return self.start_error
                if not _blank_tab(table):
                    return "Open a blank Notepad tab first. No app command is allowed on this screen."
                if not self.check.text:
                    self.step = 1
            self.number = _number(table, _STEPS[self.step])
            if self.step == 4:
                name = _number(table, _STEPS[3])
                field = table.get(name) if name is not None else None
                if not field or field.get("value") != str(self.check.path):
                    self.number = None
                    return "The file name field has not confirmed the requested path. Reply with wait 200."
        if self.number is None:
            return "The next control is not visible yet. Reply with wait 200, with no other commands."
        label = _STEPS[self.step].label
        return (
            f"For this turn select the visible {label} with exactly one command: press #{self.number}\n"
            "Reply with that line by itself. Freefall will fill the requested text or path if it is a text control."
        )

    def bind(self, cmd: Command, table: ElementTable | None) -> Command | None:
        n = self.number
        if n is None or table is None:
            return None
        target = table.get(n)
        is_selection = cmd.verb in ("el_press", "el_focus") and cmd.args["el"] == n
        if self.step in (0, 3) and cmd.verb in ("type", "el_type"):
            value = self.check.text if self.step == 0 else str(self.check.path)
            is_selection = cmd.args.get("el", n) == n and cmd.args["text"] == value
        if cmd.verb == "click" and cmd.args["button"] == "left" and cmd.args["count"] == 1:
            x, y = cmd.args["x"], cmd.args["y"]
            is_selection = target["x"] <= x < target["x"] + target["w"] and target["y"] <= y < target["y"] + target["h"]
        if not is_selection:
            return None
        if self.step in (0, 3):
            value = self.check.text if self.step == 0 else str(self.check.path)
            line = f"type #{n} {quote(value)}"
        elif self.step == 4:
            # The Win32 save button can appear under two UIA roots with
            # different providers. Click its current rectangle once.
            line = f"click {target['x'] + target['w'] // 2} {target['y'] + target['h'] // 2} left"
        else:
            line = f"press #{n}"
        result = parse_line(line, index=cmd.index, width=table.width, height=table.height, elements=table)
        if not isinstance(result, Command):
            return None
        result.source = cmd.as_written
        result.args["notepad_save_step"] = self.step
        if self.step in (0, 3):
            result.args["replace"] = True
        return result

    def acknowledge(self, cmd: Command) -> None:
        if cmd.args.get("notepad_save_step") == self.step:
            self.step += 1
