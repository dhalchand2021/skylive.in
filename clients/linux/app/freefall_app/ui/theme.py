"""Colours and the style sheet, from the Mac app's Theme.swift.

GTK and libadwaita draw the controls; this sets the palette, the radii and the
few shapes they do not have. Class names stay clear of libadwaita's own.
"""

from __future__ import annotations

from gi.repository import Adw, Gdk, Gtk

# name: (light, dark)
PALETTE = {
    "canopy": ("#ff6233", "#ff7246"),
    "canopy_hi": ("#ff8f61", "#ff9c73"),
    "canopy_deep": ("#e34a1c", "#f0582b"),
    "sky": ("#5e9bff", "#7eafff"),
    "hold": ("#f2a600", "#ffbb2e"),
    "hold_deep": ("#d48a00", "#e8a010"),
    "cutaway": ("#e3365a", "#ff5577"),
    "landed": ("#1fa971", "#38c98b"),
    "ink": ("#15171c", "#f3f4f7"),
    "ink2": ("#5a606c", "#a4a9b5"),
    "ink3": ("#666c77", "#868d9a"),
    "surface": ("#ffffff", "#1d1f26"),
    "sunken": ("#f2f3f5", "#15171c"),
    "white": ("#ffffff", "#ffffff"),
}
# ink3 is darker in light mode and lighter in dark mode than on the Mac, so
# small text passes a 4.5:1 contrast (tests/test_linux_app.py checks it).

CSS = """
window.freefall { background: @surface; color: @ink; }
window.popover { background: transparent; }
window.clear { background: transparent; }
.panel { background: @surface; color: @ink; border-radius: 14px; border: 1px solid alpha(@ink, 0.12); }
.panel separator { background: alpha(@ink, 0.10); min-height: 1px; }
.pad { padding: 12px 14px; }
.brand { font-weight: 600; font-size: 15px; }
.big { font-weight: 700; font-size: 27px; letter-spacing: -0.5px; }
.headline { font-weight: 600; }
.callout { font-size: 12px; color: @ink2; }
.small { font-size: 11px; font-weight: 500; color: @ink2; }
.section { font-size: 11px; font-weight: 500; color: @ink3; }
.mono { font-family: monospace; font-size: 11px; color: @ink3; }
.dot { min-width: 6px; min-height: 6px; border-radius: 3px; background: @ink3; }
.dot.canopy { background: @canopy; }
.dot.hold { background: @hold; }
.dot.cutaway { background: @cutaway; }
.dot.landed { background: @landed; }
.tile { background: @sunken; border-radius: 10px; padding: 10px; box-shadow: none; }
.tile.hold { border: 1px solid alpha(@hold, 0.6); }
.ask { background: @sunken; border: 1px solid alpha(@ink, 0.10); border-radius: 8px; padding: 5px 8px 5px 6px; }
.ask:focus-within { border-color: alpha(@canopy, 0.6); }
.ask text { background: none; }
.mic { min-width: 28px; min-height: 28px; padding: 0; border-radius: 14px; border: 1px solid @canopy; color: @canopy;
  background: none; }
.mic.on { background: @canopy; color: white; }
.segments { background: @sunken; border-radius: 9px; padding: 2px; }
.segments button { min-height: 24px; padding: 0 4px; border-radius: 7px; background: none; box-shadow: none;
  font-size: 12px; font-weight: 400; color: @ink; }
.segments button:checked { background: @surface; font-weight: 600; box-shadow: 0 1px 2px alpha(black, 0.15); }
.segments button:disabled { color: @ink3; }
button.primary { background: linear-gradient(to bottom, @canopy_hi, @canopy); color: @on_canopy; font-weight: 600;
  border-radius: 7px; min-height: 28px; padding: 0 12px; }
button.primary:active { background: @canopy_deep; }
button.secondary { background: @surface; border: 1px solid alpha(@ink, 0.16); border-radius: 7px; min-height: 26px;
  padding: 0 12px; font-weight: 500; }
button.quiet { background: none; box-shadow: none; padding: 0; min-height: 22px; font-size: 12px; font-weight: 400;
  color: @ink2; }
button.quiet:hover { color: @ink; }
button.stop { background: @surface; border: 1px solid alpha(@ink, 0.16); border-radius: 11px; min-height: 20px;
  padding: 0 8px; font-size: 12px; font-weight: 500; }
.bubble { background: @surface; color: @ink; border-radius: 17px; border: 1px solid alpha(@ink, 0.14);
  padding: 4px 6px 4px 12px; box-shadow: 0 3px 10px alpha(black, 0.22); margin: 12px; font-size: 12px;
  font-weight: 500; }
.bubble button { min-height: 22px; }
.glyph { min-width: 16px; min-height: 16px; border-radius: 8px; font-size: 9px; font-weight: 700; }
.glyph.done, .glyph.active { background: alpha(@canopy, 0.14); color: @canopy; }
.glyph.failed { background: alpha(@cutaway, 0.14); color: @cutaway; }
.sky { background: linear-gradient(to bottom, #1c3f8f, #5e9bff 55%, #cfe3ff 85%, #ffd9c7); }
.steps { background: @sunken; border-radius: 17px; padding: 3px; }
.steps label { padding: 4px 12px; border-radius: 14px; font-weight: 500; color: @ink2; }
.steps label.current { background: @ink; color: @surface; font-weight: 600; }
"""

# Text on the orange: white at the Mac's values is 3:1, so the label is dark ink.
ON_CANOPY = "#15171c"


def dark() -> bool:
    return Adw.StyleManager.get_default().get_dark()


def rgb(name: str) -> tuple[float, float, float]:
    value = PALETTE[name][dark()]
    return tuple(int(value[i : i + 2], 16) / 255 for i in (1, 3, 5))


def style(is_dark: bool) -> str:
    colours = {name: pair[is_dark] for name, pair in PALETTE.items()}
    colours |= {"on_canopy": ON_CANOPY, "accent_bg_color": colours["canopy"], "accent_fg_color": ON_CANOPY}
    colours |= {"accent_color": colours["canopy_deep"]}
    names = "".join(f"@define-color {name} {value};\n" for name, value in colours.items())
    # Newer libadwaita reads the accent from CSS variables. GTK before 4.16 has
    # none and warns about the rule; the named colours above are enough there.
    if Gtk.check_version(4, 16, 0) is None:
        names += ":root { --accent-bg-color: @accent_bg_color; --accent-fg-color: @accent_fg_color; }\n"
    return names + CSS


def install(display: Gdk.Display) -> None:
    provider = Gtk.CssProvider()
    manager = Adw.StyleManager.get_default()

    def apply(*_args):
        provider.load_from_string(style(manager.get_dark()))

    apply()
    manager.connect("notify::dark", apply)
    Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
