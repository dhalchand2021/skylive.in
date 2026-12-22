"""Windows live: F8/F9 answer a terminal confirmation without focus.

The agent may move the foreground window (opening the Start menu, say), so
the terminal can stop receiving the keys typed at it. On Windows live the
brain then waits on the input monitor instead: F8 approves, F9 declines, and
an agent-injected key (tagged) never counts. Offline; fake input only.
"""

import asyncio

from brain_host import as_brain_host
from freefall.act.interrupt import UserInputMonitor
from freefall.brain import loop as brain_loop
from freefall.brain.loop import ANSWER_KEY, CONFIRM_KEYS_VK, CONFIRM_NO_VK, CONFIRM_YES_VK
from freefall.decide.fake import FakeDecider
from freefall.safety.killswitch import KillSwitch
from test_brain import make

VK_F8 = 0x77
VK_F9 = 0x78


def run_with_key(monkeypatch, keycode, host="windows", confirm_keys=True, tagged=False):
    """Run one task that asks to confirm, and press `keycode` on the input
    monitor while the prompt is open. Returns (result, backend, printed, asked, brain)."""
    as_brain_host(monkeypatch, host)
    # The real wait is 60 s; a non-answer key must not stall the test that long.
    monkeypatch.setattr(brain_loop, "CONFIRM_TIMEOUT_S", 0.05)
    printed = []
    asked = []
    brain, provider, backend, _ = make(
        'type "sample"\ndone "ok"\n',
        decider=FakeDecider({"risk": 4}),
        platform=host,
        dry_run=False,
        max_turns=1,
        app_response_timeout_s=0.01,
        confirm_keys=confirm_keys,
    )

    async def confirm(c, v):
        # Only reached when the keyboard path is not in charge (macOS, or
        # confirm_keys off). With `confirm_keys` on Windows this must not run.
        asked.append(c.verb)
        printed.append(brain_loop.confirm_prompt(c, v))
        return False

    brain.gate.live = True
    brain.gate.confirm = confirm
    brain.print = printed.append
    monitor = UserInputMonitor(KillSwitch(), on_user_input=None)

    async def go():
        run = asyncio.ensure_future(brain.run("fill the form"))
        for _ in range(500):
            if any("[confirm]" in line for line in printed):
                break
            await asyncio.sleep(0.002)
        await asyncio.sleep(0.005)
        # What the CLI monitor does for a real key: `handle` filters tagged
        # input, then calls back with the virtual-key code.
        monitor.on_user_input = lambda kind, keycode, at: brain.interrupt(f"user {kind}", keycode, at)
        monitor.handle("key_down", keycode, tagged=tagged)
        return await run

    result = asyncio.run(go())
    return result, backend, printed, asked, brain


def test_f8_approves_the_confirmation_without_a_terminal(monkeypatch):
    result, backend, printed, asked, brain = run_with_key(monkeypatch, VK_F8)
    prompt = next(line for line in printed if "[confirm]" in line)
    assert "F8" in prompt and "F9" in prompt
    assert "[y/N]" not in prompt, "the key path must not offer a typed answer"
    assert asked == [], "the blocking terminal prompt must not run"
    assert "".join(e.text for e in backend.posted if e.kind == "unicode") == "sample"
    assert result.timings[0].extra["verdict"] == "allow"
    assert brain.takeovers == 0


def test_f9_declines_and_nothing_is_posted(monkeypatch):
    result, backend, printed, asked, brain = run_with_key(monkeypatch, VK_F9)
    assert backend.posted == []
    assert asked == []
    assert result.timings[0].extra["verdict"] == "deny"
    assert brain.takeovers == 0


def test_another_key_neither_approves_nor_declines(monkeypatch):
    # 'a' (0x41) is not an answer key: the prompt stays open until the
    # timeout (shortened here), so no line is posted.
    result, backend, printed, asked, _ = run_with_key(monkeypatch, 0x41)
    assert backend.posted == []
    assert asked == []
    assert result.timings[0].extra["verdict"] == "deny"


def test_an_agent_injected_key_never_approves(monkeypatch):
    # A tagged F8 is our own injected input: the monitor drops it, so it
    # never reaches the brain and the line is not approved.
    result, backend, printed, asked, _ = run_with_key(monkeypatch, VK_F8, tagged=True)
    assert backend.posted == []
    assert asked == []
    assert result.timings[0].extra["verdict"] == "deny"


def test_off_windows_the_confirmation_callback_still_runs(monkeypatch):
    # macOS has its own answer path: confirm_keys changes nothing there.
    result, backend, printed, asked, _ = run_with_key(monkeypatch, VK_F8, host="macos")
    assert asked == ["type"]
    assert backend.posted == []


def test_the_terminal_prompt_still_asks_for_y_or_n(monkeypatch):
    # The keyboard path is unchanged: the same question, and no key named.
    result, backend, printed, asked, _ = run_with_key(monkeypatch, VK_F8, host="macos")
    prompt = next(line for line in printed if "[confirm]" in line)
    assert "[y/N]" in prompt
    assert "F8" not in prompt and "F9" not in prompt


def test_the_key_sets_are_the_windows_f8_and_f9():
    assert CONFIRM_YES_VK == frozenset({VK_F8})
    assert CONFIRM_NO_VK == frozenset({VK_F9})
    assert CONFIRM_KEYS_VK == CONFIRM_YES_VK | CONFIRM_NO_VK
