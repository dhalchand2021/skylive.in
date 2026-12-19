"""#2290 (candidate 2): confirmation floor covers unambiguous credentials, payment and recovery fields."""

from __future__ import annotations

import asyncio

import pytest

from freefall.commands import parse_line
from freefall.decide.base import Answer
from freefall.safety.gate import SafetyGate, sensitive_floor


class _LowScoreDecider:
    name = "low-score-stub"

    async def decide(self, questions, *, text="", images=()):
        return [Answer(name=q.name, choice="0", score=0.10, probs={}) for q in questions]


@pytest.mark.parametrize(
    "label",
    [
        "Card number",
        "Credit card",
        "CVV",
        "CVC",
        "Security code",
        "IBAN",
        "Account number",
        "Routing number",
        "OTP",
        "One-time code",
        "Verification code",
        "2FA",
        "Seed phrase",
        "Recovery phrase",
        "Mnemonic",
        "API key",
        "Private key",
        "Access token",
        "Password",
        "银行卡号",
        "验证码",
        "助记词",
        "私钥",
        "カード番号",
        "비밀번호",
    ],
)
def test_typing_into_credential_fields_always_confirms_despite_low_decider_score(label):
    assert sensitive_floor(label)
    gate = SafetyGate(_LowScoreDecider(), mode="mutating", threshold=0.5, fast_path=True)
    el = {"role": "Edit", "title": label, "x": 10, "y": 10, "w": 120, "h": 24}
    cmd = parse_line('type #7 "hunter2"', elements={"7": el})
    verdict = asyncio.run(gate.assess(cmd, context="fill form"))
    assert verdict.action == "confirm", (label, verdict)
    assert label in verdict.reason


@pytest.mark.parametrize("label", ["Order id", "Key", "Full name", "Search", "Document title", "Note"])
def test_ordinary_fields_do_not_trigger_credentials_floor(label):
    assert not sensitive_floor(label)
    gate = SafetyGate(_LowScoreDecider(), mode="mutating", threshold=0.5, fast_path=False)
    el = {"role": "Edit", "title": label, "x": 10, "y": 10, "w": 120, "h": 24}
    cmd = parse_line('type #7 "hello"', elements={"7": el})
    verdict = asyncio.run(gate.assess(cmd, context="fill form"))
    assert verdict.action == "allow", (label, verdict)


def test_pressing_credential_field_does_not_fire_typing_only_floor():
    gate = SafetyGate(_LowScoreDecider(), mode="mutating", threshold=0.5, fast_path=False)
    el = {"role": "Edit", "title": "Card number", "x": 10, "y": 10, "w": 120, "h": 24}
    cmd = parse_line("press #7", elements={"7": el})
    verdict = asyncio.run(gate.assess(cmd, context="focus card field"))
    assert verdict.action == "allow", verdict


def test_plain_type_with_under_focus_also_enforces_credentials_floor():
    gate = SafetyGate(_LowScoreDecider(), mode="mutating", threshold=0.5, fast_path=False)
    cmd = parse_line('type "4111"')
    verdict = asyncio.run(gate.assess(cmd, under='textfield "Card number"', context="checkout"))
    assert verdict.action == "confirm", verdict
    assert "Card number" in verdict.reason
