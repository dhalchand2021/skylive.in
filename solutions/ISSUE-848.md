# Issue #848 — Linux: screen capture fails on Kali GNOME Wayland with “no frame from the compositor yet.....

- Upstream: https://github.com/walidboulanouar/freefall/issues/848
- Status: **needs platform**

## Verdict

Linux/GNOME Wayland bug: official AppImage fails screen capture with 'no
frame from the compositor yet' on Kali GNOME (checksum verified). Same
symptom family as #967 (Hyprland) and #820 (GNOME portal app id) - the
xdg-desktop-portal ScreenCast path; needs a Wayland session + cargo to
diagnose per-compositor.

## Response draft

Same family as #967/#820: the portal flow isn't producing a PipeWire
stream on your compositor. Two things would pin it down: the output of
`xdg-desktop-portal` in a journal while starting a run, and whether other
portal apps (e.g. GNOME Screenshot) can share the screen. We'll dedupe
against #967 once we know which portal version Kali ships.
