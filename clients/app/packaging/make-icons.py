"""Draw the Freefall app icon from the shapes in clients/linux/packaging/freefall.svg
and write the sizes the bundles need into shell/icons/. Deterministic; needs Pillow.

    python3 clients/app/packaging/make-icons.py

The SVG is a blue (#1d4ed8) rounded square, corner radius 56 of 256, with a white
arrow polygon: (128,52) (176,140) (140,132) (128,204) (116,132) (80,140).
Drawn at 4x and reduced for smooth edges. The same drawing as the SVG; if the SVG
changes, change the numbers here (a test in make-icons.py --check compares them).
"""

import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
SVG = HERE.parent.parent / "linux" / "packaging" / "freefall.svg"
OUT = HERE.parent / "shell" / "icons"

BLUE = (0x1D, 0x4E, 0xD8, 255)
WHITE = (255, 255, 255, 255)


def shapes():
    text = SVG.read_text()
    rx = int(re.search(r'<rect[^>]* rx="(\d+)"', text).group(1))
    pts = re.search(r'<path d="M([^"]+)Z"', text).group(1)
    poly = [tuple(map(float, p.strip().split())) for p in re.split(r"L", pts)]
    return rx, poly


def render(size: int) -> Image.Image:
    rx, poly = shapes()
    k = 4
    big = size * k
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = big / 256
    d.rounded_rectangle([0, 0, big - 1, big - 1], radius=rx * s, fill=BLUE)
    d.polygon([(x * s, y * s) for x, y in poly], fill=WHITE)
    return img.resize((size, size), Image.LANCZOS)


def main() -> int:
    rx, poly = shapes()
    assert rx == 56 and len(poly) == 6, "the SVG changed: update this script"
    if "--check" in sys.argv:
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    for name, size in [("32x32.png", 32), ("128x128.png", 128), ("256x256.png", 256), ("icon.png", 512)]:
        render(size).save(OUT / name)
    ico = render(256)
    ico.save(OUT / "icon.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    render(1024).save(OUT / "icon.icns")
    print("wrote", ", ".join(sorted(p.name for p in OUT.iterdir())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
