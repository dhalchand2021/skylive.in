# Issue #1726 — macOS: element tree (ax.elements) is silently coupled to Private mode — Background-mode users get blind pixel-clicks with no signal

- Upstream: https://github.com/walidboulanouar/freefall/issues/1726
- Status: **triage**

## Verdict

Design issue: the element table (`ax.elements`) is only accepted from
Private-mode clients, so Background-mode users get blind pixel-clicks with
`elements: 0` and no signal in the UI. The coupling is deliberate (elements
reveal app structure; Private is the opt-in) but the discoverability gap is
real - the planner just guesses instead of saying why.

## Response draft

The coupling may be right, but silence is not: when the planner has no
element table in Background, the reply/context should say 'no element
table: Background mode, pixel targets only' so the model (and the user)
knows why clicks miss. Longer term, a Privacy-mode-adjacent toggle for
'elements without Private' would need a threat model - worth a design note
on #165. The one-line context hint is a good first PR.
