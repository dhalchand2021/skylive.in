# Issue #967 — Linux Wayland (Hyprland): AppImage exits with "error: no frame from the compositor yet" after selecting full screen

- Upstream: https://github.com/walidboulanouar/freefall/issues/967
- Status: **needs platform**

## Verdict

Linux client bug (Rust): Hyprland (Omarchy) AppImage fails with 'no frame
from the compositor yet' after selecting full screen; portal/PipeWire path
as in #848 (GNOME) and #820 (portal app id). Needs that compositor + cargo
to diagnose.

## Response draft

Hyprland + xdg-desktop-portal-hyprland has known ScreenCast quirks (the
picker grants, but the stream node needs the right cursor/fractional-scale
flags). A portal debug log (`G_MESSAGES_DEBUG=xdg-desktop-portal` during a
run) would show where it stalls - please attach it and we'll dedupe with
#848.
