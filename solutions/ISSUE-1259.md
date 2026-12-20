# Issue #1259 — Linux AppImage: no screen capture on Hyprland (Wayland DMA-BUF frames not handled)

- Upstream: https://github.com/walidboulanouar/freefall/issues/1259
- Status: **needs platform**

## Verdict

Linux/Hyprland capture bug: v0.2.0 AppImage gets no frames because
Wayland DMA-BUF buffers aren't handled (portal/PipeWire path, same family
as #967 and #848). Fix in the Linux client's capture path; needs cargo +
Hyprland to verify.

## Response draft

DMA-BUF frames need either explicit import (linux-dmabuf feedback) or a
conversion through the portal's shared-memory path - v0.2.0 likely only
handles the latter and Hyprland prefers the former. Same family as #967;
a fix would negotiate the buffer types and fall back to memfd when dmabuf
isn't accepted. Needs a Linux contributor with cargo on Hyprland.
