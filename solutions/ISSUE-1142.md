# Issue #1142 — Linux: Background mode can't press GTK buttons under a non-English locale

- Upstream: https://github.com/walidboulanouar/freefall/issues/1142
- Status: **unfixed — Rust client fix, needs a Rust toolchain to verify**

## Verdict

Real and well-localised: `do_action` in
`clients/linux/src/atspi_dbus.rs` matches the press-like action names from
`GetActions`, but GTK returns those names **translated** ("clicar" under
`LANG=pt_BR.UTF-8`), so nothing on the allowed list matches and the press
fails with `the element has no press action`. `GetName(index)` on the same
interface returns the untranslated name ("click") — the fix direction the
issue points at: match on `GetName` (or compare against both), not on the
localized label.

## Fix starting point

In `do_action`, for each action index from `GetActions`, call
`GetName(index)` on the same `AtspiAction` interface and match the
resulting English name against the existing allow-list; keep the localized
string only as a fallback for toolkits that do not translate `GetName`.
The issue's e2e check is `LANG=pt_BR.UTF-8 clients/linux/scripts/e2e.sh`
(needs the pt_BR locale + GTK translations installed); `LANG=C.UTF-8`
passes today, so a regression test can at least assert the code path uses
`GetName`.

## Environment note

This sandbox has no Rust toolchain (`cargo`/`rustc` absent), so the patch
cannot be compiled or tested here — recorded for the Rust-side pass.
