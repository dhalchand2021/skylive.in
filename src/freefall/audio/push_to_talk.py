"""One Windows push-to-talk recording. Audio stays in memory until key-up."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import aclosing

from freefall.audio.sources import mic_chunks

RATE = 16000
MAX_SECONDS = 60
VK_F8 = 0x77


def key_down(vk: int) -> bool:
    from ctypes import windll

    return bool(windll.user32.GetAsyncKeyState(vk) & 0x8000)


async def record(
    *,
    cancelled: Callable[[], bool] = lambda: False,
    on_start: Callable[[], None] | None = None,
) -> bytes:
    """Hold F8 to talk. Discard the clip on Escape, interruption or device timeout."""
    while not key_down(VK_F8):
        if cancelled() or key_down(0x1B):
            return b""
        await asyncio.sleep(0.02)

    # Start on key-down. A slow device may deliver much less than 60 s of PCM.
    loop = asyncio.get_running_loop()
    deadline = loop.time() + MAX_SECONDS
    too_long = f"Recording discarded. Hold F8 for less than {MAX_SECONDS} seconds."
    pcm = bytearray()
    async with aclosing(mic_chunks(rate=RATE)) as source:
        while key_down(VK_F8):
            if cancelled() or key_down(0x1B):
                return b""
            read_until = min(deadline, loop.time() + 2)
            try:
                async with asyncio.timeout_at(read_until):
                    chunk, _ = await anext(source)
            except TimeoutError:
                if read_until == deadline:
                    raise RuntimeError(too_long) from None
                raise RuntimeError("The microphone stopped delivering audio. Check the input device.") from None
            # A ready chunk can beat the timeout callback, including on key-up.
            if loop.time() >= deadline or len(pcm) + len(chunk) >= 2 * RATE * MAX_SECONDS:
                raise RuntimeError(too_long)
            if not pcm and on_start is not None:
                on_start()
            pcm.extend(chunk)
    if cancelled() or key_down(0x1B):
        return b""
    return bytes(pcm)
