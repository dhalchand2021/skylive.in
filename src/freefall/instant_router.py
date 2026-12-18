"""Semantic instant-command router.

The grammar in instant.py catches exact phrasings ("scroll down", "next
tab"). This module catches short natural-language variants ("go down a bit",
"take me back to the previous page") with one fast choice decision from the
configured decider, and maps the answer onto the same `Intent` types so the
normal instant plan and the safety gate run unchanged.

It is opt-in (`instant_router = true`) because it adds one decider call to
short requests the grammar did not match. It never runs when the text names
an object, asks a question or asks for more than one action: any uncertainty
goes to the planner. Only flows the grammar already owns are routed (scrolls,
clicks at the pointer, browser shortcuts, tabs, zoom, undo); opening an app or
link and typing text stay with the grammar because they carry free text.
"""

from __future__ import annotations

import asyncio

from . import instant
from .decide.base import Answer, Decider, Question

PLANNER = "planner"

# Every option is a fixed, parameter-free action the grammar can already plan.
# Free-text actions ("open X", "type Y") are deliberately absent.
ROUTER_OPTIONS: tuple[str, ...] = (
    PLANNER,
    "scroll_down",
    "scroll_up",
    "scroll_down_more",
    "scroll_up_more",
    "page_down",
    "page_up",
    "next_tab",
    "previous_tab",
    "zoom_in",
    "zoom_out",
    "back",
    "forward",
    "reload",
    "new_tab",
    "find_on_page",
    "undo",
    "click",
    "double_click",
    "right_click",
)

ROUTER_QUESTION = Question(
    name="instant_intent",
    kind="choice",
    instructions=(
        "Classify the user's short spoken command to a computer assistant. Choose one of the local "
        "commands ONLY when the entire request is exactly that single action and names no object, "
        "target, app, or second step. Otherwise choose 'planner'. "
        "Local commands: scroll_down / scroll_up = a few lines in that direction; "
        "scroll_down_more / scroll_up_more = a lot more in that direction; "
        "page_down / page_up = one screen; next_tab / previous_tab = switch browser tab; "
        "zoom_in / zoom_out = zoom the page; back / forward / reload / new_tab / find_on_page = browser "
        "shortcuts; undo = undo; click / double_click / right_click = click at the current pointer only. "
        "If the request names what to click, open, or type, asks a question, refers to something on "
        "screen, needs the screen, has multiple steps, or is anything else, choose 'planner'. "
        "Examples: 'go down a bit' -> scroll_down; 'take me back to the previous page' -> back; "
        "'open a fresh tab' -> new_tab; 'click the Send button' -> planner; "
        "'open settings and turn on dark mode' -> planner; 'what does this error mean' -> planner."
    ),
    options=list(ROUTER_OPTIONS),
)

_BROWSER_LABELS = {
    "back": "back",
    "forward": "forward",
    "reload": "reload",
    "new_tab": "new_tab",
    "find_on_page": "find",
}
_CLICK_LABELS = frozenset({"click", "double_click", "right_click"})


def eligible(text: str) -> bool:
    """Cheap prefilter so the router never adds a model call to long or
    multi-step requests. The decision's own instructions still decide the
    rest."""
    if not isinstance(text, str):
        return False
    s = text.strip()
    if not s or "\n" in s or len(s) > 140:
        return False
    if any(c in s for c in "?;:0123456789"):
        return False
    if len(s.split()) > 12:
        return False
    return True


def _intent_for(choice: str, *, platform: str | None, pointer_known: bool, app: str | None) -> instant.Intent | None:
    if choice == "scroll_down":
        return instant.Intent("scroll", dy=instant.DEFAULT_NOTCHES * instant.NOTCH_PX)
    if choice == "scroll_up":
        return instant.Intent("scroll", dy=-instant.DEFAULT_NOTCHES * instant.NOTCH_PX)
    if choice == "scroll_down_more":
        return instant.Intent("scroll", dy=8 * instant.NOTCH_PX)
    if choice == "scroll_up_more":
        return instant.Intent("scroll", dy=-8 * instant.NOTCH_PX)
    if choice == "page_down":
        return instant.Intent("scroll", pages=1.0)
    if choice == "page_up":
        return instant.Intent("scroll", pages=-1.0)
    if choice == "next_tab":
        return instant.Intent("press", keys=("control", "tab"))
    if choice == "previous_tab":
        return instant.Intent("press", keys=("control", "shift", "tab"))
    if choice == "zoom_in":
        return instant.zoom_intent("in", platform)
    if choice == "zoom_out":
        return instant.zoom_intent("out", platform)
    if choice in _BROWSER_LABELS:
        if not instant.is_browser(app):
            return None
        return instant.shortcut_intent(_BROWSER_LABELS[choice], platform)
    if choice == "undo":
        return instant.shortcut_intent("undo", platform)
    if choice in _CLICK_LABELS:
        if not pointer_known:
            return None
        if choice == "double_click":
            return instant.Intent("click", count=2)
        if choice == "right_click":
            return instant.Intent("click", button="right")
        return instant.Intent("click")
    return None


def _confidence(answer: Answer) -> float | None:
    signals: list[float] = []
    if answer.confidence is not None:
        signals.append(answer.confidence)
    if answer.probabilities:
        signals.append(max(answer.probabilities.values()))
    return min(signals) if signals else None


async def route(
    decider: Decider | None,
    text: str,
    *,
    app: str | None = None,
    platform: str | None = None,
    pointer_known: bool = False,
    threshold: float = 0.7,
    timeout_s: float = 0.8,
) -> instant.Intent | None:
    """The local command `text` clearly asks for, or None for the planner.

    Any failure, timeout, missing confidence or answer below `threshold` is
    None: the planner handles the request as before. The returned Intent is
    planned and safety-checked exactly like one the grammar matched."""
    if decider is None or not eligible(text):
        return None
    try:
        async with asyncio.timeout(timeout_s):
            answers = await decider.decide([ROUTER_QUESTION], text=text)
    except Exception:
        return None
    if not answers or len(answers) != 1:
        return None
    answer = answers[0]
    if answer.name != ROUTER_QUESTION.name or answer.choice not in ROUTER_OPTIONS:
        return None
    confidence = _confidence(answer)
    if confidence is None or confidence < threshold:
        return None
    return _intent_for(answer.choice, platform=platform, pointer_known=pointer_known, app=app)
