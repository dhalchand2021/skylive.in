# Issue #2072 — Catalog 16 MB limit checked after the whole body is downloaded

- Upstream: https://github.com/walidboulanouar/freefall/issues/2072
- Status: **fixed on this branch**

## Verdict

Confirmed: `catalog.fetch` did `resp = c.get(url)` (full body in
memory) and only then checked the 16 MB cap - a 17 MB mock raised
CatalogError after materializing everything; no content-length precheck.

Fixed on this branch (commit `6e687e2`): the fetch streams - a declared
content-length over the cap is refused before the body, and a
lying/chunked response stops the moment accumulated bytes pass MAX_BYTES
(then the usual not-JSON handling on the bytes read so far). Tests:
`tests/test_catalog_writes.py::test_a_declared_oversize_catalog_is_refused_before_reading_it`
and `::test_a_streaming_oversize_catalog_stops_reading_at_the_cap`
(asserts the stream was not pulled past cap + one chunk).

## Response draft

Fixed as suggested: content-length precheck plus streaming with an
abort at the cap - the limit now bounds memory instead of only judging
it. A hostile or misconfigured base URL can burn at most 16 MB + one
chunk before CatalogError. Thanks for the mock-transport repro; the
byte-count assertion pins the actual bound.
