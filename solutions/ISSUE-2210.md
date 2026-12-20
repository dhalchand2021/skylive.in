# ISSUE-2210: Can't open Freefall after installing

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2210
- **Status:** needs-info
- **Dates:** reported 2026-12-17 (v0.3.0)

## Summary

"Can't open Freefall after installing" — no platform, no installer, no
error text.

## What is needed

1. Platform + install method (AppImage? `.deb`? built from source?).
2. What "can't open" means: double-click does nothing / window flashes /
   terminal error.
3. The terminal output of running the binary by hand, plus
   `freefall log --jsonl | tail -40` if a log exists.

## Why this matters

"Doesn't open" splits into at least three very different failures here:
a missing runtime library (packaging), a GPU/compositor black window
(see #2179's CachyOS report), or the app starting and exiting on a
config error (which `log` names directly). Without the split, any change
would be a guess.
