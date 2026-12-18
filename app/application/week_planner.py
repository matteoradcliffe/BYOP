"""Suggest focus blocks for the rest of the local week without writing to Calendar."""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from itertools import groupby
from zoneinfo import ZoneInfo

from app.application.personal_todos import PersonalTodo
from app.application.school_calendar import study_windows_between
from app.integrations.calendar import CalendarEvent, CalendarEventStatus, CalendarInvitationResponse


FOCUS_TITLE = "Focus block"
_DAILY_LIMIT = 3
_BREAK = timedelta(minutes=5)
_MINUTE = timedelta(minutes=1)
_MIN_PARTIAL_MINUTES = 10


@dataclass(frozen=True, slots=True)
class PlannedBlock:
    starts_at: datetime
    ends_at: datetime
    todo: PersonalTodo | None
    reason: str

    @property
    def minutes(self) -> int:
        return (self.ends_at.astimezone(UTC) - self.starts_at.astimezone(UTC)) // _MINUTE


def is_busy(event: CalendarEvent) -> bool:
    return (
        event.blocks_time
        and event.status != CalendarEventStatus.CANCELLED
        and event.invitation_response != CalendarInvitationResponse.DECLINED
    )


def is_focus_block(event: CalendarEvent) -> bool:
    return not event.all_day and is_busy(event) and event.title.strip().casefold() == FOCUS_TITLE.casefold()


def task_deadline_utc(due: datetime, *, timed: bool) -> datetime:
    """Allow date-only work through the entire local day, including its final minute."""
    try:
        limit = due if timed else datetime.combine(due.date() + timedelta(days=1), time.min, due.tzinfo)
        return limit.astimezone(UTC)
    except OverflowError:
        # Local midnight or the UTC conversion can cross the supported year range.
        return (datetime.max if due.year == date.max.year else datetime.min).replace(tzinfo=UTC)


def _round_up(start: datetime) -> datetime:
    rounded = start.replace(minute=start.minute // 5 * 5, second=0, microsecond=0)
    return rounded if rounded == start else rounded + _BREAK


def _boundary(day: date, clock: time, timezone: ZoneInfo, *, opening: bool) -> datetime:
    # Use the narrower interval when clocks repeat. Skip a missing wall time
    # to the first valid minute, rather than extending the day by a whole hour.
    local = datetime.combine(day, clock, tzinfo=None)
    while True:
        instant = local.replace(tzinfo=timezone, fold=int(opening)).astimezone(UTC)
        if instant.astimezone(timezone).replace(tzinfo=None) == local:
            return instant
        local += _MINUTE


@dataclass(frozen=True, slots=True)
class _Day:
    # UTC boundaries keep elapsed durations correct across clock changes.
    gaps: tuple[tuple[datetime, datetime], ...]
    ready: datetime
    count: int

    def reserve(self, before: datetime, after: datetime, *, starts_here: bool) -> _Day:
        gaps = []
        for start, end in self.gaps:
            # A later, shorter estimate can still use an earlier opening.
            if start < before:
                gaps.append((start, min(end, before)))
            if after < end:
                gaps.append((max(start, after), end))
        if starts_here:
            return _Day(tuple(gaps), max(after, self.ready), self.count + 1)
        return _Day(tuple(gaps), self.ready, self.count)


def _available_days(
    now: datetime, timezone: ZoneInfo, events: tuple[CalendarEvent, ...], day_start: time, day_end: time,
) -> dict[date, _Day]:
    busy = []
    booked = Counter()
    for event in events:
        if not is_busy(event):
            continue
        if is_focus_block(event):
            booked[event.starts_at.astimezone(timezone).date()] += 1
            event = replace(
                event,
                starts_at=event.starts_at.astimezone(UTC) - _BREAK,
                ends_at=event.ends_at.astimezone(UTC) + _BREAK,
            )
        busy.append(event)

    days = {}
    earliest = now.astimezone(UTC) + _BREAK
    for offset in range(7 - now.weekday()):
        day = now.date() + timedelta(days=offset)
        start = max(earliest, _boundary(day, day_start, timezone, opening=True))
        end = _boundary(day, day_end, timezone, opening=False)
        if start >= end or booked[day] >= _DAILY_LIMIT:
            continue
        windows = study_windows_between(busy, start, end, timezone, 1)
        gaps = tuple((_round_up(gap.starts_at.astimezone(UTC)), gap.ends_at.astimezone(UTC)) for gap in windows)
        if gaps:
            days[day] = _Day(gaps, start, booked[day])
    return days


@dataclass(frozen=True, slots=True)
class _Task:
    todo: PersonalTodo | None
    deadline: datetime | None
    reason: str
    minutes_left: int | None


def _ranked_tasks(
    todos: tuple[PersonalTodo, ...], now: datetime, today_ids: tuple[str, ...], week_ids: tuple[str, ...],
    reserved_ids: tuple[str, ...], task_minutes: Mapping[str, int],
) -> list[tuple[int, _Task]]:
    # The caller already deducted booked time from estimates. Other tasks
    # still require at most one placement, including a pre-existing booking.
    seen = set(reserved_ids).difference(task_minutes)
    candidates = []
    clock = now.astimezone(UTC)
    for todo in todos:
        minutes = task_minutes.get(todo.todo_id)
        if todo.completed or todo.todo_id in seen or minutes == 0:
            continue
        seen.add(todo.todo_id)
        due = deadline = None
        label = ""
        if todo.due_at:
            due = datetime.fromisoformat(todo.due_at).replace(tzinfo=now.tzinfo)
            deadline = task_deadline_utc(due, timed=bool(todo.due_time_input))
            label = "today" if due.date() == now.date() else f"{due:%a, %b} {due.day}"
            if todo.due_time_input:
                label += " at " + due.strftime("%I:%M %p").lstrip("0")
        reason = f"Due {label}" if label else ""
        rank = 0
        sort_time = deadline or clock
        if deadline and deadline <= clock:
            group = 0
            reason = f"Overdue · {label}"
            deadline = None
        elif due and due.date() <= now.date() + timedelta(days=1):
            group = 1
        elif todo.todo_id in today_ids:
            group, rank = 2, today_ids.index(todo.todo_id)
            reason = "Today’s Top 3" + (f" · {reason}" if reason else "")
        elif todo.todo_id in week_ids:
            group, rank = 3, week_ids.index(todo.todo_id)
            reason = "Weekly priority" + (f" · {reason}" if reason else "")
        else:
            group = 4 if deadline else 5
        key = (group, rank, sort_time)
        candidates.append((key, _Task(todo, deadline, reason or "Open to-do", minutes)))
    # Give overdue and imminent deadlines one turn each before repeating.
    return [(max(group, 1), task) for (group, _, _), task in sorted(candidates, key=lambda item: item[0])]


def _fit(
    days: dict[date, _Day], task: _Task, minutes: int, now: datetime, today_ids: tuple[str, ...],
) -> PlannedBlock | None:
    todo = task.todo
    prefer_today = todo is not None and (todo.todo_id in today_ids or (bool(todo.due_at) and task.deadline is None))
    can_shorten = todo is not None and task.minutes_left is not None
    best = None
    for day, state in days.items():
        if state.count >= _DAILY_LIMIT:
            continue
        for start, end in state.gaps:
            # Keep one-off tasks and generic goal blocks in their original
            # planning order. Only an estimate can use a skipped shorter gap.
            if not can_shorten and start < state.ready:
                continue
            if task.deadline is not None:
                end = min(end, task.deadline)
            length = min(minutes, (end - start) // _MINUTE)
            if length < minutes and (not can_shorten or length < _MIN_PARTIAL_MINUTES):
                continue
            # Prefer a full session, then the longest usable opening.
            key = (-length, not (prefer_today and day == now.date()), state.count, start)
            if best is None or key < best:
                best = key
            if length == minutes:
                break
    if best is None:
        return None
    negative_minutes, _, _, start = best
    end = start + (-negative_minutes) * _MINUTE
    return PlannedBlock(start.astimezone(now.tzinfo), end.astimezone(now.tzinfo), todo, task.reason)


def _free_days(base: dict[date, _Day], blocks: list[PlannedBlock]) -> dict[date, _Day]:
    days = base.copy()
    for block in blocks:
        # A break crossing midnight clips the adjacent day's gaps too, but
        # only the day the session starts on uses one of its three slots.
        before = block.starts_at.astimezone(UTC) - _BREAK
        after = _round_up(block.ends_at.astimezone(UTC) + _BREAK)
        zone = block.starts_at.tzinfo
        start_day = block.starts_at.date()
        for day in {start_day, before.astimezone(zone).date(), after.astimezone(zone).date()}:
            if day in days:
                days[day] = days[day].reserve(before, after, starts_here=day == start_day)
    return days


def plan_week(
    *, now: datetime, timezone: ZoneInfo, events: tuple[CalendarEvent, ...], todos: tuple[PersonalTodo, ...],
    today_ids: tuple[str, ...], week_ids: tuple[str, ...], reserved_ids: tuple[str, ...],
    remaining_minutes: int | None, block_minutes: int, day_start: time, day_end: time,
    task_minutes: Mapping[str, int] | None = None,
) -> tuple[PlannedBlock, ...]:
    """Plan estimated minutes net of logged and booked work, or one block for an unestimated task."""
    if now.utcoffset() is None or block_minutes <= 0:
        raise ValueError("Choose an aware planning time and a positive block length.")
    task_minutes = task_minutes or {}
    if any(type(value) is not int or value < 0 for value in task_minutes.values()):
        raise ValueError("Use nonnegative whole minutes for estimated work.")
    if remaining_minutes is not None and remaining_minutes <= 0:
        return ()
    now = now.astimezone(timezone)
    base = _available_days(now, timezone, events, day_start, day_end)
    days = base
    capacity = sum(_DAILY_LIMIT - day.count for day in days.values())
    tasks = _ranked_tasks(todos, now, today_ids, week_ids, reserved_ids, task_minutes)
    if remaining_minutes is not None:
        tasks.append((6, _Task(None, None, "Weekly focus goal", remaining_minutes)))
    blocks: list[PlannedBlock] = []
    flexible: list[int] = []
    for _, group in groupby(tasks, key=lambda item: item[0]):
        if remaining_minutes == 0 or len(blocks) >= capacity:
            break
        # Requeue only after a successful placement. Even a huge estimate is
        # bounded by the number of available sessions, never its minute count.
        queue = deque(task for _, task in group)
        while queue and remaining_minutes != 0 and len(blocks) < capacity:
            task = queue.popleft()
            minutes = min(block_minutes, task.minutes_left or block_minutes)
            if remaining_minutes is not None:
                minutes = min(minutes, remaining_minutes)
            block = _fit(days, task, minutes, now, today_ids)
            if task.deadline is not None and (block is None or block.minutes < minutes):
                # Relocate flexible work at its original duration. Swapping
                # only the labels could give the wrong task a short remainder.
                for i in reversed(flexible):
                    prior = blocks[i]
                    if prior.starts_at.astimezone(UTC) >= task.deadline:
                        continue
                    trial = blocks.copy()
                    del trial[i]
                    candidate = _fit(_free_days(base, trial), task, minutes, now, today_ids)
                    if candidate is None or (block and candidate.minutes <= block.minutes):
                        continue
                    trial.append(candidate)
                    displaced = _Task(prior.todo, None, prior.reason, None)
                    moved = _fit(_free_days(base, trial), displaced, prior.minutes, now, today_ids)
                    if moved:
                        blocks[i], block = moved, candidate
                        break
            if block is None:
                continue
            if task.deadline is None:
                flexible.append(len(blocks))
            blocks.append(block)
            days = _free_days(base, blocks)
            if remaining_minutes is not None:
                remaining_minutes -= block.minutes
            if task.minutes_left is not None and task.minutes_left > block.minutes:
                queue.append(replace(task, minutes_left=task.minutes_left - block.minutes))
    return tuple(sorted(blocks, key=lambda block: block.starts_at.astimezone(UTC)))
