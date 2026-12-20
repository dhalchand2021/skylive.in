# Issue #1495 — Linux Wayland (niri): link fails with "no more input formats" because the format offer has no Video:modifier; DMA-BUF frames are never read

- Upstream: https://github.com/walidboulanouar/freefall/issues/1495
- Status: **needs platform**

## Verdict

Linux/niri capture failure: the portal's format offer carries no
Video:modifier, so the link fails with 'no more input formats' and DMA-BUF
frames are never read - same capture family as #967/#1185/#1259. Fix in
the Linux client's pipewire format negotiation; needs cargo + niri to
verify.

## Response draft

Same family as the other portal issues: the format negotiation must
accept the modifier-less (or implicit-modifier) DMA-BUF candidates niri
offers instead of demanding an explicit Video:modifier. A Linux contributor
with cargo on niri can land it; your log line ('no more input formats')
is the regression assertion to keep.
