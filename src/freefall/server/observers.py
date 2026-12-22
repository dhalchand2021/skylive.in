"""Read-only observers: what the app shows, for other local programs.

A local program (captions, a streaming overlay, an avatar that speaks the
replies, a status light) subscribes over the owner-only control channel with
`{"op": "events"}` and gets one JSON line per event, in the same envelope the
app gets: `{"type", "id", "session", "ts", "data"}`.

Only what the app shows as status or says reaches an observer: spoken and
written replies, task titles and states, the status label and the Live
voice state and transcripts. Commands, typed text, screen frames, drawings,
confirmations, memory and errors are never sent. An observer cannot send
anything back: every line it writes after subscribing is ignored.

The control channel is owner-only (a 0700 directory on POSIX, a per-run token
on Windows) and already allows observing the screen and running tasks, so a
read-only subscription there adds no new way in.
"""

import asyncio
import json
import sys
from typing import TextIO

# Event types an observer gets. Anything else stays between the brain and the app.
OBSERVED = frozenset(
    {
        "say",
        "task.updated",
        "computer.label.updated",
        "live.state",
        "live.activity",
        "live.transcript",
    }
)

# Fields dropped from an observed event: a routine candidate carries the
# steps of the task, typed text included, and a task's notes carry its run's
# summary or its failure message (errors never leave). An observer still gets
# the task's id, title, state and origin.
_DROPPED = {"task.updated": ("routine", "notes")}

# Events held for one slow observer before it is dropped (it can reconnect).
QUEUE_SIZE = 256


class Observers:
    def __init__(self):
        self._queues: set[asyncio.Queue] = set()

    def __len__(self) -> int:
        return len(self._queues)

    def publish(self, envelope: dict) -> None:
        """Hand one event envelope to every observer. Never blocks the session."""
        kind = envelope.get("type")
        if kind not in OBSERVED or not self._queues:
            return
        data = {k: v for k, v in envelope.get("data", {}).items() if k not in _DROPPED.get(kind, ())}
        try:
            line = json.dumps({**envelope, "data": data}, allow_nan=False)
        except (TypeError, ValueError):
            return  # an observer never breaks the app's session
        for q in list(self._queues):
            try:
                q.put_nowait(line)
            except asyncio.QueueFull:
                # Too slow: stop feeding it rather than hold events in memory.
                # Its backlog goes and None tells its stream to say so and end.
                self._queues.discard(q)
                while not q.empty():
                    q.get_nowait()
                q.put_nowait(None)

    async def stream(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Write events to `writer` until the observer leaves, falls behind or the brain stops."""
        q: asyncio.Queue = asyncio.Queue(QUEUE_SIZE)
        self._queues.add(q)
        gone = asyncio.ensure_future(_closed(reader))
        nxt = None
        try:
            writer.write(json.dumps({"subscribed": sorted(OBSERVED)}).encode() + b"\n")
            await writer.drain()
            while True:
                nxt = asyncio.ensure_future(q.get())
                done, _ = await asyncio.wait({nxt, gone}, return_when=asyncio.FIRST_COMPLETED)
                if gone in done:
                    return
                line = nxt.result()
                if line is None:
                    writer.write(json.dumps({"error": "observer too slow; reconnect"}).encode() + b"\n")
                    await writer.drain()
                    return
                writer.write(line.encode() + b"\n")
                await writer.drain()
        finally:
            # Cancelled (brain shutdown) or not, both waits end here: one left
            # pending on the queue would outlive the subscription.
            self._queues.discard(q)
            children = [t for t in (nxt, gone) if t is not None]
            for t in children:
                t.cancel()
            await asyncio.gather(*children, return_exceptions=True)


async def _closed(reader: asyncio.StreamReader) -> None:
    """Returns when the observer closes its end. Anything it sends is read and ignored."""
    while await reader.read(4096):
        pass


async def watch(port: int, out: TextIO) -> int:
    """`freefall events`: subscribe to the brain on `port` and copy each event line to `out`."""
    from ..mcp import Bridge
    from . import socket_path

    path = socket_path(port)
    token = None
    if sys.platform == "win32":
        conn = await Bridge._open_windows(path)
        if conn is None:
            print("no brain is running", file=sys.stderr)
            return 1
        reader, writer, token = conn
    else:
        try:
            reader, writer = await asyncio.open_unix_connection(path, limit=1 << 20)
        except (FileNotFoundError, ConnectionRefusedError):
            print("no brain is running", file=sys.stderr)
            return 1
    request: dict = {"op": "events"}
    if token is not None:
        request["token"] = token
    try:
        writer.write(json.dumps(request).encode() + b"\n")
        await writer.drain()
        while line := await reader.readline():
            out.write(line.decode())
            out.flush()
            if line.startswith(b'{"error"'):
                return 1
        return 0
    finally:
        writer.close()
