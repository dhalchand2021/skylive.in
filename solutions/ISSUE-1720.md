# Issue #1720 — Parakeet v3 download fails: pinned Hugging Face revision 36f28a2 no longer exists (404)

- Upstream: https://github.com/walidboulanouar/freefall/issues/1720
- Status: **fixed on this branch**

## Verdict

Confirmed: `local_speech.py` pinned
`istupakov/parakeet-tdt-0.6b-v3-onnx` at revision `36f28a2...`, which the
uploader's re-upload deleted - every file URL 404'd while the hash check
correctly rejected the new files.

Fixed on this branch (commit `bc5a5dc`):

- The pin now targets `676e7dfc730a954fba4463b3c03611ab513fa273`
  (2026-12-13), which the reporter verified still carries exactly the
  pinned sizes and SHA-256s for all four files - hash checks unchanged.
- A 404 now raises "this model's files moved upstream (the pinned revision
  is gone). Try a later Freefall release." instead of the misleading
  'check your connection'.

The reporter's fallback-revision-list/mirror suggestion remains open as
hardening.

## Response draft

Pinned to the surviving revision (676e7dfc) that still has exactly the
hashed files, and a 404 now says the files moved upstream instead of
blaming your connection. Thanks for doing the archaeology - the sizes/sha
table made the fix mechanical. The mirror-or-fallback-list hardening from
your report is a good follow-up if the uploader rewrites history again.
