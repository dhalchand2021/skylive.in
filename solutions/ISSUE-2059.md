# Issue #2059 — Parakeet v3 and Canary downloads fail: pinned Hugging Face revisions return 404

- Upstream: https://github.com/walidboulanouar/freefall/issues/2059
- Status: **partially fixed**

## Verdict

Third report of the istupakov pin 404s (parakeet:v3 and
canary:180m-flash), with the curl evidence.

- parakeet:v3: fixed on this branch (commit `bc5a5dc`) - re-pinned to a
  surviving revision; a 404 now names the real cause instead of 'check
  your connection'.
- canary:180m-flash: still pinned to a deleted revision; huggingface.co
  became unreachable from this environment mid-sweep, so the re-pin and
  checksum recompute are pending (same plan as #1935/#1959).

Whisper pins were fine, as reported.

## Response draft

Same as #1935/#1959: parakeet installs again, canary is next the moment
huggingface.co answers - the recipe is pinned revision + freshly
computed sha256 for every file, verified by a real install. Three
independent reports of the same 404s shows how visible the breakage is;
thanks for the curl one-liner, it is the check I run for the new pin.
