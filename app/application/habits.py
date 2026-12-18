"""Private habit schedules and check-ins in the owner's profile database."""

from __future__ import annotations

from collections import defaultdict
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
import sqlite3
from uuid import uuid4


MAX_HABIT_TITLE_LENGTH = 80


@dataclass(frozen=True, slots=True)
class Habit:
    id: str
    title: str
    weekdays: tuple[int, ...]
    archived: bool
    created_on: date
    completed: frozenset[date]
    _schedule: tuple[tuple[date, int], ...] = field(repr=False)

    def scheduled(self, day: date) -> bool:
        # A check-in made before a same-day schedule change stays on the calendar.
        if day in self.completed:
            return True
        for effective, mask in reversed(self._schedule):
            if day >= effective:
                return bool(mask & (1 << day.weekday()))
        return False


def _settings(title: str, weekdays: tuple[int, ...]) -> tuple[str, int]:
    title = " ".join(title.split()) if isinstance(title, str) else ""
    if not title or "\x00" in title or len(title) > MAX_HABIT_TITLE_LENGTH:
        raise ValueError("Enter a habit name between 1 and 80 characters.")
    if not isinstance(weekdays, (tuple, list)) or not weekdays or any(
        type(day) is not int or not 0 <= day <= 6 for day in weekdays
    ):
        raise ValueError("Choose at least one weekday for this habit.")
    return title, sum(1 << day for day in set(weekdays))


def _load(connection: sqlite3.Connection, habit_id: str | None = None) -> tuple[Habit, ...]:
    params = (habit_id,) if habit_id is not None else ()
    where = " WHERE habit_id = ?" if params else ""
    schedules = defaultdict(list)
    for key, effective, mask in connection.execute(
        "SELECT habit_id, effective_on, mask FROM habit_schedule" + where + " ORDER BY effective_on", params,
    ):
        schedules[key].append((date.fromisoformat(effective), mask))
    checkins = defaultdict(set)
    for key, day in connection.execute("SELECT habit_id, day FROM habit_checkins" + where, params):
        checkins[key].add(date.fromisoformat(day))
    habits = []
    for key, title, mask, archived in connection.execute(
        "SELECT habit_id, title, weekdays, archived FROM habits" + where + " ORDER BY rowid", params,
    ):
        history = tuple(schedules[key])
        weekdays = tuple(day for day in range(7) if mask & (1 << day))
        habits.append(Habit(key, title, weekdays, bool(archived), history[0][0], frozenset(checkins[key]), history))
    return tuple(habits)


def _existing(connection: sqlite3.Connection, habit_id: str, today: date) -> Habit:
    habits = _load(connection, habit_id) if isinstance(habit_id, str) else ()
    if not habits:
        raise LookupError("Habit not found.")
    habit = habits[0]
    if habit._schedule[-1][0] > today:
        raise ValueError("The habit schedule changed. Refresh and try again.")
    return habit


def _save_schedule(
    connection: sqlite3.Connection, habit_id: str, title: str, mask: int, archived: bool, today: date,
) -> None:
    # Keep the chosen weekdays for restoration. A zero in the history marks a pause.
    try:
        connection.execute(
            """
            INSERT INTO habits (habit_id, title, title_key, weekdays, archived) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(habit_id) DO UPDATE SET
                title = excluded.title, title_key = excluded.title_key,
                weekdays = excluded.weekdays, archived = excluded.archived
            """,
            (habit_id, title, title.casefold(), mask, archived),
        )
    except sqlite3.IntegrityError as exc:
        if exc.sqlite_errorcode != sqlite3.SQLITE_CONSTRAINT_UNIQUE:
            raise
        raise ValueError("An active habit already has this name.") from None
    connection.execute(
        """
        INSERT INTO habit_schedule (habit_id, effective_on, mask) VALUES (?, ?, ?)
        ON CONFLICT(habit_id, effective_on) DO UPDATE SET mask = excluded.mask
        """,
        (habit_id, today.isoformat(), 0 if archived else mask),
    )


class HabitStore:
    def __init__(self, profile_path: Path) -> None:
        self.path = profile_path

    @contextmanager
    def _write(self, today: date):
        if type(today) is not date:
            raise ValueError("Choose a valid date.")
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA secure_delete = ON")
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS habits (
                    habit_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    title_key TEXT NOT NULL,
                    weekdays INTEGER NOT NULL CHECK (weekdays BETWEEN 1 AND 127),
                    archived INTEGER NOT NULL CHECK (archived IN (0, 1))
                )
                """
            )
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS active_habit_title ON habits(title_key) WHERE archived = 0"
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS habit_schedule (
                    habit_id TEXT NOT NULL REFERENCES habits(habit_id),
                    effective_on TEXT NOT NULL,
                    mask INTEGER NOT NULL CHECK (mask BETWEEN 0 AND 127),
                    PRIMARY KEY (habit_id, effective_on)
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS habit_checkins (
                    habit_id TEXT NOT NULL REFERENCES habits(habit_id),
                    day TEXT NOT NULL,
                    PRIMARY KEY (habit_id, day)
                )
                """
            )
            yield connection

    def list(self) -> tuple[Habit, ...]:
        if not self.path.is_file():
            return ()
        with closing(sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True)) as connection, connection:
            connection.execute("BEGIN")
            exists = connection.execute("SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'habits'")
            if not exists.fetchone():
                return ()
            return _load(connection)

    def create(self, title: str, weekdays: tuple[int, ...], today: date) -> Habit:
        name, mask = _settings(title, weekdays)
        key = uuid4().hex
        with self._write(today) as connection:
            _save_schedule(connection, key, name, mask, False, today)
            return _existing(connection, key, today)

    def update(self, habit_id: str, title: str, weekdays: tuple[int, ...], today: date) -> None:
        name, mask = _settings(title, weekdays)
        with self._write(today) as connection:
            habit = _existing(connection, habit_id, today)
            _save_schedule(connection, habit.id, name, mask, habit.archived, today)

    def set_archived(self, habit_id: str, archived: bool, today: date) -> None:
        if type(archived) is not bool:
            raise ValueError("Choose whether to archive this habit.")
        with self._write(today) as connection:
            habit = _existing(connection, habit_id, today)
            if habit.archived != archived:
                mask = sum(1 << day for day in habit.weekdays)
                _save_schedule(connection, habit.id, habit.title, mask, archived, today)

    def set_completion(self, habit_id: str, day: date, done: bool, today: date) -> None:
        if type(done) is not bool or type(day) is not date:
            raise ValueError("Choose a valid check-in and date.")
        with self._write(today) as connection:
            habit = _existing(connection, habit_id, today)
            if habit.archived:
                raise ValueError("Restore the habit before changing a check-in.")
            if day > today or not habit.scheduled(day):
                raise ValueError("Choose a scheduled day up to and including today.")
            if done:
                connection.execute(
                    "INSERT INTO habit_checkins (habit_id, day) VALUES (?, ?) ON CONFLICT DO NOTHING",
                    (habit.id, day.isoformat()),
                )
            else:
                connection.execute(
                    "DELETE FROM habit_checkins WHERE habit_id = ? AND day = ?", (habit.id, day.isoformat()),
                )
