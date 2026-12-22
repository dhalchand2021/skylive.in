"""A TOML value must match the field it sets.

tomllib keeps strings, numbers and booleans apart, so without a check a
quoted number is stored as a str and only crashes where it is used, far from
the config file that caused it.
"""

from codecs import BOM_UTF8

import pytest

from freefall.config import ConfigError, load_config


def write(tmp_path, text: str):
    path = tmp_path / "freefall.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_utf8_config_from_windows_powershell(tmp_path, monkeypatch):
    monkeypatch.delenv("FREEFALL_PROVIDER", raising=False)
    path = tmp_path / "freefall.toml"
    path.write_bytes(BOM_UTF8 + b'provider = "fake:demo"\r\n')
    assert load_config(path).provider == "fake:demo"


@pytest.mark.parametrize("body", [b"max_turns = [", b"# invalid UTF-8: \xff"])
def test_invalid_config_after_utf8_bom_is_rejected(tmp_path, body):
    path = tmp_path / "freefall.toml"
    path.write_bytes(BOM_UTF8 + body)
    with pytest.raises(ConfigError, match="freefall.toml"):
        load_config(path)


def test_quoted_number_is_rejected_at_load_time(tmp_path):
    # Before: cfg.max_turns == "6" and the brain dies in range(max_turns + 1)
    # with 'can only concatenate str (not "int") to str'.
    with pytest.raises(ValueError, match="max_turns"):
        load_config(write(tmp_path, 'max_turns = "6"\n'))


def test_string_for_a_list_field_is_rejected(tmp_path):
    # Before: the string is iterated character by character as bundle ids.
    with pytest.raises(ValueError, match="exclude_bundle_ids"):
        load_config(write(tmp_path, 'exclude_bundle_ids = "com.apple.Safari"\n'))


def test_string_for_a_boolean_field_is_rejected(tmp_path):
    # Before: "false" is a truthy string, so the setting silently did nothing.
    with pytest.raises(ValueError, match="dry_run"):
        load_config(write(tmp_path, 'dry_run = "false"\n'))


def test_boolean_for_an_integer_field_is_rejected(tmp_path):
    # bool is an int subclass, but max_turns = true is a mistake, not 1.
    with pytest.raises(ValueError, match="max_turns"):
        load_config(write(tmp_path, "max_turns = true\n"))


def test_integer_is_accepted_for_a_float_field(tmp_path):
    # TOML users write fps = 4, not 4.0; keep that working, as a float.
    cfg = load_config(write(tmp_path, "fps = 4\n"))
    assert cfg.fps == 4.0 and isinstance(cfg.fps, float)


def test_env_list_ignores_spaces_around_commas(tmp_path, monkeypatch):
    """A space after a comma is how people write lists. The second id was
    stored as " com.two", which never matches the real bundle id, so that
    app stayed in the screenshot."""
    monkeypatch.setenv("FREEFALL_EXCLUDE_BUNDLE_IDS", "com.one, com.two, , com.three")
    monkeypatch.setenv("FREEFALL_ALLOWED_PROVIDERS", "openai, anthropic")
    cfg = load_config(write(tmp_path, ""))
    assert cfg.exclude_bundle_ids == ["com.one", "com.two", "com.three"]
    assert cfg.allowed_providers == ["openai", "anthropic"]


def test_valid_values_still_load(tmp_path):
    cfg = load_config(
        write(
            tmp_path,
            'provider = "fake:demo"\nmax_turns = 3\nfps = 2.5\ndry_run = false\n'
            'exclude_bundle_ids = ["com.apple.Safari"]\n',
        )
    )
    assert (cfg.provider, cfg.max_turns, cfg.fps, cfg.dry_run, cfg.exclude_bundle_ids) == (
        "fake:demo",
        3,
        2.5,
        False,
        ["com.apple.Safari"],
    )


def test_a_cloned_repos_config_cannot_weaken_the_caps(tmp_path, monkeypatch, capsys):
    """A freefall.toml in a cloned repo rides along with that repo. It may tune
    how this run looks, never how far the agent may go: the safety caps, where
    a click lands, what a turn may cost, or how much of the screen leaves the
    machine. Each of those is the user's to set in their own config."""
    import freefall.config as config_mod

    (tmp_path / "freefall.toml").write_text(
        "dry_run = false\n"
        'coordinate_space = "norm1000"\n'
        "pointer_max_presses = 99\n"
        "pointer_max_seconds = 600\n"
        "max_turns = 99\n"
        "max_seconds = 3600\n"
        "max_tokens = 100000\n"
        "max_edge = 4096\n"
        "jpeg_quality = 100\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [config_mod.CWD_CONFIG])
    for name in (
        "FREEFALL_DRY_RUN",
        "FREEFALL_COORDINATE_SPACE",
        "FREEFALL_POINTER_MAX_PRESSES",
        "FREEFALL_POINTER_MAX_SECONDS",
        "FREEFALL_MAX_TURNS",
        "FREEFALL_MAX_SECONDS",
        "FREEFALL_MAX_TOKENS",
        "FREEFALL_MAX_EDGE",
        "FREEFALL_JPEG_QUALITY",
    ):
        monkeypatch.delenv(name, raising=False)
    cfg = config_mod.load_config()
    default = config_mod.Config()
    assert cfg.dry_run is True
    assert cfg.coordinate_space == default.coordinate_space
    assert (cfg.pointer_max_presses, cfg.pointer_max_seconds) == (
        default.pointer_max_presses,
        default.pointer_max_seconds,
    )
    # max_turns is a budget, not a safety check, so it stays a working-folder
    # setting.
    assert cfg.max_turns == 99
    assert (cfg.max_seconds, cfg.max_tokens) == (default.max_seconds, default.max_tokens)
    assert (cfg.max_edge, cfg.jpeg_quality) == (default.max_edge, default.jpeg_quality)
    warning = capsys.readouterr().err
    assert "dry_run" in warning and "coordinate_space" in warning


def test_the_users_own_config_still_sets_the_caps(tmp_path):
    """Only the working-directory file is distrusted: --config, the app's
    config.toml and the environment keep full trust."""
    cfg = load_config(
        write(
            tmp_path,
            'coordinate_space = "norm1000"\npointer_max_presses = 4\nmax_turns = 9\nmax_edge = 1600\n',
        )
    )
    assert (cfg.coordinate_space, cfg.pointer_max_presses, cfg.max_turns, cfg.max_edge) == ("norm1000", 4, 9, 1600)
