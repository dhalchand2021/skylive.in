# Issue #1796 — Question: Should Python release_all report failed input releases?

- Upstream: https://github.com/walidboulanouar/freefall/issues/1796
- Status: **triage**

## Verdict

Question: should the Python executor's `release_all()` report failed
`backend.post()` releases instead of clearing HeldState first and ignoring
exceptions (PR #992 handles the Linux/Rust side)? Yes - a swallowed failed
release leaves keys logically held while the state says clean, the mirror
of what #992 fixed on Linux.

## Response draft

Yes, a Python-side fix is useful and mirrors #992: clear HeldState only
for keys whose release actually posted, and surface (at least log) the
failures so a partial release is visible. A regression test with a backend
whose post() raises on key-up would pin it. Go ahead with a PR - happy to
review.
