"""Return after plain type in a verified address/search bar runs without asking (#2048)."""

import asyncio

import pytest

from test_gate_round3 import STATE, lag, run
from test_server import send

BAR = dict(role="AXTextField", title="Address and search bar")  # Chrome's omnibox
CHAT = dict(role="AXTextArea", title="Message")


def report_bar_after_every_line():
    async def on_cmd(ws, c, ran):
        await asyncio.sleep(0.05)  # after the server noted the focus move
        await send(ws, "client.state", **STATE, ax_focus=dict(BAR, after_cmd=c["cmd_id"]))

    return on_cmd


@pytest.mark.parametrize(
    "script",
    [
        ['press return\ndone "x"\n'],
        ['type "youtube.com"\n', 'press return\ndone "x"\n'],
        ['type "youtube.com"\npress return\ndone "x"\n'],
        ['press cmd+l\n', 'type "youtube.com"\npress return\ndone "x"\n'],
        ['type "hello"\ntype " world"\npress return\ndone "x"\n'],
    ],
    ids=["return-alone", "type|return", "type+return", "cmd+l|type+return", "type+type+return"],
)
def test_return_in_the_address_bar_after_type_runs(monkeypatch, script):
    lag(monkeypatch)
    ran, asked = run(
        monkeypatch,
        [],
        script,
        focus=BAR,
        on_cmd=report_bar_after_every_line(),
        step_done=0.0,
        delay_s=0.05,
    )
    assert asked == [] and "press return" in ran, (ran, asked)


def test_return_after_type_in_chat_or_unknown_field_still_asks(monkeypatch):
    lag(monkeypatch)
    ran, asked = run(monkeypatch, [], ['type "hello"\npress return\ndone "x"\n'], focus=CHAT)
    assert asked and "press return" not in ran

    ran2, asked2 = run(monkeypatch, [], ['type "hello"\npress return\ndone "x"\n'], focus=None)
    assert asked2 == ["press return (the focused element is unknown)"] and "press return" not in ran2


def test_tab_or_shortcut_or_stale_focus_before_type_still_asks(monkeypatch):
    lag(monkeypatch)
    ran, asked = run(monkeypatch, [], ['press tab\ntype "youtube.com"\npress return\ndone "x"\n'], focus=BAR)
    assert asked == ["press return (the focused element is unknown)"] and "press return" not in ran

    ran2, asked2 = run(monkeypatch, [], ['type "youtube.com\\t"\npress return\ndone "x"\n'], focus=BAR)
    assert asked2 == ["press return (the focused element is unknown)"] and "press return" not in ran2


def test_carried_address_bar_focus_never_outlives_its_turn_without_fresh_report(monkeypatch):
    lag(monkeypatch)
    # Turn 1 types without Return; Turn 2 presses Return with NO fresh client report.
    ran, asked = run(
        monkeypatch,
        [],
        ['type "youtube.com"\n', 'press return\ndone "x"\n'],
        focus=BAR,
        step_done=0.0,
    )
    assert asked == ["press return (the focused element is unknown)"] and "press return" not in ran
