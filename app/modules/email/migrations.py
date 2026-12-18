from __future__ import annotations

import sqlite3

from app.core.migrations import Migration


def _create_email_assistant_core_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS email_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider TEXT NOT NULL
                CHECK (length(trim(provider)) BETWEEN 1 AND 64),
            provider_message_id TEXT NOT NULL
                CHECK (length(trim(provider_message_id)) BETWEEN 1 AND 512),
            thread_reference TEXT CHECK (
                thread_reference IS NULL
                OR length(trim(thread_reference)) BETWEEN 1 AND 512
            ),
            sender_name TEXT CHECK (
                sender_name IS NULL
                OR length(trim(sender_name)) BETWEEN 1 AND 320
            ),
            sender_address TEXT CHECK (
                sender_address IS NULL
                OR length(trim(sender_address)) BETWEEN 1 AND 320
            ),
            subject TEXT NOT NULL DEFAULT '' CHECK (length(subject) <= 500),
            snippet TEXT NOT NULL DEFAULT '' CHECK (length(snippet) <= 1000),
            received_at TEXT NOT NULL,
            is_unread INTEGER NOT NULL DEFAULT 1 CHECK (is_unread IN (0, 1)),
            has_attachments INTEGER NOT NULL DEFAULT 0
                CHECK (has_attachments IN (0, 1)),
            attachment_count INTEGER NOT NULL DEFAULT 0
                CHECK (attachment_count BETWEEN 0 AND 1000),
            processed_at TEXT,
            expires_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (provider, provider_message_id),
            CHECK (
                (has_attachments = 0 AND attachment_count = 0)
                OR (has_attachments = 1 AND attachment_count > 0)
            ),
            CHECK (expires_at IS NULL OR processed_at IS NOT NULL),
            CHECK (
                expires_at IS NULL OR processed_at IS NULL OR expires_at > processed_at
            ),
            CHECK (updated_at >= created_at)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS email_classifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id INTEGER NOT NULL,
            label TEXT NOT NULL CHECK (label IN (
                'career', 'school', 'shpe', 'financial_admin',
                'account_security', 'informational', 'promotional',
                'newsletter', 'personal', 'receipt', 'other'
            )),
            importance INTEGER NOT NULL CHECK (importance BETWEEN 1 AND 5),
            reason TEXT NOT NULL
                CHECK (length(trim(reason)) BETWEEN 1 AND 1000),
            classifier_key TEXT NOT NULL
                CHECK (length(trim(classifier_key)) BETWEEN 1 AND 100),
            classified_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (message_id) REFERENCES email_messages(id)
                ON DELETE CASCADE,
            UNIQUE (message_id, label),
            CHECK (updated_at >= created_at)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS email_action_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id INTEGER NOT NULL,
            extraction_key TEXT NOT NULL
                CHECK (length(trim(extraction_key)) BETWEEN 1 AND 100),
            title TEXT NOT NULL CHECK (length(trim(title)) BETWEEN 1 AND 500),
            evidence TEXT NOT NULL
                CHECK (length(trim(evidence)) BETWEEN 1 AND 1000),
            source_field TEXT NOT NULL
                CHECK (source_field IN ('subject', 'snippet', 'body')),
            extraction_rule TEXT NOT NULL
                CHECK (length(trim(extraction_rule)) BETWEEN 1 AND 100),
            category TEXT NOT NULL DEFAULT 'other' CHECK (category IN (
                'reply', 'submit', 'review', 'schedule', 'follow_up',
                'complete', 'other'
            )),
            confidence REAL NOT NULL DEFAULT 1.0
                CHECK (confidence >= 0.0 AND confidence <= 1.0),
            importance INTEGER NOT NULL DEFAULT 3
                CHECK (importance BETWEEN 1 AND 5),
            deadline_at TEXT,
            deadline_date TEXT,
            deadline_text TEXT CHECK (
                deadline_text IS NULL
                OR length(trim(deadline_text)) BETWEEN 1 AND 200
            ),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'completed', 'dismissed')),
            completed_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (message_id) REFERENCES email_messages(id)
                ON DELETE CASCADE,
            UNIQUE (message_id, extraction_key),
            CHECK (deadline_at IS NULL OR deadline_date IS NULL),
            CHECK (
                (deadline_at IS NULL AND deadline_date IS NULL)
                OR deadline_text IS NOT NULL
            ),
            CHECK (
                (status = 'completed' AND completed_at IS NOT NULL)
                OR (status <> 'completed' AND completed_at IS NULL)
            ),
            CHECK (updated_at >= created_at)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS email_entity_associations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id INTEGER NOT NULL,
            module TEXT NOT NULL CHECK (module IN ('career', 'school', 'shpe')),
            entity_type TEXT NOT NULL
                CHECK (length(trim(entity_type)) BETWEEN 1 AND 100),
            entity_id INTEGER NOT NULL CHECK (entity_id > 0),
            reason TEXT NOT NULL DEFAULT '' CHECK (length(reason) <= 500),
            confidence REAL NOT NULL DEFAULT 1.0
                CHECK (confidence >= 0.0 AND confidence <= 1.0),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (message_id) REFERENCES email_messages(id)
                ON DELETE CASCADE,
            UNIQUE (message_id, module, entity_type, entity_id),
            CHECK (updated_at >= created_at)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS email_draft_suggestions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_message_id INTEGER NOT NULL,
            suggestion_key TEXT NOT NULL
                CHECK (length(trim(suggestion_key)) BETWEEN 1 AND 100),
            intended_recipient TEXT NOT NULL
                CHECK (length(trim(intended_recipient)) BETWEEN 1 AND 320),
            subject TEXT NOT NULL
                CHECK (length(trim(subject)) BETWEEN 1 AND 500),
            body_text TEXT NOT NULL
                CHECK (length(trim(body_text)) BETWEEN 1 AND 5000),
            thread_reference TEXT CHECK (
                thread_reference IS NULL
                OR length(trim(thread_reference)) BETWEEN 1 AND 512
            ),
            rationale TEXT NOT NULL DEFAULT '' CHECK (length(rationale) <= 1000),
            status TEXT NOT NULL DEFAULT 'suggested' CHECK (status IN (
                'suggested', 'edited', 'ready_for_review', 'discarded'
            )),
            finalized_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (source_message_id) REFERENCES email_messages(id)
                ON DELETE CASCADE,
            UNIQUE (source_message_id, suggestion_key),
            CHECK (
                (status IN ('ready_for_review', 'discarded')
                    AND finalized_at IS NOT NULL)
                OR (status IN ('suggested', 'edited') AND finalized_at IS NULL)
            ),
            CHECK (updated_at >= created_at)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS email_sync_state (
            provider TEXT PRIMARY KEY
                CHECK (length(trim(provider)) BETWEEN 1 AND 64),
            last_successful_sync_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (updated_at >= created_at)
        )
        """
    )

    indexes = (
        """
        CREATE INDEX IF NOT EXISTS idx_email_messages_received
        ON email_messages(received_at DESC, id DESC)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_email_messages_unread_received
        ON email_messages(is_unread, received_at DESC, id DESC)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_email_messages_thread
        ON email_messages(provider, thread_reference)
        WHERE thread_reference IS NOT NULL
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_email_messages_expiration
        ON email_messages(expires_at, id)
        WHERE expires_at IS NOT NULL
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_email_classifications_label_importance
        ON email_classifications(label, importance DESC, classified_at DESC)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_email_classifications_message
        ON email_classifications(message_id, importance DESC)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_email_actions_status_importance
        ON email_action_items(status, importance DESC, created_at DESC)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_email_actions_deadline_date
        ON email_action_items(status, deadline_date)
        WHERE deadline_date IS NOT NULL
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_email_actions_deadline_at
        ON email_action_items(status, deadline_at)
        WHERE deadline_at IS NOT NULL
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_email_actions_message
        ON email_action_items(message_id, status)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_email_associations_target
        ON email_entity_associations(module, entity_type, entity_id)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_email_associations_message
        ON email_entity_associations(message_id, module)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_email_drafts_status_updated
        ON email_draft_suggestions(status, updated_at DESC)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_email_drafts_source
        ON email_draft_suggestions(source_message_id, status)
        """,
    )
    for statement in indexes:
        connection.execute(statement)


EMAIL_ASSISTANT_CORE_MIGRATION = Migration(
    6,
    "email_assistant_core",
    _create_email_assistant_core_schema,
)


def _create_starred_email_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS email_starred_summaries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider TEXT NOT NULL CHECK (length(trim(provider)) BETWEEN 1 AND 64),
            provider_message_id TEXT NOT NULL CHECK (length(trim(provider_message_id)) BETWEEN 1 AND 512),
            thread_reference TEXT,
            sender_name TEXT,
            sender_address TEXT,
            subject TEXT NOT NULL DEFAULT '' CHECK (length(subject) <= 500),
            received_at TEXT NOT NULL,
            content_hash TEXT NOT NULL CHECK (length(trim(content_hash)) BETWEEN 1 AND 128),
            summary TEXT NOT NULL CHECK (length(trim(summary)) BETWEEN 1 AND 600),
            action TEXT CHECK (action IS NULL OR length(trim(action)) BETWEEN 1 AND 500),
            deadline_date TEXT,
            deadline_text TEXT CHECK (deadline_text IS NULL OR length(trim(deadline_text)) BETWEEN 1 AND 200),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (provider, provider_message_id),
            CHECK (deadline_date IS NULL OR deadline_text IS NOT NULL),
            CHECK (updated_at >= created_at)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS email_starred_sync_state (
            provider TEXT PRIMARY KEY CHECK (length(trim(provider)) BETWEEN 1 AND 64),
            last_attempted_at TEXT NOT NULL,
            last_successful_sync_at TEXT,
            last_error_code TEXT,
            result_count INTEGER NOT NULL DEFAULT 0 CHECK (result_count BETWEEN 0 AND 100)
        )
        """
    )
    connection.execute(
        """CREATE INDEX IF NOT EXISTS idx_email_starred_received
        ON email_starred_summaries(received_at DESC, id DESC)"""
    )
    connection.execute(
        """CREATE INDEX IF NOT EXISTS idx_email_starred_deadline
        ON email_starred_summaries(deadline_date, received_at DESC)
        WHERE deadline_date IS NOT NULL"""
    )


EMAIL_STARRED_SUMMARIES_MIGRATION = Migration(
    8,
    "email_starred_summaries",
    _create_starred_email_schema,
)
EMAIL_MIGRATIONS = (EMAIL_ASSISTANT_CORE_MIGRATION, EMAIL_STARRED_SUMMARIES_MIGRATION)


__all__ = [
    "EMAIL_ASSISTANT_CORE_MIGRATION",
    "EMAIL_STARRED_SUMMARIES_MIGRATION",
    "EMAIL_MIGRATIONS",
]
