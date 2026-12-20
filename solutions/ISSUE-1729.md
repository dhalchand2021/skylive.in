# Issue #1729 — Linux: --max-width 7680 can leave the brain without a frame on a 7680×2160 display

- Upstream: https://github.com/walidboulanouar/freefall/issues/1729
- Status: **needs platform**

## Verdict

Linux: `--max-width 7680` on a 7680x2160 display can leave the brain with
no frame (`bad_event: Invalid event or busy session` per screenshot) - the
client's fit_width/jpeg path produces something the server rejects at that
extreme. Rust client; the reporter has an offline repro through fit_width,
but landing it needs cargo.

## Response draft

A width equal to the full ultrawide span likely hits an edge in
fit_width/jpeg (scale rounding or buffer size) that the server's event
validation then rejects. Your offline repro through fit_width is the right
test harness; a Linux contributor with cargo can add it as a regression
test and fix the scale path.
