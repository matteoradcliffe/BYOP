from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import re
import sqlite3
from uuid import NAMESPACE_URL, uuid5

from app.application.personal_todos import MAX_TODO_TITLE_LENGTH, PersonalTodo, PersonalTodoStore
from app.application.profile import private_profile_path


_BILL_KEY = re.compile(r"([1-9][0-9]{0,18}):([0-9]{4}-(?:0[1-9]|1[0-2]))")
_EVENT_KEY = re.compile(r"[0-9a-f]{32}")


class TodoConnectionStorageError(OSError):
    """The private task-link store could not read or save its data."""


def _link_text(value: str) -> str:
    return " ".join(value.split())[:300] if isinstance(value, str) else ""


def private_connections_path() -> Path:
    return private_profile_path().parent.parent / "connections" / "todo-connections.sqlite3"


def _source_key(kind: str, key: str) -> None:
    if isinstance(key, str):
        if kind == "bill" and (bill := _BILL_KEY.fullmatch(key)) and int(bill[1]) <= 2**63 - 1:
            if not bill[2].startswith("0000-"):
                return
        if kind == "event" and _EVENT_KEY.fullmatch(key):
            return
    raise ValueError("Choose a valid bill or calendar event.")


@dataclass(frozen=True, slots=True)
class TodoConnection:
    kind: str
    key: str
    todo_id: str
    title: str
    source_date: str
    detail: str = ""

    def __post_init__(self) -> None:
        _source_key(self.kind, self.key)
        if not isinstance(self.todo_id, str) or not self.todo_id.strip():
            raise ValueError("Choose a to-do to link.")
        try:
            day = date.fromisoformat(self.source_date).isoformat()
        except (TypeError, ValueError):
            raise ValueError("Choose a valid date for the link.") from None
        if day != self.source_date or (self.kind == "bill" and self.key.split(":")[1] != day[:7]):
            raise ValueError("Choose a valid date for the link.")

        title = _link_text(self.title)
        if not title:
            raise ValueError("Choose a record with a title to link.")
        object.__setattr__(self, "title", title)
        object.__setattr__(self, "detail", _link_text(self.detail))

    @property
    def href(self) -> str:
        if self.kind == "bill":
            bill_id, month = self.key.split(":")
            return f"/budget?month={month}#budget-bill-{bill_id}"
        return f"/calendar?view=day&date={self.source_date}#calendar-event-{self.source_date}-{self.key}"


class TodoConnections:
    """Keep task links in the owner's private data directory."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def _connection(self, *, create: bool = False, write: bool = False):
        try:
            if create:
                self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                database = sqlite3.connect(self.path)
            else:
                if not self.path.is_file():
                    yield None
                    return
                database = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=rw", uri=True)

            with closing(database), database:
                database.execute("PRAGMA secure_delete = ON")
                if write:
                    database.execute("BEGIN IMMEDIATE")
                if create and database.execute("PRAGMA user_version").fetchone()[0] == 0:
                    if not database.in_transaction:
                        database.execute("BEGIN IMMEDIATE")
                    database.execute(
                        """
                        CREATE TABLE IF NOT EXISTS todo_connections (
                            kind TEXT NOT NULL CHECK (kind IN ('bill', 'event')),
                            key TEXT NOT NULL,
                            todo_id TEXT NOT NULL,
                            title TEXT NOT NULL,
                            source_date TEXT NOT NULL,
                            detail TEXT NOT NULL,
                            PRIMARY KEY (kind, key)
                        )
                        """
                    )
                    database.execute("PRAGMA user_version = 1")
                elif not create and not database.execute(
                    "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'todo_connections'"
                ).fetchone():
                    yield None
                    return
                yield database
        except sqlite3.Error as error:
            raise TodoConnectionStorageError("Could not read or save to-do links.") from error

    def list(self) -> tuple[TodoConnection, ...]:
        with self._connection() as database:
            if database is None:
                return ()
            rows = database.execute(
                """
                SELECT kind, key, todo_id, title, source_date, detail
                FROM todo_connections ORDER BY source_date, title COLLATE NOCASE, kind, key
                """
            )
            return tuple(TodoConnection(*row) for row in rows)

    def set(self, connection: TodoConnection) -> None:
        self._save(connection, replace=True)

    def set_if_unlinked(self, connection: TodoConnection) -> None:
        """Attach a new event without overriding a later selection on retry."""
        self._save(connection, replace=False)

    def ensure_linked_todo(
        self, todos: PersonalTodoStore, *, kind: str, key: str, title: str, source_date: str, detail: str = "",
    ) -> PersonalTodo:
        """Create a task once for the source, preserving an existing valid link."""
        generated_id = uuid5(NAMESPACE_URL, f"personal-ops:linked-to-do:{kind}:{key}").hex
        connection = TodoConnection(kind, key, generated_id, title, source_date, detail)
        prefix = "Pay " if kind == "bill" else "Prepare for "
        task_title = (prefix + connection.title)[:MAX_TODO_TITLE_LENGTH].rstrip()
        # Hold the link lock first. If the link write fails, the persisted task ID
        # lets the next attempt recover the same task without changing its fields.
        with self._connection(create=True, write=True) as database:
            row = database.execute(
                "SELECT todo_id FROM todo_connections WHERE kind = ? AND key = ?", (kind, key),
            ).fetchone()
            existing_todo_id = row[0] if row else ""
            todo = todos.get_or_create_linked(
                generated_id, task_title, due_at=source_date, existing_todo_id=existing_todo_id,
            )
            if todo.todo_id != existing_todo_id:
                self._write_link(database, connection, replace=True)
            return todo

    def _save(self, connection: TodoConnection, *, replace: bool) -> None:
        with self._connection(create=True) as database:
            self._write_link(database, connection, replace=replace)

    @staticmethod
    def _write_link(database: sqlite3.Connection, connection: TodoConnection, *, replace: bool) -> None:
        conflict_action = """
            DO UPDATE SET todo_id = excluded.todo_id, title = excluded.title,
                source_date = excluded.source_date, detail = excluded.detail
        """ if replace else "DO NOTHING"
        database.execute(
            f"""
            INSERT INTO todo_connections (kind, key, todo_id, title, source_date, detail)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (kind, key) {conflict_action}
            """,
            (connection.kind, connection.key, connection.todo_id, connection.title, connection.source_date,
             connection.detail),
        )

    def refresh_event(self, key: str, title: str, day: date, detail: str) -> None:
        """Refresh provider details while preserving the latest user's task selection."""
        _source_key("event", key)
        title = _link_text(title)
        if not title:
            raise ValueError("Choose a record with a title to link.")
        with self._connection() as database:
            if database is not None:
                database.execute(
                    "UPDATE todo_connections SET title = ?, source_date = ?, detail = ? WHERE kind = 'event' AND key = ?",
                    (title, day.isoformat(), _link_text(detail), key),
                )

    def remove(self, kind: str, key: str) -> None:
        _source_key(kind, key)
        with self._connection() as database:
            if database is not None:
                database.execute("DELETE FROM todo_connections WHERE kind = ? AND key = ?", (kind, key))

    def remove_for_todo(self, todo_id: str) -> None:
        with self._connection() as database:
            if database is not None:
                database.execute("DELETE FROM todo_connections WHERE todo_id = ?", (todo_id,))

    def remove_for_bill(self, bill_id: int) -> None:
        if type(bill_id) is not int or not 0 < bill_id <= 2**63 - 1:
            raise ValueError("Choose a valid bill.")
        with self._connection() as database:
            if database is not None:
                database.execute("DELETE FROM todo_connections WHERE kind = 'bill' AND key LIKE ?", (f"{bill_id}:%",))
