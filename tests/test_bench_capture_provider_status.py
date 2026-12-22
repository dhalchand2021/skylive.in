"""Exit status of the optional provider probes after a capture benchmark."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from freefall import cli
from freefall.capture import backends, displays


@pytest.mark.parametrize("options", [["--provider", ""], ["capture", "--provider="], ["--provider", " \t "]])
def test_bench_rejects_blank_provider_before_capture(monkeypatch, capsys, options):
    monkeypatch.setattr(displays, "pick_display", lambda *_: pytest.fail("unexpected display lookup"))
    ping = AsyncMock()
    monkeypatch.setattr(cli, "_ping", ping)

    assert cli.main(["bench", *options, "--provider-n", "1"]) == 2
    assert "--provider" in capsys.readouterr().err
    ping.assert_not_awaited()


@pytest.mark.parametrize(
    ("outcomes", "expected_code"),
    [
        (None, 0),
        ([False, False], 1),
        ([False, True, False], 0),
        ([True, True], 0),
    ],
)
def test_bench_capture_reports_when_all_provider_probes_fail(monkeypatch, tmp_path, capsys, outcomes, expected_code):
    config = tmp_path / "freefall.toml"
    config.write_text("", encoding="utf-8")
    frame = Image.new("RGB", (16, 12), "orange")
    monkeypatch.setattr(displays, "pick_display", lambda _: object())
    monkeypatch.setattr(backends, "make_backend", lambda *_: SimpleNamespace(name="fixture", grab=lambda *_: frame))
    ping = AsyncMock(side_effect=[(ok, "fixture passed" if ok else "fixture failed") for ok in outcomes or []])
    monkeypatch.setattr(cli, "_ping", ping)
    args = ["bench", "-n", "1", "--config", str(config)]
    if outcomes is not None:
        args.extend(["--provider", "openai-compatible:fixture", "--provider-n", str(len(outcomes))])

    code = cli.main(args)
    lines = capsys.readouterr().out.splitlines()

    assert lines[0].startswith("capture fixture: 16x12")
    assert lines[1:] == [f"openai-compatible:fixture: fixture {'passed' if ok else 'failed'}" for ok in outcomes or []]
    assert ping.await_count == len(outcomes or [])
    assert code == expected_code
