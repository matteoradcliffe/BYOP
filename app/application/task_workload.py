"""Compare a task's total estimate with saved study time and this week's plans."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.application.calendar import calendar_event_bounds
from app.application.personal_todos import PersonalTodo
from app.application.week_planner import PlannedBlock, is_busy, is_focus_block, task_deadline_utc
from app.integrations.calendar import CalendarEvent


@dataclass(frozen=True, slots=True)
class TaskWorkload:
    todo: PersonalTodo
    logged_minutes: int
    booked_minutes: int
    suggested_minutes: int = 0

    @property
    def remaining_minutes(self) -> int:
        return max(0, (self.todo.estimate_minutes or 0) - self.logged_minutes)

    @property
    def unplanned_minutes(self) -> int:
        return max(0, self.remaining_minutes - self.booked_minutes - self.suggested_minutes)


def booked_by_task(
    now: datetime, bookings: tuple[PlannedBlock, ...], events: tuple[CalendarEvent, ...],
) -> dict[str, int]:
    """Count each future minute once, excluding conflicts and time past an upcoming deadline."""
    clock = now.astimezone(UTC)
    changes: list[tuple[datetime, str, int]] = []
    deadlines: dict[str, datetime] = {}
    for block in bookings:
        todo = block.todo
        if not todo:
            continue
        start = max(clock, block.starts_at.astimezone(UTC))
        end = block.ends_at.astimezone(UTC)
        if end <= start:
            continue
        if todo.due_at:
            due = datetime.fromisoformat(todo.due_at).replace(tzinfo=now.tzinfo)
            deadline = task_deadline_utc(due, timed=bool(todo.due_time_input))
            if deadline > clock:
                deadlines[todo.todo_id] = deadline
        changes.extend(((start, todo.todo_id, 1), (end, todo.todo_id, -1)))
    if not changes:
        return {}
    # An ordinary busy event blocks all tasks. Duplicate copies of a block
    # for the same task are one reservation, even across selected calendars.
    for event in events:
        if is_busy(event) and not is_focus_block(event):
            start, end = calendar_event_bounds(event, now.tzinfo)
            if end > start:
                changes.extend(((start.astimezone(UTC), "", 1), (end.astimezone(UTC), "", -1)))
    active: Counter[str] = Counter()
    reserved: dict[str, timedelta] = defaultdict(timedelta)
    previous = None
    for instant, key, delta in sorted(changes):
        if previous is not None and len(active) == 1 and "" not in active:
            task = next(iter(active))
            limit = min(instant, deadlines.get(task, instant))
            if previous < limit:
                reserved[task] += limit - previous
        active[key] += delta
        if not active[key]:
            del active[key]
        previous = instant
    return {task: duration // timedelta(minutes=1) for task, duration in reserved.items()}
