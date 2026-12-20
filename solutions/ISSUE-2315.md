# Issue #2315 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2315
- Status: **fixed on this fork**

## Verdict

The everyday bench case open-calculator-and-add scripted type "2+2=",
which settles the Calculator display to 4 - but the reporter showed the
real-world form type "2+4" leaves 4 on screen with the result still
pending, and the scorer's display-4 rule passed it as Correct: an
unfinished calculation scored as done.

Fixed: the calculator scorer now checks Calculator's input state before the
display rule - pending input fails with a reason mentioning the pending
expression - while the settled (2+2=) and split (2+ then 2=) forms still
pass. Control test:
test_the_calculator_case_fails_while_an_expression_is_pending in
tests/bench/everyday_requests/test_everyday_requests.py rebuilds the case
with type "2+4" and asserts the decline.

## Response draft

Fixed on this fork - the bench now distinguishes a settled result from a pending one.
