"""Exercise the doctor CLI against a configured, nonempty SQLite task store."""

import json
import os
from contextlib import closing
from unittest.mock import AsyncMock

import pytest

from freefall import cli
from freefall.capture import displays
from freefall.config import Config
from freefall.tasks import TaskStore


def _isolate_doctor(monkeypatch):
    """Keep the real CLI, config loader and SQLite check without probing this machine."""
    for name in list(os.environ):
        if name.startswith("FREEFALL_") and name != "FREEFALL_MODELS_DIR":
            monkeypatch.delenv(name)
    monkeypatch.setattr(cli, "_perm_checks", lambda: [])
    monkeypatch.setattr(displays, "list_displays", lambda: [])
    monkeypatch.setattr(displays, "cursor_position", lambda: (0, 0))
    monkeypatch.setattr(cli, "_local_servers", AsyncMock(return_value=[]))
    monkeypatch.setattr(cli, "_port_open", lambda *_: False)
    monkeypatch.setattr(cli, "app_selection", lambda: (None, None))
    monkeypatch.setattr(cli, "agent_accounts_check", lambda: [])
    for check in ("pointer_check", "voice_check", "chatgpt_plan_check"):
        monkeypatch.setattr(cli, check, lambda cfg: ("off", None))
    for lookup in ("api_key", "api_key_source"):
        monkeypatch.setattr(Config, lookup, lambda self, vendor: None)


@pytest.mark.parametrize("source", ["config", "env"])
@pytest.mark.parametrize("absolute", [False, True], ids=["relative", "absolute"])
def test_doctor_reads_the_configured_task_store(tmp_path, monkeypatch, capsys, source, absolute):
    _isolate_doctor(monkeypatch)
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "local-data"
    with closing(TaskStore(folder / "tasks.sqlite")) as tasks:
        tasks.add("Example")

    path = str(folder) if absolute else folder.name
    config = tmp_path / "doctor.toml"
    if source == "env":
        monkeypatch.setenv("FREEFALL_DATA_DIR", path)
        config.write_text('data_dir = "unused"\n', encoding="utf-8")
    else:
        config.write_text(f"data_dir = {json.dumps(path, ensure_ascii=False)}\n", encoding="utf-8")

    assert cli.main(["doctor", "--config", str(config)]) == 0
    # An unreadable store also exits zero and prints its name, but replaces its description with the error.
    report = " ".join(capsys.readouterr().out.split())
    assert folder.name in report
    assert "tasks.sqlite" in report and "tasks, notes and history" in report
