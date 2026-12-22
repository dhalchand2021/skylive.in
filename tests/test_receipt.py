import asyncio
import json

import pytest

from freefall.cli import main
from freefall.receipt import render_receipt
from freefall.telemetry import Telemetry
from test_brain import make


def test_fake_run_to_receipt(tmp_path, capsys):
    brain, _, _, _ = make('click 10 10\ntype "private words"\ndone "private summary"\n', dry_run=True)
    tele = Telemetry(tmp_path, brain.clock)
    brain.telemetry = tele
    try:
        tele.event("session", live=False)
        asyncio.run(brain.run("private request"))
    finally:
        tele.close()
    output = tmp_path / "receipt.html"
    assert main(["receipt", str(tele.path), "-o", str(output)]) == 0
    html = output.read_text(encoding="utf-8")
    assert "Simulated" in html and "<code>click</code>" in html and "<code>type</code>" in html
    assert "private" not in html and "private" not in capsys.readouterr().out
    assert "observation" in html and "feedback" in html
    assert "<script" not in html and "https://" not in html


@pytest.mark.parametrize("mode", ["drive", "dry-run"])
def test_interrupted_line_is_skipped_even_with_dispatch_time(mode):
    html = render_receipt(
        [
            {"type": "task_start", "mode": mode},
            {
                "type": "timing",
                "command": "click 10 10",
                "dispatched_t": 1.5,
                "extra": {"verdict": "allow", "skipped": "interrupted"},
            },
        ]
    )
    assert "<td>allow</td><td>Skipped</td>" in html
    assert "Dispatched" not in html and "Simulated" not in html


def test_receipt_does_not_echo_unknown_fields():
    secret = "<script>CANARY</script>"
    html = render_receipt(
        [
            {"type": "task_start", "mode": secret},
            {"type": "turn_done", "text": secret},
            {
                "type": "timing",
                "turn": secret,
                "command": secret,
                "clocks": {"total": secret, "feedback": float("inf")},
                "extra": {"verdict": secret, "error": secret},
            },
            {"type": "run_done", "summary": secret, "status": secret, "error": secret},
        ]
    )
    assert "CANARY" not in html
    assert "Error" in html and "Unknown" in html


def test_opt_in_escapes_markup_and_scrubs_configured_keys(monkeypatch):
    monkeypatch.setenv("FREEFALL_TEST_API_KEY", "test-canary-12345")
    event = {"type": "timing", "command": 'type "<img src=x> café test-canary-12345"'}
    assert "café" not in render_receipt([event])
    html = render_receipt([event], include_commands=True)
    assert "<img" not in html and "&lt;img src=x&gt; café" in html
    assert "test-canary" not in html and "[redacted]" in html


@pytest.mark.parametrize("status", ["stopped", "done", "error", "timeout", "stuck", "unverified"])
def test_multiple_tasks_keep_their_own_outcomes(status):
    html = render_receipt(
        [
            {"type": "task_start", "mode": "drive"},
            {"type": "timing", "command": "click 1 1", "extra": {"verdict": "deny"}, "dispatched_t": 1},
            {"type": "run_done", "status": status},
            {"type": "task_start", "mode": "dry-run"},
            {"type": "timing", "command": "press enter", "extra": {"verdict": "confirm"}, "dispatched_t": 2},
            {"type": "task_start", "mode": "guide"},
            {"type": "turn", "turn": 1},
        ]
    )
    assert f"Task 1 · <strong>{status}</strong>" in html
    assert html.count("Incomplete") == 2
    assert "Denied" in html and "Simulated" in html and "Dispatched" not in html
    assert "No command timings" in html


@pytest.mark.parametrize("content", ["", '{"type":"session"}', '{"type":"turn"}\n{"type":'])
def test_invalid_or_empty_input_creates_no_file(tmp_path, capsys, content):
    source = tmp_path / "run.jsonl"
    source.write_text(content, encoding="utf-8")
    output = tmp_path / "receipt.html"
    assert main(["receipt", str(source), "-o", str(output)]) == 1
    assert "cannot export receipt" in capsys.readouterr().err
    assert not output.exists()


def test_completion_score_is_scoped_to_the_task_and_only_shown_when_recorded():
    html = render_receipt(
        [
            {"type": "run_done", "status": "unverified", "verified_p": 0.13},
            {"type": "run_done", "status": "done"},
            {"type": "run_done", "status": "stopped", "verified_p": "private"},
        ]
    )
    assert html.count("completion check score") == 1
    assert "0.13" in html and "private" not in html


def test_receipt_wont_overwrite_source(tmp_path):
    path = tmp_path / "run.jsonl"
    data = json.dumps({"type": "run_done", "status": "done"})
    path.write_text(data, encoding="utf-8")
    assert main(["receipt", str(path), "-o", str(path)]) == 1
    assert path.read_text(encoding="utf-8") == data
