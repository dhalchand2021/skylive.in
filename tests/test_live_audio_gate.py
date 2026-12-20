"""The mic gate forwards speech to the provider and never plain silence.

A mic streams silence by default; sending it keeps the provider-side VAD
closed so no activity event fires (public #2513).
"""

import asyncio

from freefall.live.agent import _AudioGate


def _speech(ms: int) -> bytes:
    # Full-scale square wave: clearly voiced at 24 kHz.
    return b"\x00\x7f" * (24 * ms)


def _silence(ms: int) -> bytes:
    return b"\x00\x00" * (24 * ms)


def _harness():
    sent = []
    ends = []

    async def send(pcm, rate):
        sent.append(pcm)

    async def end():
        ends.append(True)

    return _AudioGate(send, end), sent, ends


def test_a_silent_buffer_never_reaches_the_backend():
    async def run():
        gate, sent, ends = _harness()
        for _ in range(10):
            await gate.feed(_silence(100))  # 1 s of silence: nothing is sent
        assert sent == [] and ends == []
        for _ in range(6):
            await gate.feed(_speech(100))  # speech opens the gate
        assert len(sent) >= 5  # pre-roll plus the speech chunks themselves
        for _ in range(12):
            await gate.feed(_silence(50))  # 600 ms > hangover: utterance ends
        assert ends == [True]
        sent_before = len(sent)  # closed now: the gate is shut for good
        for _ in range(5):
            await gate.feed(_silence(100))  # silence stays out after the close
        assert len(sent) == sent_before

    asyncio.run(run())


def test_session_shutdown_does_not_leave_an_utterance_open():
    async def run():
        gate, sent, ends = _harness()
        for _ in range(3):
            await gate.feed(_speech(100))
        assert sent and ends == []
        await gate.close()
        assert ends == [True]

    asyncio.run(run())
