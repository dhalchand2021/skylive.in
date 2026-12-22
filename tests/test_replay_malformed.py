"""freefall replay reports a record with missing or wrong fields instead of crashing."""

import json

import pytest

from freefall.cli import main


@pytest.mark.parametrize(
    "bad",
    [
        {"type": "run_done", "t": 1.0},
        {"type": "run_done", "status": "done"},
        {"type": "turn", "t": 1.0, "turn": 1},
        {"type": "turn", "t": "abc", "turn": 1, "frame_seq": 2},
        {"type": "turn", "t": None, "turn": 1, "frame_seq": 2},
        {"type": "turn_done", "text": 5},
        {"type": "timing", "t": 1.0},
        {"type": "timing", "turn": 1, "index": 1, "command": 7},
    ],
)
def test_malformed_record_is_skipped_and_the_rest_is_printed(tmp_path, capsys, bad):
    path = tmp_path / "run.jsonl"
    good = {"type": "run_done", "t": 2.0, "status": "done", "summary": "still printed"}
    path.write_text(json.dumps(bad) + "\n" + json.dumps(good) + "\n", encoding="utf-8")
    assert main(["replay", str(path)]) == 1
    captured = capsys.readouterr()
    assert "done: still printed" in captured.out
    assert f"skipping malformed {bad['type']} record" in captured.err


def test_valid_log_has_no_warning(tmp_path, capsys):
    path = tmp_path / "run.jsonl"
    events = [
        {"type": "turn", "t": 0.5, "turn": 1, "frame_seq": 3},
        {"type": "timing", "turn": 1, "index": 1, "command": "scroll"},
        {"type": "run_done", "t": 2.0, "status": "done", "summary": "ok"},
    ]
    path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    assert main(["replay", str(path)]) == 0
    assert "warning" not in capsys.readouterr().err
