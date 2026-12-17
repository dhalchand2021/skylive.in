"""Speculative next-turn prefill: while a mutating turn's screen reaction is
awaited, the next planner request starts on the newest frame. It is adopted
only when the next turn's exact prompt, frame and images match; otherwise the
provider stream is closed unused, within the configured budget."""

from __future__ import annotations

import asyncio

import pytest

from brain_host import as_brain_host
from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.types import DisplayGeometry, Frame

DISPLAY = DisplayGeometry(1, 0, 0, 1512, 982, 2.0)


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def make(script, *, speculate=True, max_calls=2, supports=True, **cfg):
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8frame-1", 1280, 831, clock.now(), display=DISPLAY))
    backend = DryRunBackend()
    ks = KillSwitch()
    provider = FakeProvider(script=script, chunk=5)
    if supports:
        provider.supports_speculation = True
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    brain = Brain(
        provider=provider,
        decider=decider,
        ring=ring,
        executor=Executor(backend, clock, ks),
        gate=SafetyGate(decider, platform="macos"),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(
            **{
                "max_turns": 3,
                "dry_run": False,
                "verify_done": False,
                "early_done_threshold": None,
                "app_response_timeout_s": 0.02,
                "speculate": speculate,
                "speculate_max_calls": max_calls,
                **cfg,
            }
        ),
        printer=lambda msg: None,
    )
    events = []
    brain._log = lambda type_, **fields: events.append((type_, fields))
    return brain, provider, ring, events


def test_speculative_request_is_adopted_when_the_next_prompt_matches():
    # scroll changes neither the frame nor adds no-change feedback, so the
    # next turn's exact request is the one already started during settle.
    brain, provider, _, events = make(["scroll 10 10 0 1\n", 'done "ok"\n'])
    result = asyncio.run(brain.run("test"))
    assert result.status == "done"
    assert len(provider.calls) == 2  # turn 1 + the pre-started turn 2
    kinds = [e[0] for e in events]
    assert kinds.count("prefetch_start") == 1
    assert [e[1]["result"] for e in events if e[0] == "prefetch"] == ["used"]
    # The shared turn log still recorded the adopted turn normally.
    assert len([e for e in events if e[0] == "turn"]) == 2


def test_a_speculative_request_is_discarded_when_the_prompt_changes():
    # The click's no-change feedback is added during settle, so the next
    # turn's prompt differs: the prefetch is closed and a fresh request starts.
    brain, provider, _, events = make(["click 10 10\n", 'done "ok"\n'])
    result = asyncio.run(brain.run("test"))
    assert result.status == "done"
    assert len(provider.calls) == 3  # turn 1 + discarded prefetch + fresh turn 2
    peaks = [e for e in events if e[0] == "prefetch"]
    assert [e[1]["result"] for e in peaks] == ["discarded"]
    told = "\n".join(str(m.content) for m in provider.calls[2]["messages"])
    assert "No visible screen change after click 10 10" in told


def test_a_newer_frame_discards_the_speculative_request():
    async def run():
        brain, provider, ring, events = make(["click 10 10\n", 'done "ok"\n'], app_response_timeout_s=0.5)
        asyncio.create_task(_push_later(ring, brain.clock, 0.03))
        result = await brain.run("test")
        assert result.status == "done"
        assert len(provider.calls) == 3
        assert [e[1]["result"] for e in events if e[0] == "prefetch"] == ["discarded"]
        told = "\n".join(str(m.content) for m in provider.calls[2]["messages"])
        assert "captured at" in told
        assert "Screenshot: 1280x831" in told

    asyncio.run(run())


async def _push_later(ring, clock, delay):
    await asyncio.sleep(delay)
    ring.push(Frame(b"\xff\xd8frame-2", 1280, 831, clock.now(), display=DISPLAY))


def test_the_budget_caps_speculative_requests():
    brain, provider, _, events = make(["scroll 10 10 0 1\n", 'done "ok"\n'], max_calls=0)
    result = asyncio.run(brain.run("test"))
    assert result.status == "done"
    assert len(provider.calls) == 2
    assert not [e for e in events if e[0] == "prefetch_start"]


def test_the_budget_allows_only_one_speculative_request_per_run():
    brain, provider, _, events = make(
        ["scroll 10 10 0 1\n", "scroll 10 10 0 1\n", 'done "ok"\n'],
        max_calls=1,
        max_turns=4,
    )
    result = asyncio.run(brain.run("test"))
    assert result.status == "done"
    assert len([e for e in events if e[0] == "prefetch_start"]) == 1
    # Turn 2 used the one prefetch; turn 3 asked the provider fresh.
    assert len(provider.calls) == 3


def test_a_provider_without_speculation_support_never_prefetches():
    brain, provider, _, events = make(["scroll 10 10 0 1\n", 'done "ok"\n'], supports=False)
    result = asyncio.run(brain.run("test"))
    assert result.status == "done"
    assert len(provider.calls) == 2
    assert not [e for e in events if e[0] == "prefetch_start"]


def test_speculation_can_be_turned_off():
    brain, provider, _, events = make(["scroll 10 10 0 1\n", 'done "ok"\n'], speculate=False)
    result = asyncio.run(brain.run("test"))
    assert result.status == "done"
    assert len(provider.calls) == 2
    assert not [e for e in events if e[0] == "prefetch_start"]


def test_an_unused_prefetch_is_closed_when_the_run_ends():
    # Stop lands while the prefetch is running: the next turn never comes and
    # the prefetch must be closed, not left pumping a provider stream.
    async def run():
        brain, provider, _, events = make(["scroll 10 10 0 1\n", 'done "ok"\n'], app_response_timeout_s=0.2)
        asyncio.create_task(_stop_later(brain.killswitch, 0.03))
        result = await brain.run("test")
        assert result.status == "stopped"
        assert len(provider.calls) == 2  # turn 1 + prefetch for a turn that never came
        assert brain._prefetch is None

    asyncio.run(run())


async def _stop_later(killswitch, delay):
    await asyncio.sleep(delay)
    killswitch.trigger("test stop")


def test_speculation_is_skipped_in_dry_run():
    brain, provider, _, events = make(["scroll 10 10 0 1\n", 'done "ok"\n'], dry_run=True)
    result = asyncio.run(brain.run("test"))
    assert result.status == "done"
    assert len(provider.calls) == 2
    assert not [e for e in events if e[0] == "prefetch_start"]


def test_speculate_max_calls_is_validated(monkeypatch):
    from freefall.config import ConfigError, load_config

    monkeypatch.setenv("FREEFALL_SPECULATE_MAX_CALLS", "999")
    with pytest.raises(ConfigError, match="speculate_max_calls"):
        load_config(overrides={})
