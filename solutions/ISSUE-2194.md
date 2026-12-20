# ISSUE-2194: [bug] ChatGPT provider fails on Windows: `ownership_issue()` rejects `os.getuid()` and discovery misses `codex.cmd`

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2194
- **Status:** fixed
- **Dates:** reported 2026-12-17 (v0.3.0), fix here same day

## Summary

Two Windows gaps: (1) `ownership_issue()` used to refuse every platform
without `os.getuid()` — including Windows — so `find_codex` returned None
with "ownership checks are unavailable"; (2) discovery looked for `codex`
and `codex.exe`, while npm on Windows installs **`codex.cmd`**.

## Findings

Part (1) was already closed by the `#282` work in this branch:
`ownership_issue` now returns None on `nt` (the native owner check
`_windows_owner_ok` — SIDs for the user, SYSTEM and Administrators — does
the job), and `_safe_owner` branches to it before ever touching
`os.getuid()`. Part (2) was still open.

## Fix (here)

`_codex_names()` — the single source of launcher names — returns
`("codex", "codex.exe", "codex.cmd")` on Windows, and the discovery loop
uses it. Trust still applies to `codex.cmd` exactly as to the others
(absolute path, owner SID, mode), so adding the name widens *discovery*,
not the trust surface.

## For the reporter

Your setup (account-owned launcher with Full Control for you, SYSTEM and
Administrators) is precisely what `_windows_owner_ok` accepts — this
branch should now find it.
