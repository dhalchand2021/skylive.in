# Issue #1086 — sitemap.xml is missing published pages

- Upstream: https://github.com/walidboulanouar/freefall/issues/1086
- Status: **fixed on this branch** (page names from the issue have since been renamed)

## Verdict

Still real: `docs/sitemap.xml` listed 5 URLs while `docs/` published more
pages. The four pages the issue names now exist under new slugs, and none
of them was in the sitemap:

| issue's name | current page |
|---|---|
| `/best-open-source-computer-use-agent/` | `/best-openai-skydive-alternatives/` |
| `/vs-skydive/` | `/freefall-vs-openai-skydive/` |
| `/vs-opensky/` | `/freefall-vs-opensky/` |
| `/release-notes/` | `/release-notes/` (unchanged) |

(`what-leaves-your-computer` had already been added since the issue.)

## Fix

Added the four current URLs to `docs/sitemap.xml` in the file's existing
single-line `<url><loc>…</loc><lastmod>…</lastmod></url>` style. The result
parses as valid XML.
