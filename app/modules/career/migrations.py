from __future__ import annotations

import sqlite3

from app.core.migrations import Migration


def _create_career_manager_core_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS career_opportunities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company TEXT NOT NULL CHECK (length(trim(company)) > 0),
            role_title TEXT NOT NULL CHECK (length(trim(role_title)) > 0),
            source TEXT NOT NULL CHECK (length(trim(source)) > 0),
            opportunity_type TEXT NOT NULL DEFAULT 'other'
                CHECK (opportunity_type IN (
                    'internship', 'full_time', 'part_time', 'research',
                    'fellowship', 'scholarship', 'networking_opportunity', 'other'
                )),
            location TEXT,
            work_mode TEXT CHECK (
                work_mode IS NULL OR work_mode IN (
                    'on_site', 'hybrid', 'remote', 'flexible', 'other'
                )
            ),
            source_url TEXT,
            external_reference TEXT,
            compensation_notes TEXT NOT NULL DEFAULT '',
            description_notes TEXT NOT NULL DEFAULT '',
            deadline TEXT,
            interest_level TEXT NOT NULL DEFAULT 'medium'
                CHECK (interest_level IN ('low', 'medium', 'high')),
            status TEXT NOT NULL DEFAULT 'interested'
                CHECK (status IN (
                    'interested', 'researching', 'preparing', 'applied',
                    'closed', 'no_longer_interested'
                )),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (updated_at >= created_at)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS career_artifacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            artifact_type TEXT NOT NULL CHECK (artifact_type IN (
                'resume', 'cover_letter', 'portfolio', 'transcript', 'other'
            )),
            label TEXT NOT NULL CHECK (length(trim(label)) > 0),
            version TEXT NOT NULL CHECK (length(trim(version)) > 0),
            file_reference TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (updated_at >= created_at)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS career_applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            opportunity_id INTEGER NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'preparing' CHECK (status IN (
                'preparing', 'submitted', 'recruiter_screen', 'interview',
                'technical_interview', 'final_round', 'offer', 'accepted',
                'rejected', 'withdrawn', 'ghosted', 'closed'
            )),
            applied_at TEXT,
            next_action TEXT,
            next_action_due_at TEXT,
            resume_artifact_id INTEGER,
            cover_letter_artifact_id INTEGER,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (opportunity_id) REFERENCES career_opportunities(id)
                ON DELETE RESTRICT,
            FOREIGN KEY (resume_artifact_id) REFERENCES career_artifacts(id)
                ON DELETE RESTRICT,
            FOREIGN KEY (cover_letter_artifact_id) REFERENCES career_artifacts(id)
                ON DELETE RESTRICT,
            CHECK (
                next_action_due_at IS NULL
                OR (next_action IS NOT NULL AND length(trim(next_action)) > 0)
            ),
            CHECK (updated_at >= created_at)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS career_application_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id INTEGER NOT NULL,
            event_type TEXT NOT NULL CHECK (event_type IN (
                'started', 'submitted', 'status_changed', 'recruiter_contacted',
                'interview_scheduled', 'interview_rescheduled',
                'interview_completed', 'follow_up_completed', 'offer_received',
                'rejection_received', 'withdrawn'
            )),
            from_status TEXT CHECK (
                from_status IS NULL OR from_status IN (
                    'preparing', 'submitted', 'recruiter_screen', 'interview',
                    'technical_interview', 'final_round', 'offer', 'accepted',
                    'rejected', 'withdrawn', 'ghosted', 'closed'
                )
            ),
            to_status TEXT CHECK (
                to_status IS NULL OR to_status IN (
                    'preparing', 'submitted', 'recruiter_screen', 'interview',
                    'technical_interview', 'final_round', 'offer', 'accepted',
                    'rejected', 'withdrawn', 'ghosted', 'closed'
                )
            ),
            occurred_at TEXT NOT NULL,
            note TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (application_id) REFERENCES career_applications(id)
                ON DELETE RESTRICT,
            CHECK (
                from_status IS NULL OR to_status IS NULL OR from_status <> to_status
            ),
            CHECK (
                event_type <> 'status_changed'
                OR (from_status IS NOT NULL AND to_status IS NOT NULL)
            )
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS career_contacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL CHECK (length(trim(name)) > 0),
            company TEXT,
            role TEXT,
            email TEXT,
            phone TEXT,
            linkedin_url TEXT,
            contact_type TEXT NOT NULL DEFAULT 'other' CHECK (contact_type IN (
                'recruiter', 'interviewer', 'employee', 'alumni', 'mentor',
                'professor', 'hiring_manager', 'networking_contact', 'other'
            )),
            notes TEXT NOT NULL DEFAULT '',
            last_contact_at TEXT,
            active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (updated_at >= created_at)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS career_contact_associations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            contact_id INTEGER NOT NULL,
            opportunity_id INTEGER,
            application_id INTEGER,
            relationship_type TEXT NOT NULL DEFAULT 'other'
                CHECK (relationship_type IN (
                    'recruiter', 'interviewer', 'referrer', 'hiring_manager',
                    'employee', 'alumni', 'mentor', 'other'
                )),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (contact_id) REFERENCES career_contacts(id)
                ON DELETE RESTRICT,
            FOREIGN KEY (opportunity_id) REFERENCES career_opportunities(id)
                ON DELETE RESTRICT,
            FOREIGN KEY (application_id) REFERENCES career_applications(id)
                ON DELETE RESTRICT,
            CHECK (
                (opportunity_id IS NOT NULL AND application_id IS NULL)
                OR (opportunity_id IS NULL AND application_id IS NOT NULL)
            )
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS career_interviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id INTEGER NOT NULL,
            interview_type TEXT NOT NULL CHECK (interview_type IN (
                'recruiter_screen', 'behavioral', 'technical', 'case', 'panel',
                'final', 'networking', 'other'
            )),
            scheduled_at TEXT NOT NULL,
            duration_minutes INTEGER CHECK (
                duration_minutes IS NULL
                OR duration_minutes BETWEEN 1 AND 1440
            ),
            location_or_link TEXT,
            interviewer_contact_id INTEGER,
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'completed', 'cancelled')),
            preparation_status TEXT NOT NULL DEFAULT 'not_started'
                CHECK (preparation_status IN (
                    'not_started', 'in_progress', 'ready'
                )),
            company_research TEXT NOT NULL DEFAULT '',
            role_research TEXT NOT NULL DEFAULT '',
            behavioral_stories TEXT NOT NULL DEFAULT '',
            technical_topics TEXT NOT NULL DEFAULT '',
            questions_to_ask TEXT NOT NULL DEFAULT '',
            logistics TEXT NOT NULL DEFAULT '',
            preparation_notes TEXT NOT NULL DEFAULT '',
            outcome_notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (application_id) REFERENCES career_applications(id)
                ON DELETE RESTRICT,
            FOREIGN KEY (interviewer_contact_id) REFERENCES career_contacts(id)
                ON DELETE RESTRICT,
            CHECK (updated_at >= created_at)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS career_followups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL CHECK (length(trim(title)) > 0),
            due_at TEXT NOT NULL,
            application_id INTEGER,
            contact_id INTEGER,
            interview_id INTEGER,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'completed', 'cancelled')),
            completed_at TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (application_id) REFERENCES career_applications(id)
                ON DELETE RESTRICT,
            FOREIGN KEY (contact_id) REFERENCES career_contacts(id)
                ON DELETE RESTRICT,
            FOREIGN KEY (interview_id) REFERENCES career_interviews(id)
                ON DELETE RESTRICT,
            CHECK (
                (status = 'completed' AND completed_at IS NOT NULL)
                OR (status <> 'completed' AND completed_at IS NULL)
            ),
            CHECK (updated_at >= created_at)
        )
        """
    )

    indexes = (
        """
        CREATE INDEX IF NOT EXISTS idx_career_opportunities_status_deadline
        ON career_opportunities(status, deadline, interest_level)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_career_opportunities_company_role
        ON career_opportunities(company COLLATE NOCASE, role_title COLLATE NOCASE)
        """,
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_career_opportunities_source_reference
        ON career_opportunities(source COLLATE NOCASE, external_reference)
        WHERE external_reference IS NOT NULL
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_career_artifacts_type_label_version
        ON career_artifacts(
            artifact_type, label COLLATE NOCASE, version COLLATE NOCASE
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_career_applications_status_next_action
        ON career_applications(status, next_action_due_at)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_career_applications_applied_at
        ON career_applications(applied_at)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_career_history_application_occurred
        ON career_application_history(application_id, occurred_at DESC, id DESC)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_career_contacts_active_type_name
        ON career_contacts(active, contact_type, name COLLATE NOCASE)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_career_contacts_company_name
        ON career_contacts(company COLLATE NOCASE, name COLLATE NOCASE)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_career_contact_associations_contact
        ON career_contact_associations(contact_id, relationship_type)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_career_contact_associations_opportunity
        ON career_contact_associations(opportunity_id)
        WHERE opportunity_id IS NOT NULL
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_career_contact_associations_application
        ON career_contact_associations(application_id)
        WHERE application_id IS NOT NULL
        """,
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_career_contact_opportunity_relationship
        ON career_contact_associations(
            contact_id, opportunity_id, relationship_type
        )
        WHERE opportunity_id IS NOT NULL AND application_id IS NULL
        """,
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_career_contact_application_relationship
        ON career_contact_associations(
            contact_id, application_id, relationship_type
        )
        WHERE application_id IS NOT NULL AND opportunity_id IS NULL
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_career_interviews_status_scheduled
        ON career_interviews(status, scheduled_at)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_career_interviews_application_scheduled
        ON career_interviews(application_id, scheduled_at)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_career_interviews_contact
        ON career_interviews(interviewer_contact_id)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_career_followups_status_due
        ON career_followups(status, due_at, id)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_career_followups_application
        ON career_followups(application_id, due_at)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_career_followups_contact
        ON career_followups(contact_id, due_at)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_career_followups_interview
        ON career_followups(interview_id, due_at)
        """,
    )
    for statement in indexes:
        connection.execute(statement)


CAREER_MANAGER_CORE_MIGRATION = Migration(
    5,
    "career_manager_core",
    _create_career_manager_core_schema,
)
CAREER_MIGRATIONS = (CAREER_MANAGER_CORE_MIGRATION,)


__all__ = ["CAREER_MANAGER_CORE_MIGRATION", "CAREER_MIGRATIONS"]
