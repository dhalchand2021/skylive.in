# Issue #2251 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2251
- Status: **fixed on this fork**

## Verdict

providers/gemini_computer_use.py read both scroll magnitude keys the same
way and pushed the value through denormalize_magnitude, which is documented
as mapping a 0-999 grid into screenshot pixels (gemini_computer_use.py:103).
magnitude_in_pixels is a pixel count - the reporter measured values past
999, which the grid mapping clamps - so every scroll from the Gemini API
was rescaled from the wrong space.

Fixed: magnitude_in_pixels is now taken as pixels (validated, clamped to
the axis the way Chrome clamps a scroll to its viewport) and only the
grid-shaped magnitude key still goes through denormalize_magnitude. The
four scroll expectations in tests/test_gemini_providers.py were updated to
the pixel values. Commit in this branch.

## Response draft

Fixed on this fork - the pixel/grid split now follows the field names; a follow-up could confirm whether Gemini's pixels are CSS or device pixels (the provider has no viewport width to convert with).
