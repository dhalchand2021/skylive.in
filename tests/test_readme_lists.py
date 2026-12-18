"""Every backend and command the code offers is named in the README.

The README is where a user picks a provider, a decision model or a command, so
a backend that is shipped and undocumented is a backend nobody uses, and a
command that is accepted and undocumented is one nobody expects.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from freefall import commands
from freefall.decide import DECIDERS
from freefall.live import TOOLS
from freefall.providers import VENDORS

README = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")

# `fake` is a test backend, documented only where it is meant to be used.
NOT_FOR_USERS = {"fake"}


def _by_module(registry: dict[str, str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for spelling, module in registry.items():
        if module not in NOT_FOR_USERS:
            out.setdefault(module, []).append(spelling)
    return out


@pytest.mark.parametrize("module,spellings", sorted(_by_module(VENDORS).items()))
def test_every_provider_backend_is_in_the_readme(module: str, spellings: list[str]) -> None:
    assert any(f"`{s}:" in README for s in spellings), f"no spelling of {module} ({spellings}) is in the README"


# The paragraph that lists the decision models, which is the only place a
# reader looks for one. `gemini:` elsewhere in the README is the planner.
DECIDER_PARAGRAPH = next(p for p in README.split("\n\n") if "Decision models (`--decider`)" in p)


@pytest.mark.parametrize("module,spellings", sorted(_by_module(DECIDERS).items()))
def test_every_decider_backend_is_in_the_readme(module: str, spellings: list[str]) -> None:
    assert any(f"`{s}:" in DECIDER_PARAGRAPH or f"`{s}`" in DECIDER_PARAGRAPH for s in spellings), (
        f"no spelling of {module} ({spellings}) is in the decision models paragraph"
    )


@pytest.mark.parametrize("tool", [t.name for t in TOOLS])
def test_every_live_tool_is_in_the_readme(tool: str) -> None:
    assert f"`{tool}`" in README, f"Live tool {tool} is not in the README"


# The grammar block, which is what a reader treats as the command list.
GRAMMAR = README.split("## Command grammar", 1)[-1].split("```", 2)[1]


@pytest.mark.parametrize("verb", sorted(commands.MUTATING - set(commands.ELEMENT_VERBS)))
def test_every_mutating_verb_is_in_the_grammar_block(verb: str) -> None:
    # A verb that changes the user's machine or their clipboard belongs in the
    # list a reader treats as the command list, not only in commands.py.
    assert verb in GRAMMAR, f"mutating verb {verb!r} is not in the grammar block"


def test_the_element_verbs_name_both_spellings() -> None:
    # commands.py:319 accepts `click #N` as well as `press #N`.
    assert "press #N" in GRAMMAR
    assert "click #N" in GRAMMAR
