from __future__ import annotations

import re
import sqlite3
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from typing import TypeVar

from app.core.database import SQLiteDatabase

from .models import (
    ActionItemStatus,
    AssociationModule,
    DraftStatus,
    EmailActionItem,
    EmailClassification,
    EmailEntityAssociation,
    EmailLabel,
    EmailSyncState,
    LocalDraftSuggestion,
    StarredEmailSummary,
    StarredEmailSyncState,
    StoredEmailMessage,
)


EnumType = TypeVar("EnumType", bound=StrEnum)
_ACTIVE_DRAFT_STATUSES = (
    DraftStatus.SUGGESTED.value,
    DraftStatus.EDITED.value,
    DraftStatus.READY_FOR_REVIEW.value,
)


class EmailRepository(SQLiteDatabase):
    """Parameterized SQLite storage for bounded Email Assistant records."""

    # Messages
    def upsert_message(self, message: StoredEmailMessage) -> StoredEmailMessage:
        if not isinstance(message, StoredEmailMessage):
            raise ValueError("message must be a StoredEmailMessage")
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO email_messages (
                    provider, provider_message_id, thread_reference, sender_name,
                    sender_address, subject, snippet, received_at, is_unread,
                    has_attachments, attachment_count, processed_at, expires_at,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(provider, provider_message_id) DO UPDATE SET
                    thread_reference = excluded.thread_reference,
                    sender_name = excluded.sender_name,
                    sender_address = excluded.sender_address,
                    subject = excluded.subject,
                    snippet = excluded.snippet,
                    received_at = excluded.received_at,
                    is_unread = excluded.is_unread,
                    has_attachments = excluded.has_attachments,
                    attachment_count = excluded.attachment_count,
                    processed_at = CASE
                        WHEN excluded.processed_at IS NOT NULL
                        THEN excluded.processed_at ELSE email_messages.processed_at
                    END,
                    expires_at = CASE
                        WHEN excluded.processed_at IS NOT NULL
                        THEN excluded.expires_at ELSE email_messages.expires_at
                    END,
                    updated_at = MAX(
                        excluded.updated_at, email_messages.updated_at
                    )
                """,
                self._message_values(message),
            )
            row = connection.execute(
                """
                SELECT * FROM email_messages
                WHERE provider = ? AND provider_message_id = ?
                """,
                (message.provider, message.provider_message_id),
            ).fetchone()
        return self._row_to_message(_required_row(row))

    def mark_message_processed(
        self,
        message_id: int,
        *,
        processed_at: datetime,
        retention_days: int,
        updated_at: datetime | None = None,
    ) -> StoredEmailMessage | None:
        identifier = _positive_id(message_id)
        processed = _as_utc(processed_at, "processed_at")
        days = _bounded_int(retention_days, "retention_days", 1, 3650)
        updated = _as_utc(updated_at or datetime.now(UTC), "updated_at")
        if updated < processed:
            updated = processed
        expires = processed + timedelta(days=days)
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE email_messages SET
                    processed_at = ?, expires_at = ?,
                    updated_at = MAX(updated_at, ?)
                WHERE id = ?
                """,
                (
                    processed.isoformat(),
                    expires.isoformat(),
                    updated.isoformat(),
                    identifier,
                ),
            )
            row = connection.execute(
                "SELECT * FROM email_messages WHERE id = ?",
                (identifier,),
            ).fetchone()
        return None if row is None else self._row_to_message(row)

    def get_message(self, message_id: int) -> StoredEmailMessage | None:
        row = self._get_row("email_messages", message_id)
        return None if row is None else self._row_to_message(row)

    def get_message_by_provider_reference(
        self,
        provider: str,
        provider_message_id: str,
    ) -> StoredEmailMessage | None:
        provider_key = _key(provider, "provider", 64)
        reference = _required_text(provider_message_id, "provider_message_id", 512)
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM email_messages
                WHERE provider = ? AND provider_message_id = ?
                """,
                (provider_key, reference),
            ).fetchone()
        return None if row is None else self._row_to_message(row)

    def list_messages(
        self,
        *,
        provider: str | None = None,
        unread_only: bool = False,
        received_since: datetime | None = None,
        received_before: datetime | None = None,
        limit: int = 100,
    ) -> list[StoredEmailMessage]:
        if not isinstance(unread_only, bool):
            raise ValueError("unread_only must be true or false")
        clauses: list[str] = []
        parameters: list[object] = []
        if provider is not None:
            clauses.append("provider = ?")
            parameters.append(_key(provider, "provider", 64))
        if unread_only:
            clauses.append("is_unread = 1")
        _append_datetime_range(
            clauses,
            parameters,
            "received_at",
            received_since,
            received_before,
        )
        parameters.append(_limit(limit))
        rows = self._select(
            "email_messages",
            clauses,
            "received_at DESC, id DESC",
            parameters,
        )
        return [self._row_to_message(row) for row in rows]

    # Classifications
    def upsert_classification(
        self,
        classification: EmailClassification,
    ) -> EmailClassification:
        if not isinstance(classification, EmailClassification):
            raise ValueError("classification must be an EmailClassification")
        with self.connect() as connection:
            self._upsert_classification_row(connection, classification)
            row = connection.execute(
                """
                SELECT * FROM email_classifications
                WHERE message_id = ? AND label = ?
                """,
                (classification.message_id, classification.label.value),
            ).fetchone()
        return self._row_to_classification(_required_row(row))

    def replace_classifications(
        self,
        message_id: int,
        classifications: Sequence[EmailClassification],
    ) -> list[EmailClassification]:
        identifier = _positive_id(message_id)
        values = tuple(classifications)
        if any(not isinstance(item, EmailClassification) for item in values):
            raise ValueError("classifications must contain EmailClassification values")
        if any(item.message_id != identifier for item in values):
            raise ValueError("every classification must reference message_id")
        labels = tuple(item.label.value for item in values)
        if len(labels) != len(set(labels)):
            raise ValueError("classification labels cannot repeat")
        with self.connect() as connection:
            for classification in values:
                self._upsert_classification_row(connection, classification)
            if labels:
                connection.execute(
                    f"""
                    DELETE FROM email_classifications
                    WHERE message_id = ? AND label NOT IN ({_placeholders(labels)})
                    """,
                    (identifier, *labels),
                )
            else:
                connection.execute(
                    "DELETE FROM email_classifications WHERE message_id = ?",
                    (identifier,),
                )
            rows = connection.execute(
                """
                SELECT * FROM email_classifications
                WHERE message_id = ?
                ORDER BY importance DESC, label ASC, id ASC
                """,
                (identifier,),
            ).fetchall()
        return [self._row_to_classification(row) for row in rows]

    def list_classifications(
        self,
        *,
        message_id: int | None = None,
        labels: Sequence[EmailLabel | str] | None = None,
        min_importance: int | None = None,
        limit: int = 500,
    ) -> list[EmailClassification]:
        clauses: list[str] = []
        parameters: list[object] = []
        if message_id is not None:
            clauses.append("message_id = ?")
            parameters.append(_positive_id(message_id))
        if labels is not None:
            label_values = _enum_values(EmailLabel, labels)
            if not label_values:
                return []
            clauses.append(f"label IN ({_placeholders(label_values)})")
            parameters.extend(label_values)
        if min_importance is not None:
            clauses.append("importance >= ?")
            parameters.append(_bounded_int(min_importance, "min_importance", 1, 5))
        parameters.append(_limit(limit))
        rows = self._select(
            "email_classifications",
            clauses,
            "importance DESC, classified_at DESC, label ASC, id ASC",
            parameters,
        )
        return [self._row_to_classification(row) for row in rows]

    # Action items
    def upsert_action_item(self, action: EmailActionItem) -> EmailActionItem:
        """Upsert extracted fields without reopening a user-resolved action."""

        if not isinstance(action, EmailActionItem):
            raise ValueError("action must be an EmailActionItem")
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO email_action_items (
                    message_id, extraction_key, title, evidence, source_field,
                    extraction_rule, category, confidence, importance,
                    deadline_at, deadline_date, deadline_text, status,
                    completed_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(message_id, extraction_key) DO UPDATE SET
                    title = excluded.title,
                    evidence = excluded.evidence,
                    source_field = excluded.source_field,
                    extraction_rule = excluded.extraction_rule,
                    category = excluded.category,
                    confidence = excluded.confidence,
                    importance = excluded.importance,
                    deadline_at = excluded.deadline_at,
                    deadline_date = excluded.deadline_date,
                    deadline_text = excluded.deadline_text,
                    updated_at = MAX(
                        excluded.updated_at, email_action_items.updated_at
                    )
                """,
                self._action_values(action),
            )
            row = connection.execute(
                """
                SELECT * FROM email_action_items
                WHERE message_id = ? AND extraction_key = ?
                """,
                (action.message_id, action.extraction_key),
            ).fetchone()
        return self._row_to_action(_required_row(row))

    def get_action_item(self, action_id: int) -> EmailActionItem | None:
        row = self._get_row("email_action_items", action_id)
        return None if row is None else self._row_to_action(row)

    def update_action_item(self, action: EmailActionItem) -> EmailActionItem | None:
        if not isinstance(action, EmailActionItem) or action.id is None:
            raise ValueError("an existing EmailActionItem is required")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE email_action_items SET
                    message_id = ?, extraction_key = ?, title = ?, evidence = ?,
                    source_field = ?, extraction_rule = ?, category = ?,
                    confidence = ?, importance = ?, deadline_at = ?,
                    deadline_date = ?, deadline_text = ?, status = ?,
                    completed_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    *self._action_values(action)[:14],
                    action.updated_at.isoformat(),
                    action.id,
                ),
            )
            row = (
                connection.execute(
                    "SELECT * FROM email_action_items WHERE id = ?", (action.id,)
                ).fetchone()
                if cursor.rowcount == 1
                else None
            )
        return None if row is None else self._row_to_action(row)

    def list_action_items(
        self,
        *,
        message_id: int | None = None,
        statuses: Sequence[ActionItemStatus | str] | None = None,
        min_importance: int | None = None,
        deadline_on_or_before: date | None = None,
        deadline_at_or_before: datetime | None = None,
        limit: int = 500,
    ) -> list[EmailActionItem]:
        clauses: list[str] = []
        parameters: list[object] = []
        if message_id is not None:
            clauses.append("message_id = ?")
            parameters.append(_positive_id(message_id))
        if statuses is not None:
            status_values = _enum_values(ActionItemStatus, statuses)
            if not status_values:
                return []
            clauses.append(f"status IN ({_placeholders(status_values)})")
            parameters.extend(status_values)
        if min_importance is not None:
            clauses.append("importance >= ?")
            parameters.append(_bounded_int(min_importance, "min_importance", 1, 5))
        deadline_clauses: list[str] = []
        deadline_parameters: list[object] = []
        if deadline_on_or_before is not None:
            deadline = _date(deadline_on_or_before, "deadline_on_or_before")
            deadline_clauses.append(
                "(deadline_date IS NOT NULL AND deadline_date <= ?)"
            )
            deadline_parameters.append(deadline.isoformat())
        if deadline_at_or_before is not None:
            deadline_at = _as_utc(deadline_at_or_before, "deadline_at_or_before")
            deadline_clauses.append("(deadline_at IS NOT NULL AND deadline_at <= ?)")
            deadline_parameters.append(deadline_at.isoformat())
        if deadline_clauses:
            clauses.append(f"({' OR '.join(deadline_clauses)})")
            parameters.extend(deadline_parameters)
        parameters.append(_limit(limit))
        rows = self._select(
            "email_action_items",
            clauses,
            """
            CASE status WHEN 'pending' THEN 0 WHEN 'completed' THEN 1 ELSE 2 END,
            importance DESC,
            deadline_date IS NULL ASC,
            deadline_date ASC,
            deadline_at IS NULL ASC,
            deadline_at ASC,
            created_at DESC,
            id ASC
            """,
            parameters,
        )
        return [self._row_to_action(row) for row in rows]

    # Entity associations
    def upsert_association(
        self,
        association: EmailEntityAssociation,
    ) -> EmailEntityAssociation:
        if not isinstance(association, EmailEntityAssociation):
            raise ValueError("association must be an EmailEntityAssociation")
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO email_entity_associations (
                    message_id, module, entity_type, entity_id, reason,
                    confidence, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(message_id, module, entity_type, entity_id)
                DO UPDATE SET
                    reason = excluded.reason,
                    confidence = excluded.confidence,
                    updated_at = MAX(
                        excluded.updated_at, email_entity_associations.updated_at
                    )
                """,
                self._association_values(association),
            )
            row = connection.execute(
                """
                SELECT * FROM email_entity_associations
                WHERE message_id = ? AND module = ?
                    AND entity_type = ? AND entity_id = ?
                """,
                (
                    association.message_id,
                    association.module.value,
                    association.entity_type,
                    association.entity_id,
                ),
            ).fetchone()
        return self._row_to_association(_required_row(row))

    def list_associations(
        self,
        *,
        message_id: int | None = None,
        module: AssociationModule | str | None = None,
        entity_type: str | None = None,
        entity_id: int | None = None,
        limit: int = 500,
    ) -> list[EmailEntityAssociation]:
        clauses: list[str] = []
        parameters: list[object] = []
        if message_id is not None:
            clauses.append("message_id = ?")
            parameters.append(_positive_id(message_id))
        if module is not None:
            clauses.append("module = ?")
            parameters.append(_enum_value(AssociationModule, module))
        if entity_type is not None:
            clauses.append("entity_type = ?")
            parameters.append(_key(entity_type, "entity_type", 100))
        if entity_id is not None:
            clauses.append("entity_id = ?")
            parameters.append(_positive_id(entity_id))
        parameters.append(_limit(limit))
        rows = self._select(
            "email_entity_associations",
            clauses,
            "confidence DESC, module ASC, entity_type ASC, entity_id ASC, id ASC",
            parameters,
        )
        return [self._row_to_association(row) for row in rows]

    def delete_association(self, association_id: int) -> bool:
        return self._delete("email_entity_associations", association_id)

    # Local draft lifecycle. There is intentionally no send operation.
    def upsert_draft_suggestion(
        self,
        draft: LocalDraftSuggestion,
    ) -> LocalDraftSuggestion:
        """Refresh an untouched suggestion without overwriting user edits."""

        if not isinstance(draft, LocalDraftSuggestion):
            raise ValueError("draft must be a LocalDraftSuggestion")
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO email_draft_suggestions (
                    source_message_id, suggestion_key, intended_recipient,
                    subject, body_text, thread_reference, rationale, status,
                    finalized_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_message_id, suggestion_key) DO UPDATE SET
                    intended_recipient = CASE
                        WHEN email_draft_suggestions.status = 'suggested'
                        THEN excluded.intended_recipient
                        ELSE email_draft_suggestions.intended_recipient
                    END,
                    subject = CASE
                        WHEN email_draft_suggestions.status = 'suggested'
                        THEN excluded.subject ELSE email_draft_suggestions.subject
                    END,
                    body_text = CASE
                        WHEN email_draft_suggestions.status = 'suggested'
                        THEN excluded.body_text ELSE email_draft_suggestions.body_text
                    END,
                    thread_reference = CASE
                        WHEN email_draft_suggestions.status = 'suggested'
                        THEN excluded.thread_reference
                        ELSE email_draft_suggestions.thread_reference
                    END,
                    rationale = CASE
                        WHEN email_draft_suggestions.status = 'suggested'
                        THEN excluded.rationale ELSE email_draft_suggestions.rationale
                    END,
                    updated_at = CASE
                        WHEN email_draft_suggestions.status = 'suggested'
                        THEN MAX(
                            excluded.updated_at,
                            email_draft_suggestions.updated_at
                        )
                        ELSE email_draft_suggestions.updated_at
                    END
                """,
                self._draft_values(draft),
            )
            row = connection.execute(
                """
                SELECT * FROM email_draft_suggestions
                WHERE source_message_id = ? AND suggestion_key = ?
                """,
                (draft.source_message_id, draft.suggestion_key),
            ).fetchone()
        return self._row_to_draft(_required_row(row))

    def get_draft_suggestion(self, draft_id: int) -> LocalDraftSuggestion | None:
        row = self._get_row("email_draft_suggestions", draft_id)
        return None if row is None else self._row_to_draft(row)

    def update_draft_suggestion(
        self,
        draft: LocalDraftSuggestion,
    ) -> LocalDraftSuggestion | None:
        if not isinstance(draft, LocalDraftSuggestion) or draft.id is None:
            raise ValueError("an existing LocalDraftSuggestion is required")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE email_draft_suggestions SET
                    source_message_id = ?, suggestion_key = ?,
                    intended_recipient = ?, subject = ?, body_text = ?,
                    thread_reference = ?, rationale = ?, status = ?,
                    finalized_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    *self._draft_values(draft)[:9],
                    draft.updated_at.isoformat(),
                    draft.id,
                ),
            )
            row = (
                connection.execute(
                    "SELECT * FROM email_draft_suggestions WHERE id = ?", (draft.id,)
                ).fetchone()
                if cursor.rowcount == 1
                else None
            )
        return None if row is None else self._row_to_draft(row)

    def list_draft_suggestions(
        self,
        *,
        source_message_id: int | None = None,
        statuses: Sequence[DraftStatus | str] | None = None,
        limit: int = 500,
    ) -> list[LocalDraftSuggestion]:
        clauses: list[str] = []
        parameters: list[object] = []
        if source_message_id is not None:
            clauses.append("source_message_id = ?")
            parameters.append(_positive_id(source_message_id))
        if statuses is not None:
            status_values = _enum_values(DraftStatus, statuses)
            if not status_values:
                return []
            clauses.append(f"status IN ({_placeholders(status_values)})")
            parameters.extend(status_values)
        parameters.append(_limit(limit))
        rows = self._select(
            "email_draft_suggestions",
            clauses,
            "updated_at DESC, id DESC",
            parameters,
        )
        return [self._row_to_draft(row) for row in rows]

    # Minimal per-provider checkpoint, not a sync history log.
    def record_successful_sync(
        self,
        provider: str,
        *,
        synced_at: datetime,
        updated_at: datetime | None = None,
    ) -> EmailSyncState:
        synchronized = _as_utc(synced_at, "synced_at")
        updated = _as_utc(updated_at or synchronized, "updated_at")
        if updated < synchronized:
            updated = synchronized
        state = EmailSyncState(
            provider=provider,
            last_successful_sync_at=synchronized,
            created_at=updated,
            updated_at=updated,
        )
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO email_sync_state (
                    provider, last_successful_sync_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(provider) DO UPDATE SET
                    last_successful_sync_at = MAX(
                        excluded.last_successful_sync_at,
                        email_sync_state.last_successful_sync_at
                    ),
                    updated_at = MAX(
                        excluded.updated_at, email_sync_state.updated_at
                    )
                """,
                (
                    state.provider,
                    state.last_successful_sync_at.isoformat(),
                    state.created_at.isoformat(),
                    state.updated_at.isoformat(),
                ),
            )
            row = connection.execute(
                "SELECT * FROM email_sync_state WHERE provider = ?",
                (state.provider,),
            ).fetchone()
        return self._row_to_sync_state(_required_row(row))

    def get_sync_state(self, provider: str | None = None) -> EmailSyncState | None:
        with self.connect() as connection:
            if provider is None:
                row = connection.execute(
                    """
                    SELECT * FROM email_sync_state
                    ORDER BY last_successful_sync_at DESC, provider ASC
                    LIMIT 1
                    """
                ).fetchone()
            else:
                row = connection.execute(
                    "SELECT * FROM email_sync_state WHERE provider = ?",
                    (_key(provider, "provider", 64),),
                ).fetchone()
        return None if row is None else self._row_to_sync_state(row)

    def get_starred_summary(
        self, provider: str, provider_message_id: str
    ) -> StarredEmailSummary | None:
        with self.connect() as connection:
            row = connection.execute(
                """SELECT * FROM email_starred_summaries
                WHERE provider = ? AND provider_message_id = ?""",
                (_key(provider, "provider", 64), _required_text(provider_message_id, "provider_message_id", 512)),
            ).fetchone()
        return None if row is None else self._row_to_starred(row)

    def list_starred_summaries(self, *, limit: int = 100) -> list[StarredEmailSummary]:
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT * FROM email_starred_summaries
                ORDER BY received_at DESC, id DESC LIMIT ?""",
                (_bounded_int(limit, "limit", 1, 100),),
            ).fetchall()
        return [self._row_to_starred(row) for row in rows]

    def replace_starred_snapshot(
        self,
        provider: str,
        summaries: Sequence[StarredEmailSummary],
        *,
        synced_at: datetime,
        complete: bool,
    ) -> None:
        normalized_provider = _key(provider, "provider", 64)
        synchronized = _as_utc(synced_at, "synced_at")
        values = tuple(summaries)
        if len(values) > 100 or any(item.provider != normalized_provider for item in values):
            raise ValueError("invalid starred email snapshot")
        identifiers = tuple(item.provider_message_id for item in values)
        with self.connect() as connection:
            for item in values:
                connection.execute(
                    """INSERT INTO email_starred_summaries (
                        provider, provider_message_id, thread_reference, sender_name,
                        sender_address, subject, received_at, content_hash, summary,
                        action, deadline_date, deadline_text, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(provider, provider_message_id) DO UPDATE SET
                        thread_reference=excluded.thread_reference,
                        sender_name=excluded.sender_name,
                        sender_address=excluded.sender_address,
                        subject=excluded.subject,
                        received_at=excluded.received_at,
                        content_hash=excluded.content_hash,
                        summary=excluded.summary,
                        action=excluded.action,
                        deadline_date=excluded.deadline_date,
                        deadline_text=excluded.deadline_text,
                        updated_at=excluded.updated_at""",
                    (
                        item.provider, item.provider_message_id, item.thread_reference,
                        item.sender_name, item.sender_address, item.subject,
                        item.received_at.isoformat(), item.content_hash, item.summary,
                        item.action, None if item.deadline_date is None else item.deadline_date.isoformat(),
                        item.deadline_text, item.created_at.isoformat(), item.updated_at.isoformat(),
                    ),
                )
            if complete:
                if identifiers:
                    connection.execute(
                        f"DELETE FROM email_starred_summaries WHERE provider = ? AND provider_message_id NOT IN ({_placeholders(identifiers)})",
                        (normalized_provider, *identifiers),
                    )
                else:
                    connection.execute(
                        "DELETE FROM email_starred_summaries WHERE provider = ?",
                        (normalized_provider,),
                    )
            connection.execute(
                """INSERT INTO email_starred_sync_state (
                    provider, last_attempted_at, last_successful_sync_at,
                    last_error_code, result_count
                ) VALUES (?, ?, ?, NULL, ?)
                ON CONFLICT(provider) DO UPDATE SET
                    last_attempted_at=excluded.last_attempted_at,
                    last_successful_sync_at=excluded.last_successful_sync_at,
                    last_error_code=NULL,
                    result_count=excluded.result_count""",
                (normalized_provider, synchronized.isoformat(), synchronized.isoformat(), len(values)),
            )

    def record_starred_failure(self, provider: str, *, attempted_at: datetime, error_code: str) -> None:
        normalized_provider = _key(provider, "provider", 64)
        attempted = _as_utc(attempted_at, "attempted_at")
        code = _key(error_code, "error_code", 100)
        with self.connect() as connection:
            connection.execute(
                """INSERT INTO email_starred_sync_state (
                    provider, last_attempted_at, last_successful_sync_at,
                    last_error_code, result_count
                ) VALUES (?, ?, NULL, ?, 0)
                ON CONFLICT(provider) DO UPDATE SET
                    last_attempted_at=excluded.last_attempted_at,
                    last_error_code=excluded.last_error_code""",
                (normalized_provider, attempted.isoformat(), code),
            )

    def get_starred_sync_state(self, provider: str) -> StarredEmailSyncState | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM email_starred_sync_state WHERE provider = ?",
                (_key(provider, "provider", 64),),
            ).fetchone()
        return None if row is None else self._row_to_starred_sync_state(row)

    # Bounded retention; protected records are deliberately skipped.
    def cleanup_expired_messages(
        self,
        *,
        now: datetime,
        limit: int = 250,
    ) -> int:
        cutoff = _as_utc(now, "now")
        return self._delete_cleanup_candidates(
            "m.expires_at IS NOT NULL AND m.expires_at <= ?",
            (cutoff.isoformat(),),
            "m.expires_at ASC, m.id ASC",
            limit,
        )

    def enforce_message_limit(
        self,
        *,
        max_messages: int,
        limit: int = 250,
    ) -> int:
        maximum = _bounded_int(max_messages, "max_messages", 1, 100_000)
        bounded_limit = _limit(limit)
        with self.connect() as connection:
            count = int(
                connection.execute("SELECT COUNT(*) FROM email_messages").fetchone()[0]
            )
            delete_limit = min(max(count - maximum, 0), bounded_limit)
            if delete_limit == 0:
                return 0
            rows = connection.execute(
                f"""
                SELECT m.id
                FROM email_messages AS m
                WHERE m.processed_at IS NOT NULL
                    AND {_not_protected_sql()}
                ORDER BY m.processed_at ASC, m.received_at ASC, m.id ASC
                LIMIT ?
                """,
                (*_active_draft_parameters(), delete_limit),
            ).fetchall()
            identifiers = tuple(int(row["id"]) for row in rows)
            if not identifiers:
                return 0
            cursor = connection.execute(
                "DELETE FROM email_messages "
                f"WHERE id IN ({_placeholders(identifiers)})",
                identifiers,
            )
        return cursor.rowcount

    def _delete_cleanup_candidates(
        self,
        condition: str,
        condition_parameters: Sequence[object],
        order_by: str,
        limit: int,
    ) -> int:
        bounded_limit = _limit(limit)
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT m.id
                FROM email_messages AS m
                WHERE {condition}
                    AND {_not_protected_sql()}
                ORDER BY {order_by}
                LIMIT ?
                """,
                (
                    *condition_parameters,
                    *_active_draft_parameters(),
                    bounded_limit,
                ),
            ).fetchall()
            identifiers = tuple(int(row["id"]) for row in rows)
            if not identifiers:
                return 0
            cursor = connection.execute(
                "DELETE FROM email_messages "
                f"WHERE id IN ({_placeholders(identifiers)})",
                identifiers,
            )
        return cursor.rowcount

    # Internal SQL helpers
    def _get_row(self, table: str, record_id: int) -> sqlite3.Row | None:
        with self.connect() as connection:
            return connection.execute(
                f"SELECT * FROM {table} WHERE id = ?",
                (_positive_id(record_id),),
            ).fetchone()

    def _delete(self, table: str, record_id: int) -> bool:
        with self.connect() as connection:
            cursor = connection.execute(
                f"DELETE FROM {table} WHERE id = ?",
                (_positive_id(record_id),),
            )
        return cursor.rowcount == 1

    def _select(
        self,
        table: str,
        clauses: Sequence[str],
        order_by: str,
        parameters: Sequence[object],
    ) -> list[sqlite3.Row]:
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.connect() as connection:
            return connection.execute(
                f"SELECT * FROM {table} {where} ORDER BY {order_by} LIMIT ?",
                parameters,
            ).fetchall()

    @staticmethod
    def _upsert_classification_row(
        connection: sqlite3.Connection,
        value: EmailClassification,
    ) -> None:
        connection.execute(
            """
            INSERT INTO email_classifications (
                message_id, label, importance, reason, classifier_key,
                classified_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(message_id, label) DO UPDATE SET
                importance = excluded.importance,
                reason = excluded.reason,
                classifier_key = excluded.classifier_key,
                classified_at = excluded.classified_at,
                updated_at = MAX(
                    excluded.updated_at, email_classifications.updated_at
                )
            """,
            (
                value.message_id,
                value.label.value,
                value.importance,
                value.reason,
                value.classifier_key,
                value.classified_at.isoformat(),
                value.created_at.isoformat(),
                value.updated_at.isoformat(),
            ),
        )

    @staticmethod
    def _message_values(value: StoredEmailMessage) -> tuple[object, ...]:
        return (
            value.provider,
            value.provider_message_id,
            value.thread_reference,
            value.sender_name,
            value.sender_address,
            value.subject,
            value.snippet,
            value.received_at.isoformat(),
            int(value.is_unread),
            int(value.has_attachments),
            value.attachment_count,
            _datetime_or_none(value.processed_at),
            _datetime_or_none(value.expires_at),
            value.created_at.isoformat(),
            value.updated_at.isoformat(),
        )

    @staticmethod
    def _action_values(value: EmailActionItem) -> tuple[object, ...]:
        return (
            value.message_id,
            value.extraction_key,
            value.title,
            value.evidence,
            value.source_field.value,
            value.extraction_rule,
            value.category.value,
            value.confidence,
            value.importance,
            _datetime_or_none(value.deadline_at),
            None if value.deadline_date is None else value.deadline_date.isoformat(),
            value.deadline_text,
            value.status.value,
            _datetime_or_none(value.completed_at),
            value.created_at.isoformat(),
            value.updated_at.isoformat(),
        )

    @staticmethod
    def _association_values(value: EmailEntityAssociation) -> tuple[object, ...]:
        return (
            value.message_id,
            value.module.value,
            value.entity_type,
            value.entity_id,
            value.reason,
            value.confidence,
            value.created_at.isoformat(),
            value.updated_at.isoformat(),
        )

    @staticmethod
    def _draft_values(value: LocalDraftSuggestion) -> tuple[object, ...]:
        return (
            value.source_message_id,
            value.suggestion_key,
            value.intended_recipient,
            value.subject,
            value.body_text,
            value.thread_reference,
            value.rationale,
            value.status.value,
            _datetime_or_none(value.finalized_at),
            value.created_at.isoformat(),
            value.updated_at.isoformat(),
        )

    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> StoredEmailMessage:
        return StoredEmailMessage(
            id=row["id"],
            provider=row["provider"],
            provider_message_id=row["provider_message_id"],
            thread_reference=row["thread_reference"],
            sender_name=row["sender_name"],
            sender_address=row["sender_address"],
            subject=row["subject"],
            snippet=row["snippet"],
            received_at=_parse_datetime(row["received_at"]),
            is_unread=bool(row["is_unread"]),
            has_attachments=bool(row["has_attachments"]),
            attachment_count=row["attachment_count"],
            processed_at=_parse_optional_datetime(row["processed_at"]),
            expires_at=_parse_optional_datetime(row["expires_at"]),
            created_at=_parse_datetime(row["created_at"]),
            updated_at=_parse_datetime(row["updated_at"]),
        )

    @staticmethod
    def _row_to_classification(row: sqlite3.Row) -> EmailClassification:
        return EmailClassification(
            id=row["id"],
            message_id=row["message_id"],
            label=row["label"],
            importance=row["importance"],
            reason=row["reason"],
            classifier_key=row["classifier_key"],
            classified_at=_parse_datetime(row["classified_at"]),
            created_at=_parse_datetime(row["created_at"]),
            updated_at=_parse_datetime(row["updated_at"]),
        )

    @staticmethod
    def _row_to_action(row: sqlite3.Row) -> EmailActionItem:
        return EmailActionItem(
            id=row["id"],
            message_id=row["message_id"],
            extraction_key=row["extraction_key"],
            title=row["title"],
            evidence=row["evidence"],
            source_field=row["source_field"],
            extraction_rule=row["extraction_rule"],
            category=row["category"],
            confidence=row["confidence"],
            importance=row["importance"],
            deadline_at=_parse_optional_datetime(row["deadline_at"]),
            deadline_date=_parse_optional_date(row["deadline_date"]),
            deadline_text=row["deadline_text"],
            status=row["status"],
            completed_at=_parse_optional_datetime(row["completed_at"]),
            created_at=_parse_datetime(row["created_at"]),
            updated_at=_parse_datetime(row["updated_at"]),
        )

    @staticmethod
    def _row_to_association(row: sqlite3.Row) -> EmailEntityAssociation:
        return EmailEntityAssociation(
            id=row["id"],
            message_id=row["message_id"],
            module=row["module"],
            entity_type=row["entity_type"],
            entity_id=row["entity_id"],
            reason=row["reason"],
            confidence=row["confidence"],
            created_at=_parse_datetime(row["created_at"]),
            updated_at=_parse_datetime(row["updated_at"]),
        )

    @staticmethod
    def _row_to_draft(row: sqlite3.Row) -> LocalDraftSuggestion:
        return LocalDraftSuggestion(
            id=row["id"],
            source_message_id=row["source_message_id"],
            suggestion_key=row["suggestion_key"],
            intended_recipient=row["intended_recipient"],
            subject=row["subject"],
            body_text=row["body_text"],
            thread_reference=row["thread_reference"],
            rationale=row["rationale"],
            status=row["status"],
            finalized_at=_parse_optional_datetime(row["finalized_at"]),
            created_at=_parse_datetime(row["created_at"]),
            updated_at=_parse_datetime(row["updated_at"]),
        )

    @staticmethod
    def _row_to_sync_state(row: sqlite3.Row) -> EmailSyncState:
        return EmailSyncState(
            provider=row["provider"],
            last_successful_sync_at=_parse_datetime(row["last_successful_sync_at"]),
            created_at=_parse_datetime(row["created_at"]),
            updated_at=_parse_datetime(row["updated_at"]),
        )

    @staticmethod
    def _row_to_starred(row: sqlite3.Row) -> StarredEmailSummary:
        return StarredEmailSummary(
            id=row["id"], provider=row["provider"],
            provider_message_id=row["provider_message_id"],
            thread_reference=row["thread_reference"], sender_name=row["sender_name"],
            sender_address=row["sender_address"], subject=row["subject"],
            received_at=_parse_datetime(row["received_at"]),
            content_hash=row["content_hash"], summary=row["summary"],
            action=row["action"], deadline_date=_parse_optional_date(row["deadline_date"]),
            deadline_text=row["deadline_text"], created_at=_parse_datetime(row["created_at"]),
            updated_at=_parse_datetime(row["updated_at"]),
        )

    @staticmethod
    def _row_to_starred_sync_state(row: sqlite3.Row) -> StarredEmailSyncState:
        return StarredEmailSyncState(
            provider=row["provider"], last_attempted_at=_parse_datetime(row["last_attempted_at"]),
            last_successful_sync_at=_parse_optional_datetime(row["last_successful_sync_at"]),
            last_error_code=row["last_error_code"], result_count=row["result_count"],
        )


def _not_protected_sql() -> str:
    return f"""
        NOT EXISTS (
            SELECT 1 FROM email_action_items AS a
            WHERE a.message_id = m.id AND a.status = 'pending'
        )
        AND NOT EXISTS (
            SELECT 1 FROM email_draft_suggestions AS d
            WHERE d.source_message_id = m.id
                AND d.status IN ({_placeholders(_ACTIVE_DRAFT_STATUSES)})
        )
    """


def _active_draft_parameters() -> tuple[str, ...]:
    return _ACTIVE_DRAFT_STATUSES


def _required_row(row: sqlite3.Row | None) -> sqlite3.Row:
    if row is None:
        raise RuntimeError("Expected the upserted Email record to exist")
    return row


def _positive_id(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("IDs must be positive integers")
    return value


def _bounded_int(value: object, field_name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer")
    if not minimum <= value <= maximum:
        raise ValueError(f"{field_name} must be from {minimum} to {maximum}")
    return value


def _required_text(value: object, field_name: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text")
    normalized = " ".join(value.split()).strip()
    if not normalized:
        raise ValueError(f"{field_name} cannot be empty")
    if len(normalized) > maximum:
        raise ValueError(f"{field_name} cannot exceed {maximum} characters")
    return normalized


def _key(value: object, field_name: str, maximum: int) -> str:
    raw = _required_text(value, field_name, maximum)
    normalized = re.sub(r"[^a-z0-9._-]+", "_", raw.casefold()).strip("_")
    if not normalized:
        raise ValueError(f"{field_name} must contain a letter or number")
    return normalized


def _enum_value(enum_type: type[EnumType], value: EnumType | str) -> str:
    if isinstance(value, enum_type):
        return value.value
    normalized = str(value).strip().casefold().replace("-", "_").replace(" ", "_")
    try:
        return enum_type(normalized).value
    except ValueError:
        raise ValueError(f"Invalid {enum_type.__name__}: {value!r}") from None


def _enum_values(
    enum_type: type[EnumType],
    values: Sequence[EnumType | str],
) -> tuple[str, ...]:
    return tuple(dict.fromkeys(_enum_value(enum_type, value) for value in values))


def _append_datetime_range(
    clauses: list[str],
    parameters: list[object],
    column: str,
    start_at: datetime | None,
    end_at: datetime | None,
) -> None:
    start = None if start_at is None else _as_utc(start_at, "received_since")
    end = None if end_at is None else _as_utc(end_at, "received_before")
    if start is not None and end is not None and end <= start:
        raise ValueError("received_before must be after received_since")
    if start is not None:
        clauses.append(f"{column} >= ?")
        parameters.append(start.isoformat())
    if end is not None:
        clauses.append(f"{column} < ?")
        parameters.append(end.isoformat())


def _date(value: date, field_name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError(f"{field_name} must be a date")
    return value


def _as_utc(value: datetime, field_name: str) -> datetime:
    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise ValueError(f"{field_name} must be a timezone-aware datetime")
    return value.astimezone(UTC)


def _datetime_or_none(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Stored Email timestamps must include a timezone")
    return parsed.astimezone(UTC)


def _parse_optional_datetime(value: str | None) -> datetime | None:
    return None if value is None else _parse_datetime(value)


def _parse_optional_date(value: str | None) -> date | None:
    return None if value is None else date.fromisoformat(value)


def _placeholders(values: Sequence[object]) -> str:
    return ", ".join("?" for _ in values)


def _limit(value: int) -> int:
    return _bounded_int(value, "limit", 1, 1000)


__all__ = ["EmailRepository"]
