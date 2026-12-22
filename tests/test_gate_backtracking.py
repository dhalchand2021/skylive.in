"""The deny patterns stay linear on adversarial input (review of #321).

Every prefix with every unit of clients/brain/gate/tests/fixtures/backtracking.json
(pieces of each alternative of the deny patterns) is repeated n times and to
the 2,000-character `type` cap. A search must not grow faster than linear and
must finish in a few ms at the cap. clients/brain/gate/tests/backtracking.rs
runs the same list on the Rust engine.
"""

import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

from freefall.safety import gate as g

DATA = json.loads(
    (Path(__file__).resolve().parents[1] / "clients/brain/gate/tests/fixtures/backtracking.json").read_text(
        encoding="utf-8"
    )
)
CHECKS = {
    "deny": lambda t: g.DENY_TEXT.search(g.normalize_for_deny(t)),
    "windows": g.windows_deny,
    "windows_ask": g.windows_asks,
}
# Below this a timing is mostly noise, so growth is not judged on it.
FLOOR_MS = 0.5
# Linear growth doubles the time when the input doubles; quadratic is 4x.
MAX_RATIO = 3.0
# Python 3.11 to 3.13 on an M-series Mac: the slowest unit takes about 2.5 ms.
CAP_MS = 10.0
# A search this slow at a small size is exponential: fail before larger ones.
ABORT_MS = 200.0


# The search is timed in CPU time, not wall-clock time. On a shared runner the
# wall clock also counts the time the process spent waiting to be scheduled, so
# one of two texts can be charged for another job's work and look like growth:
# a linear pattern then reports 0.4 -> 3.0 ms with nothing quadratic in it. CPU
# time is the work the search itself did, which is what linear growth is about.
def _ms(check, text: str, runs: int = 5, clock=time.process_time) -> float:
    """Milliseconds per call, best of `runs` single timings.

    A single call can be shorter than one tick of the clock (process_time moves
    in 15.6 ms steps on Windows), and a timing of 0 says nothing about growth.
    A sample that reads 0 is re-taken as one batch of `runs` calls divided by
    `runs`, and the batch grows until the clock moves, so a short sample is
    measured rather than reported as free."""
    best = float("inf")
    for _ in range(runs):
        start = clock()
        check(text)
        best = min(best, clock() - start)
    if best > 0:
        return best * 1000
    calls = runs
    for _ in range(6):
        start = clock()
        for _ in range(calls):
            check(text)
        took = clock() - start
        if took > 0:
            return took * 1000 / calls
        calls *= 4
    return 0.0


# Best-of runs for each try: a pair or a cap time fails only when every try
# fails (other work on the machine makes single timings noisy).
TRIES = (5, 15, 31)


def _grows(check, small: str, big: str, clock=time.process_time):
    """The two timings when the bigger text grows faster than linear on every try."""
    last = None
    for runs in TRIES:
        s, b = _ms(check, small, runs, clock), _ms(check, big, runs, clock)
        if not (b > FLOOR_MS and b > MAX_RATIO * max(s, FLOOR_MS / 2)):
            return None
        last = (s, b)
    return last


def _whole(prefix: str, unit: str, length: int) -> str:
    """The prefix and as many whole units as fit in length characters (a cut
    unit can end in a match, which answers early and hides the growth)."""
    return prefix + unit * max(1, (length - len(prefix)) // len(unit))


# Python cannot interrupt a running regex, so the sweep runs in a child
# process. The child says "ready" once it has imported the gate (a cold start
# on a CI runner takes seconds and is not a case), names each case before it
# starts and times it itself: a case over CASE_S fails with its time. A case
# that never answers is exponential: after STALL_S of silence the test stops
# the child and fails with that case. Labels are ASCII (`!a`), so the pipe's
# encoding cannot crash the child (Windows writes pipes in the ANSI code page).
STARTUP_S = 120.0
CASE_S = 10.0
STALL_S = 120.0


def _sweep(say) -> None:
    say("ready")
    for prefix in DATA["prefixes"]:
        for unit in DATA["units"]:
            for name, check in CHECKS.items():
                label = f"{name} {prefix!a} + {unit!a}"
                say(f"case {label}")
                # Wall clock, deliberately: this is how long the case took,
                # including any time the process was not running, and it is the
                # timeout that stops a case the search never returns from.
                start = time.perf_counter()
                # Best of three: one reading taken while the CPU was busy with
                # another job is not an exponential search.
                aborted = next((n for n in DATA["sizes"] if _ms(check, prefix + unit * n, 3) > ABORT_MS), None)
                if aborted is not None:
                    say(f"slow {label} x {aborted}: over {ABORT_MS} ms")
                    continue
                small_n, big_n = DATA["sizes"][-2:]
                pairs = [(prefix + unit * small_n, prefix + unit * big_n, "x 40 to x 80")]
                half_text = _whole(prefix, unit, DATA["cap"] // 2)
                cap_text = _whole(prefix, unit, DATA["cap"])
                # Only runs with the same answer compare: a match ends early.
                if bool(check(half_text)) == bool(check(cap_text)):
                    pairs.append((half_text, cap_text, "half cap to cap"))
                for small, big, what in pairs:
                    grown = _grows(check, small, big)
                    if grown:
                        say(f"slow {label}: {what} {grown[0]:.2f} -> {grown[1]:.2f} ms")
                if all(_ms(check, cap_text, runs) > CAP_MS for runs in TRIES):
                    say(f"slow {label}: over {CAP_MS} ms at the cap")
                took = time.perf_counter() - start
                if took > CASE_S:
                    say(f"slow {label}: the case took {took:.1f} s")
    say("done")


def test_a_coarse_clock_still_tells_linear_from_superlinear():
    """The growth rule does not depend on a fine clock.

    A deterministic clock that only moves in whole ticks, and two workloads that
    cost the same at the small size: one that doubles with the text, one that
    quadruples. Each call is a whole number of ticks, so the readings are exact
    and nothing here depends on how the machine is loaded.
    """
    tick = 1e-3
    now = [0.0]

    def coarse() -> float:
        return (now[0] // tick) * tick

    def linear(text: str) -> None:
        now[0] += (len(text) // 50) * tick  # 2 ticks at 100 characters, 4 at 200

    def quadratic(text: str) -> None:
        now[0] += ((len(text) // 50) ** 2 / 2) * tick  # 2 ticks at 100, 8 at 200

    def about(got: float, want: float) -> bool:
        return abs(got - want) < 1e-6  # tick arithmetic is not exact in binary

    small, big = "x" * 100, "x" * 200
    # Both cost the same at the small size, so only the shape can tell them apart.
    assert about(_ms(linear, small, 5, coarse), 2.0)
    assert about(_ms(quadratic, small, 5, coarse), 2.0)

    assert _grows(linear, small, big, coarse) is None, "linear growth must not be flagged"
    flagged = _grows(quadratic, small, big, coarse)
    assert flagged is not None, "superlinear growth must be flagged even on a coarse clock"
    assert flagged[1] > MAX_RATIO * flagged[0]


def test_a_call_shorter_than_one_tick_is_measured_as_a_batch():
    """Several calls inside one tick read 0 one at a time. The reading is taken
    as a batch and divided, so a short sample is a number rather than free."""
    tick = 1e-3
    now = [0.0]

    def coarse() -> float:
        return (now[0] // tick) * tick

    def short(text: str) -> None:
        now[0] += 0.4 * tick

    assert abs(_ms(short, "x" * 10, 5, coarse) - 0.4) < 1e-6  # five calls are two whole ticks


def test_linear_subtick_calls_are_not_flagged_at_different_clock_offsets():
    # Keep the work exact in microseconds. Only clock reads round down to a tick.
    tick_us = 15_625
    now_us = 0

    def coarse() -> float:
        return (now_us // tick_us) * tick_us / 1_000_000

    def linear(text: str) -> None:
        nonlocal now_us
        now_us += 10 * len(text)  # 1 ms for 100 characters, 2 ms for 200

    for offset_us in (0, 3_906, 7_812, 11_718):
        now_us = offset_us
        assert _grows(linear, "x" * 100, "x" * 200, coarse) is None, f"clock offset {offset_us} us"


def test_positive_timings_keep_the_fastest_sample_without_an_extra_batch():
    calls = ticks = 0

    def clock() -> float:
        return ticks / 1024  # Exact binary fractions keep this independent of timer resolution.

    def work(_text: str) -> None:
        nonlocal calls, ticks
        calls += 1
        ticks += 1 if calls == 2 else 3  # Neither the first nor the last call is fastest.

    for runs in (3, *TRIES):
        calls = ticks = 0
        assert _ms(work, "x", runs, clock) == 1000 / 1024
        assert calls == runs


def test_a_subtick_sample_stops_growing_the_batch_at_a_bounded_cost():
    """A clock that never moves is the worst case for the batch: every try reads
    0, so the batch grows to its limit before the sample is given up on. The
    growth is bounded, and a tree with thousands of cases multiplies whatever it
    costs by every case, so the ceiling is asserted here rather than assumed."""
    calls = 0
    runs = 5

    def frozen() -> float:
        return 0.0

    def work(_text: str) -> None:
        nonlocal calls
        calls += 1

    assert _ms(work, "x", runs, frozen) == 0.0
    # The single samples, then one batch per try: runs, then runs * 4 each time.
    ceiling = runs + runs * (4**6 - 1) // 3
    assert calls <= ceiling, f"the batch grew to {calls} calls, past the {ceiling} ceiling"


def test_the_batch_stops_growing_once_the_clock_moves():
    """The growth is proportional, not the ceiling: a coarse clock that moves
    during the second batch ends the sample there instead of running out the
    rest of the tries."""
    tick = 1e-3
    now = [0.0]
    calls = 0

    def coarse() -> float:
        return now[0]

    def work(_text: str) -> None:
        nonlocal calls
        calls += 1
        if calls % 30 == 0:  # the clock moves once every 30 calls
            now[0] += tick

    got = _ms(work, "x", 5, coarse)
    assert got > 0
    assert calls <= 45, f"the batch ran {calls} calls after the clock had already moved"


def test_every_deny_pattern_stays_linear_on_adversarial_repeats():
    child = subprocess.Popen(
        [sys.executable, __file__],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    lines: queue.Queue = queue.Queue()

    def read() -> None:
        for line in child.stdout:
            lines.put(line)
        lines.put(None)  # end of output: the child exited

    threading.Thread(target=read, daemon=True).start()
    slow, other, current, ready, finished = [], [], "start", False, False
    try:
        while not finished:
            try:
                line = lines.get(timeout=STALL_S if ready else STARTUP_S)
            except queue.Empty:
                wait = f"no answer in {STALL_S:.0f} s (exponential)" if ready else f"not ready in {STARTUP_S:.0f} s"
                slow.append(f"{current}: {wait}")
                break
            if line is None:
                break
            line = line.rstrip("\n")
            if line == "ready":
                ready = True
            elif line.startswith("case "):
                current = line[5:]
            elif line.startswith("slow "):
                slow.append(line[5:])
            elif line == "done":
                finished = True
            else:
                other.append(line)
    finally:
        child.kill()
        child.wait()
    output = "\n".join(other[-30:])
    assert finished or slow, f"the sweep stopped at {current} (exit {child.returncode}):\n{output}"
    assert not slow, "\n".join(slow)


if __name__ == "__main__":
    _sweep(lambda line: print(line, flush=True))
