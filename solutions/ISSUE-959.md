# Issue #959 — Discussion: plan and act while the user is still speaking (app sessions)

- Upstream: https://github.com/walidboulanouar/freefall/issues/959
- Status: **triage**

## Verdict

Discussion thread: start planning while the user is still speaking
(overlap transcription with the first plan step). Interesting pipeline
design (partial-transcript planning, cancellation on correction) -
maintainer discussion, no defect.

## Response draft

Overlapping listen + plan would cut the perceived wait a lot. The design
questions are when a partial transcript is safe to plan on (negations come
late - see #1017) and how to cancel in-flight plans when the final text
differs. Happy to think through a first-cut protocol if the maintainer
wants to take this direction.
