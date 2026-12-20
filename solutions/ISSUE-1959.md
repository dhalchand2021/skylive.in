# Issue #1959 — v0.3.0: parakeet:v3 and canary:180m-flash downloads fail (pinned revisions 404, Parakeet SHA-256 pins don't match)

- Upstream: https://github.com/walidboulanouar/freefall/issues/1959
- Status: **partially fixed**

## Verdict

Same root cause as #1935 with extra evidence: parakeet and canary pins
404, and the parakeet checksums pinned in the code do not match the files
on `main` (config 7bca5613 vs eaab5200, etc.).

- parakeet:v3: pin already moved to a surviving revision on this branch
  (commit `bc5a5dc`, `676e7dfc...`); whether that revision's files match
  the pinned sha256s must be re-verified against its files (the repo
  history was rewritten once, so the checksums may need recomputing too).
- canary:180m-flash: still 404; huggingface.co became unreachable from
  this environment mid-sweep, so neither re-pin nor checksum recompute
  could finish.

Your pinned-vs-actual table is the verification checklist for the
follow-up.

## Response draft

The diagnosis is complete and matches #1935; the follow-up is
mechanical once huggingface.co answers again: pick the current revision
of each repo, resolve every file at that revision, recompute sha256 and
update both the revision and the checksum table in one commit, then run
the speech install path against it. Your table shows exactly which
checksums moved - I will treat 'files resolve AND checksums match the
pin' as the definition of done.
