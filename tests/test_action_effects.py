"""The planner is told what its last actions did: a model shown only
`press #5 (ok)` pressed the same result again after it had opened."""

import asyncio

from freefall.elements import ElementStore, parse_table, table_changes
from freefall.types import Frame
from test_brain import DISPLAY, _live

W, H = 1280, 831


def _el(n, role, **kw):
    return {"n": n, "role": role, "x": 40, "y": 40 * n, "w": 200, "h": 30, **kw}


def _data(seq, elements, **kw):
    return {"table": f"e{seq}", "frame_seq": seq, "frame": [W, H], "elements": elements, **kw}


RESULTS = [
    _el(1, "AXLink", title="Jev result 1"),
    _el(2, "AXLink", title="Jev result 2"),
    _el(3, "AXStaticText", id="opened-label", value="Nothing opened"),
]
# The numbers moved: a banner came first.
OPENED = [
    _el(1, "AXButton", title="Close"),
    _el(2, "AXLink", title="Jev result 1"),
    _el(3, "AXLink", title="Jev result 2"),
    _el(4, "AXStaticText", id="opened-label", value="Opened Jev result 2"),
]


def _changes(a, b, **kw):
    return table_changes(parse_table(_data(1, a)), parse_table(_data(2, b, **kw)))


def test_changes_follow_names_and_not_numbers():
    assert _changes(RESULTS, OPENED) == [
        'statictext "opened-label" "Nothing opened" -> "Opened Jev result 2"',
        'now listed: button "Close"',
    ]
    assert _changes(RESULTS, RESULTS) == []


def test_a_disabled_button_and_long_lists_stay_short():
    on, off = [_el(1, "AXButton", title="Send")], [_el(1, "AXButton", title="Send", enabled=False)]
    assert _changes(on, off) == ['button "Send" is now disabled']
    many = on + [_el(n, "AXRow", title=f"Row {n}") for n in range(2, 12)]
    assert _changes(on, many)[0].endswith('row "Row 7" and 4 more')
    boxes = [_el(n, "AXCheckBox", title=f"Box {n}", value="0") for n in range(1, 10)]
    assert _changes(boxes, [{**e, "value": "1"} for e in boxes])[-1] == "and 3 more changes"


def test_a_cut_table_does_not_claim_elements_came_or_went():
    assert _changes(RESULTS, OPENED, truncated=True) == [
        'statictext "opened-label" "Nothing opened" -> "Opened Jev result 2"'
    ]


def test_a_change_late_in_a_long_text_shows_what_changed():
    a, b = "eggs " * 20, "eggs " * 20 + "milk"
    (line,) = _changes([_el(1, "AXTextArea", id="note", value=a)], [_el(1, "AXTextArea", id="note", value=b)])
    was, now = line.split(" -> ")
    assert "milk" in now and "milk" not in was and len(line) < 180


def test_rows_with_one_name_are_not_paired_by_position():
    def rows(values):
        return [_el(n, "AXStaticText", id="row", value=v) for n, v in enumerate(values, 1)]

    assert _changes(rows("ABC"), rows("CB")) == ['no longer listed: statictext "row" = "A"']
    assert _changes(rows("ABC"), rows("BCD")) == [
        'now listed: statictext "row" = "D"',
        'no longer listed: statictext "row" = "A"',
    ]
    two = [_el(n, "AXButton", title="Delete") for n in (1, 2)]
    assert _changes(two, [{**e, "enabled": False} for e in two]) == ['button "Delete" is now disabled'] * 2
    assert _changes(rows("AB"), rows("AXY")) == [
        'now listed: statictext "row" = "X", statictext "row" = "Y"',
        'no longer listed: statictext "row" = "B"',
    ]


def _run(script, after, fresh=True):
    brain, provider, _, _ = _live([script, 'done "opened"\n'], max_turns=2)
    brain.elements = ElementStore()
    brain.elements.receive(_data(brain.ring.newest().seq if brain.ring.newest() else 1, RESULTS))
    run = brain.executor.execute

    async def execute(cmd, frame):
        res = await run(cmd, frame)
        if cmd.verb in ("el_press", "el_type"):
            res.error = None  # the stand-in desktop has no elements to act on
            t = brain.ring.newest().t
            brain.ring.push(Frame(b"\xff\xd8moved", W, H, t, display=DISPLAY))
            if fresh:
                brain.elements.receive(_data(brain.ring.newest().seq, after))
        return res

    brain.executor.execute = execute
    asyncio.run(brain.run("open the second result"))
    return [c["messages"][1].content for c in provider.calls]


PRESSED = 'press #2 was link "Jev result 2"'
SHOWN = '"Nothing opened" -> "Opened Jev result 2"'


def test_the_next_turn_says_what_was_pressed_and_what_changed():
    first, second = _run("press #2\n", OPENED)[:2]
    assert "After your actions" not in first
    assert f'- {PRESSED} => statictext "opened-label" {SHOWN}' in second


def test_nothing_is_claimed_when_no_difference_was_read():
    """Clients cut long values and may not send a checkbox's state."""
    for second in (_run("press #2\n", RESULTS)[1], _run("press #2\n", OPENED, fresh=False)[1]):
        assert f"- {PRESSED}\n" in second and "=>" not in second.split("After your actions")[1]


def _notes(*reads, first=RESULTS, first_seq=1):
    """The lines after each read: (acted, frame seq, table seq, elements)."""
    brain, _, _, _ = _live(['done "x"\n'])
    out = []
    for acted, frame_seq, table_seq, elements in (([], 1, first_seq, first), *reads):
        planned, brain.table = brain.table, elements and parse_table(_data(table_seq, elements))
        brain._acted = list(acted)
        frame = Frame(b"\xff\xd8x", W, H, 1.0, display=DISPLAY)
        frame.seq = frame_seq
        brain._note_effects(planned, frame)
        out.append(list(brain._effects))
    return out[1:]


def test_a_late_change_completes_the_line():
    for elements, seq in ((RESULTS, 2), (OPENED, 1), (None, 0)):  # not yet, an older table, no table
        early, late = _notes((["press A"], 2, seq, elements), ([], 3, 3, OPENED))
        assert early == ["press A"] and len(late) == 1 and SHOWN in late[0]


def test_a_late_change_is_not_put_down_to_the_next_action_alone():
    lines = _notes((["press A"], 2, 1, RESULTS), (["press B"], 3, 3, OPENED))[-1]
    assert len(lines) == 1 and lines[0].startswith("press A; press B => ") and SHOWN in lines[0]


def test_a_new_action_after_a_seen_change_gets_its_own_line():
    lines = _notes((["press A"], 2, 2, OPENED), (["press B"], 3, 3, OPENED))[-1]
    assert len(lines) == 2 and SHOWN in lines[0] and lines[1] == "press B"


def test_a_turn_planned_on_an_old_table_only_names_its_actions():
    assert _notes((["press A"], 5, 5, OPENED), first_seq=0) == [["press A"]]


def test_typed_text_is_not_repeated_and_lines_stay_bounded():
    second = _run('type #3 "a long private sentence"\n', RESULTS)[1].split("After your actions")[1]
    assert 'type into statictext "opened-label"' in second and "private" not in second
    lines = _notes(*(([f"press {i}"], i + 2, i + 2, RESULTS) for i in range(30)))[-1]
    assert len(lines) == 1 and lines[0].count("press") == 6 and lines[0].startswith("earlier actions; press 24")
    flips = _notes(*(([f"press {i}"], i + 2, i + 2, (OPENED, RESULTS)[i % 2]) for i in range(30)))[-1]
    assert len(flips) == 4


def test_what_the_user_did_after_an_interrupt_is_not_reported():
    brain, provider, _, _ = _live(["press #2\n", 'done "x"\n'], max_turns=2)
    brain.elements = ElementStore()
    brain.elements.receive(_data(1, RESULTS))
    run = brain.executor.execute

    async def execute(cmd, frame):
        res = await run(cmd, frame)
        res.error = None
        brain.ring.push(Frame(b"\xff\xd8moved", W, H, brain.ring.newest().t, display=DISPLAY))
        brain.elements.receive(_data(brain.ring.newest().seq, OPENED))
        brain.interrupted.set()
        return res

    brain.executor.execute = execute
    asyncio.run(brain.run("open the second result"))
    assert "interrupted" in provider.calls[1]["messages"][1].content
    assert SHOWN not in provider.calls[1]["messages"][1].content


def test_a_session_without_tables_gets_the_same_context_as_before():
    for store in (None, ElementStore()):
        brain, provider, _, _ = _live(["click 10 10\n", 'done "x"\n'], max_turns=2)
        brain.elements = store
        asyncio.run(brain.run("open the second result"))
        assert "After your actions" not in provider.calls[1]["messages"][1].content


def test_a_change_already_shown_survives_a_late_or_missing_table():
    for elements, seq in ((OPENED, 2), (None, 0)):
        shown, later, after = _notes((["press A"], 2, 2, OPENED), ([], 3, seq, elements), (["press B"], 4, 4, OPENED))
        assert SHOWN in shown[0] and later == shown
        assert after[0] == shown[0] and after[1] == "press B"
