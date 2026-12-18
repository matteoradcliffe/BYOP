from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from app.application.habits import Habit


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


@dataclass(frozen=True, slots=True)
class HabitRow:
    habit: Habit
    streak: int
    best: int
    week_done: int
    week_total: int
    week_due: int


@dataclass(frozen=True, slots=True)
class HabitWeek:
    today: date
    days: tuple[date, ...]
    previous: date | None
    following: date | None
    active: tuple[HabitRow, ...]
    archived: tuple[HabitRow, ...]
    due_today: tuple[HabitRow, ...]
    today_done: int
    week_done: int
    week_total: int
    week_due: int


def _streaks(habit: Habit, through: date, today: date) -> tuple[int, int]:
    """Off days and an unfinished today leave the last scheduled streak intact."""
    current = best = 0
    for offset in range((through - habit.created_on).days + 1):
        day = habit.created_on + timedelta(days=offset)
        if day in habit.completed:
            current += 1
            best = max(best, current)
        elif day < today and habit.scheduled(day):
            current = 0
    return current, best


def habit_week(items: tuple[Habit, ...], today: date, start: date | None = None) -> HabitWeek:
    current = monday(today)
    start = start or current
    if start > current or start.weekday() != 0:
        raise ValueError("Choose the Monday of this week or an earlier week.")
    days = tuple(start + timedelta(days=index) for index in range(7))
    active, archived = [], []
    for habit in items:
        if habit.created_on > days[-1]:
            continue
        scheduled = [day for day in days if habit.scheduled(day)]
        streak, best = _streaks(habit, min(today, days[-1]), today)
        row = HabitRow(
            habit, streak, best, sum(day in habit.completed for day in scheduled),
            len(scheduled), sum(day <= today for day in scheduled),
        )
        (archived if habit.archived else active).append(row)
    rows = active + archived
    due_today = tuple(row for row in active if row.habit.scheduled(today))
    return HabitWeek(
        today=today, days=days,
        previous=start - timedelta(days=7) if any(item.created_on < start for item in items) else None,
        following=start + timedelta(days=7) if start < current else None,
        active=tuple(active), archived=tuple(archived), due_today=due_today,
        today_done=sum(today in row.habit.completed for row in due_today),
        week_done=sum(row.week_done for row in rows), week_total=sum(row.week_total for row in rows),
        week_due=sum(row.week_due for row in rows),
    )
