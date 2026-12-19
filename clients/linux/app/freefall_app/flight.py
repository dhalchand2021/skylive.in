"""The Drop's flight to the target of an action: a quadratic Bezier that arcs
up the screen. A port of the Mac app's Flight.swift and the timings in
Theme.swift; Y points down. Pure maths.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

TRAIL = 12
TRAIL_STEP = 0.022
MAX_TILT = 40.0

Point = tuple[float, float]


def ease(u: float) -> float:
    return 4 * u**3 if u < 0.5 else 1 - (-2 * u + 2) ** 3 / 2


@dataclass(frozen=True)
class Flight:
    start: Point
    control: Point
    end: Point
    duration: float
    begun: float

    @staticmethod
    def plan(s: Point, t: Point, now: float) -> Flight:
        dx, dy = t[0] - s[0], t[1] - s[1]
        d = max(0.001, math.hypot(dx, dy))
        # The unit normal that points up the screen.
        nx, ny = -dy / d, dx / d
        if ny > 0 or (ny == 0 and nx > 0):
            nx, ny = -nx, -ny
        lift = min(d * 0.22, 110)
        control = ((s[0] + t[0]) / 2 + nx * lift, (s[1] + t[1]) / 2 + ny * lift)
        return Flight(s, control, t, min(max(d / 900, 0.55), 1.2), now)

    def progress(self, now: float) -> float:
        return min(max((now - self.begun) / self.duration, 0.0), 1.0)

    def finished(self, now: float) -> bool:
        return now >= self.begun + self.duration

    def at(self, e: float) -> Point:
        a, b, c = (1 - e) ** 2, 2 * (1 - e) * e, e * e
        return (
            a * self.start[0] + b * self.control[0] + c * self.end[0],
            a * self.start[1] + b * self.control[1] + c * self.end[1],
        )

    def pose(self, now: float) -> tuple[Point, float, float]:
        """Position, tilt in degrees and scale."""
        u = self.progress(now)
        e = ease(u)
        tx = 2 * (1 - e) * (self.control[0] - self.start[0]) + 2 * e * (self.end[0] - self.control[0])
        ty = 2 * (1 - e) * (self.control[1] - self.start[1]) + 2 * e * (self.end[1] - self.control[1])
        # The tip points up-left (-135 degrees) at rest.
        angle = (math.degrees(math.atan2(ty, tx)) + 135 + 180) % 360 - 180
        w = math.sin(math.pi * u)
        return self.at(e), max(-MAX_TILT, min(MAX_TILT, angle * w)), 1 + 0.12 * w

    def trail(self, now: float) -> list[tuple[Point, float, float]]:
        """(point, diameter, opacity) behind the Drop, newest first."""
        out = []
        for i in range(1, TRAIL + 1):
            t = now - i * TRAIL_STEP
            if self.finished(now) or t <= self.begun:
                break
            k = (i - 1) / (TRAIL - 1)
            out.append((self.at(ease(self.progress(t))), 7 - 6 * k, 0.45 * (1 - k)))
        return out
