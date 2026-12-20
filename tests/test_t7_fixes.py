"""Triage batch 7: #2114, #2124, #2161, #2194 — fixes with tests."""

import re
import subprocess

from freefall.commands import parse_line
from freefall.providers.chatgpt import _codex_names, _codex_runs, find_codex
from freefall.server.dispatch import _wire_line


# ------------------------------------------------ #2124 skip broken candidates

def test_a_broken_codex_wrapper_is_skipped_for_a_working_one(tmp_path):
    nvm = tmp_path / "nvm"
    nvm.mkdir()
    broken = nvm / "codex"
    broken.write_text("#!/bin/sh\nexit 1\n")
    broken.chmod(0o755)
    later = tmp_path / "later"
    later.mkdir()
    good = later / "codex"
    good.write_text("#!/bin/sh\necho codex 1.0.0\n")
    good.chmod(0o755)
    import freefall.providers.chatgpt as m

    m._runs_ok.clear()
    got = find_codex(env={"PATH": f"{nvm}:{later}"}, home=tmp_path)
    assert got == str(good)
    assert _codex_runs(str(broken)) is False
    assert _codex_runs(str(good)) is True


def test_the_chatgpt_app_bundle_is_a_candidate_folder():
    from freefall.providers.chatgpt import _candidate_dirs

    assert any("ChatGPT.app" in d for d in _candidate_dirs(__import__("pathlib").Path("/tmp/x")))


# ------------------------------------------------ #2194 Windows names

def test_windows_discovery_also_looks_for_codex_cmd():
    import freefall.providers.chatgpt as m

    real = m.os.name
    try:
        m.os.name = "nt"
        assert "codex.cmd" in _codex_names()
    finally:
        m.os.name = real
    assert _codex_names() == ("codex",)


# ------------------------------------------------ #2161 canonical wire lines

def test_key_lines_reach_the_client_in_canonical_spelling():
    for line, wire in [
        ("press rightctrl+j", "press rightcontrol+j"),
        ("press rightalt+shift+f4", "press rightoption+shift+f4"),
        ("hold rightwin", "hold rightcmd"),
        ("release rightalt", "release rightoption"),
        ("press cmd+q", "press cmd+q"),     # already canonical
    ]:
        cmd = parse_line(line)
        assert _wire_line(cmd) == wire, line
    # Lines dispatch builds itself (element targets, bare verbs) keep theirs.
    from freefall.commands import Command

    assert _wire_line(Command("press", {"el": 5}, "press #5")) == "press #5"
    assert _wire_line(Command("click", {}, "click")) == "click"


def test_every_wire_key_name_is_known_to_the_swift_parser():
    """The names we send must exist in Keys.swift: keys, modifiers or aliases."""
    swift = open("app/Sources/FreefallCore/Keys.swift").read()
    known: set[str] = set()
    for block in re.findall(r"\[(.*?)\]", swift, re.S):
        known.update(re.findall(r'"([A-Za-z_+-]+)":', block))
    for line in ["press rightcontrol+j", "hold rightcmd", "release rightoption",
                 "press cmd+shift+escape"]:
        for part in re.split(r"[ +]", line.split(" ", 1)[1]):
            assert part in known, (line, part)


# ------------------------------------------------ #2114 the scan's shape

def test_the_path_scan_requires_a_trailing_slash(tmp_path):
    """$HOME without a trailing slash matches the AT-SPI ".../accessible/root"
    constant when HOME=/root; with the slash it does not. The script must
    use the trailing-slash form (#2114)."""
    script = open("clients/linux/packaging/build-appimage.sh").read()
    assert '-e "$HOME/"' in script and '-e "$ROOT/"' in script
    atspi = tmp_path / "client"
    atspi.write_bytes(b"\x00/org/a11y/atspi/accessible/root\x00")
    under_root = tmp_path / "real_path"
    under_root.write_bytes(b"\x00/root/.config/freefall\x00")
    # the script's own pattern shape: HOME=/root -> "/root/"
    without_slash = subprocess.run(
        ["grep", "-rlF", "--binary-files=text", "-e", "/root/", str(tmp_path)],
        capture_output=True, text=True,
    )
    assert str(under_root) in without_slash.stdout
    assert str(atspi) not in without_slash.stdout
