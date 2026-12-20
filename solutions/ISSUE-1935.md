# Issue #1935 — speech-model install fails for parakeet:v3 and canary:180m-flash — pinned HF revisions return 404

- Upstream: https://github.com/walidboulanouar/freefall/issues/1935
- Status: **partially fixed**

## Verdict

Both pinned Hugging Face revisions 404'd (istupakov repos rewritten
2026-12-17): parakeet:v3 and canary:180m-flash.

- parakeet:v3: FIXED on this branch (commit `bc5a5dc`) - pin moved to
  the surviving revision `676e7dfc730a954fba4463b3c03611ab513fa273`
  and a 404 now says the model's files moved upstream instead of
  'check your connection'.
- canary:180m-flash: still pinned to `a9b578f...` (404). Re-pin needs
  the repo's current revision; huggingface.co became unreachable from
  this environment mid-sweep (SSL failure), so the canary pin could not
  be verified or updated yet.

The checksum-rewrite concern from #1959 applies to whichever revision
ends up pinned: the pinned sha256s must be recomputed from that
revision's files.

## Response draft

parakeet:v3 installs again (new pin + a 404 message that names the real
cause). canary:180m-flash is next: I will re-pin it to the current
revision with freshly computed checksums as soon as huggingface.co is
reachable again - the network dropped mid-investigation. Your table of
pinned-vs-actual sha256s is exactly the verification the new pin needs;
if you would like to race me to it, the recipe is commits/main ->
resolve each file at that revision -> sha256sum.
