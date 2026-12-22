"""Scoring checks for the simulated Mac, independent of WebSocket timing."""

import pytest

from everyday_cases import Outcome, calculator_sum, switch_to_safari
from everyday_mac import FakeMac


@pytest.mark.parametrize(
    ("after_open", "target"),
    [
        pytest.param('open "Mail"', "Mail", id="later-open"),
        pytest.param("click 10 10", "Finder", id="click"),
        pytest.param("double 10 10", "Finder", id="double-click"),
        pytest.param("move 10 10", "Finder", id="move"),
        pytest.param("drag 10 10 20 20", "Finder", id="drag"),
        pytest.param("scroll 10 10 0 5", "Finder", id="scroll"),
        pytest.param("press #1", "Finder", id="press-element"),
        pytest.param('type #1 "hello"', "Finder", id="type-element"),
        pytest.param("focus #1", "Finder", id="focus-element"),
        pytest.param("wait 0.1", "Safari", id="wait"),
    ],
)
def test_switch_to_safari_checks_the_final_key_target(after_open, target):
    mac = FakeMac(front="Finder", running={"Safari"})
    for line in ('open "Safari"', after_open):
        ok, error, _ = mac.run(line)
        assert ok, error

    assert mac.front == "Finder"  # Background mode leaves Finder in front.
    assert mac.key_app == target
    if after_open.startswith("type"):
        assert mac.typed == {"Finder": "hello"}
    outcome = Outcome(state="done", errors=(), model_turns=2)
    assert (switch_to_safari(mac, outcome) is None) == (target == "Safari")


def test_switch_to_safari_in_drive_uses_the_front_app():
    mac = FakeMac(front="Finder", mode="drive")
    ok, error, _ = mac.run('open "Safari"')
    assert ok, error
    assert mac.front == "Safari"
    assert switch_to_safari(mac, Outcome(state="done", errors=(), model_turns=2)) is None


@pytest.mark.parametrize(
    ("lines", "correct"),
    [
        pytest.param(('type "2+4"',), False, id="pending-sum"),
        pytest.param(('type "4"',), False, id="bare-operand"),
        pytest.param(('type "4="',), False, id="bare-result"),
        pytest.param(('type "1+3="',), False, id="different-sum"),
        pytest.param(('type "2*2="',), False, id="different-operation"),
        pytest.param(('type "2+2+0="',), False, id="extra-operand"),
        pytest.param(('type "2.00000000000000001+2="',), False, id="rounded-display"),
        pytest.param(('type "-4="',), False, id="leading-minus"),
        pytest.param(("press 2", "press plus", "press plus", "press 4", "press equals"), False, id="double-plus"),
        pytest.param(('type "2+2=4"',), False, id="pending-after-sum"),
        pytest.param(('type "2+2=1+3="',), False, id="replaced-result"),
        pytest.param(('type "2+2="',), True, id="typed-equals"),
        pytest.param(('type "2.0+2="',), True, id="decimal"),
        pytest.param(('type "02+2="',), True, id="leading-zero"),
        pytest.param(('type "2+002.00="',), True, id="padded-second-operand"),
        pytest.param(('type "2+"', 'type "2="'), True, id="split-input"),
        pytest.param(('type "2+2"', "press return"), True, id="return-key"),
        pytest.param(("press 2", "press plus", "press 2", "press equals"), True, id="named-keys"),
        pytest.param(('type "2+2"', "press equal"), True, id="equal-key"),
    ],
)
def test_calculator_sum_requires_the_requested_calculation(lines, correct):
    mac = FakeMac(front="Finder")
    for line in ('open "Calculator"', *lines):
        ok, error, _ = mac.run(line)
        assert ok, error

    assert mac.calc_display == "4"  # The display alone cannot distinguish these cases.
    outcome = Outcome(state="done", errors=(), model_turns=3)
    assert (calculator_sum(mac, outcome) is None) == correct


@pytest.mark.parametrize(
    ("key", "expression", "display", "correct"),
    [
        pytest.param("c", "", "0", False, id="clear"),
        pytest.param("equals", "2+2", "4", True, id="equals-again"),
    ],
)
def test_calculator_after_completed_sum(key: str, expression: str, display: str, correct: bool) -> None:
    mac = FakeMac(front="Finder")
    for line in ('open "Calculator"', 'type "2+2="'):
        ok, error, _ = mac.run(line)
        assert ok, error
    outcome = Outcome(state="done", errors=(), model_turns=3)
    assert calculator_sum(mac, outcome) is None

    ok, error, _ = mac.run(f"press {key}")
    assert ok, error
    assert mac.calc_input == ""
    assert mac.calc_last == expression
    assert mac.calc_display == display
    assert (calculator_sum(mac, outcome) is None) == correct


def test_calculator_rejects_a_bare_plus_key():
    mac = FakeMac(front="Calculator")
    ok, _, _ = mac.run("press +")
    assert not ok
    assert not mac.calc_input


def test_trailing_operator_does_not_finish_a_sum():
    mac = FakeMac(front="Calculator")
    mac.run('type "2+2+="')
    assert mac.calc_display != "4"
    assert not mac.calc_last
