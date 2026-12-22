"""`freefall bench -n` needs at least one capture to report a median."""

import pytest

from freefall.cli import main


@pytest.mark.parametrize("n", ["0", "-3"])
def test_bench_rejects_n_below_one(n, monkeypatch, capsys):
    def no_capture(*_args, **_kwargs):
        raise AssertionError("capture must not start")

    monkeypatch.setattr("freefall.capture.displays.pick_display", no_capture)
    monkeypatch.setattr("freefall.capture.backends.make_backend", no_capture)
    assert main(["bench", "-n", n]) == 2
    assert f"error: -n must be 1 or more, got {n}" in capsys.readouterr().err
