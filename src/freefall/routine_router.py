"""Semantic matching for saved routines.

`routines.match` recognises the explicit form "run <name>". When the user
asks for the same task in natural words ("do the weekly report"), this module
asks the configured decider one choice question over the session's routine
catalog and replays the chosen routine through the normal gated replay.

It never allows a routine the client did not register, and any uncertainty,
error or timeout returns None so the planner handles the request as before.
"""

from __future__ import annotations

import asyncio

from .decide.base import Answer, Decider, Question
from .tasks.routines import Routine

PLANNER = "planner"


def eligible(text: str) -> bool:
    if not isinstance(text, str):
        return False
    s = text.strip()
    return bool(s) and "\n" not in s and len(s) <= 512


def _confidence(answer: Answer) -> float | None:
    signals: list[float] = []
    if answer.confidence is not None:
        signals.append(answer.confidence)
    if answer.probabilities:
        signals.append(max(answer.probabilities.values()))
    return min(signals) if signals else None


def _question(routines: dict[str, Routine]) -> tuple[list[str], dict[str, str], Question]:
    ids: dict[str, str] = {}
    lines: list[str] = []
    for index, (name, routine) in enumerate(routines.items()):
        choice = f"routine_{index}"
        ids[choice] = name
        request = " ".join(routine.request.split())[:240]
        lines.append(f"{choice}: {name} (request: {request}; target: {routine.target[:80]})")
    options = [PLANNER, *ids]
    instructions = (
        "Choose the saved routine the user's request asks to run, or 'planner' when none clearly matches. "
        "Only choose a routine when the whole request is that routine's saved task; if the request is new, "
        "names a different app or target, adds or omits a step, or is uncertain, choose 'planner'. "
        "Saved routines:\n" + "\n".join(lines)
    )
    return options, ids, Question("routine_match", "choice", instructions, options)


async def route(
    decider: Decider | None,
    routines: dict[str, Routine],
    text: str,
    *,
    threshold: float = 0.7,
    timeout_s: float = 0.8,
) -> Routine | None:
    """The saved routine `text` clearly asks for, or None for the planner."""
    if decider is None or not routines or not eligible(text):
        return None
    options, ids, question = _question(routines)
    try:
        async with asyncio.timeout(timeout_s):
            answers = await decider.decide([question], text=text)
    except Exception:
        return None
    if not answers or len(answers) != 1:
        return None
    answer = answers[0]
    if answer.name != question.name or answer.choice not in options:
        return None
    confidence = _confidence(answer)
    if confidence is None or confidence < threshold:
        return None
    name = ids.get(answer.choice)
    return routines.get(name) if name is not None else None
