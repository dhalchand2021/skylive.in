"""The README's list of what Freefall keeps on your Mac is the whole list.

Every store is exercised here and the names it leaves in the data folder are
compared with the README table, so a new file cannot appear in `~/.freefall`
without someone saying what it holds, whether it grows and whether it is safe
to delete.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from freefall import catalog, server
from freefall.app_notes import AppNotes
from freefall.clock import SessionClock
from freefall.config import Config
from freefall.tasks import TaskStore
from freefall.telemetry import Telemetry

README = Path(__file__).resolve().parents[1] / "README.md"
HEADING = "### What Freefall keeps on your Mac"
END = "Speech models are not in this folder"


def table_rows() -> list[str]:
    text = README.read_text(encoding="utf-8")
    return [line for line in text[text.index(HEADING) : text.index(END)].splitlines() if line.startswith("| `")]


def documented() -> list[str]:
    """Every backticked path in the table's first column, as written."""
    return [name for row in table_rows() for name in re.findall(r"`([^`]+)`", row.split("|")[1])]


def is_documented(name: str) -> bool:
    """Whether the table covers `name`: an exact path, a pattern with <x> or *,
    or the folder a listed file lives in."""
    for entry in documented():
        wild = re.sub(r"<[^>]+>", "[^/]+", re.escape(entry)).replace(r"\*", "[^/]+")
        if re.fullmatch(wild, name):
            return True
        if "/" in entry:
            folder = re.sub(r"<[^>]+>", "[^/]+", re.escape(entry.split("/")[0]))
            if re.fullmatch(folder, name):
                return True
    return False


def everything_freefall_writes(tmp_path) -> set[str]:
    cfg = Config(data_dir=str(tmp_path))
    AppNotes.in_data_dir(cfg.data_dir).add("Mail", "sign with Best, Sam")
    store = TaskStore(Path(cfg.data_dir) / "tasks.sqlite")
    store.add("a task")
    store.close()
    Telemetry(str(tmp_path / "runs"), SessionClock())
    catalog.load(
        "openrouter",
        cfg,
        refresh=True,
        transport=__import__("httpx").MockTransport(
            lambda _: __import__("httpx").Response(200, json={"data": [{"id": "m1"}]})
        ),
    )
    return {p.name for p in tmp_path.iterdir()}


def test_every_file_in_the_data_folder_is_in_the_readme_table(tmp_path):
    written = everything_freefall_writes(tmp_path)
    assert written, "the stores should have written something"
    missing = sorted(name for name in written if not is_documented(name))
    assert not missing, f"in the data folder but not in the README table: {missing}"


def test_the_control_endpoint_is_listed_and_cleans_up_after_itself(tmp_path):
    async def run():
        path = tmp_path / "control-1.json"
        control = await server._start_windows_control(server.Hub(Config(data_dir=str(tmp_path))), path)
        async with control:
            assert is_documented("control-1.json")
            assert path.is_file()
        assert not path.exists(), "the endpoint file must not outlive the brain"

    asyncio.run(run())


def test_the_table_states_whether_each_entry_grows(tmp_path):
    rows = table_rows()
    assert rows, "the table should have rows"
    for row in rows:
        cells = [cell.strip() for cell in row.strip("|").split("|")]
        assert len(cells) == 4, f"a row needs path, holds, grows and safe to delete: {row}"
        assert cells[2], f"a row must say whether it grows: {row}"
        assert cells[3], f"a row must say whether it is safe to delete: {row}"
