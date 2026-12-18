"""Suggest up to three tasks for an immediate, one-off focus session."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.application.personal_todos import PersonalTodo
from app.application.week_planner import task_deadline_utc


_MAX_SESSION = 120
_MINUTE = timedelta(minutes=1)
_NO_DEADLINE = datetime.max.replace(tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class FocusChoice:
    todo: PersonalTodo
    minutes: int
    remaining_minutes: int | None
    reason: str

    @property
    def fits(self) -> bool:
        return self.remaining_minutes is not None and self.remaining_minutes <= self.minutes


def recommend_tasks(
    *, now: datetime, minutes: int, todos: tuple[PersonalTodo, ...], logged: Mapping[str, int],
    today_ids: tuple[str, ...], week_ids: tuple[str, ...], booked_id: str = "", finish_only: bool = False,
) -> tuple[FocusChoice, ...]:
    """Rank open tasks, counting saved work and preserving the user's priority order."""
    if now.utcoffset() is None or type(minutes) is not int or minutes < 0:
        raise ValueError("Choose an aware start time and nonnegative whole minutes.")
    if not minutes:
        return ()

    clock = now.astimezone(UTC)
    seen = set()
    ranked = []
    for todo in todos:
        key = todo.todo_id
        if todo.completed or key in seen:
            continue
        seen.add(key)
        duration = min(minutes, _MAX_SESSION)
        remaining = todo.estimate_minutes
        if remaining is not None:
            remaining -= logged.get(key, 0)
            if remaining <= 0:
                continue
            duration = min(duration, remaining)

        # Use elapsed time across clock changes. Once a deadline passes, catch-up work is allowed.
        due = deadline = None
        if todo.due_at:
            due = datetime.fromisoformat(todo.due_at).replace(tzinfo=now.tzinfo)
            deadline = task_deadline_utc(due, timed=bool(todo.due_time_input))
            if deadline > clock:
                duration = min(duration, (deadline - clock) // _MINUTE)
        if not duration:
            continue
        fits = remaining is not None and remaining <= duration
        if finish_only and not fits:
            continue

        order = 0
        if key == booked_id:
            group, reason = 0, "Current focus block"
        elif deadline and deadline <= clock:
            group, reason = 1, "Overdue"
        elif due and due.date() == now.date():
            group, reason = 2, "Due today"
        elif due and due.date() - now.date() == timedelta(days=1):
            group, reason = 3, "Due tomorrow"
        elif key in today_ids:
            group, order, reason = 4, today_ids.index(key), "Today’s Top 3"
        elif key in week_ids:
            group, order, reason = 5, week_ids.index(key), "Weekly priority"
        elif fits:
            group, reason = 6, "Fits your time"
        elif deadline:
            group, reason = 7, "Upcoming deadline"
        else:
            group, reason = 8, "Open task"
        choice = FocusChoice(todo, duration, remaining, reason)
        rank = (group, order, deadline or _NO_DEADLINE, not fits, todo.title.casefold(), key)
        ranked.append((rank, choice))

    choices = [choice for _, choice in sorted(ranked, key=lambda item: item[0])]
    selected = choices[:3]
    # Keep a quick win available even when the top three are all larger projects.
    if len(choices) > 3 and not any(choice.fits for choice in selected):
        selected[-1] = next((choice for choice in choices[3:] if choice.fits), selected[-1])
    return tuple(selected)
