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


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-be"])
def test_utf16_config_from_windows_powershell_redirect(tmp_path, monkeypatch, encoding):
    # `'provider = "fake:demo"' > freefall.toml` in Windows PowerShell 5.1.
    monkeypatch.delenv("FREEFALL_PROVIDER", raising=False)
    path = tmp_path / "freefall.toml"
    bom = b"\xfe\xff" if encoding == "utf-16-be" else b""  # utf-16 adds its own BOM
    path.write_bytes(bom + 'provider = "fake:demo"\r\n'.encode(encoding))
    assert load_config(path).provider == "fake:demo"


@pytest.mark.parametrize("cut, why", [(1, "truncated data"), (6, "Unterminated string")])
def test_truncated_utf16_config_is_rejected(tmp_path, cut, why):
    path = tmp_path / "freefall.toml"
    path.write_bytes('provider = "fake:demo"\n'.encode("utf-16")[:-cut])
    with pytest.raises(ConfigError, match=rf"freefall\.toml: .*{why}"):
        load_config(path)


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


@pytest.mark.parametrize("literal", ["nan", "+nan", "-nan", "inf", "+inf", "-inf"])
@pytest.mark.parametrize("field", ["risk_threshold", "fps", "risk_timeout_s"])
def test_non_finite_toml_float_is_rejected(tmp_path, field, literal):
    # Public #2071: tomllib parses nan/inf literals; risk_threshold = nan makes
    # `score >= threshold` always False and silently disables confirmations.
    with pytest.raises(ConfigError, match=f"{field}.*finite number"):
        load_config(write(tmp_path, f"{field} = {literal}\n"))


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), 10**400])
def test_non_finite_override_float_is_rejected(tmp_path, bad):
    with pytest.raises(ValueError, match="risk_threshold.*finite number"):
        load_config(write(tmp_path, ""), overrides={"risk_threshold": bad})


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
