from __future__ import annotations

from calendar import monthrange
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from threading import RLock
from uuid import uuid4
from zoneinfo import ZoneInfo


MAX_TODO_TITLE_LENGTH = 180
MAX_TODO_STEPS = 30
MAX_TODO_ESTIMATE_MINUTES = 10_080
_KEEP_ESTIMATE = object()
_REPEAT_RULES = frozenset({"none", "daily", "weekly", "monthly"})


def typed_date(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    for pattern in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(value, pattern).date().isoformat()
        except ValueError:
            pass
    raise ValueError("Enter a valid date as MM/DD/YYYY or YYYY-MM-DD")


def typed_time(value: str) -> str:
    value = " ".join(value.strip().upper().split())
    if not value:
        return ""
    for pattern in ("%H:%M", "%I:%M %p", "%I:%M%p", "%I %p", "%I%p"):
        try:
            return datetime.strptime(value, pattern).strftime("%H:%M")
        except ValueError:
            pass
    raise ValueError("Enter a valid time such as 2:30 PM or 14:30")


def typed_deadline(raw_date: str, raw_time: str = "") -> str:
    day, clock = typed_date(raw_date), typed_time(raw_time)
    if clock and not day:
        raise ValueError("Add a date before entering a time")
    return f"{day}T{clock}" if clock else day


class StepsConflict(Exception):
    """The checklist changed after the submitted form was displayed."""


@dataclass(frozen=True, slots=True)
class TodoStep:
    step_id: str
    title: str
    completed: bool = False


def _new_steps(text: str) -> tuple[TodoStep, ...]:
    if not isinstance(text, str):
        raise ValueError("Enter one step per line.")
    steps = []
    for line in text.splitlines():
        if line.strip():
            if len(steps) == MAX_TODO_STEPS:
                raise ValueError(f"A task can have up to {MAX_TODO_STEPS} steps.")
            steps.append(TodoStep(uuid4().hex, " ".join(line.split())))
    return tuple(steps)


def _validate_steps(steps: tuple[TodoStep, ...]) -> None:
    if len(steps) > MAX_TODO_STEPS:
        raise ValueError(f"A task can have up to {MAX_TODO_STEPS} steps.")
    ids = set()
    for step in steps:
        if (not isinstance(step.step_id, str) or not re.fullmatch(r"[0-9a-f]{32}", step.step_id)
                or step.step_id in ids or type(step.completed) is not bool):
            raise ValueError("Invalid checklist data.")
        if (not isinstance(step.title, str) or not step.title or step.title != " ".join(step.title.split())
                or "\x00" in step.title or len(step.title) > MAX_TODO_TITLE_LENGTH):
            raise ValueError(f"Enter a step with 1 to {MAX_TODO_TITLE_LENGTH} characters.")
        ids.add(step.step_id)


@dataclass(frozen=True, slots=True)
class PersonalTodo:
    todo_id: str
    title: str
    due_at: str = ""
    notes: str = ""
    completed: bool = False
    reminder_choice: str = "none"
    reminder_at: str = ""
    reminder_revision: str = ""
    reminder_sent_at: str = ""
    reminder_claim: str = ""
    reminder_claim_until: str = ""
    completed_at: str = ""
    repeat: str = "none"
    repeat_month_day: int = 0
    repeat_time: str = ""
    repeat_reminder_choice: str = "none"
    repeat_next_id: str = ""
    steps: tuple[TodoStep, ...] = ()
    estimate_minutes: int | None = None

    def __post_init__(self) -> None:
        minutes = self.estimate_minutes
        if minutes is not None and (type(minutes) is not int or not 1 <= minutes <= MAX_TODO_ESTIMATE_MINUTES):
            raise ValueError(f"Enter an estimate of 1 to {MAX_TODO_ESTIMATE_MINUTES:,} whole minutes.")

    @property
    def steps_done(self) -> int:
        return sum(step.completed for step in self.steps)

    @property
    def next_step(self) -> TodoStep | None:
        return next((step for step in self.steps if not step.completed), None)

    @property
    def steps_revision(self) -> str:
        rows = [(step.step_id, step.title, step.completed) for step in self.steps]
        return sha256(json.dumps([self.todo_id, rows]).encode("utf-8")).hexdigest()

    @property
    def due_date_input(self) -> str:
        return self.due_at[:10]

    @property
    def due_time_input(self) -> str:
        return self.due_at[11:16]


class PersonalTodoStore:
    """Small atomic JSON store for user-managed dashboard priorities."""

    def __init__(self, path: Path, timezone_name: str = "America/New_York") -> None:
        self.path = path
        self.timezone = ZoneInfo(timezone_name)
        self._lock = RLock()

    @contextmanager
    def _transaction(self):
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # Portable cross-process lock shared by the dashboard and Discord bot.
            with closing(sqlite3.connect(str(self.path) + ".lock.sqlite", timeout=15)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    yield

    def list(self) -> tuple[PersonalTodo, ...]:
        with self._transaction():
            items = self._read()
        return tuple(sorted(items, key=self._sort_key))

    def create(self, title: str, *, due_at: str = "", notes: str = "",
               reminder_choice: str = "none", reminder_at: str = "", repeat: str = "none",
               steps: str = "", estimate_minutes: int | None = None) -> PersonalTodo:
        due = self._due(due_at)
        reminder = self._reminder(due, reminder_choice, reminder_at)
        repeat_month_day, repeat_time = self._repeat_anchor(due, repeat)
        checklist = _new_steps(steps)
        _validate_steps(checklist)
        item = PersonalTodo(uuid4().hex, self._title(title), due, notes.strip(),
                            reminder_choice=reminder_choice, reminder_at=reminder,
                            reminder_revision=uuid4().hex if reminder else "", repeat=repeat,
                            repeat_month_day=repeat_month_day, repeat_time=repeat_time,
                            repeat_reminder_choice=self._repeat_reminder(repeat, reminder_choice), steps=checklist,
                            estimate_minutes=estimate_minutes)
        with self._transaction():
            items = self._read()
            items.append(item)
            self._write(items)
        return item

    def get_or_create_linked(
        self, todo_id: str, title: str, *, due_at: str, existing_todo_id: str = "",
        estimate_minutes: int | None = None, steps: str = "",
    ) -> PersonalTodo:
        """Reuse the linked task or recover a task created by an interrupted link write."""
        with self._transaction():
            items = self._read()
            by_id = {item.todo_id: item for item in items}
            existing = by_id.get(existing_todo_id) or by_id.get(todo_id)
            if existing is not None:
                return existing
            checklist = _new_steps(steps)
            _validate_steps(checklist)
            item = PersonalTodo(
                todo_id, self._title(title), self._due(due_at), steps=checklist, estimate_minutes=estimate_minutes,
            )
            items.append(item)
            self._write(items)
            return item

    def update(self, todo_id: str, *, title: str, due_at: str = "", notes: str = "",
               reminder_choice: str = "none", reminder_at: str = "", repeat: str | None = None,
               estimate_minutes: int | None | object = _KEEP_ESTIMATE) -> None:
        due = self._due(due_at)
        reminder = self._reminder(due, reminder_choice, reminder_at)
        with self._transaction():
            items = self._read()
            index = self._find(items, todo_id)
            current = items[index]
            same_custom = reminder_choice == current.reminder_choice == "custom" and reminder == current.reminder_at[:16]
            if same_custom:
                # The local-time form omits the offset and seconds of a snoozed reminder.
                reminder = current.reminder_at
            repeat = current.repeat if repeat is None else repeat
            repeat_month_day, repeat_time = self._repeat_anchor(due, repeat)
            if repeat == current.repeat and due == current.due_at:
                repeat_month_day, repeat_time = current.repeat_month_day, current.repeat_time
            repeat_reminder = self._repeat_reminder(repeat, reminder_choice)
            if repeat != "none" and current.repeat != "none" and reminder_choice == "custom":
                repeat_reminder = current.repeat_reminder_choice
            changed = (due, reminder) != (current.due_at, current.reminder_at)
            items[index] = replace(
                current, title=self._title(title), due_at=due, notes=notes.strip(),
                estimate_minutes=current.estimate_minutes if estimate_minutes is _KEEP_ESTIMATE else estimate_minutes,
                reminder_choice=reminder_choice, reminder_at=reminder,
                repeat=repeat, repeat_month_day=repeat_month_day, repeat_time=repeat_time,
                repeat_reminder_choice=repeat_reminder,
                reminder_revision=uuid4().hex if changed else current.reminder_revision,
                reminder_sent_at="" if changed else current.reminder_sent_at,
                reminder_claim="" if changed else current.reminder_claim,
                reminder_claim_until="" if changed else current.reminder_claim_until,
            )
            self._write(items)

    def change_steps(
        self, todo_id: str, *, action: str, revision: str, step_id: str = "", text: str = "",
    ) -> PersonalTodo:
        """Apply one checklist edit without changing the task or its reminder state."""
        if action not in ("add", "done", "undo", "rename", "remove", "up", "down"):
            raise ValueError("Choose a checklist action.")
        if not isinstance(step_id, str) or (action == "add" and step_id) or (action != "add" and not step_id):
            raise ValueError("Check the selected step.")
        if action not in ("add", "rename") and text:
            raise ValueError("Only add and rename accept step text.")
        with self._transaction():
            items = self._read()
            index = self._find(items, todo_id)
            current = items[index]
            if current.completed:
                raise ValueError("Reopen the task before changing its steps.")
            if revision != current.steps_revision:
                raise StepsConflict("This checklist changed. Review the latest steps and try again.")

            steps = list(current.steps)
            if action == "add":
                additions = _new_steps(text)
                if not additions:
                    raise ValueError("Enter at least one step.")
                steps.extend(additions)
            else:
                pos = next((i for i, step in enumerate(steps) if step.step_id == step_id), None)
                if pos is None:
                    raise LookupError("Step not found.")
                if action == "rename":
                    if not isinstance(text, str) or len(text.splitlines()) != 1:
                        raise ValueError("Enter a single step name.")
                    steps[pos] = replace(steps[pos], title=" ".join(text.split()))
                elif action == "remove":
                    del steps[pos]
                elif action in ("up", "down"):
                    target = pos + (-1 if action == "up" else 1)
                    if not 0 <= target < len(steps):
                        raise ValueError("This step cannot move farther in that direction.")
                    steps[pos], steps[target] = steps[target], steps[pos]
                else:
                    steps[pos] = replace(steps[pos], completed=action == "done")
            updated = replace(current, steps=tuple(steps))
            _validate_steps(updated.steps)
            items[index] = updated
            self._write(items)
            return updated

    def toggle(self, todo_id: str, *, completed: bool | None = None) -> None:
        if completed is not None and type(completed) is not bool:
            raise ValueError("Choose a valid completion status")
        with self._transaction():
            items = self._read()
            index = self._find(items, todo_id)
            current = items[index]
            target = not current.completed if completed is None else completed
            if target == current.completed:
                return
            if target:
                items[index] = self._complete(current, items, datetime.now(UTC))
            else:
                items[index] = replace(
                    current, completed=False, completed_at="",
                    reminder_revision=uuid4().hex if current.reminder_at else current.reminder_revision,
                )
            self._write(items)

    def delete(self, todo_id: str) -> None:
        with self._transaction():
            items = self._read()
            del items[self._find(items, todo_id)]
            self._write(items)

    def claim_due_reminders(self, now: datetime) -> tuple[PersonalTodo, ...]:
        """Claim pending reminders; catch up after an offline period."""
        claimed = []
        with self._transaction():
            items = self._read()
            for index, item in enumerate(items):
                if item.completed or not item.reminder_at or item.reminder_sent_at:
                    continue
                if self._local(item.reminder_at).astimezone(UTC) > now.astimezone(UTC):
                    continue
                if item.reminder_claim_until and datetime.fromisoformat(item.reminder_claim_until) > now:
                    continue
                item = replace(item, reminder_claim=uuid4().hex,
                               reminder_claim_until=(now.astimezone(UTC) + timedelta(minutes=5)).isoformat())
                items[index] = item
                claimed.append(item)
            if claimed:
                self._write(items)
        return tuple(claimed)

    def reminder_is_current(self, claimed: PersonalTodo) -> bool:
        with self._transaction():
            return any(item.todo_id == claimed.todo_id and not item.completed
                       and item.reminder_revision == claimed.reminder_revision
                       and item.reminder_claim == claimed.reminder_claim
                       for item in self._read())

    def finish_reminder(self, claimed: PersonalTodo, sent_at: datetime | None) -> None:
        if not claimed.reminder_claim:
            return
        with self._transaction():
            items = self._read()
            for index, item in enumerate(items):
                # Reopening a task invalidates the buttons but keeps the in-flight receipt.
                if (item.todo_id, item.reminder_claim) == (claimed.todo_id, claimed.reminder_claim):
                    items[index] = replace(item, reminder_claim="", reminder_claim_until="",
                                           reminder_sent_at=sent_at.isoformat() if sent_at else "")
                    self._write(items)
                    break

    def apply_reminder_action(
        self, todo_id: str, reminder_revision: str, action: str, now: datetime,
    ) -> PersonalTodo | None:
        """Apply an action once to the current Discord reminder."""
        if action not in {"done", "snooze"}:
            raise ValueError("Choose Done or Snooze for a task reminder")
        if now.utcoffset() is None:
            raise ValueError("The task reminder action time needs a timezone")
        if not reminder_revision:
            return None
        now_utc = now.astimezone(UTC)
        with self._transaction():
            items = self._read()
            try:
                index = self._find(items, todo_id)
            except LookupError:
                return None
            current = items[index]
            if (current.completed or not current.reminder_at or current.reminder_revision != reminder_revision
                    or not (current.reminder_sent_at or current.reminder_claim)):
                return None

            updated = replace(current, reminder_revision=uuid4().hex, reminder_claim="", reminder_claim_until="")
            if action == "done":
                updated = replace(updated, reminder_sent_at=current.reminder_sent_at or now_utc.isoformat())
                updated = self._complete(updated, items, now_utc)
            else:
                reminder = (now_utc + timedelta(hours=1)).astimezone(self.timezone).isoformat()
                updated = replace(updated, reminder_choice="custom", reminder_at=reminder, reminder_sent_at="")
            items[index] = updated
            self._write(items)
            return updated

    def _complete(self, item: PersonalTodo, items: list[PersonalTodo], now: datetime) -> PersonalTodo:
        completed = replace(item, completed=True, completed_at=now.isoformat())
        if item.repeat == "none" or item.repeat_next_id:
            return completed
        due = self._next_repeat_due(item, now)
        if not due:
            return completed
        choice = item.repeat_reminder_choice
        try:
            reminder = self._reminder(due, choice, "")
        except OverflowError:
            reminder = ""
        next_item = PersonalTodo(
            uuid4().hex, item.title, due, item.notes,
            reminder_choice=choice, reminder_at=reminder, reminder_revision=uuid4().hex if reminder else "",
            repeat=item.repeat, repeat_month_day=item.repeat_month_day, repeat_time=item.repeat_time,
            repeat_reminder_choice=choice,
            steps=tuple(TodoStep(uuid4().hex, step.title) for step in item.steps),
            estimate_minutes=item.estimate_minutes,
        )
        items.append(next_item)
        return replace(completed, repeat_next_id=next_item.todo_id)

    @staticmethod
    def _repeat_anchor(due: str, repeat: str) -> tuple[int, str]:
        if repeat not in _REPEAT_RULES:
            raise ValueError("Choose a valid repeat schedule")
        if repeat == "none":
            return 0, ""
        if not due:
            raise ValueError("Repeating to-dos need a due date")
        return int(due[8:10]) if repeat == "monthly" else 0, due[11:16]

    @staticmethod
    def _repeat_reminder(repeat: str, choice: str) -> str:
        return choice if repeat != "none" and choice != "custom" else "none"

    @staticmethod
    def _repeat_candidate_days(item: PersonalTodo, today: date) -> Iterator[date]:
        due_day = date.fromisoformat(item.due_date_input)
        if item.repeat == "monthly":
            due_month = (due_day.year - 1) * 12 + due_day.month - 1
            current_month = (today.year - 1) * 12 + today.month - 1
            first_month = max(due_month + 1, current_month)
            anchor = item.repeat_month_day or due_day.day
            for month_index in (first_month, first_month + 1):
                year, month = divmod(month_index, 12)
                if year >= date.max.year:
                    return
                year, month = year + 1, month + 1
                yield date(year, month, min(anchor, monthrange(year, month)[1]))
            return
        step = 7 if item.repeat == "weekly" else 1
        elapsed = (today - due_day).days
        first_occurrence = max(1, (elapsed + step - 1) // step)
        for occurrence in (first_occurrence, first_occurrence + 1):
            ordinal = due_day.toordinal() + occurrence * step
            if ordinal > date.max.toordinal():
                return
            yield date.fromordinal(ordinal)

    def _next_repeat_due(self, item: PersonalTodo, now: datetime) -> str:
        today = now.astimezone(self.timezone).date()
        nominal_time = item.repeat_time or item.due_time_input
        for day in self._repeat_candidate_days(item, today):
            if day < today:
                continue
            if not nominal_time:
                return day.isoformat()
            wall_time = datetime.combine(day, time.fromisoformat(nominal_time), tzinfo=self.timezone)
            try:
                instant = wall_time.astimezone(UTC)
            except OverflowError:
                return ""
            if instant > now:
                # Round-trip through UTC to move spring-forward gaps to their valid local time.
                local_due = instant.astimezone(self.timezone).replace(tzinfo=None)
                return local_due.isoformat(timespec="minutes")
        return ""

    def _local(self, value: str) -> datetime:
        naive = datetime.fromisoformat(value)
        if naive.tzinfo is not None:
            return naive.astimezone(self.timezone)
        local = naive.replace(tzinfo=self.timezone)
        if local.astimezone(UTC).astimezone(self.timezone).replace(tzinfo=None) != naive:
            raise ValueError("That time does not exist because of daylight saving time; choose another time")
        return local

    def _reminder(self, due: str, choice: str, custom: str) -> str:
        if choice not in {"none", "default", "1", "2", "8", "24", "48", "custom"}:
            raise ValueError("Choose a valid Discord reminder")
        if choice == "none":
            return ""
        if not due:
            if choice == "default":
                return ""
            raise ValueError("A Discord reminder needs a due date")
        if choice == "custom":
            reminder = self._due(custom)
            if "T" not in reminder:
                raise ValueError("Choose both a date and time for the Discord reminder")
            return reminder
        # A date-only deadline has no invented due time. Its reminder uses 9 AM.
        try:
            if "T" not in due:
                morning = datetime.combine(date.fromisoformat(due), time(9))
                if choice != "default":
                    morning -= timedelta(hours=int(choice))
                return morning.isoformat(timespec="minutes")
            hours = 8 if choice == "default" else int(choice)
            reminder = (self._local(due).astimezone(UTC) - timedelta(hours=hours)).astimezone(self.timezone)
        except OverflowError:
            raise ValueError("Choose a reminder within the supported date range.") from None
        # Keep the offset so the repeated hour when clocks fall back stays exact.
        return reminder.isoformat(timespec="minutes")

    def _read(self) -> list[PersonalTodo]:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError("Saved priorities could not be read") from exc
        if not isinstance(payload, list):
            raise ValueError("Saved priorities have an invalid format")
        items = []
        for item in payload:
            if not isinstance(item, dict):
                raise ValueError("Saved priorities have an invalid format")
            # Older tasks have no steps field. Reject malformed rows before any write.
            rows = item.pop("steps", [])
            if not isinstance(rows, list) or len(rows) > MAX_TODO_STEPS:
                raise ValueError("Saved checklist has an invalid format")
            try:
                steps = tuple(TodoStep(**row) for row in rows)
                _validate_steps(steps)
                items.append(PersonalTodo(**item, steps=steps))
            except (TypeError, ValueError) as exc:
                raise ValueError("Saved priorities have an invalid format") from exc
        return items

    def _write(self, items: list[PersonalTodo]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f".{self.path.name}.{uuid4().hex}.tmp")
        try:
            temporary.write_text(
                json.dumps([asdict(item) for item in items], indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _find(items: list[PersonalTodo], todo_id: str) -> int:
        for index, item in enumerate(items):
            if item.todo_id == todo_id:
                return index
        raise LookupError("Priority not found")

    @staticmethod
    def _title(value: str) -> str:
        title = " ".join(value.split()).strip()
        if not title:
            raise ValueError("Task is required")
        if len(title) > MAX_TODO_TITLE_LENGTH:
            raise ValueError(f"Task must be {MAX_TODO_TITLE_LENGTH} characters or fewer")
        return title

    def _due(self, value: str) -> str:
        due_at = value.strip()
        if due_at:
            if "T" not in due_at:
                return typed_date(due_at)
            try:
                parsed = datetime.fromisoformat(due_at)
                if parsed.tzinfo is not None:
                    raise ValueError
                due_at = parsed.isoformat(timespec="minutes")
                self._local(due_at)
            except (ValueError, OverflowError) as exc:
                raise ValueError("Due date and time must be valid in your local timezone") from exc
        return due_at

    @staticmethod
    def _sort_key(item: PersonalTodo) -> tuple[bool, str, str]:
        return item.completed, item.due_at or "9999-12-31T23:59", item.title.casefold()


__all__ = [
    "MAX_TODO_ESTIMATE_MINUTES", "MAX_TODO_STEPS", "MAX_TODO_TITLE_LENGTH", "PersonalTodo",
    "PersonalTodoStore", "StepsConflict", "TodoStep", "typed_deadline",
]
