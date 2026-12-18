"""Read local activity totals for two consecutive periods of equal length."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from app.application.budget import BudgetStore
from app.application.focus_history import FocusHistory
from app.application.personal_todos import PersonalTodo
from app.application.voice_diary import MOOD_OPTIONS, VoiceDiary


MoodCounts = tuple[tuple[str, int], ...]


@dataclass(frozen=True, slots=True)
class AnalyticsDay:
    day: date
    focus_minutes: int
    sessions: int
    tasks: int
    spent_cents: int
    moods: MoodCounts


@dataclass(frozen=True, slots=True)
class AnalyticsPeriod:
    start: date
    end: date
    focus_minutes: int
    sessions: int
    tasks: int
    spent_cents: int
    moods: MoodCounts
    days: tuple[AnalyticsDay, ...]


@dataclass(frozen=True, slots=True)
class Analytics:
    current: AnalyticsPeriod
    previous: AnalyticsPeriod


def _moods(counts: Counter[str]) -> MoodCounts:
    # Keep the Diary's option order for ties.
    pairs = ((emoji, counts[emoji]) for emoji, _ in MOOD_OPTIONS if counts[emoji])
    return tuple(sorted(pairs, key=lambda pair: -pair[1]))


def _period(rows: tuple[AnalyticsDay, ...]) -> AnalyticsPeriod:
    counts = Counter()
    for row in rows:
        counts.update(dict(row.moods))
    return AnalyticsPeriod(
        start=rows[0].day, end=rows[-1].day, days=rows, moods=_moods(counts),
        focus_minutes=sum(row.focus_minutes for row in rows),
        sessions=sum(row.sessions for row in rows),
        tasks=sum(row.tasks for row in rows),
        spent_cents=sum(row.spent_cents for row in rows),
    )


def build_analytics(
    *, now: datetime, history: FocusHistory, todos: tuple[PersonalTodo, ...],
    budget: BudgetStore, diary: VoiceDiary, days: int = 7,
) -> Analytics:
    if type(days) is not int or days not in (7, 28):
        raise ValueError("Choose 7 or 28 days.")
    zone = now.tzinfo
    if zone is None or now.utcoffset() is None:
        raise ValueError("Analytics needs a timezone-aware clock.")
    first = now.date() - timedelta(days=2 * days - 1)
    start = datetime.combine(first, time.min, zone).astimezone(UTC)
    end = now.astimezone(UTC)
    # Timer completions use whole milliseconds and the focus store has an exclusive upper bound.
    focus_end = end.replace(microsecond=(end.microsecond // 1000) * 1000) + timedelta(milliseconds=1)
    focus = history.daily_totals_between(start, focus_end, zone)
    spending = budget.daily_expenses(first, now.date())
    moods = diary.daily_moods_between(start, end, zone)
    tasks = Counter()
    for todo in todos:
        if not todo.completed or not todo.completed_at:
            continue
        try:
            completed = datetime.fromisoformat(todo.completed_at)
        except (TypeError, ValueError):
            continue
        if completed.tzinfo is not None and start <= completed.astimezone(UTC) <= end:
            tasks[completed.astimezone(zone).date()] += 1

    rows = []
    for offset in range(2 * days):
        day = first + timedelta(days=offset)
        minutes, sessions = focus.get(day, (0, 0))
        tags = _moods(moods[day]) if day in moods else ()
        rows.append(AnalyticsDay(day, minutes, sessions, tasks[day], spending.get(day, 0), tags))
    return Analytics(current=_period(tuple(rows[days:])), previous=_period(tuple(rows[:days])))
