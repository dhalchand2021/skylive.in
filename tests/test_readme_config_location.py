"""The README may not point a key at a file that refuses it.

A working-directory `freefall.toml` is deliberately not allowed to set the
keys in `config.CWD_CONFIG_UNTRUSTED`: a cloned repo must not reroute screen
frames or voice. So naming one of those keys as something you set there sends
the reader to a file that drops the value with a warning.

The restriction is on how the file was reached, not on where it sits. The
check is `if path is None and p == CWD_CONFIG`, so `./freefall.toml` is
untrusted when `load_config` finds it on its own and fully trusted when the
same path is handed to it with `--config`: naming a file is the user choosing
it, and finding one is the file choosing itself. The README has to say which
of the two it means, which is what `test_the_same_file_is_trusted_when_named`
below pins against the code rather than against the prose.
"""

from __future__ import annotations

import re
from pathlib import Path

from freefall import config

README = Path(__file__).resolve().parent.parent / "README.md"

# "`live_provider` in `freefall.toml`" and the same with the two backticked
# parts the other way round.
NAMED = re.compile(r"`([a-z_]+)`\s+in\s+`freefall\.toml`")


def test_readme_names_no_untrusted_key_as_a_cwd_config_key() -> None:
    text = README.read_text(encoding="utf-8")
    named = {m.group(1) for m in NAMED.finditer(text)}
    refused = sorted(k for k in named if k in config.CWD_CONFIG_UNTRUSTED)
    assert not refused, (
        f"README tells the reader to set {refused} in ./freefall.toml, "
        "which load_config drops: use ~/.config/freefall/config.toml or --config"
    )


def test_the_key_the_readme_used_to_name_is_still_refused() -> None:
    # If this ever stops holding the README line can go back; until then the
    # guard above has something real to guard.
    assert "live_provider" in config.CWD_CONFIG_UNTRUSTED


def test_the_same_file_is_trusted_when_named(tmp_path, monkeypatch) -> None:
    """One file, two ways of reaching it, two answers. Raised on review: the
    README said a working-directory `freefall.toml` may not set the key, full
    stop, which reads as a fact about the path and is a fact about discovery."""
    (tmp_path / "freefall.toml").write_text('live_provider = "openai-realtime:gpt-realtime"\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATHS", [config.CWD_CONFIG])
    monkeypatch.delenv("FREEFALL_LIVE_PROVIDER", raising=False)

    found = config.load_config()
    named = config.load_config(tmp_path / "freefall.toml")

    assert found.live_provider != "openai-realtime:gpt-realtime", "the found file set an untrusted key"
    assert named.live_provider == "openai-realtime:gpt-realtime", "--config did not keep full trust"


def test_a_trusted_key_is_set_either_way(tmp_path, monkeypatch) -> None:
    """The control: the restriction is a list, not a blanket. A key that is
    not in CWD_CONFIG_UNTRUSTED is read from the found file too, so the test
    above is measuring the list and not a file that was never read at all."""
    assert "fps" not in config.CWD_CONFIG_UNTRUSTED
    (tmp_path / "freefall.toml").write_text("fps = 3.0\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATHS", [config.CWD_CONFIG])
    monkeypatch.delenv("FREEFALL_FPS", raising=False)

    assert config.load_config().fps == 3.0
    assert config.load_config(tmp_path / "freefall.toml").fps == 3.0


def test_the_readme_says_which_of_the_two_it_means() -> None:
    """The sentence the test above is about. If the wording goes back to
    naming the path without naming discovery, this says so."""
    text = README.read_text(encoding="utf-8")
    line = next(li for li in text.splitlines() if "**Providers.**" in li and "live_provider" in li)
    assert "--config" in line, line
    assert "automatically" in line or "discovered" in line or "found" in line, line
