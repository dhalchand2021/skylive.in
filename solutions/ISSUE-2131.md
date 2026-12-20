# ISSUE-2131: Windows voice confirm dialog does not close

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2131
- **Status:** needs-platform
- **Dates:** reported 2026-12-16 (v0.3.0)

## Summary

On Windows, the voice confirmation dialog "No. — Confirm with Ctrl+Enter"
stays open; the user must close it manually with the X button, and if the
turn is dismissed first the dialog lingers too.

## Findings

A dialog that neither the confirm key nor the turn's dismissal reaches is
either (a) not subscribed to the same events on Windows, or (b) a
Windows-specific window (WS_EX_TOPMOST / focus steal) swallowing the
keystroke before the Python window proc. Nothing platform-specific about
the dialog's lifecycle shows up in the shared `ui/` layer.

## Status: needs-platform

No Windows box (or cross-compiled runtime) in this sandbox — the dialog
cannot be opened, so the loop cannot be reproduced or verified.

## Next

On Windows: run with a console and press Ctrl+Enter while the dialog is
up; check whether the key reaches `ui/window.py`'s handler at all. If it
does not, the fix is in the Windows message routing; if it does, the
handler's guard is the place. A screen recording plus `log --jsonl` tail
would settle it in one pass.
