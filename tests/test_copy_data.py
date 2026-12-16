"""#129: copy what is on screen as CSV, JSON or a Markdown table.

The planner writes `data csv|json|markdown "..."`; the brain checks the
shape, merges later lines (keeping repeated rows, dropping only the scroll
overlap), gives one repair turn and then
a plain error, and sends the result to the client as `data.result`. Fake
model, synthetic frames, dry run: nothing is typed or clicked.
"""

import asyncio
import json

import pytest

from freefall import extract
from freefall.act.events import HeldState
from freefall.act.executor import ExecResult
from freefall.brain import BrainConfig
from freefall.brain.loop import Brain
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.commands import GUIDE_VERBS, MUTATING, Command, Rejected, parse_line, quote
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.types import Frame

from test_server import ack, client, send

INVOICES = 'Invoice,Amount,Status\nA-17,120.00,Paid\nA-18,"1,075.50",Open'


def data_line(fmt, text):
    return f"data {fmt} {quote(text)}"


# ----------------------------------------------------------------- grammar
def test_data_line_parses_with_a_format_tag():
    p = parse_line(data_line("csv", INVOICES))
    assert isinstance(p, Command) and p.verb == "data"
    assert p.args == {"format": "csv", "text": INVOICES}
    assert parse_line('data md "- one"').args["format"] == "markdown"
    assert parse_line("Data from the dashboard shows growth") is None  # prose
    for line, why in [
        ('data xml "<a/>"', "needs a format"),
        ("data csv a,b", "in quotes"),
        ('data json "[1, 2', "cut off"),
        ('data csv ""', "needs text"),
        ("data csv " + quote("x" * (extract.MAX_DATA_CHARS + 1)), "longer than"),
    ]:
        r = parse_line(line)
        assert isinstance(r, Rejected) and why in r.reason, (line, r)


def test_data_is_read_only_and_allowed_in_guide():
    assert "data" not in MUTATING and "data" in GUIDE_VERBS


# ---------------------------------------------------------------- checking
def test_csv_columns_must_match():
    d = extract.parse("csv", INVOICES)
    assert d.rows[2] == ["A-18", "1,075.50", "Open"] and d.count == 2
    assert d.render() == INVOICES
    with pytest.raises(extract.DataError, match="row 3 has 2 columns"):
        extract.parse("csv", "a,b,c\n1,2,3\n4,5")


def test_json_must_parse():
    assert extract.parse("json", '[{"a": 1}, {"a": 2}]').count == 2
    with pytest.raises(extract.DataError, match="JSON does not parse"):
        extract.parse("json", '[{"a": 1},')
    with pytest.raises(extract.DataError, match="array or an object"):
        extract.parse("json", '"just text"')


def test_markdown_table_or_list():
    t = extract.parse("markdown", "| Name | Qty |\n|---|---:|\n| Pen | 2 |\n| A \\| B | 3 |")
    assert t.rows == [["Name", "Qty"], ["Pen", "2"], ["A | B", "3"]]
    assert t.render() == "| Name | Qty |\n|---|---|\n| Pen | 2 |\n| A \\| B | 3 |"
    assert extract.parse("markdown", "- milk\n2. eggs").render() == "- milk\n- eggs"
    for bad, why in [
        ("| a | b |\n| 1 | 2 |", "separator"),
        ("| a | b |\n|---|---|\n| 1 |", "1 columns"),
        ("just a sentence", "not a Markdown table"),
    ]:
        with pytest.raises(extract.DataError, match=why):
            extract.parse("markdown", bad)


def test_merge_keeps_repeated_rows_drops_only_the_overlap_and_keeps_the_header_once():
    first, added = extract.merge(None, extract.parse("csv", "a,b\n1,2\n1,2\n3,4"))
    assert first.rows == [["a", "b"], ["1", "2"], ["1", "2"], ["3", "4"]] and added == 3
    more, added = extract.merge(first, extract.parse("csv", "a,b\n3,4\n3,5\n5,6"))
    assert more.render() == "a,b\n1,2\n1,2\n3,4\n3,5\n5,6" and added == 2
    again, added = extract.merge(more, extract.parse("csv", "a,b\n1,2\n7,8"))
    assert again.render().endswith("5,6\n1,2\n7,8") and added == 2
    with pytest.raises(extract.DataError, match="header changed"):
        extract.merge(more, extract.parse("csv", "x,y\n7,8"))
    with pytest.raises(extract.DataError, match="keep that format"):
        extract.merge(more, extract.parse("json", "[1]"))
    j, _ = extract.merge(None, extract.parse("json", '[{"a": 1}]'))
    j, added = extract.merge(j, extract.parse("json", '[{"a": 1}, {"a": 2}]'))
    assert json.loads(j.render()) == [{"a": 1}, {"a": 2}] and added == 1


@pytest.mark.parametrize(
    "fmt, text",
    [
        ("csv", "Item,Qty\nPen,1\nPen,1\nPen,1"),
        ("json", '[{"Item": "Pen", "Qty": 1}, {"Item": "Pen", "Qty": 1}, {"Item": "Pen", "Qty": 1}]'),
        ("markdown", "| Item | Qty |\n|---|---|\n| Pen | 1 |\n| Pen | 1 |\n| Pen | 1 |"),
    ],
)
def test_three_identical_rows_export_as_three_rows(fmt, text):
    data, added = extract.merge(None, extract.parse(fmt, text))
    assert data.count == 3 and added == 3
    out = data.render()
    if fmt == "csv":
        assert out.splitlines().count("Pen,1") == 3
    elif fmt == "json":
        assert json.loads(out) == [{"Item": "Pen", "Qty": 1}] * 3
    else:
        assert out.splitlines().count("| Pen | 1 |") == 3
    brain, rec, result = run_brain([data_line(fmt, text) + '\ndone "Copied"\n'])
    assert result.status == "done" and result.data == out
    assert [c.args["rows"] for c in rec.seen if c.verb == "data"] == [3]


# ------------------------------------------------------------- brain loop
class Recorder:
    """Takes what the brain sends after the gate; posts nothing."""

    def __init__(self):
        self.held = HeldState()
        self.killswitch = KillSwitch()
        self.seen: list[Command] = []

    async def execute(self, cmd, frame):
        self.seen.append(cmd)
        return ExecResult(cmd, posted_t=0.0)

    def release_all(self):
        return []


def run_brain(scripts, **cfg):
    ring = FrameRing(4)
    ring.push(Frame(b"\xff\xd8jpeg", 640, 400, 0.1), seq=1)
    rec = Recorder()
    brain = Brain(
        provider=FakeProvider(script=scripts),
        decider=None,
        ring=ring,
        executor=rec,
        gate=SafetyGate(None),
        clock=SessionClock(),
        printer=lambda _: None,
        config=BrainConfig(max_turns=4, **cfg),
    )
    return brain, rec, asyncio.run(brain.run("copy this table as CSV"))


def test_valid_csv_ends_the_task_with_the_data():
    brain, rec, result = run_brain([data_line("csv", INVOICES) + '\ndone "Copied 2 invoices"\n'])
    assert result.status == "done" and result.turns == 1
    assert result.data == INVOICES
    sent = [c for c in rec.seen if c.verb == "data"]
    assert len(sent) == 1 and sent[0].args["result"] == INVOICES and sent[0].args["rows"] == 2
    assert not {c.verb for c in rec.seen} & MUTATING  # read-only
    assert "data csv" in brain.provider.calls[0]["messages"][0].content  # the prompt lists it


def test_broken_json_gets_one_repair_turn():
    fixed = '[{"invoice": "A-17", "amount": 120}]'
    brain, rec, result = run_brain(
        [
            data_line("json", '[{"invoice": "A-17", "amount": 120},') + '\ndone "ok"\n',
            data_line("json", fixed) + '\ndone "ok"\n',
        ]
    )
    assert result.status == "done" and result.turns == 2
    assert json.loads(result.data) == json.loads(fixed)
    # The first done did not count, and the model was told why.
    second = brain.provider.calls[1]["messages"][1].content
    assert "was not kept: JSON does not parse" in second
    assert [c.args["rows"] for c in rec.seen if c.verb == "data"] == [1]


def test_bad_data_twice_is_a_plain_error():
    bad = data_line("csv", "a,b\n1,2,3")
    brain, rec, result = run_brain([bad + '\ndone "ok"\n', bad + '\ndone "ok"\n', 'done "never"\n'])
    assert result.status == "error" and result.turns == 2
    assert result.error.startswith("the data did not check out after a repair: CSV row 2 has 3 columns")
    assert not [c for c in rec.seen if c.verb == "data"] and result.data == ""


def test_a_cut_off_data_line_counts_as_bad_data():
    brain, rec, result = run_brain(['data csv "a,b\\n1,2\n', 'data csv "a,b\\n1,2"\ndone "ok"\n'])
    assert result.status == "done" and result.turns == 2 and result.data == "a,b\n1,2"


def test_rows_after_a_scroll_are_merged_without_duplicates():
    page1 = data_line("csv", "Invoice,Amount\nA-1,10\nA-2,20") + "\nscroll 320 200 0 300\n"
    page2 = data_line("csv", "Invoice,Amount\nA-2,20\nA-3,30") + '\ndone "3 invoices"\n'
    brain, rec, result = run_brain([page1, page2])
    assert result.status == "done" and result.data == "Invoice,Amount\nA-1,10\nA-2,20\nA-3,30"
    assert [c.args["rows"] for c in rec.seen if c.verb == "data"] == [2, 3]


def test_guide_mode_may_read_data():
    brain, rec, result = run_brain([data_line("markdown", "- milk\n- eggs") + "\n"], guide=True, dry_run=False)
    assert result.status == "done" and result.data == "- milk\n- eggs"


# ------------------------------------------------------- over the protocol
def test_the_client_gets_data_result_and_no_command(monkeypatch):
    planner = FakeProvider(script=data_line("csv", INVOICES) + '\ndone "Copied"\n')
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    async def run():
        async with client() as (ws, s):
            await send(ws, "input.text.append", text="copy this table as CSV")
            seen = []
            async with asyncio.timeout(5):
                while True:
                    ev = json.loads(await ws.recv())
                    seen.append(ev)
                    if ev["type"] == "computer.commands":
                        assert all(not c["line"].startswith("data") for c in ev["data"]["cmds"])
                        await ack(ws, ev["data"]["cmds"][0])
                    if ev["type"] == "task.updated" and ev["data"]["state"] == "done":
                        break
            results = [e["data"] for e in seen if e["type"] == "data.result"]
            assert results == [{"format": "csv", "text": INVOICES, "rows": 2}]
            assert not [e for e in seen if e["type"] == "error"]

    asyncio.run(run())


def test_bad_data_twice_reaches_the_client_as_an_error(monkeypatch):
    bad = data_line("json", "[1,") + "\n"
    planner = FakeProvider(script=[bad, bad])
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    async def run():
        async with client() as (ws, s):
            await send(ws, "input.text.append", text="copy this as JSON")
            async with asyncio.timeout(5):
                while True:
                    ev = json.loads(await ws.recv())
                    assert ev["type"] not in ("data.result", "computer.commands"), ev
                    if ev["type"] == "error":
                        assert ev["data"]["code"] == "error"
                        assert "did not check out after a repair" in ev["data"]["message"]
                        break

    asyncio.run(run())
