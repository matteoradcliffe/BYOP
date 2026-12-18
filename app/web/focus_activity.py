from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from math import ceil

from app.application.focus_history import FocusHistory
from app.core.time import local_day_bounds


_DAYS_PER_WEEK = 7
_WEEKS = 4


@dataclass(frozen=True, slots=True)
class FocusDay:
    day: date
    minutes: int | None
    session_count: int

    @property
    def label(self) -> str:
        return f"{self.day:%A, %B} {self.day.day}, {self.day.year}"

    @property
    def level(self) -> int:
        return min(4, self.minutes // 25 + 1) if self.minutes else 0


@dataclass(frozen=True, slots=True)
class FocusActivity:
    today: date
    weeks: tuple[tuple[FocusDay, ...], ...]
    total_minutes: int
    active_days: int
    streak_days: int


@dataclass(frozen=True, slots=True)
class WeeklyFocusGoal:
    target: int
    minutes: int
    summary: str
    note: str


def _duration(minutes: int) -> str:
    hours, remainder = divmod(minutes, 60)
    if not hours:
        return f"{minutes} min"
    return f"{hours}h {remainder}m" if remainder else f"{hours}h"


def build_weekly_goal(
    history: FocusHistory, now: datetime, *, week_minutes: int | None = None,
) -> WeeklyFocusGoal | None:
    """Count all saved sessions in the dashboard week, regardless of the active class filter."""
    target = history.weekly_goal()
    if target is None:
        return None
    if week_minutes is None:
        monday = now.date() - timedelta(days=now.weekday())
        start, _ = local_day_bounds(monday, now.tzinfo)
        week_minutes = sum(history.class_minutes_between(start, now).values())
    remaining = target - week_minutes
    days = _DAYS_PER_WEEK - now.weekday()
    sunday = now.date() + timedelta(days=days - 1)
    _, reset_at = local_day_bounds(sunday, now.tzinfo)
    if remaining <= 0:
        note = "Goal reached" if not remaining else f"Goal reached · {_duration(-remaining)} over target"
    elif days == 1 or timedelta(minutes=remaining) > reset_at - now:
        note = f"{_duration(remaining)} to goal · resets Monday"
    else:
        pace = ceil(remaining / days)
        note = f"{_duration(remaining)} left · {_duration(pace)} per day through Sunday"
    return WeeklyFocusGoal(target, week_minutes, f"{_duration(week_minutes)} of {_duration(target)}", note)


def build_focus_activity(
    history: FocusHistory, now: datetime, *, course_id: int | None = None, local_class_id: str | None = None,
) -> FocusActivity:
    """Summarize four local calendar weeks through the supplied time."""
    timezone = now.tzinfo
    if timezone is None or now.utcoffset() is None:
        raise ValueError("The focus activity clock needs a timezone.")
    today = now.date()
    start_day = today - timedelta(days=today.weekday() + (_WEEKS - 1) * _DAYS_PER_WEEK)
    start = datetime.combine(start_day, time.min, tzinfo=timezone)
    totals = history.daily_totals_between(start, now, timezone, course_id=course_id, local_class_id=local_class_id)

    days = []
    streak_days = current_run = 0
    for offset in range(_WEEKS * _DAYS_PER_WEEK):
        day = start_day + timedelta(days=offset)
        minutes, count = totals.get(day, (0, 0))
        days.append(FocusDay(day, minutes if day <= today else None, count))
        current_run = current_run + 1 if minutes else 0
        streak_days = max(streak_days, current_run)

    return FocusActivity(
        today=today,
        weeks=tuple(tuple(days[index:index + _DAYS_PER_WEEK]) for index in range(0, len(days), _DAYS_PER_WEEK)),
        total_minutes=sum(minutes for minutes, _ in totals.values()),
        active_days=len(totals),
        streak_days=streak_days,
    )
