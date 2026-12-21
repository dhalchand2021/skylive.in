import json
import pytest
from freefall.cli import main


def trial(index, **changes):
    return (
        dict(
            mode="live",
            client="headless",
            run=index,
            ok=True,
            guard_tripped=None,
            end_to_verified_ms=900,
            notes=["private"],
        )
        | changes
    )


def test_saved_trials_are_scored_per_client_without_printing_notes(tmp_path, capsys):
    path = tmp_path / "results.json"
    rows = [
        trial(1),
        trial(2, guard_tripped="private"),
        trial(3, ok=False),
        trial(1, client="overlay", end_to_verified_ms=1100),
    ]
    path.write_text(json.dumps({"runs": rows, "summary": []}))
    assert main(["live-report", str(path), "--deadline-ms", "1000"]) == 1
    text = capsys.readouterr().out
    assert "private" not in text
    a, b = json.loads(text)
    assert a == dict(mode="live", client="headless", runs=3, verified=1, guard_aborts=1, within_deadline=1, p95_ms=900)
    assert b["within_deadline"] == 0 and b["verified"] == 1
    path.write_text(json.dumps({"runs": [trial(1)]}))
    assert main(["live-report", str(path), "--deadline-ms", "900"]) == 0


@pytest.mark.parametrize(
    "rows", [[], [trial(1), trial(1)], [trial(1, ok="false")], [trial(1, end_to_verified_ms=float("nan"))]]
)
def test_invalid_trials_cannot_pass(tmp_path, capsys, rows):
    path = tmp_path / "results.json"
    path.write_text(json.dumps({"runs": rows}))
    assert main(["live-report", str(path), "--deadline-ms", "1000"]) == 2
    assert not capsys.readouterr().out


def test_missing_verification_time_is_not_zero(tmp_path, capsys):
    path = tmp_path / "results.json"
    path.write_text(json.dumps({"runs": [trial(1, end_to_verified_ms=None)]}))
    assert main(["live-report", str(path), "--deadline-ms", "1"]) == 1
    row = json.loads(capsys.readouterr().out)[0]
    assert row["p95_ms"] is None and row["within_deadline"] == 0
