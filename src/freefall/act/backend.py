"""Choose the OS input backend: dry-run records events, live posts them."""

from __future__ import annotations

import sys

from .quartz import DryRunBackend


def live_backend():
    if sys.platform == "win32":
        from .windows import WindowsBackend

        return WindowsBackend()
    if sys.platform != "darwin":
        # Headless hosts plan in dry-run and let the host
        # agent perform approved input through its own tools.
        raise RuntimeError(
            f"live input injection is not available on {sys.platform}; use dry-run with the glimpse backend"
        )
    from .quartz import QuartzBackend

    return QuartzBackend()


def make_input_backend(live: bool):
    return live_backend() if live else DryRunBackend()
