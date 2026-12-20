# Issue #2280 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2280
- Status: **fixed on this fork**

## Verdict

safety/acting.py's contract says a crashed or killed holder lets go of the
lock "at once", but Windows msvcrt.locking releases a moment after the
holder process actually dies, so
tests/test_acting_lock.py::test_another_process_holds_it_until_it_dies -
which kills the holder and immediately expects success - fails on a clean
Windows checkout.

Fixed: the test now polls for the lock with a bounded 5-second deadline
after holder.kill() instead of assuming the release is synchronous, which
matches the OS behaviour without weakening the assertion (the lock must
still be held while the holder lives, and must become acquirable after it
dies).

## Response draft

Fixed on this fork - the test now waits out the OS release instead of racing it.
