"""The Drop's flight from S to T: exact port of Flight.swift."""

from __future__ import annotations

import math
from dataclasses import dataclass
from .theme import BuddyConfig


@dataclass
class Flight:
    start: tuple[float, float]
    control: tuple[float, float]
    end: tuple[float, float]
    duration: float
    start_time: float

    @classmethod
    def plan(cls, start: tuple[float, float], end: tuple[float, float], at: float) -> Flight:
        dx = end[0] - start[0]
        dy = end[1] - start[1]
        d = max(0.001, math.hypot(dx, dy))
        mid = ((start[0] + end[0]) / 2.0, (start[1] + end[1]) / 2.0)
        nx, ny = -dy / d, dx / d
        if ny > 0 or (ny == 0 and nx > 0):
            nx, ny = -nx, -ny
        lift = BuddyConfig.arc_lift(d)
        c = (mid[0] + nx * lift, mid[1] + ny * lift)
        return cls(
            start=start,
            control=c,
            end=end,
            duration=BuddyConfig.flight_duration(d),
            start_time=at,
        )

    @staticmethod
    def ease_in_out_cubic(u: float) -> float:
        if u < 0.5:
            return 4.0 * u * u * u
        return 1.0 - math.pow(-2.0 * u + 2.0, 3.0) / 2.0

    def progress(self, at: float) -> float:
        if self.duration <= 0:
            return 1.0
        return min(max((at - self.start_time) / self.duration, 0.0), 1.0)

    def finished(self, at: float) -> bool:
        return at >= self.start_time + self.duration

    def point(self, e: float) -> tuple[float, float]:
        a = (1.0 - e) * (1.0 - e)
        b = 2.0 * (1.0 - e) * e
        c = e * e
        return (
            a * self.start[0] + b * self.control[0] + c * self.end[0],
            a * self.start[1] + b * self.control[1] + c * self.end[1],
        )

    def tangent(self, e: float) -> tuple[float, float]:
        return (
            2.0 * (1.0 - e) * (self.control[0] - self.start[0]) + 2.0 * e * (self.end[0] - self.control[0]),
            2.0 * (1.0 - e) * (self.control[1] - self.start[1]) + 2.0 * e * (self.end[1] - self.control[1]),
        )

    def pose(self, at: float) -> tuple[tuple[float, float], float, float]:
        """Return (point, tilt_deg, scale) of the Drop at `at`."""
        u = self.progress(at)
        e = self.ease_in_out_cubic(u)
        tx, ty = self.tangent(e)
        angle = math.atan2(ty, tx) * 180.0 / math.pi + 135.0
        while angle > 180.0:
            angle -= 360.0
        while angle < -180.0:
            angle += 360.0
        w = math.sin(math.pi * u)
        tilt = max(-BuddyConfig.maxTilt, min(BuddyConfig.maxTilt, angle * w))
        return (self.point(e), tilt, 1.0 + 0.12 * w)

    def trail(self, at: float) -> list[tuple[tuple[float, float], float, float]]:
        """Trail samples behind the Drop: (point, diameter, opacity), newest first."""
        if self.finished(at):
            return []
        out: list[tuple[tuple[float, float], float, float]] = []
        n = BuddyConfig.trailSamples
        for i in range(1, n + 1):
            t = at - float(i) * BuddyConfig.trailStep
            if t <= self.start_time:
                break
            k = float(i - 1) / float(n - 1)
            pt = self.point(self.ease_in_out_cubic(self.progress(t)))
            out.append((pt, 7.0 - 6.0 * k, 0.45 * (1.0 - k)))
        return out
