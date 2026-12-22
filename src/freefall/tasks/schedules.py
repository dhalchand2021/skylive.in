"""When a saved routine runs on its own (#140). Pure data plus a due check.

A schedule is stored with its routine by the client and handed to the brain
with `routines.set` (see `server/routines.py`); this module only validates
that shape and decides, for a given wall-clock moment, whether a run is due,
missed (the Mac was asleep), or paused. Starting the run, approving the
first Dry-run, and notifying the user are the app's job (the issue's design
keeps schedules in the app); nothing here touches a screen, a clock the
system provides, or the network, so tests inject datetimes directly.

Safety carried in the shape itself:

- `first_run_dry_run` defaults to True: a new schedule's first run is a
  Dry-run the user approves (issue #140). The app clears it only after that
  approved run completes; the brain never clears it on its own.
- `paused` schedules never fire; a schedule whose moment passed while the
  machine was asleep is reported missed, never run late on its own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta

# Minutes of grace after the scheduled moment before a run counts as missed.
# The app may be waking up; beyond this the user is told, not surprised by a
# late unattended run.
GRACE_MINUTES = 10
MAX_SCHEDULES = 32

_HHMM = re.compile(r"\A([01]\d|2[0-3]):([0-5]\d)\Z")
# Python weekday(): Monday is 0. A schedule names the days it may run on.
_ALL_DAYS = frozenset(range(7))


def _check_hhmm(value: object) -> str:
    if not isinstance(value, str) or not _HHMM.match(value):
        raise ValueError("invalid schedule time")
    return value


def _parse_hhmm(value: str) -> time:
    return time(int(value[:2]), int(value[3:]))


def _check_last_run(value: object) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("invalid schedule last_run")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("invalid schedule last_run") from None
    if parsed.tzinfo is None:
        raise ValueError("invalid schedule last_run")
    return parsed


def _check_days(value: object) -> tuple[int, ...]:
    if not isinstance(value, list) or not value or len(value) > 7:
        raise ValueError("invalid schedule days")
    days = set()
    for day in value:
        if type(day) is not int or not 0 <= day <= 6:
            raise ValueError("invalid schedule day")
        days.add(day)
    return tuple(sorted(days))


@dataclass(frozen=True)
class Schedule:
    """One routine's weekly schedule: a time of day on chosen weekdays."""

    routine: str  # routine name, as registered with routines.set (casefolded key)
    time_hhmm: str  # "09:00", local wall clock (the zone comes from `now`)
    days: tuple[int, ...]  # weekdays (Monday 0 … Sunday 6) the schedule may fire on
    paused: bool = False
    # True until the first scheduled run has been approved and completed.
    # Set by the app, never by a payload: a payload may only carry it forward.
    first_run_dry_run: bool = True
    # The scheduled moment last started or reported, as the app persisted
    # it (ISO-8601, aware). Seeds the session's consumed-moment map so a
    # reconnect/restart inside the grace window cannot re-run a moment
    # that already fired, nor report it missed.
    last_run: datetime | None = None

    def payload(self) -> dict:
        p = dict(
            routine=self.routine,
            time=self.time_hhmm,
            days=list(self.days),
            paused=self.paused,
            first_run_dry_run=self.first_run_dry_run,
        )
        if self.last_run is not None:
            p["last_run"] = self.last_run.isoformat()
        return p

    @classmethod
    def read(cls, data: object) -> Schedule:
        if not isinstance(data, dict):
            raise ValueError("invalid schedule")
        allowed = {"routine", "time", "days", "paused", "first_run_dry_run", "last_run"}
        if not set(data) <= allowed or not {"routine", "time", "days"} <= set(data):
            raise ValueError("invalid schedule")
        name = data["routine"]
        if not isinstance(name, str) or len(name) > 80 or not name.isprintable() or not " ".join(name.split()):
            raise ValueError("invalid schedule routine")
        paused = data.get("paused", False)
        first = data.get("first_run_dry_run", True)
        if type(paused) is not bool or type(first) is not bool:
            raise ValueError("invalid schedule flag")
        last_run = _check_last_run(data.get("last_run"))
        return cls(
            routine=" ".join(name.split()).casefold(),
            time_hhmm=_check_hhmm(data["time"]),
            days=_check_days(data["days"]),
            paused=paused,
            first_run_dry_run=first,
            last_run=last_run,
        )

    def _moment(self, day, tz) -> datetime:
        # The scheduled moment on `day` in the caller's zone: `now` carries
        # the Mac's zone, so a 09:00 schedule fires at 09:00 local even
        # across a DST change (the zone is re-read from `now` each call).
        return datetime.combine(day, _parse_hhmm(self.time_hhmm), tzinfo=tz)

    def due(self, now: datetime) -> str:
        """Status at `now` (aware, any tz): "paused" | "missed" | "due" | "waiting".

        "due" means the scheduled moment today (a scheduled weekday) has
        arrived within the grace window; the caller records the run and
        re-checks later (a consumed moment is the caller's `last_run`, not
        stored here). "missed" means the moment passed beyond grace
        without running — reported to the user, never run late unattended.
        Times are the local wall clock carried by `now`'s zone.
        """
        if self.paused:
            return "paused"
        if now.tzinfo is None:
            raise ValueError("schedule due() needs an aware datetime")
        local = now
        # Today's moment first; just after midnight, yesterday's moment is
        # still inside grace (a 23:55 run checked at 00:02 must fire or be
        # reported, not silently dropped).
        for day in (local.date(), local.date() - timedelta(days=1)):
            if day.weekday() not in self.days:
                continue
            moment = self._moment(day, local.tzinfo)
            if local < moment:
                continue
            if local - moment <= timedelta(minutes=GRACE_MINUTES):
                return "due"
            if day == local.date():
                return "missed"
        return "waiting"

    def due_moment(self, now: datetime) -> datetime | None:
        """The scheduled moment `due()` evaluated at `now` (today's, or
        yesterday's just after midnight); None when neither day is
        scheduled. Callers record this as consumed, never today's date
        blindly."""
        if now.tzinfo is None:
            raise ValueError("schedule due_moment() needs an aware datetime")
        for day in (now.date(), now.date() - timedelta(days=1)):
            if day.weekday() in self.days:
                moment = self._moment(day, now.tzinfo)
                if now >= moment:
                    return moment
        return None

    def next_after(self, now: datetime) -> datetime | None:
        """The next scheduled moment strictly after `now`, or None if paused
        with no days (unreachable after validation; kept for totality)."""
        if self.paused or not self.days:
            return None
        if now.tzinfo is None:
            raise ValueError("schedule next_after() needs an aware datetime")
        local = now
        for offset in range(8):
            day = local.date() + timedelta(days=offset)
            if day.weekday() not in self.days:
                continue
            moment = self._moment(day, local.tzinfo)
            if moment > local:
                return moment
        return None  # pragma: no cover - a week always contains a scheduled day


def read_schedules(data: object, routine_names: set[str]) -> tuple[Schedule, ...]:
    """Validate a client-supplied schedule list against the routine catalog.

    Every schedule must name a routine that was registered in the same
    `routines.set`; duplicates for one routine are refused (one schedule per
    routine keeps the app's Settings list unambiguous).
    """
    if data is None:
        return ()
    if not isinstance(data, list) or len(data) > MAX_SCHEDULES:
        raise ValueError("invalid schedule list")
    schedules = []
    seen = set()
    for row in data:
        schedule = Schedule.read(row)
        if schedule.routine not in routine_names:
            raise ValueError(f"schedule for unknown routine {schedule.routine!r}")
        if schedule.routine in seen:
            raise ValueError(f"duplicate schedule for routine {schedule.routine!r}")
        seen.add(schedule.routine)
        schedules.append(schedule)
    return tuple(schedules)


def due_routines(schedules, now: datetime, last_run: dict) -> list:
    """Schedules due at `now` whose moment has not been consumed yet.

    `last_run` maps routine key -> the scheduled moment last started (aware
    datetime). A due schedule fires only when its moment is after the last
    consumed one, so polling every minute cannot start it twice. Missed and
    paused schedules are not returned; the session reports them separately.
    """
    out = []
    for schedule in schedules:
        if schedule.due(now) != "due":
            continue
        moment = schedule.due_moment(now)
        consumed = last_run.get(schedule.routine)
        if consumed is not None and moment is not None and consumed >= moment:
            continue
        out.append(schedule)
    return out


def missed_routines(schedules, now: datetime, last_run: dict) -> list:
    """Schedules whose moment passed beyond grace without being consumed.

    The session reports each once (the app notifies; nothing runs late).
    """
    out = []
    for schedule in schedules:
        if schedule.due(now) != "missed":
            continue
        moment = schedule.due_moment(now)
        consumed = last_run.get(schedule.routine)
        if consumed is not None and moment is not None and consumed >= moment:
            continue
        out.append(schedule)
    return out
