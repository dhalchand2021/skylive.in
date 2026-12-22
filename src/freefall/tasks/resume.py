"""Resume an interrupted saved routine without repeating acknowledged actions (#774).

Brain-side checkpoint for `server/routines.replay`: before each step is
dispatched the checkpoint records that step as *pending*; it advances
only on a positive client acknowledgement (no error in the dispatch
timing). If the session ends with a step still pending, the outcome of
that step is unknown — the app may have received the input and the ack
was lost — so resume stops for user review instead of guessing skip or
retry. Acknowledged steps are never repeated: the fill-then-Search
double-type from #774 cannot happen.

Binding: progress is tied to the routine digest (its exact payload),
the target app and the session mode. A checkpoint for a different
routine/target/mode, an ambiguous element, or a step that would need
planner fallback (`plan` steps, unresolved elements) stops the resume —
never a guess, never reused coordinates or approvals. Remaining steps
resolve from fresh element tables through the safety gate exactly like
a normal replay (`Step.resolve` + `Brain._dispatch`).

No new wire messages: an embedded host (or a future client Resume
button) calls `resume_routine` with the saved checkpoint; the client
owns the checkpoint file, the brain owns the ack semantics.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from ..brain.loop import RunResult
from ..clock import ActionTiming
from ..tasks.routines import Routine


def routine_digest(routine: Routine) -> str:
    """Stable digest of the exact routine payload (binding, not secrecy)."""
    raw = json.dumps(routine.payload(), sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()[:16]


@dataclass
class Checkpoint:
    """Progress of one interrupted routine run. Held by the client/host;
    the brain only reads/writes it through `resume_routine` callbacks."""

    digest: str  # routine_digest()
    target: str  # target app the run was bound to
    mode: str  # session mode the run started in
    next_index: int = 0  # first step not yet acknowledged (0-based)
    pending: bool = False  # a step was dispatched, ack unknown

    def payload(self) -> dict:
        return dict(
            digest=self.digest,
            target=self.target,
            mode=self.mode,
            next_index=self.next_index,
            pending=self.pending,
        )

    @classmethod
    def read(cls, data: object) -> Checkpoint:
        if not isinstance(data, dict) or set(data) != {"digest", "target", "mode", "next_index", "pending"}:
            raise ValueError("invalid resume checkpoint")
        digest, target, mode = data["digest"], data["target"], data["mode"]
        idx, pending = data["next_index"], data["pending"]
        if not (isinstance(digest, str) and len(digest) == 16 and all(c in "0123456789abcdef" for c in digest)):
            raise ValueError("invalid resume checkpoint digest")
        if not (isinstance(target, str) and target and len(target) <= 256 and target.isprintable()):
            raise ValueError("invalid resume checkpoint target")
        if mode not in ("dry-run", "background", "drive", "guide"):
            raise ValueError("invalid resume checkpoint mode")
        if type(idx) is not int or idx < 0 or type(pending) is not bool:
            raise ValueError("invalid resume checkpoint progress")
        return cls(digest, target, mode, idx, pending)


class ResumeRefused(ValueError):
    """Resume cannot proceed safely; `reason` is shown to the user."""


def begin(routine: Routine, *, target: str, mode: str) -> Checkpoint:
    """Fresh checkpoint for a new run (pending set per step by the runner)."""
    return Checkpoint(routine_digest(routine), target, mode)


def check_binding(checkpoint: Checkpoint, routine: Routine, *, target: str, mode: str) -> None:
    """Raise ResumeRefused unless the checkpoint belongs to this run."""
    if checkpoint.digest != routine_digest(routine):
        raise ResumeRefused("this checkpoint belongs to a different routine (it changed since the run)")
    if checkpoint.target != target:
        raise ResumeRefused(f"this checkpoint is for {checkpoint.target!r}, not the current target {target!r}")
    if checkpoint.mode != mode:
        raise ResumeRefused(f"this checkpoint was made in {checkpoint.mode} mode, not {mode}")
    if not 0 <= checkpoint.next_index <= len(routine.steps):
        raise ResumeRefused("checkpoint progress is outside the routine")
    if checkpoint.pending:
        raise ResumeRefused(
            "the last step's outcome is unknown (it may already have happened). "
            "Check the current window, then start the routine again from Run."
        )


async def resume_routine(
    brain,
    routine: Routine,
    checkpoint: Checkpoint,
    *,
    target: str,
    mode: str,
    save: object = None,
) -> RunResult:
    """Resume from `checkpoint.next_index`, element steps only.

    `save(checkpoint)` (optional callable) is invoked after every pending
    mark and every ack advance, so an embedded host can persist progress
    before the next dispatch. Returns RunResult("done") when the
    remaining steps ack, ("stopped", reason) on any refusal/unknown —
    never a planner handoff (resume is explicit or not at all)."""
    session = brain.executor.s
    # Bind to the executing Session, not just the caller's word: a caller
    # that copies the checkpoint's saved target/mode into `target`/`mode`
    # would otherwise pass check_binding while this Session is bound to a
    # different app/mode, and the remaining steps would dispatch there.
    actual_target = session.target_app
    if actual_target is None or actual_target != target:
        raise ResumeRefused(f"this session is bound to {actual_target!r}, not the resume target {target!r}")
    if session.mode != mode:
        raise ResumeRefused(f"this session is in {session.mode} mode, not {mode}")
    check_binding(checkpoint, routine, target=target, mode=mode)

    def persist() -> None:
        if callable(save):
            save(checkpoint)

    brain.task = routine.request
    if not await brain.ring.wait_first():
        return RunResult("error", error="No screen frame to resume this routine")
    steps = routine.steps[checkpoint.next_index :]
    if not steps:
        return RunResult("done", "Routine already finished", commands=0, timings=brain.timings)
    for offset, step in enumerate(steps):
        index = checkpoint.next_index + offset
        if step.action == "plan":
            return RunResult(
                "stopped", f"resume stops at step {index + 1}: it needs the planner, resume is element steps only"
            )
        if session.guard_tripped() or session.stopping or brain.killswitch.stopped or brain.interrupted.is_set():
            return RunResult("stopped", "resume stopped before dispatch")
        frame = brain.ring.newest()
        if not frame or not brain.elements:
            return RunResult("stopped", "resume needs a fresh element table")
        table = await brain.elements.wait_for(frame.seq, frame.width, frame.height)
        if session.guard_tripped() or session.stopping or brain.killswitch.stopped or brain.interrupted.is_set():
            return RunResult("stopped", "resume stopped before dispatch")
        frame = brain.ring.newest()
        if not table or not frame or table.frame_seq != frame.seq or not table.fits(frame.width, frame.height):
            return RunResult("stopped", "resume needs a table that matches the current frame")
        cmd = step.resolve(table, routine.request)
        if cmd is None:
            return RunResult("stopped", f"resume stops at step {index + 1}: its element is not uniquely on screen")
        brain.table = table
        # Pending BEFORE dispatch: if the session dies here, the outcome
        # is unknown and the next resume refuses instead of repeating.
        checkpoint.pending = True
        persist()
        now = brain.clock.now()
        timing = ActionTiming(1, index + 1, cmd.raw, frame.t, now, now, now, now)
        await brain._dispatch(cmd, timing, frame)
        error = timing.extra.get("error")
        if timing.extra.get("verdict") not in ("allow", "confirm"):
            # Refused before posting: provably nothing happened, safe to clear.
            checkpoint.pending = False
            persist()
            return RunResult("stopped", "routine action refused")
        if brain.killswitch.stopped:
            # Allowed, then Stop landed in-flight or just after posting: the
            # outcome is unknown. Keep pending so the next resume refuses
            # for review instead of repeating this step.
            return RunResult("stopped", "resume stopped after dispatch: outcome unknown")
        if error:
            # Posted-but-unacked or failed: outcome unknown unless the
            # refusal proves nothing was posted (stale_target before send
            # is still ambiguous here, so stay pending for review).
            return RunResult("stopped", f"resume stops at step {index + 1}: outcome unknown ({error})")
        checkpoint.pending = False
        checkpoint.next_index = index + 1
        persist()
        if index + 1 < len(routine.steps) and not brain.cfg.dry_run:
            if not await brain.ring.wait_for(lambda f, seq=frame.seq: f.seq > seq, brain.cfg.app_response_timeout_s):
                return RunResult("stopped", "no newer frame after the acknowledged step")
    result = RunResult("done", "Routine finished", commands=len(steps), timings=brain.timings)
    brain._log("run_done", status=result.status, summary=result.summary, turns=0, commands=result.commands)
    return result
