"""Choose the OS input backend: dry-run records events, live posts them."""

from __future__ import annotations

import sys

from .quartz import DryRunBackend

INPUT_BACKENDS = ("auto", "native", "cua-driver")


def live_backend(prefer: str = "auto", **kwargs):
    mode = (prefer or "auto").strip().lower()
    if mode == "cua-driver":
        from .cua_driver import CuaDriverBackend

        return CuaDriverBackend(**kwargs)
    if mode not in ("auto", "native"):
        raise ValueError(f"unknown input backend {prefer!r}; choose auto, native or cua-driver")
    if sys.platform == "win32":
        from .windows import WindowsBackend

        return WindowsBackend()
    from .quartz import QuartzBackend

    return QuartzBackend()


def make_input_backend(live: bool, prefer: str = "auto", **kwargs):
    mode = (prefer or "auto").strip().lower()
    if mode not in INPUT_BACKENDS:
        raise ValueError(f"unknown input backend {prefer!r}; choose auto, native or cua-driver")
    if not live:
        return DryRunBackend()
    if mode == "auto" and not kwargs:
        return live_backend()
    return live_backend(mode, **kwargs)
