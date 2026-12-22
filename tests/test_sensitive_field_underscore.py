"""A field named `ssh_key` names a key, so the fast path must not take it.

`risky()` already reads an underscore as a space, for the reason in its own
docstring: "it is a word character, so the word boundary never found the word
in an accessibility id such as `send_button`, the only name an unlabelled icon
button has". SENSITIVE_FIELD is matched through `readings()`, which does not
do that, and it ends in `\b(pin|key|keys|id|ids|dob|otp)\b`.
"""

from __future__ import annotations

import pytest

from freefall.decide.local import readings
from freefall.safety.gate import SENSITIVE_FIELD, fast_name_ok
from freefall.tasks.routines import Routine, RoutineError


def sensitive(name: str) -> bool:
    return any(SENSITIVE_FIELD.search(r) for r in readings(name))


# Underscore-joined names whose spaced spelling is already caught.
SECRETS = [
    "ssh_key",
    "pin_entry",
    "my_pin",
    "encryption_key",
    "signing_key",
    "api_keys",
    "customer_id",
    "backup_otp",
    "date_of_birth_dob",
]

# Names with no sensitive word in them, underscore or not. These must keep
# taking the fast path, or every icon button costs a decider call.
ORDINARY = [
    "search_field",
    "compose_window",
    "sidebar_toggle",
    "monkey_bars",
    "turnkey_solution",
    "donkey",
    "midwifery",
    "Search",
    "Subject",
    "new_tab",
]


@pytest.mark.parametrize("name", SECRETS)
def test_an_underscored_secret_name_is_sensitive(name: str) -> None:
    assert sensitive(name), f"{name!r} reads as nothing sensitive"


@pytest.mark.parametrize("name", SECRETS)
def test_an_underscored_secret_name_does_not_take_the_fast_path(name: str) -> None:
    assert not fast_name_ok(name), f"the fast path types into {name!r} with no check"


@pytest.mark.parametrize("name", ORDINARY)
def test_an_ordinary_name_still_takes_the_fast_path(name: str) -> None:
    assert not sensitive(name), f"{name!r} now reads as sensitive"
    assert fast_name_ok(name), f"{name!r} lost the fast path"


@pytest.mark.parametrize("name", ["ssh_key", "my_pin"])
def test_a_routine_holding_one_is_refused(name: str) -> None:
    plan = {"request": f"fill the {name} field", "target": "Safari", "steps": ["press return"]}
    with pytest.raises(RoutineError):
        Routine.read(plan, "routine")


def test_the_spaced_spelling_was_always_caught() -> None:
    # The control: the words themselves were never the problem.
    for name in ("ssh key", "my pin", "encryption key"):
        assert sensitive(name)
