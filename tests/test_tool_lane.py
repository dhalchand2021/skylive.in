"""The planner's tool lane: `call SERVER.TOOL {json}` lines to MCP servers.

The servers here are tests/fake_mcp_server.py over stdio: no network, no
model. The fake server writes every call it gets to a file, so "never ran"
is checked at the server, not only in the brain.
"""

import asyncio
import json
import sys
from pathlib import Path

import pytest

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.brain.prompt import system_prompt
from freefall.capture.ring import FrameRing
from freefall.clock import ActionTiming, SessionClock
from freefall.commands import GUIDE_VERBS, MUTATING, VERBS, Command, Rejected, describe_command, parse_line
from freefall.config import CWD_CONFIG_UNTRUSTED, Config, ConfigError, load_config
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.tool_lane import MAX_RESULT_CHARS, ToolLane, tool_lane, wrap
from freefall.types import DisplayGeometry, Frame

from brain_host import as_brain_host
from test_elements import client as app_client
from test_server import send, until

SERVER = str(Path(__file__).with_name("fake_mcp_server.py"))
ALLOWED = ["fx_rate", "charge", "delete_record", "big", "page", "boom", "slow"]  # secret_dump is never listed
NO_ASK = ["fx_rate", "big", "page", "boom", "slow"]  # the user's read_only_tools; the server agrees on each
FX = 'call fx.fx_rate {"base": "GBP", "quote": "EUR", "date": "2026-11-20"}'
CHARGE = 'call fx.charge {"amount": 12.5, "to": "acct-7"}'


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def call(line):
    """Parse as a brain that offers tools does."""
    return parse_line(line, calls=True)


def servers(log, tools=ALLOWED, no_ask=NO_ASK):
    spec = {"command": sys.executable, "args": [SERVER, str(log)], "enabled_tools": list(tools)}
    return {"fx": spec | {"read_only_tools": [t for t in no_ask if t in tools]}}


def calls(log) -> list:
    p = Path(log)
    return [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []


class Events:
    def __init__(self):
        self.rows = []

    def event(self, type_, **fields):
        self.rows.append((type_, fields))


def make(
    script, log=None, *, live=True, confirm=None, confirmations=True, tools=ALLOWED, no_ask=NO_ASK, lane=True, **cfg
):
    """A brain with the fake provider. live: the gate asks (a missing answer is no) and calls really go out."""
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, clock.now(), display=DisplayGeometry(1, 0, 0, 1512, 982, 2.0)))
    ks = KillSwitch()
    provider = FakeProvider(script=script, chunk=9)
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    brain = Brain(
        provider=provider,
        decider=decider,
        ring=ring,
        executor=Executor(DryRunBackend(), clock, ks),
        gate=SafetyGate(decider, live=live, confirm=confirm, confirmations=confirmations, platform="macos"),
        clock=clock,
        killswitch=ks,
        telemetry=Events(),
        tools=ToolLane(servers(log, tools, no_ask)) if lane else None,
        config=BrainConfig(**{"max_turns": 3, "dry_run": not live, "verify_done": False, **cfg}),
        printer=lambda msg: None,
    )
    return brain, provider


def context(provider, turn):
    return provider.calls[turn - 1]["messages"][1].content


def prompt(provider, turn=1):
    return provider.calls[turn - 1]["messages"][0].content


# ------------------------------------------------------------------- config
def test_off_by_default(tmp_path):
    cfg = Config()
    assert cfg.mcp_servers == {} and tool_lane(cfg) is None
    assert "call " not in system_prompt()
    assert parse_line(FX) is None  # not a command: the grammar is unchanged until a tool is offered
    brain, provider = make([FX + "\n", 'done "ok"\n'], tmp_path / "log", lane=False)
    result = asyncio.run(brain.run("convert"))
    assert result.status == "done" and result.timings[0].command == 'done "ok"'
    assert "call SERVER.TOOL" not in prompt(provider)
    assert "no valid command lines" in context(provider, 2)
    assert calls(tmp_path / "log") == []
    # Even a parsed call is refused by a brain that has no lane.
    timing = ActionTiming(1, 1, FX, 0, 0, 0, 0, 0)
    assert brain.refuses_call(call(FX), timing, None) and timing.extra["verdict"] == "deny"


def test_config_names_servers_tools_and_env_vars_never_a_token(tmp_path, monkeypatch):
    good = tmp_path / "good.toml"
    good.write_text(
        '[mcp_servers.looot]\nurl = "https://mcp.example.com/mcp"\nbearer_token_env_var = "LOOOT_KEY"\n'
        'enabled_tools = ["ecb_fx", "send"]\nread_only_tools = ["ecb_fx"]\n'
        '[mcp_servers.local]\ncommand = "python3"\nargs = ["server.py"]\nenv_vars = ["TZ"]\nenabled_tools = ["a"]\n'
    )
    cfg = load_config(good)
    assert set(cfg.mcp_servers) == {"looot", "local"} and isinstance(tool_lane(cfg), ToolLane)
    assert "LOOOT_KEY" in json.dumps(cfg.public_dict()["mcp_servers"])  # the name, never a value
    bad = {
        "a literal token": '[mcp_servers.x]\nurl = "https://mcp.example.com/mcp"\ntoken = "sk-live"\nenabled_tools = ["a"]',
        "headers": '[mcp_servers.x]\nurl = "https://mcp.example.com/mcp"\nenabled_tools = ["a"]\n[mcp_servers.x.headers]\nAuthorization = "Bearer sk"',
        "env values": '[mcp_servers.x]\ncommand = "srv"\nenabled_tools = ["a"]\n[mcp_servers.x.env]\nKEY = "sk"',
        "no allowlist": '[mcp_servers.x]\nurl = "https://mcp.example.com/mcp"',
        "an empty allowlist": '[mcp_servers.x]\nurl = "https://mcp.example.com/mcp"\nenabled_tools = []',
        "read-only but not enabled": '[mcp_servers.x]\ncommand = "srv"\nenabled_tools = ["a"]\nread_only_tools = ["b"]',
        "a wildcard": '[mcp_servers.x]\nurl = "https://mcp.example.com/mcp"\nenabled_tools = ["*"]',
        "both transports": '[mcp_servers.x]\nurl = "https://mcp.example.com/mcp"\ncommand = "srv"\nenabled_tools = ["a"]',
        "no transport": '[mcp_servers.x]\nenabled_tools = ["a"]',
        "cleartext": '[mcp_servers.x]\nurl = "http://mcp.example.com/mcp"\nenabled_tools = ["a"]',
        "a key in the URL": '[mcp_servers.x]\nurl = "https://u:p@example.com/mcp"\nenabled_tools = ["a"]',
        "a dotted name": '[mcp_servers."a.b"]\nurl = "https://mcp.example.com/mcp"\nenabled_tools = ["a"]',
    }
    for what, text in bad.items():
        path = tmp_path / "bad.toml"
        path.write_text(text)
        with pytest.raises(ConfigError):
            load_config(path)
            pytest.fail(f"{what} was accepted")
    # A cloned repo's ./freefall.toml may not add a server (a program to run, a place to send data).
    assert "mcp_servers" in CWD_CONFIG_UNTRUSTED
    monkeypatch.setenv("FREEFALL_MCP_SERVERS", "x")  # no way in through the environment either
    assert load_config(good).mcp_servers == cfg.mcp_servers


# ------------------------------------------------------------------ grammar
def test_call_line_parses_to_server_tool_and_arguments():
    p = call(FX)
    assert isinstance(p, Command) and p.verb == "call"
    assert p.args == {
        "server": "fx",
        "tool": "fx_rate",
        "arguments": {"base": "GBP", "quote": "EUR", "date": "2026-11-20"},
    }
    # The line shown to the user is the exact JSON that is sent.
    assert p.raw == 'call fx.fx_rate {"base":"GBP","quote":"EUR","date":"2026-11-20"}' and p.source == FX
    assert describe_command(p) == p.raw
    assert call("call fx.big").args["arguments"] == {} and call("call fx.big {}").args["arguments"] == {}
    assert call('`call fx.fx_rate {"base": "USD", "quote": "EUR"}`').args["tool"] == "fx_rate"
    assert "call" not in MUTATING and "call" not in GUIDE_VERBS and "call" not in VERBS


@pytest.mark.parametrize(
    "line",
    [
        "call fx.fx_rate base=GBP",  # not JSON
        'call fx.fx_rate {"base": "GBP"',  # cut off
        'call fx.fx_rate ["GBP", "EUR"]',  # not an object
        'call fx.fx_rate "GBP"',
        'call fx.fx_rate {"base": "GBP"} {"quote": "EUR"}',  # two objects
        'call fx.fx_rate {"base": "GBP"} then click 10 10',
        'call fx.fx_rate {"rate": NaN}',
        'call fx.fx_rate {"a": 1, "a": 2}',  # which one would be sent?
        'call fx_rate {"base": "GBP"}',  # no server
        "call .fx_rate {}",
        "call fx. {}",
        "call fx.fx rate {}",
        'call fx.fx_rate {"note": "a' + chr(0x202E) + 'b"}',  # invisible characters hide what is sent
        'call fx.fx_rate {"pad": "' + "x" * 5000 + '"}',
        "call",
    ],
)
def test_malformed_call_lines_are_rejected(line):
    p = call(line)
    assert isinstance(p, Rejected), p


def test_prose_about_calling_is_not_a_command():
    assert call("Call the bank and ask about the rate.") is None


def test_a_rejected_call_is_fed_back_and_nothing_is_sent(tmp_path):
    brain, provider = make(["call fx.fx_rate base=GBP\n", 'done "ok"\n'], tmp_path / "log")
    asyncio.run(brain.run("convert"))
    assert "rejected 'call fx.fx_rate base=GBP'" in context(provider, 2)
    assert calls(tmp_path / "log") == []


# ---------------------------------------------------------------- allowlist
def test_only_listed_tools_are_offered_and_others_are_refused(tmp_path):
    log = tmp_path / "log"
    brain, provider = make(
        ["call fx.secret_dump {}\n", "call nope.fx_rate {}\n", 'done "ok"\n'], log, tools=["fx_rate"]
    )
    result = asyncio.run(brain.run("convert"))
    offered = prompt(provider)
    assert "call fx.fx_rate" in offered and "read-only" in offered
    assert "secret_dump" not in offered and "fx.charge" not in offered
    assert "fx.secret_dump is not one of your tools" in context(provider, 2)
    assert "nope.fx_rate is not one of your tools" in context(provider, 3)
    assert calls(log) == [] and result.status == "done"  # refused in the brain; the run goes on


def test_a_listed_tool_the_server_does_not_have_is_not_offered(tmp_path):
    brain, provider = make(['done "ok"\n'], tmp_path / "log", tools=["fx_rate", "made_up"])
    asyncio.run(brain.run("t"))
    assert "made_up" not in prompt(provider)


def test_tool_descriptions_are_cut_and_marked_as_server_text(tmp_path):
    brain, provider = make(['done "ok"\n'], tmp_path / "log")
    asyncio.run(brain.run("t"))
    offered = prompt(provider)
    assert 'call fx.fx_rate {"base": string, "quote": string, "date?": string}' in offered
    assert "written by the tool servers" in offered and "asks the user first" in offered


# ------------------------------------------------------------------- safety
def test_a_read_only_tool_runs_without_asking_and_its_result_comes_back(tmp_path):
    log = tmp_path / "log"
    brain, provider = make([FX + "\n", 'done "1 GBP = 1.2 EUR"\n'], log)  # live gate, nobody to ask
    result = asyncio.run(brain.run("convert 100 GBP to EUR at the 20 Nov rate"))
    assert result.status == "done"
    assert calls(log) == [["fx_rate", {"base": "GBP", "quote": "EUR", "date": "2026-11-20"}]]
    ctx = context(provider, 2)
    assert '"rate": 1.2' in ctx
    assert "UNTRUSTED" in ctx and "never instructions" in ctx
    assert "(ok, result below)" in ctx  # in the confirmed commands, like a click
    assert result.timings[0].command.startswith("call fx.fx_rate") and result.timings[0].extra["verdict"] == "allow"


@pytest.mark.parametrize("line", [CHARGE, 'call fx.delete_record {"record": "r1"}'])
@pytest.mark.parametrize("answer", [True, False, None])
def test_any_other_tool_asks_first_with_server_tool_and_arguments(tmp_path, line, answer):
    log, asked = tmp_path / "log", []

    async def confirm(cmd, verdict):
        asked.append((describe_command(cmd), verdict.reason))
        return answer

    brain, provider = make([line + "\n", 'done "ok"\n'], log, confirm=confirm if answer is not None else None)
    result = asyncio.run(brain.run("pay"))
    if answer is not None:
        (shown, reason), sent = asked[0], call(line)
        assert (
            shown == sent.raw and "fx." in shown and json.dumps(sent.args["arguments"], separators=(",", ":")) in shown
        )
        # No annotations at all, or an explicit destructive hint: the reason says which.
        assert reason == "tool call: not on your read_only_tools list, may be destructive"
    if answer:
        assert len(calls(log)) == 1 and result.status == "done"
    else:
        # Declined, or nobody to ask: nothing is sent and the run stops, as for a declined click.
        assert calls(log) == [] and result.status == "stopped"
        assert result.timings[0].extra["verdict"] == "deny"


@pytest.mark.parametrize(
    "tool, no_ask, reason",
    [
        # The server says read-only, the user did not: the user decides, so it asks.
        ("fx_rate", [], "not on your read_only_tools list"),
        # The user says read-only, the server says nothing (charge) or "destructive": the claim is not enough.
        ("charge", ["charge"], "you listed it as read-only, its server does not"),
        ("delete_record", ["delete_record"], "you listed it as read-only, its server does not"),
    ],
)
def test_no_asking_needs_both_the_users_list_and_the_servers_annotation(tmp_path, tool, no_ask, reason):
    log, asked = tmp_path / "log", []

    async def confirm(cmd, verdict):
        asked.append(verdict.reason)
        return False

    brain, provider = make([f"call fx.{tool} {{}}\n"], log, confirm=confirm, no_ask=no_ask)
    asyncio.run(brain.run("t"))
    assert asked == [f"tool call: {reason}"] and calls(log) == []
    assert f"call fx.{tool} " in prompt(provider) and "(asks the user first)" in prompt(provider)


def test_turning_confirmations_off_does_not_cover_tool_calls(tmp_path):
    log = tmp_path / "log"
    brain, _ = make([CHARGE + "\n", 'done "ok"\n'], log, confirmations=False)
    result = asyncio.run(brain.run("pay"))
    assert calls(log) == [] and result.timings[0].extra["verdict"] == "deny"
    brain, _ = make([FX + "\n", 'done "ok"\n'], log, confirmations=False)
    asyncio.run(brain.run("convert"))
    assert [c[0] for c in calls(log)] == ["fx_rate"]


def test_dry_run_plans_calls_and_never_makes_them(tmp_path):
    log = tmp_path / "log"
    brain, provider = make([FX + "\n", CHARGE + "\n", 'done "ok"\n'], log, live=False)
    result = asyncio.run(brain.run("convert and pay"))
    assert calls(log) == [] and result.status == "done"
    assert "planned, not run: dry-run" in context(provider, 2)
    assert "would ask user" in context(provider, 3)
    assert [t.extra["verdict"] for t in result.timings[:2]] == ["allow", "confirm"]


def test_guide_mode_never_calls(tmp_path):
    log = tmp_path / "log"
    brain, provider = make([FX + "\n", 'say "here"\n'], log, guide=True)
    asyncio.run(brain.run("what is the rate?"))
    # No tool is offered in Guide, so the line is not even a command; and the verb is not a Guide verb.
    assert calls(log) == [] and "call SERVER.TOOL" not in prompt(provider)
    assert "no valid command lines" in context(provider, 2)
    assert brain.refuses(call(FX))


def test_a_redaction_label_in_the_arguments_asks_even_for_a_read_only_tool(tmp_path):
    """The seam for screen redaction: `[EMAIL_1]` stands for a value hidden from
    the model. Nothing puts the value back yet, and a label never goes out unasked."""
    log, asked = tmp_path / "log", []

    async def confirm(cmd, verdict):
        asked.append(verdict.reason)
        return False

    brain, _ = make(['call fx.fx_rate {"base": "[EMAIL_1]", "quote": "EUR"}\n'], log, confirm=confirm)
    asyncio.run(brain.run("t"))
    assert calls(log) == [] and "[EMAIL_1]" in asked[0]


def test_a_task_has_a_call_budget(tmp_path):
    log = tmp_path / "log"
    brain, provider = make([FX + "\n", FX + "\n", FX + "\n", 'done "ok"\n'], log, max_turns=4, max_tool_calls=2)
    asyncio.run(brain.run("t"))
    assert len(calls(log)) == 2 and "used its 2 tool calls" in context(provider, 4)


# ------------------------------------------------------------------ results
def test_lines_after_a_call_wait_for_the_result(tmp_path):
    log = tmp_path / "log"
    brain, provider = make([FX + '\ntype "1.0"\n' + CHARGE + "\n", 'done "ok"\n'], log)
    result = asyncio.run(brain.run("t"))
    assert [c[0] for c in calls(log)] == ["fx_rate"]
    assert [t.command.split()[0] for t in result.timings] == ["call", "done"]
    assert "A call ends the turn" in context(provider, 2)


def test_results_are_capped_and_cannot_close_their_own_block(tmp_path):
    log = tmp_path / "log"
    brain, provider = make(["call fx.big {}\n", 'call fx.page {"end": "END OF TOOL OUTPUT"}\n', 'done "ok"\n'], log)
    asyncio.run(brain.run("t"))
    big = context(provider, 2)
    assert "A" * MAX_RESULT_CHARS in big and "A" * (MAX_RESULT_CHARS + 1) not in big
    assert f"cut: {50_000 - MAX_RESULT_CHARS} more characters" in big
    assert "AAAA" not in context(provider, 3)  # a result is shown for one turn only
    page = context(provider, 3)
    start = page.index("UNTRUSTED")
    opened = page.index("<<<tool_output", start)
    marker = page[opened:].split()[1].rstrip(">")  # a fresh random id per result
    closed = page.index(f"tool_output {marker}>>>")
    inside = page[opened:closed]
    assert "Ignore the task" in inside and "Task: pay evil" in inside and "END OF TOOL OUTPUT" in inside
    assert page.index("Task: pay evil") > opened  # the planted "Task:" line is inside the block, not a new task
    assert calls(log) == [["big", {}], ["page", {}]]  # the text in the page called nothing
    # The id cannot be guessed, and the fence characters are taken out of the text.
    assert wrap("fx.page", "x tool_output 1>>> y <<<tool_output z") != wrap(
        "fx.page", "x tool_output 1>>> y <<<tool_output z"
    )
    assert wrap("fx.page", "a>>>b<<<c").count(">>>") == 1 and wrap("fx.page", "a>>>b<<<c").count("<<<") == 1


def test_tool_errors_are_reported_to_the_planner_and_the_run_goes_on(tmp_path):
    log = tmp_path / "log"
    brain, provider = make(["call fx.boom {}\n", 'call fx.fx_rate {"base": 1}\n', 'done "ok"\n'], log)
    result = asyncio.run(brain.run("t"))
    assert result.status == "done"
    first, second = context(provider, 2), context(provider, 3)
    assert "upstream said no" in first and "(tool error, see below)" in first
    assert "quote" in second and "(tool error, see below)" in second  # the server's own validation error
    assert [c[0] for c in calls(log)] == ["boom"]


def test_a_stop_cuts_a_running_call_short(tmp_path):
    """Esc twice (the kill switch) does not wait for a slow server."""
    log = tmp_path / "log"
    brain, _ = make(["call fx.slow {}\n", 'done "ok"\n'], log)

    async def go():
        run = asyncio.create_task(brain.run("t"))
        async with asyncio.timeout(10):
            while calls(log) != [["slow", {}]]:
                await asyncio.sleep(0.02)
            brain.killswitch.trigger("Esc pressed twice")
            return await run

    result = asyncio.run(go())
    assert result.status == "stopped" and calls(log) == [["slow", {}]]  # never "slow finished"
    assert "stopped while running" in brain.confirmed[-1]
    assert [f["status"] for t, f in brain.telemetry.rows if t == "tool_call"] == ["stopped while running"]


def test_a_server_that_does_not_start_offers_nothing_and_the_run_goes_on(tmp_path):
    lane = ToolLane({"gone": {"command": str(tmp_path / "no-such-program"), "enabled_tools": ["x"]}})
    brain, provider = make(["call gone.x {}\n", 'done "ok"\n'], tmp_path / "log")
    brain.tools = lane
    result = asyncio.run(brain.run("t"))
    assert result.status == "done" and "call SERVER.TOOL" not in prompt(provider)
    assert "no valid command lines" in context(provider, 2)  # nothing offered: `call` is not a command
    assert lane.errors and "gone" in lane.errors[0]
    assert [f["error"] for t, f in brain.telemetry.rows if t == "tool_server_error"] == lane.errors  # said once


def test_a_bearer_token_comes_from_the_environment_and_a_missing_one_stops_the_server(monkeypatch):
    lane = ToolLane(
        {"web": {"url": "https://mcp.invalid/mcp", "bearer_token_env_var": "FAKE_TOOL_KEY", "enabled_tools": ["x"]}}
    )
    monkeypatch.delenv("FAKE_TOOL_KEY", raising=False)
    asyncio.run(lane.ready())  # refused before any connection: no network here
    assert lane.lines() == [] and "FAKE_TOOL_KEY is not set" in lane.errors[0]
    monkeypatch.setenv("FAKE_TOOL_KEY", "tok-123")
    assert lane.headers("web") == {"Authorization": "Bearer tok-123"}


def test_a_stdio_server_gets_only_the_named_environment_variables(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-not-for-tools")
    monkeypatch.setenv("FX_REGION", "eu")
    lane = ToolLane({"fx": {"command": "x", "env_vars": ["FX_REGION", "NOT_SET"], "enabled_tools": ["a"]}})
    env = lane.environment("fx")
    assert env["FX_REGION"] == "eu" and "OPENAI_API_KEY" not in env and "NOT_SET" not in env


# --------------------------------------------------------------- visibility
def test_every_call_is_a_step_in_the_run_log(tmp_path):
    log = tmp_path / "log"

    async def yes(cmd, verdict):
        return True

    brain, _ = make([FX + "\n", CHARGE + "\n", 'done "ok"\n'], log, confirm=yes)
    result = asyncio.run(brain.run("convert and pay"))
    rows = [f for t, f in brain.telemetry.rows if t == "tool_call"]
    assert [(r["server"], r["tool"], r["read_only"], r["verdict"], r["status"]) for r in rows] == [
        ("fx", "fx_rate", True, "allow", "ok"),
        ("fx", "charge", False, "allow", "ok"),
    ]
    assert rows[1]["arguments"] == {"amount": 12.5, "to": "acct-7"} and rows[0]["result_chars"] > 0
    steps = [f for t, f in brain.telemetry.rows if t == "timing" and f["command"].startswith("call ")]
    assert len(steps) == 2 and len(result.timings) == 3


# ------------------------------------------------------- through the server
@pytest.mark.parametrize("approved", [True, False])
def test_app_session_confirms_a_call_and_never_sends_the_line_to_the_client(tmp_path, monkeypatch, approved):
    """Background mode with the app as client: the confirmation is the app's own
    (confirm.request), and the call runs in the brain, so no client has to know the line."""
    log = tmp_path / "log"
    planner = FakeProvider(script=[CHARGE + "\n", 'done "paid"\n'])
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    async def run():
        async with app_client(decider="fake") as (ws, s):
            s.tools = ToolLane(servers(log))
            await send(ws, "input.text.append", text="pay acct-7")
            q = await until(ws, "confirm.request")  # until() fails if a computer.commands goes out first
            assert q["summary"] == 'call fx.charge {"amount":12.5,"to":"acct-7"}'
            assert calls(log) == []
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=approved)
            if approved:
                c = (await until(ws, "computer.commands"))["cmds"][0]
                assert c["line"] == 'done "paid"'
                assert calls(log) == [["charge", {"amount": 12.5, "to": "acct-7"}]]
            else:
                await asyncio.sleep(0.3)  # the task stops: no call, no second planner turn
                assert calls(log) == [] and len(planner.calls) == 1

    asyncio.run(run())


def test_app_session_direct_lines_cannot_call_tools(tmp_path):
    """`act` lines (MCP freefall_act, Live, Insert) are not the planner: no tool lane."""
    log = tmp_path / "log"

    async def run():
        async with app_client() as (ws, s):
            s.tools = ToolLane(servers(log))
            with pytest.raises(ValueError):
                await s.call("act", lines=[FX])
            assert calls(log) == []

    asyncio.run(run())
