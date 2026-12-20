# Issue #1112 — Repo: add issue templates (bug report / feature request) encoding search-first

- Upstream: https://github.com/walidboulanouar/freefall/issues/1112
- Status: **fixed on this branch**

## Verdict

Feature request: bug-report and feature-request issue templates encoding
CONTRIBUTING's search-first rules, so new issues aren't blank.

Fixed on this branch (commit `ac8c039`): `.github/ISSUE_TEMPLATE/` now
contains `bug_report.yml`, `feature_request.yml` and `config.yml`
(blank_issues_enabled with the search-first guidance). Verified present in
the tree; the PR template the issue mentions already existed.

## Response draft

Done - the repo now has structured issue templates: bug report (what
happened / expected / steps / platform / provider / searched-first
checkbox), feature request (problem / proposal), and a config that points
people at search before filing. Thanks for spelling out the field list; it
matches what triage actually needs.
