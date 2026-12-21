import json

import pytest

from freefall.cli import main
from freefall.clock import ActionTiming


def record(path, delays):
    with path.open("w", encoding="utf-8") as out:
        print(json.dumps({"type": "turn_done", "text": "PRIVATE"}), file=out)
        for i, delay in enumerate(delays):
            timing = ActionTiming(0, i, "type PRIVATE", frame_t=0, dispatched_t=delay)
            print(json.dumps({"type": "timing", **timing.to_dict()}), file=out)


def test_compare_reports_independent_samples_without_commands(tmp_path, capsys):
    old, new = tmp_path / "old", tmp_path / "new"
    record(old, [0, 0.1, None])
    record(new, [i / 1000 for i in range(1, 21)])
    assert main(["replay", str(new), "--compare", str(old)]) == 0
    output = capsys.readouterr().out
    assert "PRIVATE" not in output
    rows = {line.split()[0]: line.split()[1:] for line in output.splitlines()}
    assert rows["total"] == ["2", "50.0", "100.0", "20", "10.5", "19.0", "-39.5", "-81.0"]
    assert rows["feedback"] == ["0", "-", "-", "0", "-", "-", "-", "-"]


@pytest.mark.parametrize(
    "bad",
    ['{"type":', '{"type":"timing","frame_t":"PRIVATE"}', '{"type":"timing","frame_t":NaN}', '{"type":"session"}'],
)
def test_compare_refuses_incomplete_or_unusable_baseline(tmp_path, capsys, bad):
    old, new = tmp_path / "old", tmp_path / "new"
    old.write_text(bad, encoding="utf-8")
    record(new, [1])
    assert main(["replay", str(new), "--compare", str(old)]) == 1
    out, err = capsys.readouterr()
    assert not out and "baseline" in err and "PRIVATE" not in err


def test_compare_latest_and_missing_current(tmp_path, capsys):
    old = tmp_path / "old"
    record(old, [0.1])
    record(tmp_path / "current.jsonl", [0.3])
    assert main(["replay", str(tmp_path), "--compare", str(old)]) == 0
    assert "+200.0" in capsys.readouterr().out
    assert main(["replay", str(tmp_path / "missing"), "--compare", str(old)]) == 1
    assert "current" in capsys.readouterr().err
