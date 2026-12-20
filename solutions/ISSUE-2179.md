# ISSUE-2179: [bug] Black screen with cursor but no controls (CachyOS, Wayland)

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2179
- **Status:** needs-platform
- **Dates:** reported 2026-12-17 (v0.3.0)

## Summary

On CachyOS (Arch-based) under Wayland, Freefall shows a black screen with
a visible cursor but none of the controls; other distros on the same
setup were fine per the reporter's comparison.

## Findings

CachyOS ships a different default graphics/compositor stack (and its own
kernel tuning); a black window with a drawn cursor but no widgets is the
signature of the GTK surface compositing without painting children —
usually a renderer/backend mismatch (GL vs cairo) that a different
mesa/vulkan-driver set on other distros does not hit.

## Status: needs-platform

No CachyOS/Wayland box here; the failure is in the graphics stack before
any Freefall logic runs.

## Next

Two env probes on the reporter's machine: `GDK_BACKEND=wayland
./Freefall` vs `GDK_BACKEND=x11 ./Freefall` (does either paint?), and
`GTK_DEBUG=interactive` / `GDK_GL=software` (does the software renderer
show the controls?). Whichever flips it points at the driver class to
work around in packaging (the AppImage could force a backend).
