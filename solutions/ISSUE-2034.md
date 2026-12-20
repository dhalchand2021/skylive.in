# Issue #2034 — macOS can reuse an element table after the list changes from complete to truncated

- Upstream: https://github.com/walidboulanouar/freefall/issues/2034
- Status: **needs platform**

## Verdict

Elements 'unchanged' publication: the Mac publisher compares frame size
and retained entries before sending `unchanged`, but the retained table
does not remember whether more entries existed beyond the cap - so a 151st
control sorted after the retained 150 still publishes `unchanged`, and the
Python receiver (elements.py) advances the frame keeping the previous
'more not listed' flag: the prompt claims the list is complete when it is
not. Dual-sided fix (Swift publisher state + Python receiver); the Swift
half needs macOS CI to verify.

## Response draft

Good catch on a real completeness lie in the element table. The fix has
to live mostly on the publish side: the unchanged decision must include
the truncation state (a boolean 'was capped' computed when the table is
built), so gaining a 151st entry flips it to changed even when the
retained 150 are identical. The Python receiver can then trust `unchanged`
as 'same AND same truncation'. Your replay table is the regression test -
both directions (cap gained, cap lost). Happy to take the Python half if
someone lands the Swift field.
