"""Local eye trackers. The only output is a fresh point in desktop coordinates."""

from __future__ import annotations

import json
import math
import socket
import sys
import time
from contextlib import contextmanager
from typing import Callable, Iterator

Point = tuple[float, float]


def beam_point(user) -> Point | None:
    """SDK 2.3 screen-of-attention coordinates are global, with inclusive bounds.
    The bounded unified gaze would pin a look off-screen to an edge control.
    """
    gaze = user.screen_of_attention_gaze
    if user.timestamp_in_seconds.value < 0 or gaze.confidence < 2:  # require MEDIUM or HIGH
        return None
    bounds, p = gaze.screen_geometry, gaze.point_of_regard
    if bounds.top_left.x <= p.x <= bounds.bottom_right.x and bounds.top_left.y <= p.y <= bounds.bottom_right.y:
        return p.x, p.y
    return None


def udp_point(packet: bytes, now: float) -> Point | None:
    """One [Unix seconds, global x, global y] datagram, or [] for lost tracking."""
    try:
        sample = json.loads(packet)
        if (
            isinstance(sample, list)
            and len(sample) == 3
            and all(type(n) in (int, float) and math.isfinite(n) for n in sample)
            and 0 <= now - sample[0] <= 0.25
        ):
            return sample[1], sample[2]
    except (ValueError, RecursionError, OverflowError):
        pass
    return None


@contextmanager
def tracker(source: str) -> Iterator[Callable[[], Point | None]]:
    """Open only by explicit local opt-in. Never start Beam or the camera."""
    if source == "beam":
        from eyeware import beam_eye_tracker as beam

        api = beam.API("Freefall", beam.ViewportGeometry())
        timestamp = beam.NULL_DATA_TIMESTAMP()

        def read_beam():
            if not api.wait_for_new_tracking_state_set(timestamp, 100):
                return None
            state = api.get_latest_tracking_state_set()
            return beam_point(state.user_state())

        yield read_beam
    elif source in ("fovea", "udp"):
        # Fovea Gaze sends the same local datagrams as other UDP adapters.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", 8766))
            sock.setblocking(False)
            packet = b""

            def read_udp():
                nonlocal packet
                for _ in range(256):
                    try:
                        data = sock.recv(513)
                    except BlockingIOError:
                        break
                    packet = data if len(data) <= 512 else b""
                return udp_point(packet, time.time())

            yield read_udp
    else:
        raise ValueError("Unknown gaze source")


def main(source: str) -> int:
    """Private stdout pipe to the Mac client. No frame data or model keys needed."""
    try:
        with tracker(source) as read:
            while True:
                point = read()
                print(json.dumps([time.time(), *point] if point else []), flush=True)
                time.sleep(0.1)
    except ImportError:
        return 2
    except (OSError, RuntimeError, ValueError):
        return 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
