# Issue #1102 — docs/llms.txt Pages list is missing what-leaves-your-computer and release-notes

- Upstream: https://github.com/walidboulanouar/freefall/issues/1102
- Status: **fixed on this branch** (one of the two had already landed)

## Verdict

`what-leaves-your-computer` was already in `## Pages` (the privacy page the
issue calls the most important one). `release-notes` was still missing: the
list only had the `#whats-new` anchor on the homepage.

## Fix

One line in `docs/llms.txt`:

```
- [Release notes](https://walidboulanouar.github.io/freefall/release-notes/): every release, what changed and when.
```

placed right after the What-leaves-your-computer entry, same list style.
