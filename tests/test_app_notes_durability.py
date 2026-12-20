"""A crash must not be able to empty the per-app notes.

The store replaces the file with a temp one, so a reader never sees half a
file. These tests cover the rest of that promise: the temp file reaches the
disk before the replace, the replace is made durable, a file a crash left
empty still reads as no notes, a temp file a killed write left behind is
cleared, and a file that has content but does not parse is still refused and
never overwritten.

Flushing the folder is best effort and is asserted where it can happen: the
bytes are flushed before the rename on every platform, and the folder after it
on POSIX. Windows cannot open a folder for fsync, so there the test pins that
no folder flush is attempted instead.
"""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from freefall.app_notes import FILE_NAME, AppNotes, AppNotesError


def store(folder: Path) -> AppNotes:
    return AppNotes(folder / FILE_NAME)


def test_a_file_a_crash_emptied_reads_as_no_notes(tmp_path):
    path = tmp_path / FILE_NAME
    path.write_bytes(b"")
    notes = store(tmp_path)
    assert notes.all() == {}
    assert notes.for_app("Mail") is None
    # Not a dead end: the next change writes a complete file again.
    assert notes.add("Mail", "sign with Best, Sam") == ("Mail", ["sign with Best, Sam"])
    assert json.loads(path.read_text(encoding="utf-8"))["apps"] == {"Mail": ["sign with Best, Sam"]}


def test_a_whitespace_only_file_reads_as_no_notes(tmp_path):
    (tmp_path / FILE_NAME).write_text("  \n", encoding="utf-8")
    assert store(tmp_path).all() == {}


def test_a_truncated_file_is_refused_and_left_alone(tmp_path):
    path = tmp_path / FILE_NAME
    damaged = '{"version": 1, "apps": {"Mail": ["sign with'
    path.write_text(damaged, encoding="utf-8")
    notes = store(tmp_path)
    with pytest.raises(AppNotesError) as excinfo:
        notes.add("Safari", "open in a new tab")
    message = str(excinfo.value)
    assert str(path) in message
    assert "freefall notes clear" in message
    assert path.read_text(encoding="utf-8") == damaged


def test_the_notes_reach_the_disk_before_the_file_is_replaced(tmp_path, monkeypatch):
    calls: list[tuple[str, bool]] = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(fd: int) -> None:
        calls.append(("fsync", stat.S_ISDIR(os.fstat(fd).st_mode)))
        real_fsync(fd)

    def replace(src, dst, *args, **kwargs):
        calls.append(("replace", False))
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "replace", replace)
    store(tmp_path).add("Mail", "sign with Best, Sam")

    assert calls.count(("replace", False)) == 1
    renamed = calls.index(("replace", False))
    assert ("fsync", False) in calls[:renamed], "the temp file must be flushed before the rename"
    if sys.platform != "win32":
        assert ("fsync", True) in calls[renamed:], "the rename itself must be made durable"
    else:
        assert ("fsync", True) not in calls, "a folder cannot be flushed on Windows, so none is attempted"


def test_clearing_the_notes_makes_the_delete_durable(tmp_path, monkeypatch):
    path = tmp_path / FILE_NAME
    notes = store(tmp_path)
    notes.add("Mail", "sign with Best, Sam")
    calls: list[tuple[str, bool]] = []
    real_unlink, real_fsync = os.unlink, os.fsync

    def unlink(target, *args, **kwargs):
        calls.append(("unlink", False))
        return real_unlink(target, *args, **kwargs)

    def fsync(fd: int) -> None:
        calls.append(("fsync", stat.S_ISDIR(os.fstat(fd).st_mode)))
        real_fsync(fd)

    monkeypatch.setattr(os, "unlink", unlink)
    monkeypatch.setattr(os, "fsync", fsync)
    notes.clear()

    assert not path.exists()
    removed = calls.index(("unlink", False))
    if sys.platform != "win32":
        assert ("fsync", True) in calls[removed:], "the folder must be flushed after the delete"
    else:
        assert ("fsync", True) not in calls, "a folder cannot be flushed on Windows, so none is attempted"


def test_a_directory_that_cannot_be_fsynced_does_not_fail_the_write(tmp_path, monkeypatch):
    real_fsync = os.fsync

    def fsync(fd: int) -> None:
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError(22, "Invalid argument")
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", fsync)
    assert store(tmp_path).add("Mail", "sign with Best, Sam")[0] == "Mail"
    assert json.loads((tmp_path / FILE_NAME).read_text(encoding="utf-8"))["apps"]["Mail"]


def test_a_folder_that_cannot_be_opened_for_fsync_does_not_fail_the_write(tmp_path, monkeypatch):
    real_open = os.open
    folder = str(tmp_path)

    def opener(path, flags, *args, **kwargs):
        if str(path) == folder:
            raise PermissionError(13, "Permission denied")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", opener)
    assert store(tmp_path).add("Mail", "sign with Best, Sam")[0] == "Mail"


def test_a_temp_file_left_by_a_killed_write_is_removed(tmp_path):
    stale = tmp_path / f"{FILE_NAME}.a1b2c3.tmp"
    stale.write_text('{"version": 1, "apps": {"Mail": ["half a no', encoding="utf-8")
    notes = store(tmp_path)
    notes.add("Mail", "sign with Best, Sam")

    assert not stale.exists()
    assert notes.all() == {"Mail": ["sign with Best, Sam"]}


def test_a_write_leaves_complete_json_and_no_temp_files(tmp_path):
    notes = store(tmp_path)
    notes.add("Mail", "sign with Best, Sam")
    notes.add("Mail", "keep it short")
    notes.add("Safari", "open in a new tab")

    assert json.loads((tmp_path / FILE_NAME).read_text(encoding="utf-8"))["apps"] == {
        "Mail": ["sign with Best, Sam", "keep it short"],
        "Safari": ["open in a new tab"],
    }
    assert list(tmp_path.glob(f"{FILE_NAME}.*.tmp")) == []
