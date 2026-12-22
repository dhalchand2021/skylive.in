"""`python3 -m freefall_app`, with the distribution's Python."""

import shutil
import subprocess
import sys

MISSING = """Freefall's app needs GTK 4, libadwaita 1.4 and PyGObject from your distribution:
  Debian, Ubuntu   sudo apt install python3-gi python3-gi-cairo gir1.2-adw-1
  Fedora           sudo dnf install python3-gobject libadwaita
  Arch             sudo pacman -S python-gobject python-cairo libadwaita
  openSUSE         sudo zypper install python3-gobject python3-gobject-cairo typelib-1_0-Adw-1
The terminal client works without them: freefall client --help"""


# What can show a message when GTK cannot. The first one installed is used.
DIALOGS = (
    ["zenity", "--error", "--no-markup", "--text"],
    ["kdialog", "--error"],
    ["xmessage"],
    ["notify-send", "Freefall"],
)


def tell(text: str) -> None:
    """On the terminal, or in a dialog when the app was opened without one."""
    print(text, file=sys.stderr)
    dialog = next((d for d in DIALOGS if shutil.which(d[0])), None)
    if dialog and not sys.stderr.isatty():
        subprocess.run([*dialog, text], check=False)


def main() -> int:
    try:
        from .application import Application
    except (ImportError, ValueError) as why:
        tell(f"{MISSING}\n({why})")
        return 1
    return Application().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
