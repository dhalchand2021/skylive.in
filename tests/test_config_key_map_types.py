import pytest

from freefall.config import ConfigError, load_config


@pytest.mark.parametrize(
    "setting", ['keys = "dummy"', "[keys]\nopenai = false", 'base_urls = ["dummy"]', "[base_urls]\nopenai = 42"]
)
def test_invalid_provider_maps_fail_at_config_load(tmp_path, setting):
    path = tmp_path / "freefall.toml"
    path.write_text(setting + "\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="keys|base_urls"):
        load_config(path)


@pytest.mark.parametrize(
    "setting",
    [
        'key_envs = "X"',
        '[key_envs]\nopenai = "XYZ"',
        "[key_envs]\nopenai = false",
        "[key_envs]\nopenai = [42]",
        '[key_envs]\nopenai = ["XYZ", 42]',
        '[key-envs]\nopenai = "XYZ"',
    ],
)
def test_invalid_key_envs(tmp_path, setting):
    path = tmp_path / "freefall.toml"
    path.write_text(setting, encoding="utf-8")
    with pytest.raises(ConfigError, match="key_envs"):
        load_config(path)


def test_key_envs_replaces_defaults(tmp_path, monkeypatch):
    path = tmp_path / "freefall.toml"
    path.write_text('[key_envs]\nopenai = ["XYZ", "FREEFALL_TEST_KEY_B"]', encoding="utf-8")
    monkeypatch.delenv("XYZ", raising=False)
    monkeypatch.setenv("X", "dummy-short")
    monkeypatch.setenv("FREEFALL_TEST_KEY_B", "dummy-second")
    cfg = load_config(path)
    assert cfg.key_envs == {"openai": ["XYZ", "FREEFALL_TEST_KEY_B"]}
    assert cfg.api_key_source("openai") == "FREEFALL_TEST_KEY_B"
