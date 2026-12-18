from __future__ import annotations

import sqlite3

from app.core.migrations import Migration


def _create_school_certification_core_schema(
    connection: sqlite3.Connection,
) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS school_courses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL CHECK (length(trim(code)) > 0),
            name TEXT NOT NULL CHECK (length(trim(name)) > 0),
            term TEXT NOT NULL CHECK (length(trim(term)) > 0),
            instructor TEXT,
            location TEXT,
            importance INTEGER NOT NULL DEFAULT 3
                CHECK (importance BETWEEN 1 AND 5),
            notes TEXT NOT NULL DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (updated_at >= created_at)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS school_assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            course_id INTEGER NOT NULL,
            title TEXT NOT NULL CHECK (length(trim(title)) > 0),
            due_at TEXT,
            due_date TEXT,
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'not_started'
                CHECK (status IN (
                    'not_started', 'in_progress', 'submitted', 'completed',
                    'cancelled'
                )),
            priority TEXT NOT NULL DEFAULT 'normal'
                CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
            estimated_minutes INTEGER
                CHECK (estimated_minutes IS NULL OR estimated_minutes > 0),
            actual_minutes INTEGER
                CHECK (actual_minutes IS NULL OR actual_minutes >= 0),
            grade TEXT,
            notes TEXT NOT NULL DEFAULT '',
            completed_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (course_id) REFERENCES school_courses(id)
                ON DELETE RESTRICT,
            CHECK (
                (due_at IS NOT NULL AND due_date IS NULL)
                OR (due_at IS NULL AND due_date IS NOT NULL)
            ),
            CHECK (
                (status = 'completed' AND completed_at IS NOT NULL)
                OR (status != 'completed' AND completed_at IS NULL)
            ),
            CHECK (updated_at >= created_at)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS school_exams (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            course_id INTEGER NOT NULL,
            title TEXT NOT NULL CHECK (length(trim(title)) > 0),
            exam_at TEXT NOT NULL,
            location TEXT,
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'completed', 'cancelled')),
            importance INTEGER NOT NULL DEFAULT 3
                CHECK (importance BETWEEN 1 AND 5),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (course_id) REFERENCES school_courses(id)
                ON DELETE RESTRICT,
            CHECK (updated_at >= created_at)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS certification_tracks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL CHECK (length(trim(name)) > 0),
            provider TEXT NOT NULL CHECK (length(trim(provider)) > 0),
            exam_code TEXT,
            target_date TEXT,
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN (
                    'planned', 'studying', 'scheduled', 'passed', 'paused',
                    'cancelled'
                )),
            importance INTEGER NOT NULL DEFAULT 3
                CHECK (importance BETWEEN 1 AND 5),
            notes TEXT NOT NULL DEFAULT '',
            passed_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (
                (status = 'passed' AND passed_at IS NOT NULL)
                OR (status != 'passed' AND passed_at IS NULL)
            ),
            CHECK (updated_at >= created_at)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS certification_objectives (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            certification_track_id INTEGER NOT NULL,
            title TEXT NOT NULL CHECK (length(trim(title)) > 0),
            objective_code TEXT,
            description TEXT NOT NULL DEFAULT '',
            weight REAL CHECK (weight IS NULL OR weight > 0),
            mastery TEXT NOT NULL DEFAULT 'not_started'
                CHECK (mastery IN (
                    'not_started', 'learning', 'practicing', 'comfortable',
                    'mastered'
                )),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (certification_track_id)
                REFERENCES certification_tracks(id) ON DELETE RESTRICT,
            UNIQUE (id, certification_track_id),
            CHECK (updated_at >= created_at)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS study_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            started_at TEXT NOT NULL,
            duration_minutes INTEGER NOT NULL CHECK (duration_minutes > 0),
            activity_type TEXT NOT NULL
                CHECK (length(trim(activity_type)) > 0),
            course_id INTEGER,
            certification_track_id INTEGER,
            certification_objective_id INTEGER,
            notes TEXT NOT NULL DEFAULT '',
            confidence_after INTEGER
                CHECK (confidence_after IS NULL OR confidence_after BETWEEN 1 AND 5),
            created_at TEXT NOT NULL,
            FOREIGN KEY (course_id) REFERENCES school_courses(id)
                ON DELETE RESTRICT,
            FOREIGN KEY (certification_track_id)
                REFERENCES certification_tracks(id) ON DELETE RESTRICT,
            FOREIGN KEY (certification_objective_id, certification_track_id)
                REFERENCES certification_objectives(id, certification_track_id)
                ON DELETE RESTRICT,
            CHECK (
                (course_id IS NOT NULL AND certification_track_id IS NULL
                    AND certification_objective_id IS NULL)
                OR (course_id IS NULL AND certification_track_id IS NOT NULL)
            )
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS school_quiz_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            certification_track_id INTEGER NOT NULL,
            certification_objective_id INTEGER,
            question_key TEXT NOT NULL CHECK (length(trim(question_key)) > 0),
            correct INTEGER NOT NULL CHECK (correct IN (0, 1)),
            answered_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (certification_track_id)
                REFERENCES certification_tracks(id) ON DELETE RESTRICT,
            FOREIGN KEY (certification_objective_id, certification_track_id)
                REFERENCES certification_objectives(id, certification_track_id)
                ON DELETE RESTRICT
        )
        """
    )

    indexes = (
        """
        CREATE INDEX IF NOT EXISTS idx_school_courses_active_term_code
        ON school_courses(active, term, code COLLATE NOCASE)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_school_assignments_status_due_at
        ON school_assignments(status, due_at)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_school_assignments_status_due_date
        ON school_assignments(status, due_date)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_school_assignments_course_status
        ON school_assignments(course_id, status)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_school_exams_status_exam_at
        ON school_exams(status, exam_at)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_school_exams_course_exam_at
        ON school_exams(course_id, exam_at)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_certification_tracks_status_target
        ON certification_tracks(status, target_date)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_certification_objectives_track_mastery
        ON certification_objectives(certification_track_id, mastery, id)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_study_sessions_started_at
        ON study_sessions(started_at)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_study_sessions_course_started_at
        ON study_sessions(course_id, started_at)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_study_sessions_track_started_at
        ON study_sessions(certification_track_id, started_at)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_study_sessions_objective_started_at
        ON study_sessions(certification_objective_id, started_at)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_school_quiz_attempts_track_answered_at
        ON school_quiz_attempts(certification_track_id, answered_at)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_school_quiz_attempts_objective_answered_at
        ON school_quiz_attempts(certification_objective_id, answered_at)
        """,
    )
    for statement in indexes:
        connection.execute(statement)


SCHOOL_CERTIFICATION_CORE_MIGRATION = Migration(
    4,
    "school_certification_core",
    _create_school_certification_core_schema,
)
SCHOOL_MIGRATIONS = (SCHOOL_CERTIFICATION_CORE_MIGRATION,)


__all__ = ["SCHOOL_CERTIFICATION_CORE_MIGRATION", "SCHOOL_MIGRATIONS"]
