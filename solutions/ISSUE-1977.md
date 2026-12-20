# Issue #1977 — Freefall v0.3.0: PipeWire capture fails on Pop!_OS COSMIC Wayland with "no more output formats"

- Upstream: https://github.com/walidboulanouar/freefall/issues/1977
- Status: **needs platform**

## Verdict

Pop!_OS 24.04 COSMIC Wayland: 'pipewire: the capture stream failed (no
more output formats)' - the COSMIC portal's format negotiation differs
from GNOME/KDE's; GStreamer elements are present. Linux Rust client
needs cargo to iterate against xdg-desktop-portal-cosmic.

## Response draft

Same family as #1853/#1495 - portal-specific negotiation. The COSMIC
portal is stricter about the format set it accepts, so the client should
offer the intersection the portal advertises (read the portal's
formats/fourcc list instead of assuming RGB/BGRX) and log the offered vs
requested sets on failure, which turns this from a mystery into a diff.
A Linux contributor with cargo can iterate live against COSMIC; your
journal snippet is the starting trace.
