"""One local Parakeet helper, called under local_speech's model lock."""

from __future__ import annotations

import json
import socket
import subprocess
import time
import weakref
from pathlib import Path

_STARTUP_TIMEOUT = 45.0  # the first request may include loading and priming the encoder
_TIMEOUT = 10.0
_MAX_REPLY = 64 * 1024


class WorkerError(RuntimeError):
    """The helper could not run or return a complete transcript."""


def supports(pcm: bytes, rate: int) -> bool:
    """The Swift helper accepts 0.1–15 seconds of mono PCM16LE at 24 kHz."""
    return rate == 24_000 and 4_800 <= len(pcm) <= 720_000 and len(pcm) % 2 == 0


def _stop(channel: socket.socket, process: subprocess.Popen[bytes]) -> None:
    channel.close()  # EOF between requests lets the helper exit normally
    try:
        process.wait(timeout=0.2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


class Worker:
    def __init__(self, executable: Path, folder: Path):
        # A private socket pair gives both stdin and stdout a deadline, even
        # when the helper stalls before reading a recording larger than a pipe.
        try:
            self._channel, child = socket.socketpair(socket.AF_UNIX)
            with child:
                self._process = subprocess.Popen(
                    [executable.absolute(), folder.absolute(), "--prime"],
                    stdin=child.fileno(),
                    stdout=child.fileno(),
                    stderr=subprocess.DEVNULL,
                    env={},
                )
        except (OSError, ValueError) as exc:
            if hasattr(self, "_channel"):
                self._channel.close()
            raise WorkerError("Could not start the Parakeet Core ML helper.") from exc
        self._cleanup = weakref.finalize(self, _stop, self._channel, self._process)
        self._timeout = _STARTUP_TIMEOUT

    def close(self) -> None:
        self._cleanup()

    def transcribe(self, pcm: bytes) -> str:
        """Send a 24 kHz mono PCM16LE recording and read one UTF-8 JSON line."""
        if not supports(pcm, 24_000):
            raise WorkerError("Invalid recording length for Parakeet Core ML.")
        try:
            deadline = time.monotonic() + self._timeout
            self._channel.settimeout(self._timeout)
            self._channel.sendall(len(pcm).to_bytes(4, "little") + pcm)
            line = bytearray()
            while len(line) < _MAX_REPLY:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError
                self._channel.settimeout(remaining)
                chunk = self._channel.recv(_MAX_REPLY - len(line))
                if not chunk:
                    raise EOFError
                line.extend(chunk)
                if b"\n" in chunk:
                    break
            if not line.endswith(b"\n") or line.count(b"\n") != 1:
                raise ValueError
            reply = json.loads(line.decode("utf-8"))
            if not isinstance(reply, dict) or not isinstance(reply.get("text"), str):
                raise ValueError
            self._timeout = _TIMEOUT
            return reply["text"]
        except (OSError, EOFError, ValueError, RecursionError) as exc:
            # Never let a late or partial reply answer the next recording.
            self.close()
            raise WorkerError("Parakeet Core ML did not return a transcript.") from exc
