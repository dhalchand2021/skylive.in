"""Drive mode verifies keyboard focus before typing (app InputFocus.swift).

The client reports the text input it verified in the ack's observed
(focus_role, focus_name, focus_editable). The brain uses that only to drop
the "focused element is unknown" floor; risk scores, the name floor and
password fields still ask as before, and so does Return in a verified text
input where Return may send or submit (aatmaj28 on #1368).
"""

import asyncio
import json

import pytest

from freefall.brain.loop import verified_focus
from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import UNKNOWN_FOCUS, SafetyGate, Verdict
from freefall.server.dispatch import recoverable

from brain_host import as_brain_host
from test_elements import client
from test_gate_round3 import lag
from test_server import send

SEARCH = {"focus_role": "AXTextField", "focus_name": "Search", "focus_editable": "true", "focus_verified": "true"}


@pytest.fixture(autouse=True)
def mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def gate(risk=0):
    return SafetyGate(FakeDecider({"risk": risk}), platform="macos")


def assess(g, line):
    return asyncio.run(g.assess(parse_line(line), None, "Task: search YouTube for Geo News"))


def test_verified_focus_reads_only_editable_non_secure_inputs():
    assert verified_focus(SEARCH) == {"role": "AXTextField", "title": "Search"}
    assert verified_focus({**SEARCH, "focus_editable": "false"}) is None
    assert verified_focus({**SEARCH, "focus_secure": "true"}) is None
    assert verified_focus({"via": "hid-events"}) is None
    assert verified_focus(None) is None
    assert verified_focus({**SEARCH, "focus_role": "x" * 65}) is None
    assert verified_focus({**SEARCH, "focus_name": "n" * 200})["title"] == "n" * 80


def test_unknown_focus_still_asks_without_a_verified_field():
    for line in ("press return", 'type "Geo News"'):
        v = assess(gate(), line)
        assert v.action == "confirm" and v.reason == UNKNOWN_FOCUS


def test_verified_search_field_drops_only_the_unknown_floor():
    g = gate()
    # A real search field (AXSearchField): its Return searches, it does not send.
    search = verified_focus({**SEARCH, "focus_role": "AXSearchField"})
    for line in ("press return", 'type "Geo News"'):
        cmd = parse_line(line)
        v = g.with_verified_focus(cmd, assess(g, line), search)
        assert v.action == "allow" and v.reason.startswith("focus verified")
    # Typing into a plain text field named "Search" still runs.
    v = g.with_verified_focus(parse_line('type "Geo News"'), assess(g, 'type "Geo News"'), verified_focus(SEARCH))
    assert v.action == "allow" and v.reason.startswith("focus verified")


def test_risky_field_name_still_asks():
    g = gate()
    send = verified_focus({**SEARCH, "focus_name": "Send message"})
    v = g.with_verified_focus(parse_line("press return"), assess(g, "press return"), send)
    assert v.action == "confirm" and v.reason.startswith("target is")


def test_high_risk_still_asks_with_a_verified_field():
    g = gate(risk=4)
    v0 = assess(g, "press return")
    assert v0.action == "confirm" and v0.reason != UNKNOWN_FOCUS
    assert g.with_verified_focus(parse_line("press return"), v0, verified_focus(SEARCH)) is v0


def test_other_verdicts_are_unchanged():
    g = gate()
    focus = verified_focus(SEARCH)
    for v in (Verdict("deny", "rule"), Verdict("allow"), Verdict("confirm", "no usable risk score: x")):
        assert g.with_verified_focus(parse_line("press return"), v, focus) is v
    unknown = Verdict("confirm", UNKNOWN_FOCUS, 0.0, 0.0, "fake")
    assert g.with_verified_focus(parse_line("press return"), unknown, None) is unknown
    # Tab then a space presses whatever took focus after the Tab: still asks.
    tab = parse_line('type "a\tb c"')
    assert g.with_verified_focus(tab, unknown, focus) is unknown


def test_input_not_focused_is_recoverable_in_drive_only_that_one():
    assert recoverable("input_not_focused: nothing has keyboard focus", "drive")
    assert recoverable("typed_text_not_seen: x", "drive") is None  # keys went out: stop
    assert recoverable("no_target_app", "drive") is None
    assert recoverable("no_target_app", "background")


# ------------------------------------------- Return in a verified text input

MESSAGE = {"focus_role": "AXTextArea", "focus_name": "Message", "focus_editable": "true", "focus_verified": "true"}
NAME = {"focus_role": "AXTextField", "focus_name": "Name", "focus_editable": "true", "focus_verified": "true"}
BAR = {"focus_role": "AXTextField", "focus_name": "Address and search bar", "focus_editable": "true"}
MAC_SEARCH = {"focus_role": "AXTextField", "focus_subrole": "AXSearchField", "focus_name": "Search",
              "focus_editable": "true", "focus_verified": "true"}


def verified(g, line, observed):
    return g.with_verified_focus(parse_line(line), assess(g, line), verified_focus(observed))


@pytest.mark.parametrize("observed", [MESSAGE, NAME, SEARCH], ids=["textarea-Message", "textfield-Name", "textfield-Search"])
@pytest.mark.parametrize("line", ["press return", "press shift+return", "hold return"])
def test_return_in_a_verified_text_input_where_it_may_send_asks(observed, line):
    v = verified(gate(), line, observed)
    assert v.action == "confirm" and "where Return may send" in v.reason, v


@pytest.mark.parametrize(
    "observed",
    [BAR, MAC_SEARCH, {**SEARCH, "focus_role": "AXSearchField"}],
    ids=["address-bar", "mac-search-subrole", "search-field"],
)
def test_return_in_a_verified_search_or_address_field_runs(observed):
    v = verified(gate(), "press return", observed)
    assert v.action == "allow" and v.reason.startswith("focus verified"), v


@pytest.mark.parametrize("observed", [MESSAGE, NAME])
def test_typing_into_a_verified_text_input_still_runs(observed):
    # Plain typing does not press Return: allowed on its own, verified or not.
    v = verified(gate(), 'type "hello"', observed)
    assert v.action == "allow", v


def test_mac_search_subrole_is_reported_as_a_search_field():
    assert verified_focus(MAC_SEARCH) == {"role": "AXSearchField", "title": "Search"}
    # Only a text field with that subrole is a search field.
    assert verified_focus({**MESSAGE, "focus_subrole": "AXSearchField"})["role"] == "AXTextArea"


# ------------------------------- end to end: acks carry the Drive focus fields

OBSERVED = {
    "textarea-Message": MESSAGE,
    "textfield-Name": NAME,
    "address-bar": BAR,
    "mac-search-subrole": MAC_SEARCH,
}


async def replay_with_acks(monkeypatch, script, observed):
    """Drive-mode task with the fake planner and a decider scoring 0.1; every
    ack carries observed, as the Drive client reports the field it verified.
    Returns (lines run, confirmations); every confirmation is refused."""
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", json.dumps({"risk": 0.4, "step_done": 0.0}))
    planner = FakeProvider(script=script, delay_s=0.05)
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    ran, asked = [], []
    as_brain_host(monkeypatch, "macos")
    async with client(decider="fake", platform="macos") as (ws, _s):
        await asyncio.sleep(0.05)
        await send(ws, "input.text.append", text="Write a note.")
        async with asyncio.timeout(10):
            while True:
                event = json.loads(await ws.recv())
                kind, data = event["type"], event["data"]
                if kind == "computer.commands":
                    for c in data["cmds"]:
                        ran.append(c["line"])
                        await send(
                            ws,
                            "computer.command.results",
                            results=[dict(cmd_id=c["cmd_id"], at=1, ok=True, observed=observed)],
                        )
                elif kind == "confirm.request":
                    asked.append(data["summary"])
                    await send(ws, "confirm.reply", confirm_id=data["confirm_id"], approved=False)
                elif kind == "task.updated" and data.get("state") in ("done", "failed", "stopped", "cancelled"):
                    return ran, asked


SAME_REPLY = ['type "hello"\npress return\ndone "x"\n']


@pytest.mark.parametrize("case", ["textarea-Message", "textfield-Name"])
def test_e2e_return_after_type_in_a_verified_text_input_asks(monkeypatch, case):
    lag(monkeypatch)
    ran, asked = asyncio.run(replay_with_acks(monkeypatch, SAME_REPLY, OBSERVED[case]))
    assert "press return" not in ran and len(asked) == 1 and "where Return may send" in asked[0], (ran, asked)


@pytest.mark.parametrize("case", ["address-bar", "mac-search-subrole"])
def test_e2e_return_after_type_in_a_verified_search_or_address_field_runs(monkeypatch, case):
    lag(monkeypatch)
    ran, asked = asyncio.run(replay_with_acks(monkeypatch, SAME_REPLY, OBSERVED[case]))
    assert asked == [] and "press return" in ran, (ran, asked)
