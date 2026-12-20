# Issue #2470 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2470
- Status: **already fixed**

## Verdict

The failure the reporter hit on v0.3.0 - `Download failed
(HTTPStatusError). Check your connection and try again.` - is two problems,
and this branch already carries fixes for both:

- The pinned Hugging Face revision for `parakeet:v3`
  (`istupakov/parakeet-tdt-0.6b-v3-onnx`) had moved upstream; the tree here
  pins `676e7dfc730a954fba4463b3c03611ab513fa273`, the same revision upstream
  PR #2430 switches to.
- A 404 now gets its own message - "this model's files moved upstream (the
  pinned revision is gone). Try a later Freefall release." - instead of the
  generic connection hint, so a vanished revision never reads as a network
  problem (the #1720 fix in src/freefall/audio/local_speech.py). Every file
  is still hash-checked, so a wrong file never looks installed.

Upstream PR #2430 carries the same revision bump and a per-file HTTP status
in the error text; no code change was needed here.

## Response draft

Already fixed on this branch: the download pins the current revision of the
Parakeet v3 repo (the same one PR #2430 moves to) and a vanished revision
now reports "the pinned revision is gone" instead of a generic connection
error, with every file still hash-checked. Reinstalling with a recent build
should get past the 404.
