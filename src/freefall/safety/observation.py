"""Observation-bound actions: the screen state an action was proposed from.

Every acting line is bound to the observation that produced it: the frame it
was planned on, the element table, the page URL, keyboard focus, the target's
geometry and what covered it (layers, dialogs, extra windows). The brain sends
the binding with the command; the client checks the parts it can see and the
brain refuses a line when its observation changed before it went out (the
model replans from a fresh observation). An approval (Now/Cancel) is bound to
the same state: it is one-shot and invalidated when the target changed or the
task resumed.

The observation is a pure value: digests are short SHA-256 hex strings of
canonical JSON, never the raw app text.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace

WIRE_MAX = 64  # digest and short field cap on the wire


def digest(value: object, length: int = 16) -> str:
    """Short stable digest of `value` (canonical JSON, sorted keys)."""
    try:
        text = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        text = repr(value)
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:length]


def frame_digest(jpeg: bytes) -> str:
    """Digest of a frame's pixels (the JPEG bytes), for reconciliation."""
    return hashlib.sha256(jpeg).hexdigest()[:16]


@dataclass(frozen=True)
class Observation:
    """The observed state one action is bound to."""

    frame_seq: int | None = None
    width: int | None = None
    height: int | None = None
    display: int | None = None
    app: str | None = None
    table: str | None = None
    url: str | None = None
    focus: str | None = None
    geometry: str | None = None
    # Layers, dialogs and window count over the target: anything that could
    # take the click or the keys instead.
    occlusion: str | None = None
    # user | screen | ocr | dom | mixed | untrusted (an instruction on screen)
    provenance: str = "user"
    # The app identifiers (bundle id, name) the policy may match.
    apps: tuple[str, ...] = ()
    # Risky capabilities the untrusted screen text asks for (send, delete,
    # pay, credential): kept in the brain, not on the wire.
    risks: tuple[str, ...] = ()
    # The text looked like an instruction to act, not just a label.
    instruction: bool = False
    # Full-frame digest at proposal time (for in-flight reconciliation).
    frame_hash: str | None = None
    digest: str = ""

    @property
    def untrusted(self) -> bool:
        p = (self.provenance or "").lower()
        return self.instruction or any(x in p for x in ("untrusted", "ocr", "dom", "mixed"))

    def with_digest(self) -> Observation:
        """The observation with its digest computed from the bound fields."""
        d = digest(self._key())
        return self if d == self.digest else replace(self, digest=d)

    def _key(self) -> dict:
        return {
            "frame_seq": self.frame_seq,
            "width": self.width,
            "height": self.height,
            "display": self.display,
            "app": self.app,
            "table": self.table,
            "url": self.url,
            "focus": self.focus,
            "geometry": self.geometry,
            "occlusion": self.occlusion,
            "provenance": self.provenance,
            "instruction": self.instruction,
        }

    def wire(self) -> dict:
        """The wire form of the observation (optional WireCommand field)."""
        out: dict[str, object] = {}
        if self.frame_seq is not None:
            out["frame_seq"] = self.frame_seq
        if self.table is not None:
            out["table"] = self.table[:WIRE_MAX]
        if self.url is not None:
            out["url"] = self.url[:512]
        if self.focus is not None:
            out["focus"] = self.focus[:WIRE_MAX]
        if self.geometry is not None:
            out["geometry"] = self.geometry[:WIRE_MAX]
        if self.occlusion is not None:
            out["occlusion"] = self.occlusion[:WIRE_MAX]
        if self.provenance:
            out["provenance"] = self.provenance[:WIRE_MAX]
        out["instruction"] = bool(self.instruction)
        if self.digest:
            out["digest"] = self.digest[:WIRE_MAX]
        return out


def changed_reason(old: Observation | None, new: Observation | None) -> str | None:
    """Why `new` no longer matches `old`, or None when the observation still
    holds. A missing new observation (cannot tell) fails closed when old had
    something to bind; a different frame, table, URL, focus, geometry or
    occlusion is a change. The frame is compared by sequence only when the
    brain knows a newer changed frame replaced it (the caller passes a
    `new.frame_seq` different from old only when that frame changed)."""
    if old is None:
        return None
    if new is None:
        return "the observation is unavailable"
    for name, label in (
        ("width", "frame size"),
        ("height", "frame size"),
        ("display", "display"),
        ("app", "app"),
        ("table", "element table"),
        ("url", "page URL"),
        ("geometry", "target geometry"),
        ("occlusion", "occlusion"),
    ):
        a, b = getattr(old, name), getattr(new, name)
        if a != b and (a is not None or b is not None):
            return f"{label} changed"
    # A missing new focus report is the brain's own earlier line having
    # moved focus (the client's old report no longer counts), not a change of
    # the observed screen; a new or different report is a real change.
    if old.focus != new.focus and new.focus not in (None, "unknown"):
        return "focus changed"
    if old.frame_seq is not None and new.frame_seq is not None and old.frame_seq != new.frame_seq:
        return "the frame changed"
    return None
