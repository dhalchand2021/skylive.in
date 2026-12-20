# Issue #776 — CASK: brew install not working, attempts non-existing repository

- Upstream: https://github.com/walidboulanouar/freefall/issues/776
- Status: **triage**

## Verdict

Packaging support report: `brew tap walidboulanouar/freefall` clones
`walidboulanouar/homebrew-freefall`, which does not exist (404), so the
documented cask path fails. The fix is upstream account/repo work (create
the tap repo or repoint the docs); the DMG/install.sh paths are unaffected.
No code change possible in this repository.

## Response draft

The tap repository `walidboulanouar/homebrew-freefall` was never created,
so brew can't clone it. Until it exists, install from the signed DMG or
`scripts/install.sh`. Maintainer action: either create the empty tap repo
(the cask can live there) or update the README's brew section to the DMG
link.
