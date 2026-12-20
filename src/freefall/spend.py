"""What a task and a day cost, in USD.

Provider streams report input and output token counts (providers/base.py
StreamTiming); prices.json holds USD per 1M tokens per model. A model with
no row costs "unknown", never $0 — the run happened, we just cannot price
it. Local and subscription providers always cost $0:

- ollama, lmstudio, vllm, openai-compatible, whisper-local, fake: the model
  runs on the user's own hardware or a scripted replay.
- chatgpt: the user's ChatGPT plan, a flat subscription with no per-token
  charge.

Today's total lives in <data_dir>/spend.json so a brain restart does not
reset the daily cap. The file holds a date, the summed known spend and a
count of runs whose price was unknown. Every cap check and every charge
reads the current date and the file, so a session that stays up past
midnight starts a new day, and two sessions that share the data folder
share one ledger.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .config import split_spec

try:
    import fcntl
except ImportError:  # Windows: msvcrt.locking below instead
    fcntl = None
try:
    import msvcrt
except ImportError:  # macOS and Linux: fcntl.flock above
    msvcrt = None

# Specs whose runs are free of per-token charges (see module docstring).
FREE_VENDORS = {"ollama", "lmstudio", "vllm", "openai-compatible", "whisper-local", "fake", "chatgpt"}

_PRICES: dict | None = None
# flock is per process on Linux, so two sessions in one brain also take this
# lock around a read-modify-write of the same spend.json.
_THREAD_LOCKS: dict[str, threading.Lock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()
LOCK_WAIT_S = 10.0  # how long a writer waits for another one on Windows


def prices() -> dict:
    """model -> {"in": $/1M, "out": $/1M} from the packaged price table."""
    global _PRICES
    if _PRICES is None:
        data = json.loads((Path(__file__).parent / "prices.json").read_text(encoding="utf-8"))
        _PRICES = data["models"]
    return _PRICES


def task_cost(provider_name: str, input_tokens: int, output_tokens: int) -> float | None:
    """USD for one run, or None when the model's price is unknown."""
    vendor, model = split_spec(provider_name)
    if vendor in FREE_VENDORS or (not input_tokens and not output_tokens):
        return 0.0
    p = prices().get(model)
    if p is None:
        return None
    return (input_tokens * p["in"] + output_tokens * p["out"]) / 1e6


def fmt(usd: float | None) -> str:
    """$0.03 for a known cost, 'unknown' otherwise."""
    if usd is None:
        return "unknown"
    return f"${usd:.2f}" if usd >= 0.005 else f"${usd:.4f}"


def today() -> str:
    return time.strftime("%Y-%m-%d")


def _thread_lock(path: Path) -> threading.Lock:
    key = str(path)
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _THREAD_LOCKS[key] = lock
        return lock


def _lock_windows(fd: int) -> None:
    """The Windows equivalent of flock here: lock the first byte of the lock
    file. LK_NBLCK fails at once while another writer holds it, so wait with
    short sleeps, up to LOCK_WAIT_S."""
    deadline = time.monotonic() + LOCK_WAIT_S
    while True:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise TimeoutError("another session kept the spend ledger locked; try again") from None
            time.sleep(0.01)


class SpendLedger:
    """Today's spend in <data_dir>/spend.json (owner-only, like the brain log).

    `usd`: the summed cost of priced runs. `unknown`: runs whose model price
    is not in prices.json — they cannot be capped, so they are counted and
    shown rather than silently free.

    The cap check (`over`) and the charge (`add`) both look at the current
    date and re-read the file, so midnight and a second session writing the
    same ledger are visible at once.
    """

    def __init__(self, data_dir: str | Path, today: str | None = None) -> None:
        self.path = Path(data_dir) / "spend.json" if str(data_dir).strip() else None
        # Tests freeze the clock by passing today; production leaves it unset
        # so every check and charge asks for the current date.
        self._fixed_today = today
        self._today = today or globals()["today"]()
        self.usd = 0.0
        self.unknown = 0
        self._sync()

    def add(self, usd: float | None, today: str | None = None) -> None:
        """Record one finished run. `usd` None = the model's price is unknown."""
        if today:
            self._fixed_today = today
        with self._locked():
            self._sync(today)
            if usd is None:
                self.unknown += 1
            else:
                self.usd += usd
            self._write()

    def over(self, cap: float) -> bool:
        """Priced spend at or past the daily cap (unknown spend cannot be capped)."""
        self._sync()
        return cap > 0 and self.usd >= cap

    def summary(self, task_usd: float | None) -> dict:
        """The spend field of task.updated: this task and today so far."""
        self._sync()
        return {
            "task_usd": task_usd,
            "day_usd": round(self.usd, 5),
            "day_unknown": self.unknown,
        }

    def _day(self, today: str | None = None) -> str:
        return today or self._fixed_today or globals()["today"]()

    def _sync(self, today: str | None = None) -> None:
        """Bring usd/unknown in line with the current date and the shared file."""
        day = self._day(today)
        usd, unknown = 0.0, 0
        if self.path is not None:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            if data.get("date") == day:
                usd = float(data.get("usd") or 0.0)
                unknown = int(data.get("unknown") or 0)
        elif day == self._today:
            usd, unknown = self.usd, self.unknown
        self._today, self.usd, self.unknown = day, usd, unknown

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """One writer at a time for this ledger file: a process-wide thread
        lock, then flock on macOS and Linux and msvcrt.locking on Windows."""
        if self.path is None:
            yield
            return
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        thread_lock = _thread_lock(self.path)
        thread_lock.acquire()
        fd = None
        try:
            fd = os.open(self.path.with_name(self.path.name + ".lock"), os.O_CREAT | os.O_RDWR, 0o600)
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX)
            elif msvcrt is not None:
                _lock_windows(fd)
            yield
        finally:
            if fd is not None:
                try:
                    if fcntl is None and msvcrt is not None:
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                finally:
                    os.close(fd)  # closing releases a flock
            thread_lock.release()

    def _write(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:  # mkstemp makes it 0600
                json.dump({"date": self._today, "usd": round(self.usd, 5), "unknown": self.unknown}, fh)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
