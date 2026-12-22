import pytest

from freefall.config import ConfigError, load_config


@pytest.mark.parametrize("value, expected", [("2.5", 2.5), ("4", 4.0)])
def test_finite_toml_float(tmp_path, monkeypatch, value, expected):
    monkeypatch.delenv("FREEFALL_FPS", raising=False)
    path = tmp_path / "config.toml"
    path.write_text(f"fps = {value}\n", encoding="utf-8")
    assert load_config(path).fps == expected


@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_nonfinite_toml_float(tmp_path, value):
    path = tmp_path / "config.toml"
    path.write_text(f"fps = {value}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="fps.*finite"):
        load_config(path)


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", "  TrUe  "])
def test_true_boolean_environment(tmp_path, monkeypatch, value):
    path = tmp_path / "config.toml"
    path.write_text("", encoding="utf-8")
    monkeypatch.setenv("FREEFALL_LOG_SESSIONS", value)
    assert load_config(path).log_sessions is True


@pytest.mark.parametrize("value", ["0", "false", "no", "off", "  OfF  "])
def test_false_boolean_environment(tmp_path, monkeypatch, value):
    path = tmp_path / "config.toml"
    path.write_text("", encoding="utf-8")
    monkeypatch.setenv("FREEFALL_LOG_SESSIONS", value)
    assert load_config(path).log_sessions is False


@pytest.mark.parametrize("value", ["treu", "", "maybe", "2", "  "])
def test_invalid_boolean_environment(tmp_path, monkeypatch, value):
    path = tmp_path / "config.toml"
    path.write_text("", encoding="utf-8")
    monkeypatch.setenv("FREEFALL_LOG_SESSIONS", value)
    with pytest.raises(ConfigError, match="FREEFALL_LOG_SESSIONS.*boolean"):
        load_config(path)


def test_unknown_toml_key_warns_and_known_key_loads(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("FREEFALL_FPS", raising=False)
    path = tmp_path / "config.toml"
    path.write_text("fpps = 3\nfps = 2.5\n", encoding="utf-8")
    assert load_config(path).fps == 2.5
    warning = capsys.readouterr().err
    assert "unknown config key 'fpps'" in warning
    assert str(path) in warning and "top level" in warning
