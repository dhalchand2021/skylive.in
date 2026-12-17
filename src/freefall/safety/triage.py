"""Local triage for the risk question: the part that needs no decider call.

The decider answers one question, `risk` (a score on a 0..levels-1 scale).
`SafetyGate.assess` turns that score into allow or confirm, and the rule
layer's floor overrides it: a target whose own name says send, submit, delete,
pay or credentials, a risky dialog around it, Return with an unknown focused
element, or Tab mid-text always asks. With a floor set the decider's score
cannot change the outcome (at or above the threshold it confirms by the
threshold, below it by the floor, and a missing score asks), so `LocalTriage`
answers that case locally: confirm, at the floor's reason.

It never allows. The allow decision still belongs to the decider, or to the
gate's fast path (safety/gate.py) for what the rules settle on their own.
Extending triage to a local allow needs a calibrated model with labelled
evidence; there is none here yet.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Route:
    action: str  # "confirm"
    reason: str


class LocalTriage:
    name = "local triage"

    def classify(self, floor: str) -> Route | None:
        """The local verdict when the rule layer already settles it, or None
        (ask the decider)."""
        return Route("confirm", floor) if floor else None
