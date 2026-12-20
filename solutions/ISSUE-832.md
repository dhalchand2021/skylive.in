# Issue #832 — macOS feedback: "open XXX" fails instead of falling back to browser, and non-streaming models have high latency / low success rate

- Upstream: https://github.com/walidboulanouar/freefall/issues/832
- Status: **triage**

## Verdict

Two macOS UX proposals: (1) `open XXX` should fall back to the browser when
no native app matches (today the task just fails); (2) non-streaming models
show high latency / low success. (1) is an app/brain action-design change;
(2) is provider tuning. Both are roadmap items requiring macOS to verify;
no defect in the current contract (the planner chose 'open app', the app
correctly reported no match).

## Response draft

Both fair: (1) an `open` fallback - try the app, else hand the URL to the
default browser - would make the common case succeed; worth defining when
the planner may guess a URL vs ask. (2) Non-streaming latency is mostly the
chosen endpoint; streaming models or a longer per-step timeout address it.
Neither is a bug in the current design - suggest tracking both on #165.
