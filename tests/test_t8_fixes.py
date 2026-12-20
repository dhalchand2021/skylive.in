"""New-issue sweep batch 8: #2273, #2290 (+ later batch B)."""

from freefall.commands import parse_line
from freefall.decide.local import LocalDecider
from freefall.safety.gate import SafetyGate


def _gate(platform: str) -> SafetyGate:
    return SafetyGate(LocalDecider(), mode="off", platform=platform)


def test_the_confirmation_floor_asks_for_credential_field_names():
    """The floor's own comment promises send, delete, pay *and credentials*,
    but only `risky()` was consulted; the SENSITIVE_FIELD list bought one
    decider call and never a confirmation (#2290)."""
    cmd = parse_line('type "hunter2"')
    assert SafetyGate.floor(cmd, 'textfield "Card number"')
    assert SafetyGate.floor(cmd, 'textfield "Password"')
    assert SafetyGate.floor(cmd, 'button "Send"')  # the risky class still asks
    assert SafetyGate.floor(cmd, 'button "Cancel"') == ""  # backs out
    assert SafetyGate.floor(cmd, 'textfield "Your name"') == ""  # an ordinary name
