"""Run from a Freefall checkout with python -m clients.windows.desktop."""

import ctypes
import sys


def launch():
    if sys.platform != "win32":
        raise SystemExit("The Freefall desktop client requires Windows.")
    try:
        from .window import main

        return main()
    except Exception as exc:
        if sys.stderr is not None:
            raise
        ctypes.windll.user32.MessageBoxW(
            None, f"{exc}\n\nSee Windows desktop in README.md for setup commands.", "Freefall startup", 0x10
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(launch())
