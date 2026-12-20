"""max_edge is the long edge every frame is scaled to fit, so it needs a floor.

A zero or negative value is not a no-op: fit_size clamps it to a 1x1 frame, so
every screenshot the planner sees is one pixel and nothing says why. The check
sits next to the ring_size and frames_per_turn ones, and names the key and the
way to set it.
"""

import pytest

from freefall.config import ConfigError, load_config


@pytest.fixture(autouse=True)
def _no_max_edge_in_the_environment(monkeypatch):
    """The environment overrides the config file and the default, so a
    developer with FREEFALL_MAX_EDGE set would see their own value in every
    test here: the default and the file cases would read 640 instead, and a
    file value of 0 would be replaced before the check ever saw it."""
    monkeypatch.delenv("FREEFALL_MAX_EDGE", raising=False)


def write(tmp_path, text: str):
    path = tmp_path / "freefall.toml"
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize("value", ["0", "-5", "-1"])
def test_a_nonpositive_max_edge_in_the_config_is_refused(tmp_path, value):
    path = write(tmp_path, f"max_edge = {value}\n")
    with pytest.raises(ConfigError, match="max_edge must be at least 1"):
        load_config(path)


@pytest.mark.parametrize("value", ["0", "-5"])
def test_a_nonpositive_max_edge_in_the_environment_is_refused(tmp_path, monkeypatch, value):
    monkeypatch.setenv("FREEFALL_MAX_EDGE", value)
    with pytest.raises(ConfigError, match="max_edge must be at least 1"):
        load_config(write(tmp_path, 'provider = "fake:demo"\n'))


def test_a_positive_max_edge_still_loads(tmp_path):
    assert load_config(write(tmp_path, "max_edge = 1\n")).max_edge == 1
    assert load_config(write(tmp_path, "max_edge = 1920\n")).max_edge == 1920


def test_the_default_is_above_the_floor(tmp_path):
    assert load_config(write(tmp_path, 'provider = "fake:demo"\n')).max_edge == 1280


def test_the_message_names_the_key_and_the_environment_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_MAX_EDGE", "0")
    with pytest.raises(ConfigError) as error:
        load_config(write(tmp_path, 'provider = "fake:demo"\n'))
    assert "max_edge" in str(error.value) and "FREEFALL_MAX_EDGE" in str(error.value)


def test_an_explicit_override_beats_a_nonpositive_environment_value(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_MAX_EDGE", "0")
    cfg = load_config(write(tmp_path, "max_edge = 1920\n"), {"max_edge": 1})
    assert cfg.max_edge == 1


def test_an_explicit_zero_is_refused_even_when_the_environment_is_positive(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_MAX_EDGE", "640")
    with pytest.raises(ConfigError, match="max_edge must be at least 1"):
        load_config(write(tmp_path, "max_edge = 1920\n"), {"max_edge": 0})
