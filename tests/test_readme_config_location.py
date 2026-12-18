"""The README may not point a key at a file that refuses it.

A working-directory `freefall.toml` is deliberately not allowed to set the
keys in `config.CWD_CONFIG_UNTRUSTED`: a cloned repo must not reroute screen
frames or voice. So naming one of those keys as something you set there sends
the reader to a file that drops the value with a warning.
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
