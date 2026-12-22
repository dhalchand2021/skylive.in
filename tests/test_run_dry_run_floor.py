"""`dry_run` in the config is a floor, not a default.

Before, `Config.dry_run` was accepted from the config file and from
FREEFALL_DRY_RUN and read by nothing: `freefall run --live` set it to False and
built the brain from the flag alone, so a machine set up to never inject input
injected input anyway, and a repo that shipped `dry_run = false` in a
freefall.toml looked like it turned real input on when it did nothing. A flag
cannot lift the floor now: `--live` refuses and says how to change the setting.
"""

import pytest

from freefall import config
from freefall.cli import main


def run_live(capsys, *extra):
    """`freefall run --live` with a scripted model, so nothing is ever captured
    or injected whatever the outcome."""
    code = main(["run", "--live", "--yes-live", "--text", "x", "--provider", "fake:demo", *extra])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.delenv("FREEFALL_DRY_RUN", raising=False)
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path / "data"))
    return tmp_path


def test_a_config_that_says_dry_run_refuses_live(data_dir, capsys):
    path = data_dir / "freefall.toml"
    path.write_text("dry_run = true\n", encoding="utf-8")
    code, out = run_live(capsys, "--config", str(path))
    assert code == 2
    assert "refusing --live" in out and "dry_run is on" in out
    # It says what to change, the way the other config errors name their source.
    assert "FREEFALL_DRY_RUN" in out
    # The floor is the reason, not the scripted model behind it.
    assert "scripted model" not in out


def test_the_environment_floor_counts_too(data_dir, capsys, monkeypatch):
    monkeypatch.setenv("FREEFALL_DRY_RUN", "1")
    code, out = run_live(capsys)
    assert code == 2
    assert "refusing --live" in out and "dry_run is on" in out


def test_without_the_setting_the_floor_does_not_refuse_live(data_dir, capsys):
    path = data_dir / "freefall.toml"
    path.write_text("dry_run = false\n", encoding="utf-8")
    code, out = run_live(capsys, "--config", str(path))
    # The next refusal answers instead (the scripted model), so the run is not
    # stopped by a floor nobody set.
    assert code == 2
    assert "scripted model" in out
    assert "dry_run is on" not in out


def test_no_config_and_no_environment_means_no_floor(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("FREEFALL_DRY_RUN", raising=False)
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path / "data"))
    # No config file at all: the flags alone decide, as they did before.
    monkeypatch.setattr(config, "CONFIG_PATHS", [tmp_path / "absent.toml"])
    code, out = run_live(capsys)
    assert code == 2
    assert "dry_run is on" not in out


def _run_with_the_screen_and_brain_stubbed(monkeypatch):
    """The normal `freefall run` path, with only the screen, the input backend
    and the brain's own construction left out. The brain config the run builds
    is recorded, so the mode that reaches the brain is what the test checks."""
    from types import SimpleNamespace

    from PIL import Image

    from freefall import brain as brain_module
    from freefall import providers
    from freefall.act import backend as act_backend
    from freefall.act.quartz import DryRunBackend
    from freefall.capture import backends, displays
    from freefall.providers.fake import FakeProvider
    from freefall.types import DisplayGeometry

    seen = {}
    real_brain = brain_module.Brain

    class RecordingBrain(real_brain):
        def __init__(self, **kwargs):
            seen["config"] = kwargs["config"]
            seen["front_app"] = kwargs.get("front_app")
            super().__init__(**kwargs)

    monkeypatch.setattr(providers, "get_provider", lambda *_: FakeProvider(script='done "ok"\n'))
    monkeypatch.setattr(act_backend, "make_input_backend", lambda live: DryRunBackend())
    monkeypatch.setattr(displays, "pick_display", lambda _: DisplayGeometry(1, 0, 0, 64, 48))
    monkeypatch.setattr(displays, "cursor_position", lambda: (0, 0))
    monkeypatch.setattr(
        backends, "make_backend", lambda *_: SimpleNamespace(name="fake", grab=lambda *_: Image.new("RGB", (64, 48)))
    )
    monkeypatch.setattr(brain_module, "Brain", RecordingBrain)
    # No front app is read: on macOS the live run would otherwise ask
    # LaunchServices (`lsappinfo`) what is in front, which is neither the run
    # path this test is about nor hermetic.
    from freefall.act import focus

    monkeypatch.setattr(focus, "make_front_app", lambda: None)
    return seen


def test_a_plain_run_passes_the_dry_run_mode_to_the_brain(data_dir, monkeypatch, capsys):
    """No `--live`, no floor: the run itself builds the brain for a dry run."""
    seen = _run_with_the_screen_and_brain_stubbed(monkeypatch)
    code = main(["run", "--text", "x", "--provider", "fake:demo", "--no-tap"])
    out = capsys.readouterr().out
    assert code == 0, out
    assert seen["config"].dry_run is True


def test_a_live_run_passes_the_live_mode_to_the_brain(data_dir, monkeypatch, capsys):
    """With no floor set, `--live` is what clears the dry run, and the brain the
    run builds is the one that gets it."""
    seen = _run_with_the_screen_and_brain_stubbed(monkeypatch)
    code = main(["run", "--live", "--yes-live", "--text", "x", "--provider", "ollama:demo", "--no-tap"])
    out = capsys.readouterr().out
    assert code == 0, out
    assert seen["config"].dry_run is False
    # The live run asked for no front app, so nothing here reads the desktop.
    assert seen["front_app"] is None
