"""Bounded bilingual desktop actions. Unrecognized speech stays text."""

from dataclasses import dataclass
from enum import Enum

from . import instant


class Action(str, Enum):
    DOWN = "scroll down"
    UP = "scroll up"
    NEXT = "next tab"
    PREVIOUS = "previous tab"
    IN = "zoom in"
    OUT = "zoom out"


PHRASES = {
    Action.DOWN: (
        "прокрути вниз",
        "прокрутим вниз",
        "листай вниз",
        "пролистай вниз",
        "ниже по странице",
        "scroll lower",
    ),
    Action.UP: (
        "прокрути вверх",
        "прокрутим вверх",
        "листай вверх",
        "пролистай вверх",
        "выше по странице",
        "scroll higher",
    ),
    Action.NEXT: ("следующая вкладка", "перейди на следующую вкладку", "вкладка справа", "switch to the next tab"),
    Action.PREVIOUS: (
        "предыдущая вкладка",
        "вернись на предыдущую вкладку",
        "вкладка слева",
        "switch to the previous tab",
    ),
    Action.IN: ("увеличь масштаб", "приблизь страницу", "сделай крупнее", "make it larger"),
    Action.OUT: ("уменьши масштаб", "отдали страницу", "сделай мельче", "make it smaller"),
}
LOOKUP = {phrase: action for action, phrases in PHRASES.items() for phrase in (*phrases, action.value)}


@dataclass(frozen=True)
class Decision:
    action: Action
    intent: instant.Intent


def decide(text: str, *, platform: str = "windows") -> Decision | None:
    """Only compiled phrases can supply a shortcut. Never parse a user-provided chord."""
    if len(text) > 128 or not text.isprintable():
        return None
    phrase = " ".join(text.casefold().split()).rstrip(".!")
    phrase = phrase.removeprefix("пожалуйста, ").removeprefix("please ")
    action = LOOKUP.get(phrase)
    if action is None:
        return None
    intent = instant.match(action.value, platform=platform)
    return Decision(action, intent) if intent and intent.kind in ("scroll", "press") else None
