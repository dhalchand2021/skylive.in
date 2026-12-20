# Issue #1775 — Don't publish a tag release while CI on the tagged commit is red (v0.3.0 went out with 10 failing tests)

- Upstream: https://github.com/walidboulanouar/freefall/issues/1775
- Status: **triage**

## Verdict

Release-process issue: v0.3.0 was published while CI on the tagged commit
was red (10 failing tests across macos/ubuntu/windows/leak-scan). Process
gate for the maintainer: releases should require green CI on the exact
commit - a workflow condition on the release job, not a code defect in the
product.

## Response draft

Strongly agree: a release tag should be cut only from a green commit.
Concrete suggestion for the release workflow: `needs: [ci]` plus an `if:
needs.ci.result == 'success'` on the publish job, and prefer tagging the
commit CI actually ran on (re-run if it was queued). Happy to draft the
workflow change.
