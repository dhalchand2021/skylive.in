# Issue #2392 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2392
- Status: **triage**

## Verdict

Background mode on Hyprland fails before any action: the GlobalShortcuts
session registers with an empty trigger because
xdg-desktop-portal-hyprland logs `unknown shortcut data type
preferred_trigger`, and `bound_trigger()` (clients/linux/src/monitor.rs)
correctly refuses to proceed when no key is actually bound - so the brain
stops with "the compositor bound no keys to the stop shortcut".

The reporter confirmed the root cause upstream: hyprwm/
xdg-desktop-portal-hyprland#312, where the maintainer answered "no" to
honouring `preferred_trigger` (keybinds belong in Hyprland's own config)
and the issue remains open with no fix. So the current handshake cannot
succeed on Hyprland no matter what Freefall sends; the paths are an
upstream change, or a client-side fallback (a documented static keybind
the user adds to their Hyprland config, if the global-shortcuts protocol
can recognise a pre-existing compositor binding for the app id) - a
product decision. The cheap immediate follow-up is an error message that
points at hyprwm#312 instead of only stating the symptom.

## Response draft

Root cause confirmed on both sides: the portal drops preferred_trigger (hyprwm/xdg-desktop-portal-hyprland#312, maintainer says no) and bound_trigger correctly refuses an empty bind, so Background/Drive cannot complete the stop-shortcut handshake on Hyprland today. This is a design fork - an upstream change, or a fallback to a user-configured static keybind - so it stays triage; the immediate improvement we can take is an error that points at #312. Thanks for the thorough diagnosis and the offer to test.
