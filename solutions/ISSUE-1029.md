# Issue #1029 — Attribution/license issue: 0X-42/open-skydive removes "Freefall contributors" from LICENSE

- Upstream: https://github.com/walidboulanouar/freefall/issues/1029
- Status: **triage**

## Verdict

Attribution/legal report: a fork (0X-42/open-skydive) replaced history
with an orphan root commit and stripped 'Freefall contributors' from the
LICENSE while keeping ~85% of the code. Licensing enforcement is the
upstream maintainer's call (DMCA/notice to GitHub), not something a code
change in this repository can fix.

## Response draft

If the fork keeps the LICENSE text but removed copyright lines, that's a
LICENSE-modification issue GitHub can act on; the upstream maintainer would
need to send the notice (this account can't act on their behalf). The
analysis here is solid evidence: orphan commit, line-match percentages, and
the exact LICENSE diff.
