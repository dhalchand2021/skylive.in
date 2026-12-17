"""Evidence selection for provider vision input (#1661).

The planner used to send the newest `frames_per_turn` frames and nothing
told a provider why a frame was in a request or which action it proved.
This module is the pure, deterministic selector between already-accepted
observations (the capture ring's masked frames) and the provider's image
list: given the current frame, the ring, per-action evidence records and
an image limit, it returns an ordered packet of labeled picks.

Three concepts (the issue's contract):

- `EvidenceFrame`: an immutable reference to an accepted frame — seq,
  capture time, role (current | baseline | effect | anomaly), the action
  it is evidence for, a short reason, and display/geometry identity so
  mismatched frames are never combined as if they showed one result.
- `ActionEvidence`: the causal record between a dispatched command and
  observations — baseline, first-reaction/settled frame seqs, and the
  dispatch outcome. An unacknowledged action is representable as
  `unknown` and never fabricates an `effect` pick.
- `EvidencePacket`: the ordered picks, the applied limit, whether
  anything was dropped, and a log line (seq, role, reason per pick) so
  replay can reproduce the choice.

`select` performs no capture, model call, safety decision or mutation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Sequence

from ..types import Frame

Role = Literal["current", "baseline", "effect", "anomaly"]
Outcome = Literal["ack", "unknown", "failed"]


@dataclass(frozen=True)
class EvidenceFrame:
    """An immutable reference to an accepted frame, labeled for the model."""

    seq: int
    t: float
    role: Role
    action_id: str | None = None
    reason: str = ""
    display_id: int | None = None
    geometry: tuple[float, float, float, float] | None = None


@dataclass(frozen=True)
class ActionEvidence:
    """The causal relation between one dispatched command and observations."""

    action_id: str
    command: str
    dispatched_t: float
    baseline_seq: int | None = None  # the frame the planner saw when it wrote the command
    first_reaction_seq: int | None = None  # first changed frame after dispatch
    settled_seq: int | None = None  # settled effect frame, when observed
    outcome: Outcome = "ack"  # ack | unknown (sent, no reaction seen) | failed
    verified: bool | None = None


@dataclass(frozen=True)
class EvidencePacket:
    """The ordered picks one provider request receives; every image keeps its role."""

    frames: tuple[EvidenceFrame, ...]
    limit: int
    reduced: bool = False  # at least one group was dropped for the limit
    picks_log: str = ""  # "3:baseline(a1,shown-at-write) 5:effect(a1,app-reacted) 7:current"


def _identity(f: Frame) -> tuple[int | None, tuple[float, float, float, float] | None]:
    d = f.display
    if d is None:
        return (None, None)
    return (d.display_id, (d.x, d.y, d.width_pt, d.height_pt))


def _matches(a: Frame, b: Frame) -> bool:
    """Two frames can be combined as "the same screen" only when their
    display identity and geometry agree (a moved display or a capture on
    another screen would show a different result)."""
    return _identity(a) == _identity(b)


def _ef(f: Frame, role: Role, action_id: int | None, reason: str) -> EvidenceFrame:
    display_id, geometry = _identity(f)
    return EvidenceFrame(
        seq=f.seq, t=f.t, role=role, action_id=action_id, reason=reason, display_id=display_id, geometry=geometry
    )


def select(
    *,
    current: Frame,
    ring: Sequence[Frame] = (),
    actions: Sequence[ActionEvidence] = (),
    anomalies: Sequence[Frame] = (),
    baseline: Frame | None = None,
    recents: Sequence[Frame] = (),
    limit: int = 4,
) -> EvidencePacket:
    """Choose the causal evidence set for one provider request.

    `current` is always in the packet (its role is `current`); the newest
    frame is never promoted to an evidence role by recency alone — a
    heartbeat, a caret or a known animation stays `current` or nothing.
    Groups enter in priority order (context baseline, action evidence
    newest-first, then anomalies) while they fit `limit`; a group that
    does not fit is dropped whole — never a lone half of a baseline/effect
    pair — and the packet degrades to `current` alone.
    """
    by_seq = {f.seq: f for f in ring}
    by_seq.setdefault(current.seq, current)
    limit = max(1, limit)

    cur_reason = ["newest frame"]
    groups: list[list[EvidenceFrame]] = []

    if baseline is not None and baseline.seq != current.seq and _matches(baseline, current):
        groups.append([_ef(baseline, "baseline", None, "frame the plan was written for")])

    for a in sorted(actions, key=lambda x: -x.dispatched_t):
        eff_seq = a.settled_seq if a.settled_seq is not None else a.first_reaction_seq
        eff = by_seq.get(eff_seq) if eff_seq is not None else None
        if a.outcome != "ack" or eff is None or not _matches(eff, current):
            if a.outcome == "unknown":
                cur_reason.append(f"action #{a.action_id} sent but not acknowledged")
            continue  # missing or mismatched evidence is never combined
        base = by_seq.get(a.baseline_seq) if a.baseline_seq is not None else None
        group: list[EvidenceFrame] = []
        if base is not None and base.seq not in (current.seq, eff.seq) and _matches(base, current):
            group.append(_ef(base, "baseline", a.action_id, f"before {a.command!r}"))
        if eff.seq != current.seq:
            group.append(_ef(eff, "effect", a.action_id, f"after {a.command!r}"))
        else:
            # The current frame already carries the effect role; note it and
            # still let the action's baseline in.
            cur_reason.append(f"shows the effect of {a.command!r}")
        if group:
            groups.append(group)

    for f in anomalies:
        if f.changed and f.seq != current.seq and _matches(f, current):
            groups.append([_ef(f, "anomaly", None, "unexpected change while planning")])

    # frames_per_turn > 1: older recent frames rank below causal evidence.
    if recents:
        groups.append([_ef(f, "current", None, "recent frame") for f in recents if f.seq != current.seq])

    picks: dict[int, EvidenceFrame] = {}
    room = limit - 1
    reduced = False
    for group in groups:
        new = [p for p in group if p.seq not in picks and p.seq != current.seq]
        if len(new) <= room:
            for p in new:
                picks[p.seq] = p
            room -= len(new)
        else:
            reduced = True  # a group enters whole or not at all
            break

    merged = list(picks.values()) + [_ef(current, "current", None, "; ".join(cur_reason))]
    merged.sort(key=lambda p: p.seq)
    packet = EvidencePacket(
        frames=tuple(merged),
        limit=limit,
        reduced=reduced,
        picks_log=" ".join(f"{p.seq}:{p.role}{f'(a{p.action_id})' if p.action_id is not None else ''}" for p in merged),
    )
    return packet
