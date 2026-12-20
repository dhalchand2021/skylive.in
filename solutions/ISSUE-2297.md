# Issue #2297 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2297
- Status: **needs a platform**

## Verdict

Linux/Wayland: Background mode fails on Hyprland with "An app id is
required" (CachyOS AppImage, xdg-desktop-portal-hyprland 1.5.0). Capture
via the portal needs an application identifier on this compositor, which is
a Linux client/packaging concern (the AppImage does not supply one in a
form Hyprland accepts).

The brain and connection work; the failing piece is the Linux capture
backend, which needs a Wayland/Hyprland machine to develop and verify.

## Response draft

Needs the Linux/Wayland platform - the fix likely lives in the Linux client's portal interaction (setting the window/app identifier the compositor requires); not verifiable from this Python-only environment.
