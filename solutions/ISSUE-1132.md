# Issue #1132 — Check local documentation links in pytest

- Upstream: https://github.com/walidboulanouar/freefall/issues/1132
- Status: **triage — contributor claimed the test, page content belongs to the docs PRs**

## Verdict

A good fit for the offline suite: resolve links from the HTML pages,
`sitemap.xml` and `llms.txt` against files under `docs/` and fail with the
source plus the broken URL — no network. It would have caught the two gaps
this branch just fixed (#1086 sitemap, #1102 llms.txt) and the 404 the
issue found (`release-notes/` has a versioned `.md` but no `index.html`).

The reporter explicitly takes the test ("I'll put together the test here")
and leaves page content to the docs PRs, so the split is already agreed.
Related landed work: #1086, #1102.
