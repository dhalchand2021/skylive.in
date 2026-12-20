# Issue #1661 — Action-linked Evidence Selector for planner vision input

- Upstream: https://github.com/walidboulanouar/freefall/issues/1661
- Status: **triage**

## Verdict

Feature proposal: action-linked evidence selection for planner vision
input (use FrameRing, change metadata, action timing and watchers to choose
which images each turn sees, instead of plain recency). Sound direction -
the pieces exist; it's a planner-context design change with bench
measurement to prove it helps.

## Response draft

The recency-only selector is the current cost/quality trade; your
inventory of available signals (change metadata, action timing, watchers)
is the right starting point. Suggest a first PR that scores candidate
frames by 'changed since last action' only, measured against the everyday
bench - a small, provable step toward the full evidence selector.
