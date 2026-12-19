"""Who works on which of FreeFall's desktops.

Desktop 0 is the main one, in the FreeFall window. Every agent gets a desktop of its own (1 and up) with its own mouse,
keyboard, windows and browser, and keeps it from its first call until it says so, goes away, or leaves it unused.
The lock decides and the kernel lets go of it when its process dies, so a crash never blocks a desktop.

Two locks, two questions: the lease (here) says whose desktop it is between calls; the seat (ff_mcp.Seat) says whose
turn it is during one, because the owner may step in on any of them.
"""

from __future__ import annotations

import fcntl
import json
import os
import time
from pathlib import Path

import ff_vdesk

WAIT = 120.0  # MCP clients give up on a call after 300 s, and the work comes after the wait
FREE_MB = 4000  # a desktop with a browser takes 1 to 2 GB: never push the owner's computer into swap


def folder(runtime: str, no: int) -> Path:
    path = Path(runtime) / (f"freefall-seat-{no}" if no else "freefall-seat")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def has_room(meminfo: str = "/proc/meminfo") -> bool:
    try:
        rows = dict(line.split(":", 1) for line in Path(meminfo).read_text().splitlines() if ":" in line)
        return int(rows["MemAvailable"].split()[0]) / 1024 >= FREE_MB
    except (OSError, ValueError, KeyError, IndexError):
        return True


def views(tenants: list[dict]) -> list[int]:
    """The desktops there are to look at: the main one, then those of the agents."""
    return [0, *sorted(t["no"] for t in tenants if t["no"])]


def turn(there: list[int], now: int, by: int) -> int:
    """The next (by 1) or previous (by -1) one to look at; round and round."""
    return there[(there.index(now) + by) % len(there)] if now in there else there[0]


def _locked(path: Path) -> bool:
    try:
        with open(path) as fh:
            fcntl.flock(fh, fcntl.LOCK_SH | fcntl.LOCK_NB)  # shared: looking never gets in the way of another look
            return False
    except BlockingIOError:
        return True
    except OSError:
        return False


def others_busy(runtime: str, mine: int) -> bool:
    """Is a task running on another desktop?"""
    return any(_locked(p) for p in Path(runtime).glob("freefall-seat*/lock") if p.parent != folder(runtime, mine))


class Lease:
    def __init__(self, desks: Desks, no: int, handle):
        self.desks, self.no, self.handle, self.used = desks, no, handle, time.monotonic()

    def label(self, who: str) -> None:
        self.used = time.monotonic()
        path = folder(self.desks.runtime, self.no) / "tenant"
        new = path.with_name("tenant.new")
        new.write_text(json.dumps({"who": who[:200], "pid": os.getpid(), "since": time.time()}))
        os.replace(new, path)

    def idle(self) -> bool:
        return time.monotonic() - self.used > self.desks.idle

    def close(self) -> None:
        """Give it back. An agent's desktop ends with its apps; the main one stays as it is."""
        if self.handle.closed:
            return
        try:
            if self.no and (desk := self.desks.desk(no=self.no)).running():
                desk.stop()
        finally:
            self.handle.close()


class Desks:
    def __init__(self, runtime: str, count: int = 3, idle: float = 900, desk=ff_vdesk.VirtualDesk, room=has_room):
        self.runtime, self.count, self.idle, self.desk, self.room = runtime, count, idle, desk, room

    def _try(self, no: int) -> Lease | None:
        handle = open(folder(self.runtime, no) / "lease", "a")  # noqa: SIM115 - held for as long as the desktop is
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            return None
        return Lease(self, no, handle)

    def take(self, no: int | None, who: str, wait: float | None = None, on_wait=None, give_up=lambda: False) -> Lease:
        """Desktop no, or any free one that is not the main one. Waits its turn, then says who has them."""
        end, told = time.monotonic() + (WAIT if wait is None else wait), False
        while True:
            full = no != 0 and not self.room()
            for n in () if full else range(1, self.count + 1) if no is None else (no,):
                if lease := self._try(n):
                    if n and (desk := self.desk(no=n)).running():
                        desk.stop()  # left over from a crash: the next agent starts clean
                    lease.label(who)
                    return lease
            holders = "; ".join(t["who"] for t in self.tenants() if (t["no"] == 0) == (no == 0)) or "someone else"
            if full:
                holders = "the computer is short of memory"
            if time.monotonic() >= end or give_up():
                what = "FreeFall's main desktop is" if no == 0 else "all of FreeFall's desktops are"
                raise RuntimeError(f"{what} in use ({holders}). Try again in a few minutes.")
            if on_wait and not told:
                told = True
                on_wait(holders)
            time.sleep(0.1)

    def tenants(self) -> list[dict]:
        """[{no, who, since}] of every desktop an agent holds."""
        out = []
        for n in range(self.count + 1):
            path = Path(self.runtime) / (f"freefall-seat-{n}" if n else "freefall-seat")
            if _locked(path / "lease"):
                try:
                    out.append({"who": "an agent", **json.loads((path / "tenant").read_text()), "no": n})
                except (OSError, ValueError):
                    out.append({"no": n, "who": "an agent"})
        return out


def from_config(cfg: dict, runtime: str) -> Desks:
    desk = cfg.get("desk") or {}
    return Desks(runtime, count=max(1, int(desk.get("agents", 3))), idle=60 * float(desk.get("agent_idle_minutes", 15)))
