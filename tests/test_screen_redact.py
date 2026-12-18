"""Labels for private values in the accessibility text (screen_redact.py):
detectors, one label per value, what may be typed back, the config rule and
the brain's hook points. All values are invented."""

import asyncio
from io import BytesIO

import pytest
from PIL import Image

from freefall.act.executor import ExecResult, Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.commands import parse_line
from freefall.config import ConfigError, load_config
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore, parse_table
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.screen_redact import ScreenRedactor, find, iban_ok, luhn
from freefall.types import Frame

EMAIL = "marta.okafor@example.com"
CARD = "4242 4242 4242 4242"
AWS_ID = "AKIAIOSFODNN7EXAMPLE"
TOKEN = "ghp_FAKEfake0123456789FAKEfake0123456789"  # gitleaks:allow (made-up token for the redaction test)


def kinds(text):
    return [(kind, text[start:end]) for kind, start, end in find(text)]


def type_line(text):
    return parse_line(f'type "{text}"', width=1280, height=800)


def test_checksums():
    assert luhn("4242424242424242") and not luhn("4242424242424241")
    assert iban_ok("GB82WEST12345698765432") and not iban_ok("GB00TEST12345678901234")


def test_finds_each_kind():
    assert kinds(f"write to {EMAIL} or call +1 (202) 555-0143") == [("EMAIL", EMAIL), ("PHONE", "+1 (202) 555-0143")]
    assert kinds(f"card {CARD} exp 12/29") == [("CARD", CARD)]
    assert kinds("IBAN GB82 WEST 1234 5698 7654 32 please") == [("IBAN", "GB82 WEST 1234 5698 7654 32")]
    assert kinds("IBAN GB00 TEST 1234 5678 9012 34") == [("IBAN", "GB00 TEST 1234 5678 9012 34")]  # bad checksum
    assert kinds("key sk-proj-FAKEfakeFAKEfake0123456789abcdEXAMPLE") == [
        ("KEY", "sk-proj-FAKEfakeFAKEfake0123456789abcdEXAMPLE")
    ]
    assert kinds(f"{AWS_ID} and {TOKEN}") == [("KEY", AWS_ID), ("KEY", TOKEN)]
    # redact._PATTERNS with a group: the scheme stays, the token is the value.
    assert kinds("Authorization: Bearer FAKEtoken0123456789") == [("KEY", "FAKEtoken0123456789")]


@pytest.mark.parametrize(
    "text",
    [
        "Order ORD-2026-004417 shipped 2026-12-16 at 10:30",
        "tracking 1234 5678 9012 3456",  # 16 digits, fails Luhn
        "host 192.168.14.22, app v5.12.0, total 1,250.00",
        "trace 3f2c1b9a-7d4e-4a1b-9c0d-112233445566",
        "Card •••• 4242 · Mandate 0048213377 · Acct 7733-1920-44",
        # Known gap: a key with no known prefix and one digit does not look
        # random enough (the AWS secret key shape). Not detected, on purpose.
        "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
    ],
)
def test_ordinary_text_is_left_alone(text):
    assert kinds(text) == []


def test_one_label_per_value():
    r = ScreenRedactor()
    assert r.text(f"From {EMAIL}, cc {EMAIL}, card {CARD}") == "From [EMAIL_1], cc [EMAIL_1], card [CARD_1]"
    # Another way of writing the same value is the same value.
    assert r.text(f"{EMAIL.upper()} paid with {CARD.replace(' ', '-')}") == "[EMAIL_1] paid with [CARD_1]"
    # A near match is another value: jan@ is not jon@.
    assert r.text("jan@example.com, jon@example.com") == "[EMAIL_2], [EMAIL_3]"
    assert r.vault.value("[EMAIL_1]") == EMAIL


def test_labels_do_not_depend_on_reading_order():
    # Regression (live run on a Mac): the same key got [KEY_3] in one reading
    # and [KEY_1] in another. Labels come from one vault keyed by value.
    r = ScreenRedactor()
    assert r.text(f"{AWS_ID} {TOKEN}") == "[KEY_1] [KEY_2]"
    assert r.text(f"{TOKEN} then {AWS_ID}, and sk-proj-FAKEfakeFAKEfake0123456789") == (
        "[KEY_2] then [KEY_1], and [KEY_3]"
    )


def test_restore_puts_back_only_contact_details():
    r = ScreenRedactor()
    r.text(f"{EMAIL} {CARD} GB82 WEST 1234 5698 7654 32 {AWS_ID}")
    cmd = type_line("To: [EMAIL_1]")
    real, error = r.restore(cmd)
    assert error is None and real.args["text"] == f"To: {EMAIL}" and real.raw == f'type "To: {EMAIL}"'
    assert cmd.args["text"] == "To: [EMAIL_1]"  # the planner's line is not changed
    for label in ("[CARD_1]", "[IBAN_1]", "[KEY_1]"):
        assert "may not be typed" in r.restore(type_line(label))[1]
    assert "not a value from this screen" in r.restore(type_line("[EMAIL_9]"))[1]
    assert r.restore(parse_line("click 10 10", width=1280, height=800)) == (
        parse_line("click 10 10", width=1280, height=800),
        None,
    )


# ------------------------------------------------------------------- config


def test_config_is_off_by_default_and_checked(tmp_path, monkeypatch):
    monkeypatch.delenv("FREEFALL_REDACT_SCREEN", raising=False)
    assert BrainConfig().redact_screen == "off"
    path = tmp_path / "c.toml"
    path.write_text('redact_screen = "On"\n', encoding="utf-8")
    assert load_config(path).redact_screen == "on"
    path.write_text('redact_screen = "strict"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="redact_screen"):
        load_config(path)


@pytest.mark.parametrize("user, cwd, expected", [("on", "off", "on"), ("off", "on", "on"), (None, "on", "on")])
def test_working_folder_config_may_turn_redaction_on_never_off(tmp_path, monkeypatch, user, cwd, expected):
    import freefall.config as config

    user_file = tmp_path / "user.toml"
    user_file.write_text(f'redact_screen = "{user}"\n' if user else "", encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_PATHS", [user_file, config.CWD_CONFIG])
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FREEFALL_REDACT_SCREEN", raising=False)
    (tmp_path / "freefall.toml").write_text(f'redact_screen = "{cwd}"\n', encoding="utf-8")
    assert load_config().redact_screen == expected
    # An explicit --config path keeps full trust.
    assert load_config(tmp_path / "freefall.toml").redact_screen == cwd


# -------------------------------------------------------------------- brain

TABLE = {
    "table": "t1",
    "frame_seq": 1,
    "frame": [1280, 800],
    "elements": [
        {"n": 1, "role": "AXStaticText", "title": f"From {EMAIL}", "x": 10, "y": 10, "w": 300, "h": 16},
        {"n": 2, "role": "AXTextField", "title": "To", "x": 10, "y": 100, "w": 300, "h": 20},
        {"n": 3, "role": "AXStaticText", "title": f"Keys: {AWS_ID} {TOKEN}", "x": 10, "y": 200, "w": 300, "h": 16},
    ],
}


def _frame() -> Frame:
    buf = BytesIO()
    Image.new("RGB", (1280, 800), "white").save(buf, "JPEG", quality=70)
    return Frame(buf.getvalue(), 1280, 800, 0.0, seq=1)


def brain_with(script, redact="on", verify_done=False):
    clock, ring, backend, ks = SessionClock(), FrameRing(), DryRunBackend(), KillSwitch()
    ring.push(_frame())
    elements = ElementStore()
    elements.put(parse_table(TABLE))
    provider = FakeProvider(script=script)
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    printed: list[str] = []
    brain = Brain(
        provider=provider,
        decider=decider,
        ring=ring,
        executor=Executor(backend, clock, ks),
        gate=SafetyGate(decider),
        clock=clock,
        killswitch=ks,
        elements=elements,
        config=BrainConfig(max_turns=2, verify_done=verify_done, early_done_threshold=None, redact_screen=redact),
        printer=printed.append,
    )
    return brain, provider, decider, backend, printed


def context(provider) -> str:
    return provider.calls[0]["messages"][-1].content


def typed(backend) -> str:
    return "".join(e.text for e in backend.posted if e.kind == "unicode")


def test_off_changes_nothing():
    brain, provider, _, backend, _ = brain_with('type "[EMAIL_1]"\ndone "ok"\n', redact="off")
    asyncio.run(brain.run("Reply to the sender"))
    assert brain.redactor is None
    assert EMAIL in context(provider)
    assert typed(backend) == "[EMAIL_1]"  # typed as written


def test_the_planner_gets_labels_and_the_executor_gets_the_value():
    brain, provider, decider, backend, printed = brain_with('type "[EMAIL_1]"\ndone "ok"\n', verify_done=True)
    result = asyncio.run(brain.run("Reply to the sender"))
    assert result.status == "done"
    ctx = context(provider)
    assert '#1 statictext "From [EMAIL_1]"' in ctx and '"Keys: [KEY_1] [KEY_2]"' in ctx
    assert EMAIL not in ctx and AWS_ID not in ctx and TOKEN not in ctx
    assert 'type "[EMAIL_1]"' in ctx  # the label hint
    assert typed(backend) == EMAIL
    # The decider's app state uses the same vault: the same labels.
    states = [c["text"] for c in decider.calls if "App state" in c["text"]]
    assert states and all(EMAIL not in s and "From [EMAIL_1]" in s and "[KEY_1] [KEY_2]" in s for s in states)
    # The next turn's context, the timings and the printed events keep the label.
    assert all(EMAIL not in line for line in brain.confirmed)
    assert all(EMAIL not in t.command for t in result.timings)
    assert not any(EMAIL in line for line in printed)


def test_an_element_line_goes_to_the_client_with_the_value():
    # The app client runs `line` as written (server/dispatch.py WireSink), so
    # the raw line carries the value too; the brain's own record does not.
    brain, _, _, _, _ = brain_with('type #2 "[EMAIL_1]"\ndone "ok"\n')
    sent = []

    async def execute(cmd, frame):
        sent.append(cmd)
        return ExecResult(cmd, posted_t=brain.clock.now())

    brain.executor.execute = execute
    asyncio.run(brain.run("Reply to the sender"))
    assert [(c.raw, c.args["text"]) for c in sent if c.verb == "el_type"] == [(f'type #2 "{EMAIL}"', EMAIL)]
    assert brain.confirmed[0].startswith('type #2 "[EMAIL_1]"')


@pytest.mark.parametrize("label, why", [("[KEY_1]", "may not be typed"), ("[EMAIL_7]", "not a value from this screen")])
def test_a_refused_label_types_nothing_and_says_why(label, why):
    brain, _, _, backend, _ = brain_with(f'type "{label}"\n')
    result = asyncio.run(brain.run("Paste the key"))
    assert typed(backend) == ""
    # A refused line stops this run (stops_on_refused_line); the reason names
    # the label, never a value. The app session carries on and the model
    # reads the same reason in its feedback.
    assert result.status == "stopped" and why in result.summary and AWS_ID not in result.summary
    assert why in brain.feedback[0]
