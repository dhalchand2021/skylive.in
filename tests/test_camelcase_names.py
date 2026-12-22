"""A field named apiKey names a key so the fast path must not take it.

Both word layers are word boundary anchored. Neither split camelCase so
apiKey and sendButton read as ordinary names where api key and send button
ask. The joined reading stays so PassWords still reads as passwords.
"""

from __future__ import annotations

import pytest

from freefall.decide.local import readings, risky
from freefall.safety.gate import SENSITIVE_FIELD, fast_name_ok
from freefall.tasks.routines import Routine, RoutineError


def sensitive(name: str) -> bool:
    return any(SENSITIVE_FIELD.search(r) for r in readings(name))


SECRETS = ["apiKey", "sshKey", "myPin", "APIKey"]

RISKY_NAMES = ["sendButton", "deleteAll", "apiKey"]

ORDINARY = [
    "searchField",
    "composeWindow",
    "sidebarToggle",
    "newTab",
    "monkeyBars",
    "turnkeySolution",
    "Search",
    "Subject",
]


@pytest.mark.parametrize("name", SECRETS)
def test_a_camelcase_secret_name_is_sensitive(name: str) -> None:
    assert sensitive(name), f"{name!r} reads as nothing sensitive"


@pytest.mark.parametrize("name", SECRETS + RISKY_NAMES)
def test_a_camelcase_name_does_not_take_the_fast_path(name: str) -> None:
    assert not fast_name_ok(name), f"the fast path types into {name!r} with no check"


@pytest.mark.parametrize("name", RISKY_NAMES)
def test_a_camelcase_risk_word_is_risky(name: str) -> None:
    assert risky(name), f"{name!r} reads as nothing risky"


@pytest.mark.parametrize("name", ORDINARY)
def test_an_ordinary_camelcase_name_still_takes_the_fast_path(name: str) -> None:
    assert not sensitive(name), f"{name!r} now reads as sensitive"
    assert not risky(name), f"{name!r} now reads as risky"
    assert fast_name_ok(name), f"{name!r} lost the fast path"


def test_the_joined_reading_stays() -> None:
    assert risky("PassWords")


def test_a_routine_holding_one_is_refused() -> None:
    plan = {"request": "fill the apiKey field", "target": "Safari", "steps": ["press return"]}
    with pytest.raises(RoutineError):
        Routine.read(plan, "routine")


def test_the_spaced_spelling_was_always_caught() -> None:
    assert sensitive("api key")
    assert risky("send button")
