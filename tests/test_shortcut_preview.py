import json

import pytest

from freefall.cli import main


def preview(capsys, *args):
    assert main(["shortcut-preview", *args]) == 0
    return json.loads(capsys.readouterr().out)


def test_preview_uses_app_and_target_platform(capsys):
    assert preview(capsys, "new tab", "--app", "Safari", "--platform", "macos")["lines"] == ["press cmd+t"]
    assert preview(capsys, "new tab", "--app", "Chrome", "--platform", "windows")["lines"] == ["press control+t"]
    assert preview(capsys, "new tab", "--app", "Mail") == {"matched": False}
    assert preview(capsys, "write an email about scrolling") == {"matched": False}


def test_preview_handles_pointer_and_frame_bounds(capsys):
    assert preview(capsys, "scroll down", "--frame", "800", "400")["lines"] == ["scroll 400 200 0 360"]
    assert preview(capsys, "click", "--pointer", "1", "2")["lines"] == ["click 1 2"]
    assert main(["shortcut-preview", "click"]) == 1
    assert "pointer" in capsys.readouterr().err
    for args in (["--frame", "0", "20"], ["--pointer", "-1", "20"]):
        assert main(["shortcut-preview", "scroll down", *args]) == 1
        assert capsys.readouterr().err


def test_preview_keeps_dictation_out_of_report(capsys):
    result = preview(capsys, 'type "PRIVATE"')
    assert result["matched"] and "PRIVATE" not in str(result)
    with pytest.raises(SystemExit):
        main(["shortcut-preview", "click", "--platform", "unsupported"])
