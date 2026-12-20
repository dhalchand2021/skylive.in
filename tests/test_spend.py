"""Spend accounting (#152): price table, daily ledger, the cap, and the
spend field that rides task.updated. Offline only."""

from __future__ import annotations

import asyncio
import json
import sys
from types import SimpleNamespace

import pytest

from freefall.config import Config
from freefall.providers.fake import FakeProvider
from freefall.server.session import Session, SpendCapReached
from freefall.spend import SpendLedger, fmt, task_cost
from freefall.types import Frame


def test_known_models_cost_money_unknown_models_cost_unknown():
    assert task_cost("openai:gpt-6-luna", 10_000, 500) == pytest.approx(0.00125)
    assert task_cost("openrouter:google/gemini-3.1-flash-lite", 10_000, 500) == pytest.approx(0.00325)
    assert task_cost("gemini:gemini-3.1-flash-lite", 10_000, 500) == pytest.approx(0.00325)
    # Unpriced models show as unknown, never as free.
    assert task_cost("openai:gpt-99-unicorn", 10_000, 500) is None
    assert task_cost("deepseek:deepseek-flash", 10_000, 500) is None


def test_local_and_subscription_and_tokenless_runs_are_zero():
    for spec in (
        "ollama:qwen2.5vl:7b",
        "vllm:x",
        "lmstudio:x",
        "openai-compatible:group/vision",
        "fake:demo",
        "chatgpt:",
    ):
        assert task_cost(spec, 10_000, 500) == 0.0
    # Any provider that reported no tokens costs nothing to display.
    assert task_cost("openai:gpt-99-unicorn", 0, 0) == 0.0


def test_fmt_shows_money_or_unknown():
    assert fmt(0.031) == "$0.03"
    assert fmt(0.00012) == "$0.0001"
    assert fmt(None) == "unknown"


def test_ledger_persists_across_restarts_and_rolls_over(tmp_path):
    led = SpendLedger(tmp_path, today="2026-05-04")
    led.add(0.03)
    led.add(None)  # unpriced run: counted, not free
    led.add(0.41)
    data = json.loads((tmp_path / "spend.json").read_text())
    assert data == {"date": "2026-05-04", "usd": 0.44, "unknown": 1}
    # A new brain on the same day continues the same day.
    assert SpendLedger(tmp_path, today="2026-05-04").usd == pytest.approx(0.44)
    # The next day starts at zero.
    fresh = SpendLedger(tmp_path, today="2026-05-05")
    assert fresh.usd == 0 and fresh.unknown == 0
    # The ledger is owner-only like the brain log. Windows has no POSIX modes.
    if sys.platform != "win32":
        import stat

        assert stat.S_IMODE((tmp_path / "spend.json").stat().st_mode) == 0o600


def test_cap_covers_priced_spend_only():
    led = SpendLedger("", today="2026-05-04")
    assert not led.over(2.0)
    led.add(2.5)
    assert led.over(2.0) and led.over(2.5) and not led.over(0)
    assert not led.over(0)  # 0 = no cap
    led.add(1.0, today="2026-05-05")  # a new day resets the cap
    assert not led.over(2.0)


def test_a_running_ledger_rolls_over_at_midnight(tmp_path, monkeypatch):
    day = {"value": "2026-05-04"}
    monkeypatch.setattr("freefall.spend.today", lambda: day["value"])
    led = SpendLedger(tmp_path)
    led.add(2.5)
    assert led.over(2.0)
    day["value"] = "2026-05-05"
    # The cap check reads the current date: yesterday's spend no longer counts.
    assert not led.over(2.0)
    assert led.usd == 0 and led.unknown == 0
    # The charge also reads the current date and writes the new day.
    led.add(0.4)
    data = json.loads((tmp_path / "spend.json").read_text())
    assert data == {"date": "2026-05-05", "usd": 0.4, "unknown": 0}
    assert not led.over(2.0)


def test_two_ledgers_share_writes_and_midnight(tmp_path, monkeypatch):
    day = {"value": "2026-05-04"}
    monkeypatch.setattr("freefall.spend.today", lambda: day["value"])
    first = SpendLedger(tmp_path)
    second = SpendLedger(tmp_path)
    first.add(1.5)
    # The other session sees the charge on its next cap check.
    assert second.over(1.5)
    second.add(1.0)
    assert first.summary(None)["day_usd"] == pytest.approx(2.5)
    data = json.loads((tmp_path / "spend.json").read_text())
    assert data == {"date": "2026-05-04", "usd": 2.5, "unknown": 0}
    day["value"] = "2026-05-05"
    assert not first.over(2.0) and not second.over(2.0)
    second.add(0.3)
    first.add(0.2)
    assert first.summary(None)["day_usd"] == pytest.approx(0.5)
    assert second.summary(None)["day_usd"] == pytest.approx(0.5)
    data = json.loads((tmp_path / "spend.json").read_text())
    assert data == {"date": "2026-05-05", "usd": 0.5, "unknown": 0}


def test_concurrent_charges_to_the_same_ledger_are_not_lost(tmp_path):
    import threading

    n_sessions, n_charges = 4, 25
    ledgers = [SpendLedger(tmp_path, today="2026-05-04") for _ in range(n_sessions)]

    def charge(led):
        for _ in range(n_charges):
            led.add(0.01)

    threads = [threading.Thread(target=charge, args=(led,)) for led in ledgers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    total = SpendLedger(tmp_path, today="2026-05-04")
    assert total.usd == pytest.approx(n_sessions * n_charges * 0.01)
    data = json.loads((tmp_path / "spend.json").read_text())
    assert data["usd"] == pytest.approx(n_sessions * n_charges * 0.01)


# ----------------------------------------- the session records and reports it


class PricedProvider(FakeProvider):
    """A fake that reports token usage like a priced provider."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.name = "openai:gpt-6-luna"

    async def stream(self, *args, **kw):
        async for tok in super().stream(*args, **kw):
            yield tok
        self.timing.input_tokens = 10_000
        self.timing.output_tokens = 500


def _session(tmp_path, **cfg):
    s = Session(Config(provider="fake", decider="fake", data_dir=str(tmp_path), **cfg))
    s.local = False
    s.mode, s.consent, s.modes = "dry-run", True, {"dry-run"}
    s.ring.push(Frame(b"test", 80, 60, 0))
    return s


def test_a_finished_task_reports_its_cost_and_the_days_total(tmp_path):
    async def run():
        s = _session(tmp_path)
        try:
            b = s.brain(model=PricedProvider(script='done "x"\n'), planning=True)
            t = s.tasks.add("do it", activate=True)
            await s.plan(b, t)
            return s.describe(t), s.spend.usd
        finally:
            await s.close()

    described, day = asyncio.run(run())
    assert day == pytest.approx(0.00125)
    assert described["spend"]["task_usd"] == pytest.approx(0.00125)
    assert described["spend"]["day_usd"] == pytest.approx(0.00125)
    assert described["spend"]["day_unknown"] == 0


def test_the_daily_cap_refuses_the_task_that_would_pass_it(tmp_path):
    async def run():
        s = _session(tmp_path, daily_budget_usd=0.01)
        try:
            # Two tasks at $0.00125 each stay under; pretend the day is spent.
            s.spend.add(0.02)
            with pytest.raises(SpendCapReached, match="daily cap"):
                await s.start("do it", user=True)
            return s.tasks.list()
        finally:
            await s.close()

    assert asyncio.run(run()) == []  # nothing was queued


def test_a_running_session_rolls_the_cap_over_at_midnight(tmp_path, monkeypatch):
    day = {"value": "2026-05-04"}
    monkeypatch.setattr("freefall.spend.today", lambda: day["value"])

    async def run():
        s = _session(tmp_path, daily_budget_usd=0.01)
        try:
            s.spend.add(0.02)
            with pytest.raises(SpendCapReached, match="daily cap"):
                await s.start("do it", user=True)
            day["value"] = "2026-05-05"
            await s.start("do it", provider="fake:demo", user=True)
            await s.job
            return s.tasks.list(), s.spend.usd
        finally:
            await s.close()

    tasks, day_usd = asyncio.run(run())
    assert len(tasks) == 1
    assert day_usd == 0.0


def test_two_sessions_share_the_ledger_across_midnight(tmp_path, monkeypatch):
    day = {"value": "2026-05-04"}
    monkeypatch.setattr("freefall.spend.today", lambda: day["value"])

    async def run():
        first = _session(tmp_path, daily_budget_usd=0.01)
        second = _session(tmp_path, daily_budget_usd=0.01)
        try:
            first.spend.add(0.02)
            with pytest.raises(SpendCapReached, match="daily cap"):
                await second.start("do it", user=True)
            day["value"] = "2026-05-05"
            await second.start("from the other session", provider="fake:demo", user=True)
            await second.job
            # After midnight the first session also sees a fresh day, plus
            # whatever the second session charged.
            assert not first.spend.over(0.01)
            first.spend.add(0.004)
            return first.spend.summary(None), second.spend.summary(None)
        finally:
            await first.close()
            await second.close()

    first_sum, second_sum = asyncio.run(run())
    assert first_sum["day_usd"] == pytest.approx(0.004)
    assert second_sum["day_usd"] == pytest.approx(0.004)
    data = json.loads((tmp_path / "spend.json").read_text())
    assert data["date"] == "2026-05-05"
    assert data["usd"] == pytest.approx(0.004)


def test_free_planners_still_report_zero(tmp_path):
    async def run():
        s = _session(tmp_path)
        try:
            await s.start("do it", provider="fake:demo", user=True)
            await s.job
            t = s.tasks.list()[0]
            return s.describe(t), s.spend.usd
        finally:
            await s.close()

    described, day = asyncio.run(run())
    assert day == 0.0
    assert described["spend"]["task_usd"] == 0.0


def test_brain_counter_survives_a_mid_run_failure():
    """Tokens a failed run already burned still count (loop.py finally)."""
    b = SimpleNamespace(provider=SimpleNamespace(name="openai:gpt-6-luna"), run_in_tokens=200, run_out_tokens=10)
    from freefall.server.session import Session as _S

    ledger = SpendLedger("", today="2026-05-04")
    _S._record_spend(SimpleNamespace(spend=ledger, _spend={}), b, SimpleNamespace(id=7))
    assert ledger.usd == pytest.approx(200 * 0.10 / 1e6 + 10 * 0.50 / 1e6)


def test_provider_tokens_accumulate_in_the_loop(tmp_path):
    async def run():
        s = _session(tmp_path)
        try:
            b = s.brain(model=PricedProvider(script='done "x"\n'), planning=True)
            t = s.tasks.add("do it", activate=True)
            await s.plan(b, t)
            b2 = s.brain(model=PricedProvider(script='done "y"\n'), planning=True)
            t2 = s.tasks.add("more", activate=True)
            await s.plan(b2, t2)
            return s.spend.usd
        finally:
            await s.close()

    # one turn at 10k in / 500 out -> 0.00125 per run; two runs double it.
    assert asyncio.run(run()) == pytest.approx(0.0025)
