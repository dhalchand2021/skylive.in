"""State of the companion and everything around it. Exact port of BuddyModel.swift."""

from __future__ import annotations

import math
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable

from PyQt6.QtCore import QRectF
from PyQt6.QtGui import QColor

from .flight import Flight
from .theme import BuddyConfig, BuddyState, Duration


def _polyline_point(points: list[tuple[float, float]], at: float) -> tuple[float, float] | None:
    if not points:
        return None
    if len(points) == 1 or at <= 0:
        return points[0]
    if at >= 1:
        return points[-1]
    lengths = [
        math.hypot(points[i + 1][0] - points[i][0], points[i + 1][1] - points[i][1]) for i in range(len(points) - 1)
    ]
    total = sum(lengths)
    if total <= 0:
        return points[-1]
    target = at * total
    acc = 0.0
    for i, seg in enumerate(lengths):
        if acc + seg >= target and seg > 0:
            u = (target - acc) / seg
            return (
                points[i][0] + (points[i + 1][0] - points[i][0]) * u,
                points[i][1] + (points[i + 1][1] - points[i][1]) * u,
            )
        acc += seg
    return points[-1]


@dataclass
class TrailDot:
    id: int
    point: tuple[float, float]
    size: float
    alpha: float


@dataclass
class Pose:
    tip: tuple[float, float] = (0.0, 0.0)
    tilt: float = 0.0
    scale: float = 1.0
    breath: float = 0.0
    trail: list[TrailDot] = field(default_factory=list)
    shake: float = 0.0
    time: float = 0.0


@dataclass
class Bubble:
    text: str
    style: str  # "transcript" | "say"
    start: float

    def visible(self, at: float) -> int:
        if self.style != "say":
            return len(self.text)
        per = min(0.022, 0.9 / float(max(1, len(self.text))))
        return min(len(self.text), max(0, int((at - self.start) / per)))

    def expired(self, at: float) -> bool:
        if self.style != "say":
            return at - self.start > 2.8
        typed = min(0.9, 0.022 * len(self.text))
        words = float(len(self.text.split()))
        return at > self.start + typed + 3.0 + 0.04 * words + Duration.slow

    def opacity(self, at: float) -> float:
        if self.style != "say":
            return 1.0
        typed = min(0.9, 0.022 * len(self.text))
        words = float(len(self.text.split()))
        fade_start = self.start + typed + 3.0 + 0.04 * words
        if at < fade_start:
            return 1.0
        return max(0.0, 1.0 - (at - fade_start) / Duration.slow)


@dataclass
class Confirm:
    id: str
    summary: str
    total: float
    start: float
    paused_for: float = 0.0
    hover_start: float | None = None

    def remaining(self, at: float) -> float:
        paused = self.paused_for + ((at - self.hover_start) if self.hover_start is not None else 0.0)
        return max(0.0, self.total - (at - self.start - paused))


@dataclass
class Ink:
    shape: str
    rect: QRectF
    color: QColor
    until: float
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    text: str | None = None
    end: tuple[float, float] | None = None
    clip: list[QRectF] | None = None
    fade: float = 0.8

    def opacity(self, t: float) -> float:
        if self.fade <= 0:
            return 1.0 if t < self.until else 0.0
        return max(0.0, min(1.0, (self.until - t) / self.fade))


class BuddyModel:
    guide_ink_seconds = 6.0

    def __init__(self, initial_pointer: tuple[float, float] = (200.0, 200.0)) -> None:
        self.state: BuddyState = BuddyState.IDLE
        self.label_text: str = ""
        self.command_count = 0
        self.command_until = 0.0
        self.command_title = ""
        self.progress_task = None
        self.pose = Pose(
            tip=(initial_pointer[0] + BuddyConfig.restOffset[0], initial_pointer[1] + BuddyConfig.restOffset[1])
        )
        self.bubble: Bubble | None = None
        self.confirm: Confirm | None = None
        self.mic_level: float = 0.0
        self.ink: list[Ink] = []
        self.visible: bool = True
        self.burst_start: float | None = None
        self.ripple: tuple[tuple[float, float], float] | None = None
        self.follow_pointer: bool = True
        self.pill_rect: QRectF | None = None
        self.on_stop: Callable[[], None] | None = None
        self.on_confirm: Callable[[str, bool], None] | None = None

        self.flight: Flight | None = None
        self.landing: list[tuple[float, Callable[[], None]]] = []
        self.velocity: tuple[float, float] = (0.0, 0.0)
        self.last_advance: float = 0.0
        self.last_state_change: float = 0.0
        self.error_start: float | None = None
        self.state_reset: float | None = None
        self.raw_level: float = 0.0
        self.hold_until: float | None = None
        self.previewing: bool = False
        self.flight_ripples: bool = True
        self.trace_path: tuple[list[tuple[float, float]], float, float] | None = None
        self.reduce_motion: bool = False

    @staticmethod
    def now() -> float:
        return time.monotonic()

    def reset_progress(self, task=None):
        self.command_count = 0
        self.command_until = 0.0
        self.command_title = ""
        self.progress_task = task
        if task is None:
            self.bubble = None

    def record_action(self, mode):
        self.command_count += 1
        self.command_title = {"dry-run": "Preview", "guide": "Guiding"}.get(mode, "Running command")
        self.command_until = self.now() + 1.3

    def progress_text(self, t):
        if self.state in (BuddyState.PAUSED, BuddyState.ERROR, BuddyState.WAITING, BuddyState.LISTENING):
            return self.label_text
        if self.command_count and t < self.command_until:
            suffix = f"  +{self.command_count - 1}" if self.command_count > 1 else ""
            return self.command_title + suffix
        if self.state == BuddyState.WORKING:
            return "Working"
        if self.state == BuddyState.IDLE and self.progress_task is not None:
            return "Thinking"
        return self.label_text

    def set_label(self, label: str, detail: str | None = None) -> None:
        s = BuddyState.from_label(label)
        if s == BuddyState.WORKING:
            txt = (detail or label)[:28]
        elif s == BuddyState.IDLE:
            txt = ""
        else:
            txt = label
        self.set(s, txt)

    def set(self, s: BuddyState, text: str | None = None) -> None:
        changed = s != self.state
        self.state = s
        self.label_text = s.word if text is None else text
        t = self.now()
        if changed:
            self.last_state_change = t
        self.error_start = t if s == BuddyState.ERROR else None
        if s == BuddyState.DONE:
            self.burst_start = t
        self.state_reset = (t + 4.0) if s in (BuddyState.ERROR, BuddyState.DONE) else None
        if s != BuddyState.WAITING and self.confirm is not None:
            c = self.confirm
            self.confirm = None
            self.cancel_preview()
            if self.on_confirm:
                self.on_confirm(c.id, False)

    def show_error(self, text: str) -> None:
        short = text.strip()[:40]
        self.set(BuddyState.ERROR, short)

    def say(self, text: str) -> None:
        self.bubble = Bubble(text=text, style="say", start=self.now())

    def transcript(self, text: str) -> None:
        self.bubble = Bubble(text=text, style="transcript", start=self.now())

    def request_confirm(self, cid: str, summary: str, countdown: float) -> None:
        self.confirm = Confirm(id=cid, summary=summary, total=max(1.0, countdown), start=self.now())
        self.set(BuddyState.WAITING, "Waiting for you")

    def answer_confirm(self, approved: bool) -> None:
        if self.confirm is None:
            return
        c = self.confirm
        self.confirm = None
        if not approved:
            self.cancel_preview()
        if self.on_confirm:
            self.on_confirm(c.id, approved)
        self.set(BuddyState.WORKING if approved else BuddyState.IDLE)

    def hover_confirm(self, inside: bool) -> None:
        if self.confirm is None:
            return
        t = self.now()
        if inside and self.confirm.hover_start is None:
            self.confirm.hover_start = t
        elif not inside and self.confirm.hover_start is not None:
            self.confirm.paused_for += t - self.confirm.hover_start
            self.confirm.hover_start = None

    def set_mic_level(self, level: float) -> None:
        self.raw_level = min(1.0, max(0.0, level))

    def draw(self, item: Ink) -> None:
        self.ink.append(item)
        if len(self.ink) > 24:
            self.ink = self.ink[-24:]

    def clear_ink(self) -> None:
        self.ink.clear()
        self.hold_until = None
        self.trace_path = None

    def point(self, target: tuple[float, float], hold: float = guide_ink_seconds) -> None:
        self.fly(target)
        dur = self.flight.duration if self.flight else 0.0
        self.hold_until = self.now() + hold + dur

    def preview(self, target: tuple[float, float]) -> None:
        self.fly(target)
        self.flight_ripples = False
        self.previewing = True

    def cancel_preview(self, pointer: tuple[float, float] | None = None) -> None:
        if not self.previewing:
            return
        self.previewing = False
        self.hold_until = None
        if pointer is None:
            pointer = self.pose.tip
        home = (pointer[0] + BuddyConfig.restOffset[0], pointer[1] + BuddyConfig.restOffset[1])
        self.pose.trail = []
        self.pose.tilt = 0.0
        self.pose.scale = 1.0
        if self.reduce_motion:
            self.pose.tip = home
            self.flight = None
        else:
            self.flight = Flight.plan(self.pose.tip, home, self.now())
        self.flight_ripples = False

    def fly(self, target: tuple[float, float], then: Callable[[], None] | None = None) -> None:
        t = self.now()
        self.hold_until = None
        self.previewing = False
        self.flight_ripples = True
        if self.reduce_motion:
            self.pose.tip = target
            self.flight = None
            if then:
                self.landing.append((t + 0.15, then))
            return
        self.flight = Flight.plan(self.pose.tip, target, t)
        if then and self.flight:
            self.landing.append((self.flight.start_time + self.flight.duration + 0.05, then))

    def trace(self, points: list[tuple[float, float]], duration: float) -> float:
        if not points or self.reduce_motion:
            return 0.0
        self.fly(points[0])
        t = self.now()
        begin = (self.flight.start_time + self.flight.duration if self.flight else t) + 0.05
        self.trace_path = (points, begin, duration)
        self.hold_until = begin + duration + 1.5
        return begin - t

    def click_ripple(self, p: tuple[float, float]) -> None:
        self.ripple = (p, self.now())

    def advance(self, pointer: tuple[float, float], now: float | None = None) -> None:
        t = self.now() if now is None else now
        dt = (1.0 / 60.0) if self.last_advance == 0 else min(0.05, max(0.001, t - self.last_advance))
        self.last_advance = t

        p = Pose(
            tip=self.pose.tip,
            tilt=self.pose.tilt,
            scale=self.pose.scale,
            breath=self.pose.breath,
            trail=list(self.pose.trail),
            shake=self.pose.shake,
            time=t,
        )

        # mic level: 40 ms attack, 180 ms release
        tau = 0.04 if self.raw_level > self.mic_level else 0.18
        lv = self.mic_level + (self.raw_level - self.mic_level) * (1.0 - math.exp(-dt / tau))
        if abs(lv - self.mic_level) > 0.002:
            self.mic_level = lv

        if self.trace_path and t >= self.trace_path[1] and (self.flight is None or self.flight.finished(t)):
            pts, start, dur = self.trace_path
            self.flight = None
            done = t >= start + dur
            pt = pts[-1] if done else _polyline_point(pts, (t - start) / max(dur, 0.01))
            if pt is not None:
                p.tip = pt
            p.trail = []
            p.tilt = 0.0
            p.scale = 1.0
            if done:
                self.trace_path = None
        elif self.flight is not None:
            f = self.flight
            pt, tilt, scale = f.pose(t)
            p.tip = pt
            p.tilt = tilt
            p.scale = scale
            p.trail = [TrailDot(id=i, point=tr[0], size=tr[1], alpha=tr[2]) for i, tr in enumerate(f.trail(t))]
            if f.finished(t):
                self.flight = None
                p.trail = []
                p.tilt = 0.0
                p.scale = 1.0
                if self.flight_ripples:
                    self.click_ripple(f.end)
        elif (
            self.follow_pointer
            and self.state not in (BuddyState.WORKING, BuddyState.WAITING)
            and not (self.hold_until is not None and t < self.hold_until)
        ):
            target = (pointer[0] + BuddyConfig.restOffset[0], pointer[1] + BuddyConfig.restOffset[1])
            k = 120.0
            damp = 2.0 * math.sqrt(k) * 0.72
            ax = k * (target[0] - p.tip[0]) - damp * self.velocity[0]
            ay = k * (target[1] - p.tip[1]) - damp * self.velocity[1]
            self.velocity = (self.velocity[0] + ax * dt, self.velocity[1] + ay * dt)
            p.tip = (p.tip[0] + self.velocity[0] * dt, p.tip[1] + self.velocity[1] * dt)
            p.trail = []

        if self.landing:
            due = [cb for ts, cb in self.landing if ts <= t]
            self.landing = [(ts, cb) for ts, cb in self.landing if ts > t]
            for cb in due:
                cb()

        if not self.reduce_motion and self.flight is None and (t - self.last_state_change) > 2.0:
            p.breath = (
                1.0 - math.cos(2.0 * math.pi * (t - self.last_state_change - 2.0) / BuddyConfig.breathPeriod)
            ) / 2.0
        else:
            p.breath = 0.0

        if self.error_start is not None and (t - self.error_start) < 0.4 and not self.reduce_motion:
            e = t - self.error_start
            p.shake = 6.0 * math.sin(e / 0.4 * 3.0 * 2.0 * math.pi) * (1.0 - e / 0.4)
        else:
            p.shake = 0.0

        if self.state_reset is not None and t > self.state_reset:
            self.state_reset = None
            self.set(BuddyState.IDLE, "")
        if self.bubble is not None and self.bubble.expired(t):
            self.bubble = None
        if self.confirm is not None and self.confirm.remaining(t) <= 0:
            self.answer_confirm(False)
        if any(i.until < t for i in self.ink):
            self.ink = [i for i in self.ink if i.until >= t]
        if self.hold_until is not None and t >= self.hold_until:
            self.hold_until = None
            self.velocity = (0.0, 0.0)
        if self.ripple is not None and (t - self.ripple[1]) > 0.6:
            self.ripple = None
        if self.burst_start is not None and (t - self.burst_start) > 0.7:
            self.burst_start = None

        self.pose = p
