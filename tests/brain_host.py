"""Run the brain's host-dependent parts as on one OS, whatever OS runs the tests.

Use as_brain_host to pin both the key names and the default platform for
older clients. For example, "delete" means forward delete on a Windows
brain. When the client and brain run on different systems, set the client
platform separately so the test exercises that combination on any runner.
"""

from __future__ import annotations

import sys
import types

# What sys.platform says on each OS the brain runs on.
SYS_PLATFORM = {"macos": "darwin", "windows": "win32", "linux": "linux"}

# The host the running test chose with as_brain_host; None: the machine's own.
HOST: str | None = None


def as_brain_host(monkeypatch, platform: str) -> None:
    """Make the brain read key names and its own OS as on `platform`."""
    import freefall.act.keys as keys
    import freefall.brain.prompt as prompt
    import freefall.platforms as platforms

    name = SYS_PLATFORM[platform]
    monkeypatch.setattr(sys.modules[__name__], "HOST", platform)
    own = "windows" if name == "win32" else "macos"  # as platforms.local_platform decides
    monkeypatch.setattr(keys, "sys", types.SimpleNamespace(platform=name))
    monkeypatch.setattr(platforms, "local_platform", lambda: own)
    monkeypatch.setattr(platforms, "own_platform", lambda: platform)
    monkeypatch.setattr(prompt, "local_platform", lambda: own)  # imported by name there


def pinned() -> bool:
    """Does the brain read key names like a chosen OS rather than the one
    running the test (as_brain_host, or a test's own sys for act/keys.py)?"""
    import freefall.act.keys as keys

    return keys.sys is not sys


def reads_windows_keys() -> bool:
    """Does the brain read key names like a Windows brain right now?"""
    import freefall.act.keys as keys

    return keys.sys.platform == "win32"
