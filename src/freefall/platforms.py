"""The client's OS, from `platform` in session.create: macos, windows, linux.

It decides which keyboard the planner writes for (ctrl shortcuts on Windows
and Linux, where `cmd` is the Windows or Super key), which key combos the
safety gate treats as deleting or as plain navigation, and which shell text
it denies. Older clients can omit the platform, so their default stays
Windows on Windows and macOS elsewhere.
"""

from __future__ import annotations

import sys

PLATFORMS = ("macos", "windows", "linux")
PLATFORM_NAMES = {"macos": "macOS", "windows": "Windows", "linux": "Linux"}


def local_platform() -> str:
    """Preserve the legacy default for clients that omit their platform.

    A Linux brain may serve an older macOS client. Only a clientless
    local run knows that the host itself is the target (see own_platform).
    """
    return "windows" if sys.platform == "win32" else "macos"


def own_platform() -> str:
    """The OS of the computer this brain itself drives (a clientless local run)."""
    if sys.platform == "win32":
        return "windows"
    return "linux" if sys.platform.startswith("linux") else "macos"


def resolve_platform(platform: str | None) -> str:
    if platform is None:
        return local_platform()
    if platform not in PLATFORMS:
        raise ValueError(f"unknown platform {platform!r}")
    return platform
