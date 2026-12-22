"""One-app mode: with a target app and `only_target_app`, the gate denies a
line it knows would act outside that app.

Today the Mac client keeps a session inside its target app (Private mode:
`off_target_app`, `off_target_window`, keys posted to the target's process).
The gate knew nothing of the target, so the brain relied on the client alone,
and a session with a target app on the whole screen in Drive could click and
type anywhere. With `only_target_app` the gate denies, before the line leaves
the brain: `open` of anything but the target (or an http(s) link, which the
client sends to the target when it is a browser), and an acting line while the
client reports another app in front. A deny is not a question: turning
confirmations off does not change it.

The fake decider scores every action 0. No model calls, no network, no OS
input.
"""

import asyncio

import pytest

from freefall import config
from freefall.commands import Command, parse_line
from freefall.config import CWD_CONFIG_UNTRUSTED, Config
from freefall.decide.fake import FakeDecider
from freefall.elements import parse_table
from freefall.safety.gate import SafetyGate, Verdict
from freefall.server.dispatch import WireGate
from freefall.server.session import Session

from test_elements import FIELD, payload

TABLE = parse_table(payload(FIELD))
FOCUS = [TABLE.elements[1]]


class Pinned(SafetyGate):
    """A gate that is told which app is in front, as the server's gate reads
    it from the client's last report."""

    def __init__(self, *args, front=(None, None), **kw):
        super().__init__(*args, **kw)
        self.reported = front

    def front(self):
        return self.reported


def gate(target: str | None = "Notes", only: bool = True, front=(None, None), **kw) -> Pinned:
    return Pinned(
        FakeDecider({"risk": 0}), platform="macos", target_app=target, only_target_app=only, front=front, **kw
    )


def parsed(line: str) -> Command:
    cmd = parse_line(line, elements=TABLE)
    assert isinstance(cmd, Command), cmd
    return cmd


def assess(g: SafetyGate, line: str, **kw) -> Verdict:
    return asyncio.run(g.assess(parsed(line), None, "Task: tidy my notes", targets=FOCUS, **kw))


def check(g: SafetyGate, line: str) -> Verdict:
    return asyncio.run(g.finalize(parsed(line), asyncio.run(g.assess(parsed(line), None, "Task: tidy", targets=FOCUS))))


SLACK = ("Slack", "com.tinyspeck.slackmacgap")
NOTES = ("Notes", "com.apple.Notes")


# ------------------------------------------------------------------- open
@pytest.mark.parametrize(
    "line",
    [
        'open "Mail"',
        'open "Safari"',
        'open "Slack.app"',
        'open "com.apple.mail"',
        'open "~/Documents"',
        'open "~/Downloads"',
        'open "/System/Applications/Mail.app"',
        # A path that only ends in the target's name is another bundle.
        'open "/tmp/x/Notes.app"',
        'open "mailto:ana@example.com?subject=hello"',
        # A bare domain is not known to be a link here: write the address out.
        'open "example.com"',
        'open "Notes helper"',
    ],
)
def test_open_of_anything_but_the_target_is_denied(line):
    v = assess(gate(), line)
    assert v.action == "deny", (line, v)
    assert "Notes" in v.reason and "only" in v.reason


@pytest.mark.parametrize(
    "line",
    ['open "file:///Users/ana/.aws/credentials"', 'open "x-apple.systempreferences:com.apple.preference.security"'],
)
def test_other_link_schemes_never_reach_the_gate(line):
    # The parser already refuses them (open_scheme_refused), target or not.
    assert not isinstance(parse_line(line), Command)


@pytest.mark.parametrize("line", ['open "Notes"', 'open "notes"', 'open "Notes.app"', 'open " NOTES "'])
def test_open_of_the_target_itself_is_allowed(line):
    v = assess(gate(), line)
    assert v.action == "allow", (line, v)


@pytest.mark.parametrize("target", ["com.apple.Notes", "Notes.app"])
def test_the_target_may_be_named_by_bundle_id_or_with_its_suffix(target):
    assert assess(gate(target=target), f'open "{target}"').action == "allow"
    assert assess(gate(target=target), 'open "Slack"').action == "deny"


@pytest.mark.parametrize(
    ("target", "line"),
    [
        ("com.apple.Notes", 'open "Notes"'),
        ("com.apple.Notes", 'open "Notes.app"'),
        ("Notes", 'open "com.apple.Notes"'),
    ],
)
def test_open_reaches_the_target_only_as_it_was_given(target, line):
    # The gate holds one spelling of the target and no table of which name
    # goes with which bundle id, so the same app under its other spelling is
    # denied like any other app. The reason names the line that works.
    v = assess(gate(target=target), line)
    assert v.action == "deny", (target, line, v)
    assert f'open reaches only "{target}"' in v.reason
    assert assess(gate(target=target), f'open "{target}"').action == "allow"


def test_a_target_given_as_a_bundle_id_still_matches_the_app_in_front_by_that_id():
    # The client reports the front app's name and its bundle id, so here the
    # bundle id is enough; and with another app in front the way back is the
    # target as it was given.
    notes = ("Notes", "com.apple.Notes")
    assert assess(gate(target="com.apple.Notes", front=notes), 'type "hello"').action == "allow"
    v = assess(gate(target="com.apple.Notes", front=SLACK), 'type "hello"')
    assert v.action == "deny" and 'open "com.apple.Notes"' in v.reason


@pytest.mark.parametrize(
    "line", ['open "https://example.com/docs"', 'open "http://localhost:8000"', 'open "HTTPS://example.com"']
)
def test_a_web_link_is_left_to_the_client(line):
    # With a target app the client opens a link only in the target, and only
    # when it is a browser (`off_target_app` otherwise).
    assert assess(gate(target="Safari"), line).action == "allow"


# --------------------------------------------------- another app in front
@pytest.mark.parametrize(
    "line",
    [
        'type "hello"',
        "press return",
        "press cmd+v",
        "click 40 40",
        "double 40 40",
        "drag 10 10 40 40",
        "copy 10 10 40 40",
        "hold shift",
        'type #1 "hello"',
        "press #1",
    ],
)
def test_an_acting_line_is_denied_while_another_app_is_in_front(line):
    v = assess(gate(front=SLACK), line)
    assert v.action == "deny", (line, v)
    assert "Slack" in v.reason and "Notes" in v.reason


@pytest.mark.parametrize("line", ['type "hello"', "press return", "click 40 40", "press #1"])
def test_the_target_in_front_acts_as_before(line):
    # Whatever the gate said without the setting, it says with it.
    with_it, without = assess(gate(front=NOTES), line), assess(gate(only=False, front=NOTES), line)
    assert (with_it.action, with_it.reason) == (without.action, without.reason)
    assert with_it.action != "deny"


@pytest.mark.parametrize(
    "target, front",
    [
        ("notes", ("Notes", None)),
        ("Notes.app", ("Notes", "com.apple.Notes")),
        ("com.apple.Notes", ("Notes", "com.apple.Notes")),
        ("com.apple.notes", ("Notas", "com.apple.Notes")),
    ],
)
def test_the_target_matches_by_name_or_bundle_id_whatever_the_case(target, front):
    assert assess(gate(target=target, front=front), 'type "hello"').action == "allow"


@pytest.mark.parametrize("front", [(None, None), (None, "com.tinyspeck.slackmacgap"), ("", None)])
def test_an_unknown_front_app_is_not_a_reason_to_deny(front):
    # Private mode and Background post keys to the target's process and the
    # client reports no other app's name: nothing here says "outside".
    assert assess(gate(front=front), 'type "hello"').action == "allow"


@pytest.mark.parametrize(
    "line", ["scroll 40 40 0 -3", "move 40 40", "wait 200", "release all", 'say "hi"', 'done "ok"']
)
def test_reading_and_letting_go_are_never_denied(line):
    v = assess(gate(front=SLACK), line)
    assert v.action == "allow", (line, v)


def test_the_way_back_is_open():
    # The reason tells the model what still works: open the target again.
    g = gate(front=SLACK)
    v = assess(g, "click 40 40")
    assert v.action == "deny" and 'open "Notes"' in v.reason
    assert assess(g, 'open "Notes"').action == "allow"


@pytest.mark.parametrize("line", ["press cmd+tab", "press cmd+space", "click 40 40"])
def test_the_step_that_leaves_the_target_is_not_known_ahead(line):
    # A limit, pinned: with the target in front, a step that brings another
    # app forward runs like any other. What follows is denied once the client
    # reports the other app.
    g = gate(front=NOTES)
    assert assess(g, line).action != "deny"
    g.reported = SLACK
    assert assess(g, 'type "hello"').action == "deny"


# ------------------------------------------------- a deny, not a question
def test_the_user_is_not_asked_and_cannot_be_talked_into_it():
    asked = []

    async def confirm(cmd, verdict):
        asked.append(cmd.raw)
        return True

    g = gate(front=SLACK, live=True, confirm=confirm)
    assert check(g, 'type "hello"').action == "deny"
    assert check(g, 'open "Mail"').action == "deny"
    assert asked == []


def test_confirmations_off_does_not_lift_it():
    g = gate(front=SLACK, live=True, confirmations=False)
    assert check(g, 'type "hello"').action == "deny"
    assert check(g, 'open "Mail"').action == "deny"


def test_dry_run_reports_the_deny_too():
    assert check(gate(front=SLACK), "click 40 40").action == "deny"


def test_the_front_app_is_read_again_in_command_order():
    # Assessed while Notes was in front; by the time the line runs the client
    # reports Slack (an earlier line of the same turn clicked its window).
    g = gate(front=NOTES)
    cmd = parsed('type "hello"')
    v = asyncio.run(g.assess(cmd, None, "Task: tidy", targets=FOCUS))
    assert v.action == "allow"
    g.reported = SLACK
    assert asyncio.run(g.finalize(cmd, v)).action == "deny"


# ---------------------------------------------------------------- opt-in
@pytest.mark.parametrize("line", ['open "Safari"', 'open "~/Documents"', 'type "hello"', "click 40 40"])
def test_without_the_setting_a_target_app_denies_nothing_here(line):
    assert assess(gate(only=False, front=SLACK), line).action == "allow"


@pytest.mark.parametrize("line", ['open "Safari"', 'type "hello"', "click 40 40"])
def test_the_setting_without_a_target_app_denies_nothing(line):
    assert assess(gate(target=None, front=SLACK), line).action == "allow"
    assert assess(gate(target="  ", front=SLACK), line).action == "allow"


def test_a_gate_that_is_told_nothing_about_the_front_app_only_checks_open():
    g = SafetyGate(FakeDecider({"risk": 0}), platform="macos", target_app="Notes", only_target_app=True)
    assert asyncio.run(g.assess(parsed('type "hello"'), None, "", targets=FOCUS)).action == "allow"
    assert asyncio.run(g.assess(parsed('open "Slack"'), None, "")).action == "deny"


# ------------------------------------------------------- config and server
def test_config_default_and_untrusted_cwd_config():
    # Off by default; a config file in a cloned repo cannot turn it off.
    assert Config().only_target_app is False
    assert "only_target_app" in CWD_CONFIG_UNTRUSTED


def test_the_setting_is_read_from_the_user_config_or_a_named_file(monkeypatch, tmp_path):
    user = tmp_path / "config.toml"
    user.write_text("only_target_app = true\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATHS", [user, config.CWD_CONFIG])
    assert config.load_config().only_target_app is True
    monkeypatch.setattr(config, "CONFIG_PATHS", [tmp_path / "absent.toml", config.CWD_CONFIG])
    assert config.load_config().only_target_app is False
    assert config.load_config(user).only_target_app is True  # --config


def test_a_config_file_in_the_working_directory_cannot_set_it(monkeypatch, tmp_path, capsys):
    # Neither on nor off: the file can ride along with a cloned repo.
    user = tmp_path / "config.toml"
    (tmp_path / "freefall.toml").write_text("only_target_app = true\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATHS", [tmp_path / "absent.toml", config.CWD_CONFIG])
    assert config.load_config().only_target_app is False
    assert "ignoring only_target_app" in capsys.readouterr().err
    user.write_text("only_target_app = true\n")
    (tmp_path / "freefall.toml").write_text("only_target_app = false\n")
    monkeypatch.setattr(config, "CONFIG_PATHS", [user, config.CWD_CONFIG])
    assert config.load_config().only_target_app is True


def wire(mode: str, capture: str, state: dict, only: bool = True, target: str | None = "Notes"):
    s = Session(Config(decider="fake", only_target_app=only))
    s.cmd_id = "c_test"
    s.platform = "macos"
    s.local = False  # a remote client: the only kind that has Private mode
    s.mode = mode
    s.target_app = target
    s.capture_mode = capture
    s.state = dict(state)
    return s, WireGate(s, FakeDecider({"risk": 0}))


SLACK_STATE = {"frontmost_app": "Slack", "frontmost_bundle": "com.tinyspeck.slackmacgap"}


def test_the_server_gate_takes_the_target_from_the_session_and_the_setting_from_config():
    s, g = wire("drive", "screen", SLACK_STATE)
    try:
        assert g.target_app == "Notes" and g.only_target_app is True
        assert g.front() == ("Slack", "com.tinyspeck.slackmacgap")
        assert asyncio.run(g.assess(parsed('type "hello"'), None, "", targets=FOCUS)).action == "deny"
        assert asyncio.run(g.assess(parsed('open "Mail"'), None, "")).action == "deny"
        s.state = {"frontmost_app": "Notes", "frontmost_bundle": "com.apple.Notes"}
        assert asyncio.run(g.assess(parsed('type "hello"'), None, "", targets=FOCUS)).action == "allow"
    finally:
        s.tasks.close()


@pytest.mark.parametrize("mode, capture", [("background", "screen"), ("background", "app"), ("drive", "app")])
def test_the_front_app_only_counts_where_keys_follow_it(mode, capture):
    # Background posts keys to the target's process whatever is in front, and
    # so does Drive in Private mode: Slack in front is not "outside" there.
    s, g = wire(mode, capture, SLACK_STATE)
    try:
        assert g.front() == (None, None)
        assert asyncio.run(g.assess(parsed('type "hello"'), None, "", targets=FOCUS)).action == "allow"
        assert asyncio.run(g.assess(parsed('open "Mail"'), None, "")).action == "deny"
    finally:
        s.tasks.close()


@pytest.mark.parametrize("state", [{}, {"frontmost_app": 7, "frontmost_bundle": ["x"]}, {"frontmost_app": "x" * 300}])
def test_a_report_the_gate_cannot_read_names_no_app(state):
    s, g = wire("drive", "screen", state)
    try:
        assert g.front() == (None, None)
    finally:
        s.tasks.close()


def test_the_server_gate_is_unchanged_without_the_setting_or_without_a_target():
    for only, target in ((False, "Notes"), (True, None)):
        s, g = wire("drive", "screen", SLACK_STATE, only=only, target=target)
        try:
            assert asyncio.run(g.assess(parsed('type "hello"'), None, "", targets=FOCUS)).action == "allow"
            assert asyncio.run(g.assess(parsed('open "Safari"'), None, "")).action == "allow"
        finally:
            s.tasks.close()
