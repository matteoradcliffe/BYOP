from __future__ import annotations

import sqlite3

from app.core.migrations import Migration


def _create_shpe_core_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS shpe_contacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            organization TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT 'other'
                CHECK (category IN (
                    'speaker', 'alumni', 'faculty', 'sponsor', 'campus_partner',
                    'volunteer_partner', 'shpe_officer', 'other'
                )),
            role TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS shpe_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            event_type TEXT NOT NULL DEFAULT 'other'
                CHECK (event_type IN (
                    'gbm', 'social', 'workshop', 'volunteer', 'fundraiser',
                    'alumni_panel', 'faculty_panel', 'career_event', 'convention',
                    'other'
                )),
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            location TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            expected_attendance INTEGER
                CHECK (expected_attendance IS NULL OR expected_attendance >= 0),
            status TEXT NOT NULL DEFAULT 'planning'
                CHECK (status IN (
                    'idea', 'planning', 'confirmed', 'completed', 'cancelled'
                )),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS shpe_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id INTEGER,
            owner_contact_id INTEGER,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            owner TEXT NOT NULL DEFAULT '',
            due_at TEXT,
            status TEXT NOT NULL DEFAULT 'todo'
                CHECK (status IN (
                    'todo', 'in_progress', 'blocked', 'done', 'cancelled'
                )),
            priority TEXT NOT NULL DEFAULT 'normal'
                CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
            template_key TEXT,
            completed_at TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (event_id) REFERENCES shpe_events(id) ON DELETE SET NULL,
            FOREIGN KEY (owner_contact_id) REFERENCES shpe_contacts(id) ON DELETE SET NULL
        )
        """
    )

    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_shpe_events_status_starts_at
        ON shpe_events(status, starts_at)
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_shpe_events_starts_at
        ON shpe_events(starts_at)
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_shpe_tasks_event_due_at
        ON shpe_tasks(event_id, due_at)
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_shpe_tasks_status_due_at
        ON shpe_tasks(status, due_at)
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_shpe_tasks_owner_contact
        ON shpe_tasks(owner_contact_id)
        """
    )
    connection.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_shpe_tasks_event_template_key
        ON shpe_tasks(event_id, template_key)
        WHERE event_id IS NOT NULL AND template_key IS NOT NULL
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_shpe_contacts_active_name
        ON shpe_contacts(active, name)
        """
    )


SHPE_CORE_MIGRATION = Migration(2, "shpe_core", _create_shpe_core_schema)
SHPE_MIGRATIONS = (SHPE_CORE_MIGRATION,)


__all__ = ["SHPE_CORE_MIGRATION", "SHPE_MIGRATIONS"]
