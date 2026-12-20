# Issue #1374 — A delayed Live disconnect reports an old error after a same-provider retry stops or fails

- Upstream: https://github.com/walidboulanouar/freefall/issues/1374
- Status: **triage**

## Verdict

Race in the Live disconnect path on main 9f629e4: a client that already
stopped Live can receive a second, stale 'live session closed' error after
a same-provider retry stops or fails - the old disconnect's error is
delivered to the new session's waiter. The repro is precise but the fix is
an async error-ordering change in the brain's live session management;
needs the reporter's exact event sequence (or a synthetic repro test) to
land safely.

## Response draft

Good catch on the stale-error ordering: the fix is to tag each live
session's errors with its own generation/id and drop ones from a closed
generation before they reach the UI. If you can turn your repro into an
offline test (fake provider, two sessions, delayed close), that's the PR -
happy to review the tagging approach.
