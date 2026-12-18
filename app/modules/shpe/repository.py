from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime

from app.core.database import SQLiteDatabase

from .models import ShpeContact, ShpeEvent, ShpeTask


_OUTSTANDING_STATUSES = ("todo", "in_progress", "blocked")
_TASK_ORDER = """
    CASE priority
        WHEN 'urgent' THEN 0
        WHEN 'high' THEN 1
        WHEN 'normal' THEN 2
        WHEN 'low' THEN 3
        ELSE 4
    END,
    due_at IS NULL,
    due_at ASC,
    id ASC
"""


class ShpeRepository(SQLiteDatabase):
    """SQLite persistence owned by the SHPE module."""

    def create_event(self, event: ShpeEvent) -> ShpeEvent:
        if event.id is not None:
            raise ValueError("A new SHPE event cannot already have an ID")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO shpe_events (
                    name, event_type, starts_at, ends_at, location, description,
                    notes, expected_attendance, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.name,
                    event.event_type.value,
                    event.starts_at.isoformat(),
                    event.ends_at.isoformat(),
                    event.location,
                    event.description,
                    event.notes,
                    event.expected_attendance,
                    event.status.value,
                    event.created_at.isoformat(),
                    event.updated_at.isoformat(),
                ),
            )
            return replace(event, id=int(cursor.lastrowid))

    def get_event(self, event_id: int) -> ShpeEvent | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM shpe_events WHERE id = ?", (event_id,)
            ).fetchone()
        return None if row is None else self._row_to_event(row)

    def update_event(self, event: ShpeEvent) -> ShpeEvent | None:
        if event.id is None:
            raise ValueError("Cannot update an SHPE event without an ID")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE shpe_events SET
                    name = ?, event_type = ?, starts_at = ?, ends_at = ?,
                    location = ?, description = ?, notes = ?,
                    expected_attendance = ?, status = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    event.name,
                    event.event_type.value,
                    event.starts_at.isoformat(),
                    event.ends_at.isoformat(),
                    event.location,
                    event.description,
                    event.notes,
                    event.expected_attendance,
                    event.status.value,
                    event.updated_at.isoformat(),
                    event.id,
                ),
            )
        return event if cursor.rowcount == 1 else None

    def list_upcoming_events(
        self,
        now: datetime,
        *,
        until: datetime | None = None,
        limit: int = 20,
    ) -> list[ShpeEvent]:
        clauses = ["starts_at >= ?", "status NOT IN ('completed', 'cancelled')"]
        parameters: list[object] = [_iso(now)]
        if until is not None:
            clauses.append("starts_at < ?")
            parameters.append(_iso(until))
        parameters.append(_limit(limit))
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM shpe_events
                WHERE {' AND '.join(clauses)}
                ORDER BY starts_at ASC, id ASC
                LIMIT ?
                """,
                parameters,
            ).fetchall()
        return [self._row_to_event(row) for row in rows]

    def list_events(self, *, limit: int = 200) -> list[ShpeEvent]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM shpe_events
                ORDER BY starts_at ASC, id ASC
                LIMIT ?
                """,
                (_limit(limit),),
            ).fetchall()
        return [self._row_to_event(row) for row in rows]

    def create_task(self, task: ShpeTask) -> ShpeTask:
        if task.id is not None:
            raise ValueError("A new SHPE task cannot already have an ID")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO shpe_tasks (
                    event_id, owner_contact_id, title, description, owner, due_at,
                    status, priority, template_key, completed_at, notes,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._task_values(task),
            )
            return replace(task, id=int(cursor.lastrowid))

    def create_template_tasks(
        self, tasks: list[ShpeTask] | tuple[ShpeTask, ...]
    ) -> tuple[ShpeTask, ...]:
        created: list[ShpeTask] = []
        with self.connect() as connection:
            for task in tasks:
                if task.id is not None:
                    raise ValueError("A template task cannot already have an ID")
                if task.event_id is None or task.template_key is None:
                    raise ValueError(
                        "Template tasks require both event_id and template_key"
                    )
                cursor = connection.execute(
                    """
                    INSERT OR IGNORE INTO shpe_tasks (
                        event_id, owner_contact_id, title, description, owner,
                        due_at, status, priority, template_key, completed_at,
                        notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    self._task_values(task),
                )
                if cursor.rowcount == 1:
                    created.append(replace(task, id=int(cursor.lastrowid)))
        return tuple(created)

    def get_task(self, task_id: int) -> ShpeTask | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM shpe_tasks WHERE id = ?", (task_id,)
            ).fetchone()
        return None if row is None else self._row_to_task(row)

    def update_task(self, task: ShpeTask) -> ShpeTask | None:
        if task.id is None:
            raise ValueError("Cannot update an SHPE task without an ID")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE shpe_tasks SET
                    event_id = ?, owner_contact_id = ?, title = ?,
                    description = ?, owner = ?, due_at = ?, status = ?,
                    priority = ?, template_key = ?, completed_at = ?, notes = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (*self._task_values(task)[:11], task.updated_at.isoformat(), task.id),
            )
        return task if cursor.rowcount == 1 else None

    def list_outstanding_tasks(
        self,
        *,
        until: datetime | None = None,
        event_id: int | None = None,
        limit: int = 50,
    ) -> list[ShpeTask]:
        placeholders = ", ".join("?" for _ in _OUTSTANDING_STATUSES)
        clauses = [f"status IN ({placeholders})"]
        parameters: list[object] = list(_OUTSTANDING_STATUSES)
        if until is not None:
            clauses.append("(due_at IS NULL OR due_at < ?)")
            parameters.append(_iso(until))
        if event_id is not None:
            clauses.append("event_id = ?")
            parameters.append(event_id)
        parameters.append(_limit(limit))
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM shpe_tasks
                WHERE {' AND '.join(clauses)}
                ORDER BY {_TASK_ORDER}
                LIMIT ?
                """,
                parameters,
            ).fetchall()
        return [self._row_to_task(row) for row in rows]

    def list_tasks(self, *, limit: int = 500) -> list[ShpeTask]:
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM shpe_tasks
                ORDER BY {_TASK_ORDER}
                LIMIT ?
                """,
                (_limit(limit),),
            ).fetchall()
        return [self._row_to_task(row) for row in rows]

    def list_overdue_tasks(
        self, now: datetime, *, limit: int = 50
    ) -> list[ShpeTask]:
        placeholders = ", ".join("?" for _ in _OUTSTANDING_STATUSES)
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM shpe_tasks
                WHERE status IN ({placeholders})
                  AND due_at IS NOT NULL
                  AND due_at < ?
                ORDER BY {_TASK_ORDER}
                LIMIT ?
                """,
                (*_OUTSTANDING_STATUSES, _iso(now), _limit(limit)),
            ).fetchall()
        return [self._row_to_task(row) for row in rows]

    def list_tasks_for_event(
        self, event_id: int, *, include_done: bool = False, limit: int = 100
    ) -> list[ShpeTask]:
        clauses = ["event_id = ?"]
        parameters: list[object] = [event_id]
        if not include_done:
            clauses.append("status NOT IN ('done', 'cancelled')")
        parameters.append(_limit(limit))
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM shpe_tasks
                WHERE {' AND '.join(clauses)}
                ORDER BY {_TASK_ORDER}
                LIMIT ?
                """,
                parameters,
            ).fetchall()
        return [self._row_to_task(row) for row in rows]

    def list_standalone_tasks(
        self, *, include_done: bool = False, limit: int = 100
    ) -> list[ShpeTask]:
        clauses = ["event_id IS NULL"]
        if not include_done:
            clauses.append("status NOT IN ('done', 'cancelled')")
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM shpe_tasks
                WHERE {' AND '.join(clauses)}
                ORDER BY {_TASK_ORDER}
                LIMIT ?
                """,
                (_limit(limit),),
            ).fetchall()
        return [self._row_to_task(row) for row in rows]

    def list_attached_tasks(
        self, *, include_done: bool = False, limit: int = 100
    ) -> list[ShpeTask]:
        clauses = ["event_id IS NOT NULL"]
        if not include_done:
            clauses.append("status NOT IN ('done', 'cancelled')")
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM shpe_tasks
                WHERE {' AND '.join(clauses)}
                ORDER BY {_TASK_ORDER}
                LIMIT ?
                """,
                (_limit(limit),),
            ).fetchall()
        return [self._row_to_task(row) for row in rows]

    def create_contact(self, contact: ShpeContact) -> ShpeContact:
        if contact.id is not None:
            raise ValueError("A new SHPE contact cannot already have an ID")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO shpe_contacts (
                    name, organization, category, role, email, phone, notes,
                    active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    contact.name,
                    contact.organization,
                    contact.category.value,
                    contact.role,
                    contact.email,
                    contact.phone,
                    contact.notes,
                    int(contact.active),
                    contact.created_at.isoformat(),
                    contact.updated_at.isoformat(),
                ),
            )
            return replace(contact, id=int(cursor.lastrowid))

    def get_contact(self, contact_id: int) -> ShpeContact | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM shpe_contacts WHERE id = ?", (contact_id,)
            ).fetchone()
        return None if row is None else self._row_to_contact(row)

    def list_contacts(
        self, *, active_only: bool = True, limit: int = 100
    ) -> list[ShpeContact]:
        where = "WHERE active = 1" if active_only else ""
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM shpe_contacts
                {where}
                ORDER BY name COLLATE NOCASE ASC, id ASC
                LIMIT ?
                """,
                (_limit(limit),),
            ).fetchall()
        return [self._row_to_contact(row) for row in rows]

    @staticmethod
    def _task_values(task: ShpeTask) -> tuple[object, ...]:
        return (
            task.event_id,
            task.owner_contact_id,
            task.title,
            task.description,
            task.owner,
            task.due_at.isoformat() if task.due_at is not None else None,
            task.status.value,
            task.priority.value,
            task.template_key,
            task.completed_at.isoformat() if task.completed_at is not None else None,
            task.notes,
            task.created_at.isoformat(),
            task.updated_at.isoformat(),
        )

    @staticmethod
    def _row_to_event(row: sqlite3.Row) -> ShpeEvent:
        return ShpeEvent(
            id=row["id"],
            name=row["name"],
            event_type=row["event_type"],
            starts_at=datetime.fromisoformat(row["starts_at"]),
            ends_at=datetime.fromisoformat(row["ends_at"]),
            location=row["location"],
            description=row["description"],
            notes=row["notes"],
            expected_attendance=row["expected_attendance"],
            status=row["status"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> ShpeTask:
        return ShpeTask(
            id=row["id"],
            event_id=row["event_id"],
            owner_contact_id=row["owner_contact_id"],
            title=row["title"],
            description=row["description"],
            owner=row["owner"],
            due_at=_datetime_or_none(row["due_at"]),
            status=row["status"],
            priority=row["priority"],
            template_key=row["template_key"],
            completed_at=_datetime_or_none(row["completed_at"]),
            notes=row["notes"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    @staticmethod
    def _row_to_contact(row: sqlite3.Row) -> ShpeContact:
        return ShpeContact(
            id=row["id"],
            name=row["name"],
            organization=row["organization"],
            category=row["category"],
            role=row["role"],
            email=row["email"],
            phone=row["phone"],
            notes=row["notes"],
            active=bool(row["active"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )


def _iso(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Repository datetimes must be timezone-aware")
    return value.astimezone(UTC).isoformat()


def _datetime_or_none(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def _limit(value: int) -> int:
    if isinstance(value, bool) or value < 1:
        raise ValueError("limit must be a positive integer")
    return min(value, 500)


__all__ = ["ShpeRepository"]
