"""Score the attempted action even when FakeMac ignores its spelling."""

import asyncio
from dataclasses import replace

import pytest

from everyday_cases import CASES
from test_everyday_requests import run_case


@pytest.mark.parametrize(
    "first_turn, mutating",
    [
        ('open\t"Safari"', True),
        ('write "hello"', True),
        ("sleep\t100", False),
    ],
)
def test_declined_reload_scores_dispatched_spellings(first_turn, mutating, monkeypatch):
    decline = next(c for c in CASES if c.id == "reload-in-text-editor")
    case = replace(decline, model=(first_turn + "\n",) + decline.model)
    mac, outcome = asyncio.run(run_case(case, monkeypatch))

    assert mac.lines[0] == first_turn
    assert outcome.state == "done" and not outcome.errors
    assert (decline.check(mac, outcome) is not None) == mutating
