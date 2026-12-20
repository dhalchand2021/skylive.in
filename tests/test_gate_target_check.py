"""Before a send, submit, delete or purchase, check the target is the right one.

Public #131, second slice: the gate already asks before a consequential line;
now, before it asks, it checks that the window, chat or record is the one the
task named. A mismatch blocks the line and the model replans; "not sure" only
adds the evidence to the question. No other line pays for a decider call, and a
broken decider falls back to the offline answer instead of passing.
"""

import asyncio


from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.safety.gate import SafetyGate


TASK = "tell Anna I'm late"


def gate(decider=None):
    return SafetyGate(decider or FakeDecider({"risk": 4}), platform="macos")


async def assess(line, decider=None, task=TASK, **kw):
    d = decider or FakeDecider({"risk": 4})
    return await gate(d).assess(parse_line(line), None, f"Task: {task}", task=task, **kw), d


def questions(d: FakeDecider) -> list[list[str]]:
    return [c["questions"] for c in d.calls]


def test_a_mismatch_blocks_the_send():
    v, _ = asyncio.run(assess("press return", FakeDecider({"risk": 4, "target_matches": 0.0})))
    assert v.action == "deny"
    assert "not the one the task names" in v.reason


CHAT = 'group "Chat with Priya"'


def test_a_mismatch_names_the_target_it_found():
    # The action lands on an element whose name is another person: the offline
    # answer reads the names in it, so the refusal can say whose chat it is.
    v, _ = asyncio.run(assess("press return", FakeDecider({"risk": 4}), under=CHAT))
    assert v.action == "deny"
    assert "Priya" in v.reason


def test_a_match_asks_as_before_and_says_why():
    v, _ = asyncio.run(
        assess("press return", FakeDecider({"risk": 4, "target_matches": 1.0}), under='group "Chat with Anna"')
    )
    assert v.action == "confirm"
    assert "(the target matches: Anna)" in v.reason


def test_an_unknown_target_asks_as_before_and_claims_nothing():
    # Nothing on screen names anyone, so there is no match to announce: the
    # line asks with the reason it had before the check, not a match on top.
    v, _ = asyncio.run(
        assess("press return", FakeDecider({"risk": 4, "target_matches": 0.5}), under='textarea "Message"')
    )
    unchecked, _ = asyncio.run(assess("press return", FakeDecider({"risk": 4}), task="open the settings window"))
    assert v.action == "confirm"
    assert v.reason == unchecked.reason
    assert "target matches" not in v.reason


def test_a_decider_that_is_not_sure_is_not_a_match():
    # 0.6 is neither a mismatch to block on nor a match to promise.
    v, _ = asyncio.run(assess("press return", FakeDecider({"risk": 4, "target_matches": 0.6})))
    assert v.action == "confirm"
    assert "target matches" not in v.reason


def test_a_decider_that_is_not_sure_does_not_overrule_a_name_on_screen():
    # The offline view is sure the chat is someone else's; a decider that
    # shrugs does not turn that into a send.
    v, _ = asyncio.run(assess("press return", FakeDecider({"risk": 4, "target_matches": 0.5}), under=CHAT))
    assert v.action == "deny" and "Priya" in v.reason


def test_a_line_that_does_not_ask_makes_no_extra_call():
    # A plain click at low risk: allowed, and the decider is asked about risk
    # only, never about the target.
    v, d = asyncio.run(assess("click 10 10", FakeDecider({"risk": 0.0})))
    assert v.action == "allow"
    assert questions(d) == [["risk"]]


def test_a_task_that_names_nobody_does_not_block():
    # Nothing to compare: the line asks as before, and is never denied.
    v, _ = asyncio.run(
        assess("press return", FakeDecider({"risk": 4, "target_matches": 0.0}), task="open the settings window")
    )
    assert v.action in ("confirm", "allow")


def test_a_broken_decider_falls_back_to_the_offline_answer():
    class BrokenOnTarget(FakeDecider):
        """Scores the risk, then fails when the target is asked about."""

        async def decide(self, questions_, **kw):
            if questions_[0].name == "target_matches":
                raise RuntimeError("the decider is down")
            return await super().decide(questions_, **kw)

    v, _ = asyncio.run(assess("press return", BrokenOnTarget({"risk": 4}), under=CHAT))
    assert v.action == "deny"  # the offline answer still caught the wrong chat
    assert "Priya" in v.reason


def test_an_answer_without_a_probability_falls_back_to_the_offline_answer():
    class Silent(FakeDecider):
        async def decide(self, questions_, **kw):
            from freefall.decide.base import Answer

            return [Answer(questions_[0].name, questions_[0].kind, backend="silent")]

    v, _ = asyncio.run(assess("press return", Silent({"risk": 4}), under=CHAT))
    assert v.action == "deny"


def test_the_offline_answer_decides_when_no_decider_is_configured():
    # With no decider the offline risk check decides whether the line asks; a
    # task with a send word in it makes this one ask, and then the offline
    # target answer blocks it.
    task = 'send "running late" to Anna'
    v = asyncio.run(
        SafetyGate(None, platform="macos").assess(
            parse_line("press return"), None, f"Task: {task}", task=task, under=CHAT
        )
    )
    assert v.action == "deny" and "Priya" in v.reason


def test_the_evidence_reaches_the_question_the_user_reads():
    # The pill shows the gate's reason, so the name has to be in it.
    v, _ = asyncio.run(assess("press return", FakeDecider({"risk": 4}), under=CHAT))
    assert "Priya" in v.reason
