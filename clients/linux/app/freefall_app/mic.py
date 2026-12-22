"""Push to talk: PCM16, 24 kHz, mono from the desktop's sound server, through
its own recorder (no Python audio package). Open only while the user talks.
"""

from __future__ import annotations

import math
import shutil
from array import array
from collections.abc import Callable

from gi.repository import Gio, GLib

CHUNK = 2400  # 50 ms
RECORDERS = (
    ["parec", "--rate=24000", "--channels=1", "--format=s16le", "--latency-msec=40", "--client-name=Freefall"],
    ["pw-record", "--rate=24000", "--channels=1", "--format=s16", "--raw", "-"],
)
MISSING = "Push to talk needs parec (pulseaudio-utils) or pw-record (pipewire-utils)."


def level(pcm: bytes) -> float:
    """Loudness from 0 to 1 for the rings: -50 dB is silence, -10 dB is full."""
    samples = array("h", pcm[: len(pcm) & ~1])
    if not samples:
        return 0.0
    rms = math.sqrt(sum(s * s for s in samples) / len(samples)) / 32768
    return min(1.0, max(0.0, (20 * math.log10(max(rms, 1e-6)) + 50) / 40))


class Recorder:
    def __init__(self, on_audio: Callable[[bytes], None], on_fail: Callable[[str], None]):
        self._on_audio = on_audio
        command = next((c for c in RECORDERS if shutil.which(c[0])), None)
        self._child = None
        if command is None:
            on_fail(MISSING)
            return
        try:
            self._child = Gio.Subprocess.new(
                command, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE
            )
        except GLib.Error as e:
            on_fail(f"The microphone did not open: {e.message}")
            return
        self._pipe = self._child.get_stdout_pipe()
        self._next()

    @property
    def open(self) -> bool:
        return self._child is not None

    def _next(self) -> None:
        self._pipe.read_bytes_async(CHUNK, GLib.PRIORITY_DEFAULT, None, self._got)

    def _got(self, pipe, result) -> None:
        try:
            pcm = pipe.read_bytes_finish(result).get_data() or b""
        except GLib.Error:
            pcm = b""
        if self._child is None or not pcm:
            return
        self._on_audio(pcm)
        self._next()

    def close(self) -> None:
        if self._child:
            self._child.send_signal(15)
            self._child = None
