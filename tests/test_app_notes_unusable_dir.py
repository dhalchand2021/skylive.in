"""A data folder that cannot be created is an AppNotesError, not a traceback."""

import pytest

from freefall.app_notes import AppNotes, AppNotesError


@pytest.mark.parametrize(
    "change",
    [lambda s: s.add("Mail", "hello"), lambda s: s.remove("Mail"), lambda s: s.clear()],
    ids=["add", "remove", "clear"],
)
def test_data_dir_is_a_file(tmp_path, change):
    blocker = tmp_path / "data"
    blocker.write_text("keep me", encoding="utf-8")
    with pytest.raises(AppNotesError, match="cannot write"):
        change(AppNotes.in_data_dir(blocker))
    assert blocker.read_text(encoding="utf-8") == "keep me"
