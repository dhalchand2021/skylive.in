"""Confidence-gated composite decider.

Spec: `composite:<primary>|<fallback>[|<fallback>...]` (alias `cascade`),
for example `composite:jev:openrouter:typesafe/jev-1.14|openai:gpt-6-luna`.

The fast primary answers first. Its answers are used when every answer is
confident; otherwise only the uncertain questions are sent to the next
backend, and the answers are merged. A backend that fails (network/timeout)
or answers malformed also falls through to the next one.

Fail-closed rule: a malformed reply from a backend and a later fallback that
fails raises MalformedDecision, as does an uncertain primary whose fallback
fails. The safety gate then asks instead of falling back to a laxer offline
check. Confidence is read from the answer itself: predicate probability,
choice confidence or option probabilities, and score confidence/probabilities.
A backend that reports no confidence signal for a choice or score is trusted.
"""

from __future__ import annotations

from ..config import ConfigError
from .base import Answer, Decider, MalformedDecision, Question
from .structured import validate

DEFAULT_CONFIDENCE = 0.7


def _confidence(answer: Answer) -> float | None:
    """The answer's confidence in 0..1, or None when it is unusable."""
    if answer.kind == "predicate":
        if answer.probability is None:
            return None
        signals = [max(answer.probability, 1.0 - answer.probability)]
    elif answer.kind == "choice":
        if answer.choice is None:
            return None
        signals = []
    elif answer.kind == "score":
        if answer.score is None:
            return None
        signals = []
    else:
        return None
    if answer.confidence is not None:
        signals.append(answer.confidence)
    if answer.probabilities:
        signals.append(max(answer.probabilities.values()))
    return min(signals) if signals else 1.0


def _confident(answer: Answer, threshold: float) -> bool:
    confidence = _confidence(answer)
    return confidence is not None and confidence >= threshold


def _validate(questions: list[Question], answers) -> list[Answer]:
    if not isinstance(answers, (list, tuple)) or len(answers) != len(questions):
        raise MalformedDecision("Composite decider: wrong number of answers")
    by_name = {}
    for answer in answers:
        if not isinstance(answer, Answer) or answer.name in by_name:
            raise MalformedDecision("Composite decider: invalid or duplicate answer")
        by_name[answer.name] = answer
    if set(by_name) != {q.name for q in questions}:
        raise MalformedDecision("Composite decider: answers do not match the questions")
    ordered = []
    for q in questions:
        answer = by_name[q.name]
        if answer.kind != q.kind or _confidence(answer) is None:
            raise MalformedDecision(f"Composite decider: unusable answer for {q.name}")
        if q.kind == "choice" and answer.choice not in (q.options or []):
            raise MalformedDecision(f"Composite decider: unknown choice for {q.name}")
        ordered.append(answer)
    return ordered


class CompositeDecider:
    def __init__(self, deciders: list[Decider] | tuple[Decider, ...], *, min_confidence: float = DEFAULT_CONFIDENCE):
        if len(deciders) < 2:
            raise ValueError("a composite decider needs a primary and at least one fallback")
        if not 0 < min_confidence <= 1:
            raise ValueError("min_confidence must be in (0, 1]")
        self.deciders = tuple(deciders)
        self.min_confidence = min_confidence
        self.name = "composite:" + "|".join(getattr(d, "name", type(d).__name__) for d in self.deciders)

    async def decide(self, questions, *, text="", images=(), state=None) -> list[Answer]:
        if not questions:
            return []
        validate(questions)
        order = [q.name for q in questions]
        remaining = list(questions)
        resolved: dict[str, Answer] = {}
        malformed: MalformedDecision | None = None
        last_error: BaseException | None = None
        uncertain = False
        for index, decider in enumerate(self.deciders):
            final = index == len(self.deciders) - 1
            try:
                answers = _validate(remaining, await decider.decide(remaining, text=text, images=images, state=state))
            except MalformedDecision as exc:
                malformed = exc
                last_error = exc
                continue
            except Exception as exc:
                last_error = exc
                continue
            for answer in answers:
                if final or _confident(answer, self.min_confidence):
                    resolved[answer.name] = answer
            remaining = [q for q in remaining if q.name not in resolved]
            if not remaining:
                return [resolved[name] for name in order]
            uncertain = True
        if malformed is not None:
            raise malformed
        if uncertain:
            raise MalformedDecision("Composite decider: fallback failed after an uncertain answer") from last_error
        if last_error is not None:
            raise last_error
        raise MalformedDecision("Composite decider: no answer")


def create(spec_rest: str, config) -> CompositeDecider:
    from . import get_decider

    parts = [part.strip() for part in spec_rest.split("|")]
    if len(parts) < 2 or any(not part for part in parts):
        raise ConfigError(
            "composite decider needs a primary and a fallback separated by '|', "
            "e.g. composite:jev:openrouter:typesafe/jev-1.14|openai:gpt-6-luna"
        )
    return CompositeDecider([get_decider(part, config) for part in parts])
