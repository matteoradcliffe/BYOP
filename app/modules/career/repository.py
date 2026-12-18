from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import TypeVar

from app.core.database import SQLiteDatabase

from .models import (
    ACTIVE_APPLICATION_STATUSES,
    ApplicationEventType,
    ApplicationStatus,
    ArtifactType,
    CareerApplication,
    CareerApplicationEvent,
    CareerArtifact,
    CareerContact,
    CareerContactAssociation,
    CareerFollowUp,
    CareerInterview,
    CareerOpportunity,
    ContactRelationship,
    ContactType,
    FollowUpStatus,
    InterestLevel,
    InterviewStatus,
    InterviewType,
    OpportunityStatus,
    OpportunityType,
    PreparationStatus,
    WorkMode,
)


EnumType = TypeVar("EnumType", bound=StrEnum)


class CareerRepository(SQLiteDatabase):
    """Parameterized SQLite persistence owned exclusively by Career."""

    # Opportunities
    def create_opportunity(self, opportunity: CareerOpportunity) -> CareerOpportunity:
        _require_new(opportunity.id, "opportunity")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO career_opportunities (
                    company, role_title, source, opportunity_type, location,
                    work_mode, source_url, external_reference,
                    compensation_notes, description_notes, deadline,
                    interest_level, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._opportunity_values(opportunity),
            )
        return replace(opportunity, id=int(cursor.lastrowid))

    def get_opportunity(self, opportunity_id: int) -> CareerOpportunity | None:
        row = self._get_row("career_opportunities", opportunity_id)
        return None if row is None else self._row_to_opportunity(row)

    def update_opportunity(
        self, opportunity: CareerOpportunity
    ) -> CareerOpportunity | None:
        _require_existing(opportunity.id, "opportunity")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE career_opportunities SET
                    company = ?, role_title = ?, source = ?, opportunity_type = ?,
                    location = ?, work_mode = ?, source_url = ?,
                    external_reference = ?, compensation_notes = ?,
                    description_notes = ?, deadline = ?, interest_level = ?,
                    status = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    *self._opportunity_values(opportunity)[:13],
                    opportunity.updated_at.isoformat(),
                    opportunity.id,
                ),
            )
        return opportunity if cursor.rowcount == 1 else None

    def list_opportunities(
        self,
        *,
        statuses: Sequence[OpportunityStatus | str] | None = None,
        deadline_on_or_before: date | None = None,
        limit: int = 500,
    ) -> list[CareerOpportunity]:
        clauses: list[str] = []
        parameters: list[object] = []
        if statuses is not None:
            values = _enum_values(OpportunityStatus, statuses)
            if not values:
                return []
            clauses.append(f"status IN ({_placeholders(values)})")
            parameters.extend(values)
        if deadline_on_or_before is not None:
            deadline = _date_value(deadline_on_or_before, "deadline_on_or_before")
            clauses.append("deadline IS NOT NULL AND deadline <= ?")
            parameters.append(deadline.isoformat())
        parameters.append(_limit(limit))
        rows = self._select(
            "career_opportunities",
            clauses,
            """
            deadline IS NULL ASC,
            deadline ASC,
            CASE interest_level
                WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2
            END,
            company COLLATE NOCASE ASC,
            role_title COLLATE NOCASE ASC,
            id ASC
            """,
            parameters,
        )
        return [self._row_to_opportunity(row) for row in rows]

    def list_open_opportunities(self, *, limit: int = 500) -> list[CareerOpportunity]:
        return self.list_opportunities(
            statuses=(
                OpportunityStatus.INTERESTED,
                OpportunityStatus.RESEARCHING,
                OpportunityStatus.PREPARING,
                OpportunityStatus.APPLIED,
            ),
            limit=limit,
        )

    # Artifact metadata
    def create_artifact(self, artifact: CareerArtifact) -> CareerArtifact:
        _require_new(artifact.id, "artifact")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO career_artifacts (
                    artifact_type, label, version, file_reference, notes,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                self._artifact_values(artifact),
            )
        return replace(artifact, id=int(cursor.lastrowid))

    def get_artifact(self, artifact_id: int) -> CareerArtifact | None:
        row = self._get_row("career_artifacts", artifact_id)
        return None if row is None else self._row_to_artifact(row)

    def update_artifact(self, artifact: CareerArtifact) -> CareerArtifact | None:
        _require_existing(artifact.id, "artifact")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE career_artifacts SET
                    artifact_type = ?, label = ?, version = ?, file_reference = ?,
                    notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    *self._artifact_values(artifact)[:5],
                    artifact.updated_at.isoformat(),
                    artifact.id,
                ),
            )
        return artifact if cursor.rowcount == 1 else None

    def list_artifacts(
        self,
        *,
        artifact_types: Sequence[ArtifactType | str] | None = None,
        limit: int = 500,
    ) -> list[CareerArtifact]:
        clauses: list[str] = []
        parameters: list[object] = []
        if artifact_types is not None:
            values = _enum_values(ArtifactType, artifact_types)
            if not values:
                return []
            clauses.append(f"artifact_type IN ({_placeholders(values)})")
            parameters.extend(values)
        parameters.append(_limit(limit))
        rows = self._select(
            "career_artifacts",
            clauses,
            "artifact_type ASC, label COLLATE NOCASE ASC, version COLLATE NOCASE ASC, id ASC",
            parameters,
        )
        return [self._row_to_artifact(row) for row in rows]

    # Applications and immutable history
    def create_application(self, application: CareerApplication) -> CareerApplication:
        _require_new(application.id, "application")
        with self.connect() as connection:
            persisted = self._insert_application(connection, application)
        return persisted

    def create_application_with_event(
        self,
        application: CareerApplication,
        *,
        event_type: ApplicationEventType | str = ApplicationEventType.STARTED,
        occurred_at: datetime | None = None,
        note: str | None = None,
    ) -> tuple[CareerApplication, CareerApplicationEvent]:
        """Create current state and its initial history row atomically."""

        _require_new(application.id, "application")
        with self.connect() as connection:
            persisted = self._insert_application(connection, application)
            event = CareerApplicationEvent(
                application_id=persisted.id,
                event_type=event_type,
                occurred_at=occurred_at or application.created_at,
                to_status=application.status,
                note=note,
                created_at=occurred_at or application.created_at,
            )
            persisted_event = self._insert_application_event(connection, event)
        return persisted, persisted_event

    def get_application(self, application_id: int) -> CareerApplication | None:
        row = self._get_row("career_applications", application_id)
        return None if row is None else self._row_to_application(row)

    def update_application(
        self, application: CareerApplication
    ) -> CareerApplication | None:
        """Update non-lifecycle fields; status changes require transition_application."""

        _require_existing(application.id, "application")
        with self.connect() as connection:
            existing = connection.execute(
                "SELECT opportunity_id, status FROM career_applications WHERE id = ?",
                (application.id,),
            ).fetchone()
            if existing is None:
                return None
            if int(existing["opportunity_id"]) != application.opportunity_id:
                raise ValueError("An application's opportunity cannot be changed")
            if existing["status"] != application.status.value:
                raise ValueError(
                    "Application status changes require transition_application"
                )
            self._update_application_row(connection, application)
        return application

    def transition_application(
        self,
        application: CareerApplication,
        *,
        event_type: ApplicationEventType | str = ApplicationEventType.STATUS_CHANGED,
        occurred_at: datetime | None = None,
        note: str | None = None,
    ) -> tuple[CareerApplication, CareerApplicationEvent] | None:
        """Update lifecycle state and append its event in one transaction."""

        _require_existing(application.id, "application")
        with self.connect() as connection:
            existing = connection.execute(
                "SELECT opportunity_id, status FROM career_applications WHERE id = ?",
                (application.id,),
            ).fetchone()
            if existing is None:
                return None
            if int(existing["opportunity_id"]) != application.opportunity_id:
                raise ValueError("An application's opportunity cannot be changed")
            from_status = ApplicationStatus(existing["status"])
            if from_status is application.status:
                raise ValueError("Application transition requires a new status")
            self._update_application_row(connection, application)
            event = CareerApplicationEvent(
                application_id=application.id,
                event_type=event_type,
                occurred_at=occurred_at or application.updated_at,
                from_status=from_status,
                to_status=application.status,
                note=note,
                created_at=occurred_at or application.updated_at,
            )
            persisted_event = self._insert_application_event(connection, event)
        return application, persisted_event

    def list_applications(
        self,
        *,
        opportunity_id: int | None = None,
        statuses: Sequence[ApplicationStatus | str] | None = None,
        limit: int = 500,
    ) -> list[CareerApplication]:
        clauses: list[str] = []
        parameters: list[object] = []
        if opportunity_id is not None:
            clauses.append("opportunity_id = ?")
            parameters.append(_positive_id(opportunity_id))
        if statuses is not None:
            values = _enum_values(ApplicationStatus, statuses)
            if not values:
                return []
            clauses.append(f"status IN ({_placeholders(values)})")
            parameters.extend(values)
        parameters.append(_limit(limit))
        rows = self._select(
            "career_applications",
            clauses,
            """
            next_action_due_at IS NULL ASC,
            next_action_due_at ASC,
            applied_at IS NULL ASC,
            applied_at DESC,
            id ASC
            """,
            parameters,
        )
        return [self._row_to_application(row) for row in rows]

    def list_active_applications(self, *, limit: int = 500) -> list[CareerApplication]:
        return self.list_applications(
            statuses=tuple(sorted(ACTIVE_APPLICATION_STATUSES, key=lambda item: item.value)),
            limit=limit,
        )

    def append_application_event(
        self, event: CareerApplicationEvent
    ) -> CareerApplicationEvent:
        _require_new(event.id, "application event")
        with self.connect() as connection:
            return self._insert_application_event(connection, event)

    def list_application_history(
        self,
        application_id: int,
        *,
        oldest_first: bool = True,
        limit: int = 500,
    ) -> list[CareerApplicationEvent]:
        application_id = _positive_id(application_id)
        if not isinstance(oldest_first, bool):
            raise ValueError("oldest_first must be true or false")
        direction = "ASC" if oldest_first else "DESC"
        rows = self._select(
            "career_application_history",
            ["application_id = ?"],
            f"occurred_at {direction}, id {direction}",
            [application_id, _limit(limit)],
        )
        return [self._row_to_application_event(row) for row in rows]

    def latest_application_activity(
        self, application_ids: Sequence[int] | None = None
    ) -> dict[int, datetime]:
        clauses: list[str] = []
        parameters: list[object] = []
        if application_ids is not None:
            ids = tuple(dict.fromkeys(_positive_id(item) for item in application_ids))
            if not ids:
                return {}
            clauses.append(f"application_id IN ({_placeholders(ids)})")
            parameters.extend(ids)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT application_id, MAX(occurred_at) AS latest_at
                FROM career_application_history
                {where}
                GROUP BY application_id
                ORDER BY application_id ASC
                """,
                parameters,
            ).fetchall()
        return {
            int(row["application_id"]): datetime.fromisoformat(row["latest_at"]).astimezone(UTC)
            for row in rows
        }

    # Contacts and contextual links
    def create_contact(self, contact: CareerContact) -> CareerContact:
        _require_new(contact.id, "contact")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO career_contacts (
                    name, company, role, email, phone, linkedin_url, contact_type,
                    notes, last_contact_at, active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._contact_values(contact),
            )
        return replace(contact, id=int(cursor.lastrowid))

    def get_contact(self, contact_id: int) -> CareerContact | None:
        row = self._get_row("career_contacts", contact_id)
        return None if row is None else self._row_to_contact(row)

    def update_contact(self, contact: CareerContact) -> CareerContact | None:
        _require_existing(contact.id, "contact")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE career_contacts SET
                    name = ?, company = ?, role = ?, email = ?, phone = ?,
                    linkedin_url = ?, contact_type = ?, notes = ?,
                    last_contact_at = ?, active = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    *self._contact_values(contact)[:10],
                    contact.updated_at.isoformat(),
                    contact.id,
                ),
            )
        return contact if cursor.rowcount == 1 else None

    def list_contacts(
        self,
        *,
        active_only: bool = True,
        contact_types: Sequence[ContactType | str] | None = None,
        limit: int = 500,
    ) -> list[CareerContact]:
        if not isinstance(active_only, bool):
            raise ValueError("active_only must be true or false")
        clauses: list[str] = []
        parameters: list[object] = []
        if active_only:
            clauses.append("active = 1")
        if contact_types is not None:
            values = _enum_values(ContactType, contact_types)
            if not values:
                return []
            clauses.append(f"contact_type IN ({_placeholders(values)})")
            parameters.extend(values)
        parameters.append(_limit(limit))
        rows = self._select(
            "career_contacts",
            clauses,
            "active DESC, name COLLATE NOCASE ASC, company COLLATE NOCASE ASC, id ASC",
            parameters,
        )
        return [self._row_to_contact(row) for row in rows]

    def create_contact_association(
        self, association: CareerContactAssociation
    ) -> CareerContactAssociation:
        _require_new(association.id, "contact association")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO career_contact_associations (
                    contact_id, opportunity_id, application_id,
                    relationship_type, notes, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                self._association_values(association),
            )
        return replace(association, id=int(cursor.lastrowid))

    def list_contact_associations(
        self,
        *,
        contact_id: int | None = None,
        opportunity_id: int | None = None,
        application_id: int | None = None,
        limit: int = 500,
    ) -> list[CareerContactAssociation]:
        clauses: list[str] = []
        parameters: list[object] = []
        for column, value in (
            ("contact_id", contact_id),
            ("opportunity_id", opportunity_id),
            ("application_id", application_id),
        ):
            if value is not None:
                clauses.append(f"{column} = ?")
                parameters.append(_positive_id(value))
        parameters.append(_limit(limit))
        rows = self._select(
            "career_contact_associations",
            clauses,
            "contact_id ASC, relationship_type ASC, id ASC",
            parameters,
        )
        return [self._row_to_association(row) for row in rows]

    def delete_contact_association(self, association_id: int) -> bool:
        return self._delete("career_contact_associations", association_id)

    # Interviews
    def create_interview(self, interview: CareerInterview) -> CareerInterview:
        _require_new(interview.id, "interview")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO career_interviews (
                    application_id, interview_type, scheduled_at,
                    duration_minutes, location_or_link, interviewer_contact_id,
                    status, preparation_status, company_research, role_research,
                    behavioral_stories, technical_topics, questions_to_ask,
                    logistics, preparation_notes, outcome_notes, created_at,
                    updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._interview_values(interview),
            )
        return replace(interview, id=int(cursor.lastrowid))

    def get_interview(self, interview_id: int) -> CareerInterview | None:
        row = self._get_row("career_interviews", interview_id)
        return None if row is None else self._row_to_interview(row)

    def update_interview(self, interview: CareerInterview) -> CareerInterview | None:
        _require_existing(interview.id, "interview")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE career_interviews SET
                    application_id = ?, interview_type = ?, scheduled_at = ?,
                    duration_minutes = ?, location_or_link = ?,
                    interviewer_contact_id = ?, status = ?, preparation_status = ?,
                    company_research = ?, role_research = ?, behavioral_stories = ?,
                    technical_topics = ?, questions_to_ask = ?, logistics = ?,
                    preparation_notes = ?, outcome_notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    *self._interview_values(interview)[:16],
                    interview.updated_at.isoformat(),
                    interview.id,
                ),
            )
        return interview if cursor.rowcount == 1 else None

    def list_interviews(
        self,
        *,
        application_id: int | None = None,
        statuses: Sequence[InterviewStatus | str] | None = None,
        start_at: datetime | None = None,
        end_at: datetime | None = None,
        limit: int = 500,
    ) -> list[CareerInterview]:
        clauses: list[str] = []
        parameters: list[object] = []
        if application_id is not None:
            clauses.append("application_id = ?")
            parameters.append(_positive_id(application_id))
        if statuses is not None:
            values = _enum_values(InterviewStatus, statuses)
            if not values:
                return []
            clauses.append(f"status IN ({_placeholders(values)})")
            parameters.extend(values)
        _append_datetime_range(clauses, parameters, "scheduled_at", start_at, end_at)
        parameters.append(_limit(limit))
        rows = self._select(
            "career_interviews",
            clauses,
            "scheduled_at ASC, application_id ASC, id ASC",
            parameters,
        )
        return [self._row_to_interview(row) for row in rows]

    def list_upcoming_interviews(
        self,
        now: datetime,
        *,
        until: datetime | None = None,
        limit: int = 500,
    ) -> list[CareerInterview]:
        return self.list_interviews(
            statuses=(InterviewStatus.SCHEDULED,),
            start_at=now,
            end_at=until,
            limit=limit,
        )

    # Follow-up commitments
    def create_followup(self, followup: CareerFollowUp) -> CareerFollowUp:
        _require_new(followup.id, "follow-up")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO career_followups (
                    title, due_at, application_id, contact_id, interview_id,
                    status, completed_at, notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._followup_values(followup),
            )
        return replace(followup, id=int(cursor.lastrowid))

    def get_followup(self, followup_id: int) -> CareerFollowUp | None:
        row = self._get_row("career_followups", followup_id)
        return None if row is None else self._row_to_followup(row)

    def update_followup(self, followup: CareerFollowUp) -> CareerFollowUp | None:
        _require_existing(followup.id, "follow-up")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE career_followups SET
                    title = ?, due_at = ?, application_id = ?, contact_id = ?,
                    interview_id = ?, status = ?, completed_at = ?, notes = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    *self._followup_values(followup)[:8],
                    followup.updated_at.isoformat(),
                    followup.id,
                ),
            )
        return followup if cursor.rowcount == 1 else None

    def list_followups(
        self,
        *,
        statuses: Sequence[FollowUpStatus | str] | None = None,
        application_id: int | None = None,
        contact_id: int | None = None,
        interview_id: int | None = None,
        due_start_at: datetime | None = None,
        due_end_at: datetime | None = None,
        limit: int = 500,
    ) -> list[CareerFollowUp]:
        clauses: list[str] = []
        parameters: list[object] = []
        if statuses is not None:
            values = _enum_values(FollowUpStatus, statuses)
            if not values:
                return []
            clauses.append(f"status IN ({_placeholders(values)})")
            parameters.extend(values)
        for column, value in (
            ("application_id", application_id),
            ("contact_id", contact_id),
            ("interview_id", interview_id),
        ):
            if value is not None:
                clauses.append(f"{column} = ?")
                parameters.append(_positive_id(value))
        _append_datetime_range(
            clauses, parameters, "due_at", due_start_at, due_end_at
        )
        parameters.append(_limit(limit))
        rows = self._select(
            "career_followups",
            clauses,
            "due_at ASC, title COLLATE NOCASE ASC, id ASC",
            parameters,
        )
        return [self._row_to_followup(row) for row in rows]

    def list_pending_followups(self, *, limit: int = 500) -> list[CareerFollowUp]:
        return self.list_followups(statuses=(FollowUpStatus.PENDING,), limit=limit)

    # Internal SQL helpers
    def _get_row(self, table: str, record_id: int) -> sqlite3.Row | None:
        with self.connect() as connection:
            return connection.execute(
                f"SELECT * FROM {table} WHERE id = ?", (_positive_id(record_id),)
            ).fetchone()

    def _delete(self, table: str, record_id: int) -> bool:
        with self.connect() as connection:
            cursor = connection.execute(
                f"DELETE FROM {table} WHERE id = ?", (_positive_id(record_id),)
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
    def _insert_application(
        connection: sqlite3.Connection, application: CareerApplication
    ) -> CareerApplication:
        cursor = connection.execute(
            """
            INSERT INTO career_applications (
                opportunity_id, status, applied_at, next_action,
                next_action_due_at, resume_artifact_id,
                cover_letter_artifact_id, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            CareerRepository._application_values(application),
        )
        return replace(application, id=int(cursor.lastrowid))

    @staticmethod
    def _update_application_row(
        connection: sqlite3.Connection, application: CareerApplication
    ) -> None:
        cursor = connection.execute(
            """
            UPDATE career_applications SET
                opportunity_id = ?, status = ?, applied_at = ?, next_action = ?,
                next_action_due_at = ?, resume_artifact_id = ?,
                cover_letter_artifact_id = ?, notes = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                *CareerRepository._application_values(application)[:8],
                application.updated_at.isoformat(),
                application.id,
            ),
        )
        if cursor.rowcount != 1:
            raise LookupError(f"Application {application.id} no longer exists")

    @staticmethod
    def _insert_application_event(
        connection: sqlite3.Connection, event: CareerApplicationEvent
    ) -> CareerApplicationEvent:
        _require_new(event.id, "application event")
        cursor = connection.execute(
            """
            INSERT INTO career_application_history (
                application_id, event_type, from_status, to_status,
                occurred_at, note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            CareerRepository._application_event_values(event),
        )
        return replace(event, id=int(cursor.lastrowid))

    @staticmethod
    def _opportunity_values(value: CareerOpportunity) -> tuple[object, ...]:
        return (
            value.company,
            value.role_title,
            value.source,
            value.opportunity_type.value,
            value.location,
            None if value.work_mode is None else value.work_mode.value,
            value.source_url,
            value.external_reference,
            value.compensation_notes,
            value.description_notes,
            _date_or_none(value.deadline),
            value.interest_level.value,
            value.status.value,
            value.created_at.isoformat(),
            value.updated_at.isoformat(),
        )

    @staticmethod
    def _artifact_values(value: CareerArtifact) -> tuple[object, ...]:
        return (
            value.artifact_type.value,
            value.label,
            value.version,
            value.file_reference,
            value.notes,
            value.created_at.isoformat(),
            value.updated_at.isoformat(),
        )

    @staticmethod
    def _application_values(value: CareerApplication) -> tuple[object, ...]:
        return (
            value.opportunity_id,
            value.status.value,
            _datetime_or_none(value.applied_at),
            value.next_action,
            _datetime_or_none(value.next_action_due_at),
            value.resume_artifact_id,
            value.cover_letter_artifact_id,
            value.notes,
            value.created_at.isoformat(),
            value.updated_at.isoformat(),
        )

    @staticmethod
    def _application_event_values(value: CareerApplicationEvent) -> tuple[object, ...]:
        return (
            value.application_id,
            value.event_type.value,
            None if value.from_status is None else value.from_status.value,
            None if value.to_status is None else value.to_status.value,
            value.occurred_at.isoformat(),
            value.note,
            value.created_at.isoformat(),
        )

    @staticmethod
    def _contact_values(value: CareerContact) -> tuple[object, ...]:
        return (
            value.name,
            value.company,
            value.role,
            value.email,
            value.phone,
            value.linkedin_url,
            value.contact_type.value,
            value.notes,
            _datetime_or_none(value.last_contact_at),
            int(value.active),
            value.created_at.isoformat(),
            value.updated_at.isoformat(),
        )

    @staticmethod
    def _association_values(value: CareerContactAssociation) -> tuple[object, ...]:
        return (
            value.contact_id,
            value.opportunity_id,
            value.application_id,
            value.relationship_type.value,
            value.notes,
            value.created_at.isoformat(),
        )

    @staticmethod
    def _interview_values(value: CareerInterview) -> tuple[object, ...]:
        return (
            value.application_id,
            value.interview_type.value,
            value.scheduled_at.isoformat(),
            value.duration_minutes,
            value.location_or_link,
            value.interviewer_contact_id,
            value.status.value,
            value.preparation_status.value,
            value.company_research,
            value.role_research,
            value.behavioral_stories,
            value.technical_topics,
            value.questions_to_ask,
            value.logistics,
            value.preparation_notes,
            value.outcome_notes,
            value.created_at.isoformat(),
            value.updated_at.isoformat(),
        )

    @staticmethod
    def _followup_values(value: CareerFollowUp) -> tuple[object, ...]:
        return (
            value.title,
            value.due_at.isoformat(),
            value.application_id,
            value.contact_id,
            value.interview_id,
            value.status.value,
            _datetime_or_none(value.completed_at),
            value.notes,
            value.created_at.isoformat(),
            value.updated_at.isoformat(),
        )

    @staticmethod
    def _row_to_opportunity(row: sqlite3.Row) -> CareerOpportunity:
        return CareerOpportunity(
            id=row["id"],
            company=row["company"],
            role_title=row["role_title"],
            source=row["source"],
            opportunity_type=row["opportunity_type"],
            location=row["location"],
            work_mode=row["work_mode"],
            source_url=row["source_url"],
            external_reference=row["external_reference"],
            compensation_notes=row["compensation_notes"],
            description_notes=row["description_notes"],
            deadline=_parse_date(row["deadline"]),
            interest_level=row["interest_level"],
            status=row["status"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    @staticmethod
    def _row_to_artifact(row: sqlite3.Row) -> CareerArtifact:
        return CareerArtifact(
            id=row["id"],
            artifact_type=row["artifact_type"],
            label=row["label"],
            version=row["version"],
            file_reference=row["file_reference"],
            notes=row["notes"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    @staticmethod
    def _row_to_application(row: sqlite3.Row) -> CareerApplication:
        return CareerApplication(
            id=row["id"],
            opportunity_id=row["opportunity_id"],
            status=row["status"],
            applied_at=_parse_datetime(row["applied_at"]),
            next_action=row["next_action"],
            next_action_due_at=_parse_datetime(row["next_action_due_at"]),
            resume_artifact_id=row["resume_artifact_id"],
            cover_letter_artifact_id=row["cover_letter_artifact_id"],
            notes=row["notes"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    @staticmethod
    def _row_to_application_event(row: sqlite3.Row) -> CareerApplicationEvent:
        return CareerApplicationEvent(
            id=row["id"],
            application_id=row["application_id"],
            event_type=row["event_type"],
            from_status=row["from_status"],
            to_status=row["to_status"],
            occurred_at=datetime.fromisoformat(row["occurred_at"]),
            note=row["note"],
            created_at=datetime.fromisoformat(row["created_at"]),
        )

    @staticmethod
    def _row_to_contact(row: sqlite3.Row) -> CareerContact:
        return CareerContact(
            id=row["id"],
            name=row["name"],
            company=row["company"],
            role=row["role"],
            email=row["email"],
            phone=row["phone"],
            linkedin_url=row["linkedin_url"],
            contact_type=row["contact_type"],
            notes=row["notes"],
            last_contact_at=_parse_datetime(row["last_contact_at"]),
            active=bool(row["active"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    @staticmethod
    def _row_to_association(row: sqlite3.Row) -> CareerContactAssociation:
        return CareerContactAssociation(
            id=row["id"],
            contact_id=row["contact_id"],
            opportunity_id=row["opportunity_id"],
            application_id=row["application_id"],
            relationship_type=row["relationship_type"],
            notes=row["notes"],
            created_at=datetime.fromisoformat(row["created_at"]),
        )

    @staticmethod
    def _row_to_interview(row: sqlite3.Row) -> CareerInterview:
        return CareerInterview(
            id=row["id"],
            application_id=row["application_id"],
            interview_type=row["interview_type"],
            scheduled_at=datetime.fromisoformat(row["scheduled_at"]),
            duration_minutes=row["duration_minutes"],
            location_or_link=row["location_or_link"],
            interviewer_contact_id=row["interviewer_contact_id"],
            status=row["status"],
            preparation_status=row["preparation_status"],
            company_research=row["company_research"],
            role_research=row["role_research"],
            behavioral_stories=row["behavioral_stories"],
            technical_topics=row["technical_topics"],
            questions_to_ask=row["questions_to_ask"],
            logistics=row["logistics"],
            preparation_notes=row["preparation_notes"],
            outcome_notes=row["outcome_notes"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    @staticmethod
    def _row_to_followup(row: sqlite3.Row) -> CareerFollowUp:
        return CareerFollowUp(
            id=row["id"],
            title=row["title"],
            due_at=datetime.fromisoformat(row["due_at"]),
            application_id=row["application_id"],
            contact_id=row["contact_id"],
            interview_id=row["interview_id"],
            status=row["status"],
            completed_at=_parse_datetime(row["completed_at"]),
            notes=row["notes"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )


def _require_new(value: int | None, entity: str) -> None:
    if value is not None:
        raise ValueError(f"A new {entity} cannot already have an ID")


def _require_existing(value: int | None, entity: str) -> int:
    if value is None:
        raise ValueError(f"Cannot update {entity} without an ID")
    return _positive_id(value)


def _positive_id(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("IDs must be positive integers")
    return value


def _date_value(value: date, field_name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError(f"{field_name} must be a date")
    return value


def _date_or_none(value: date | None) -> str | None:
    return None if value is None else _date_value(value, "date").isoformat()


def _parse_date(value: str | None) -> date | None:
    return None if value is None else date.fromisoformat(value)


def _datetime_or_none(value: datetime | None) -> str | None:
    return None if value is None else _as_utc(value, "datetime").isoformat()


def _parse_datetime(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value).astimezone(UTC)


def _as_utc(value: datetime, field_name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be a timezone-aware datetime")
    return value.astimezone(UTC)


def _enum_values(
    enum_type: type[EnumType], values: Sequence[EnumType | str]
) -> tuple[str, ...]:
    normalized: list[str] = []
    for value in values:
        if isinstance(value, enum_type):
            normalized.append(value.value)
            continue
        raw = str(value).strip().casefold().replace("-", "_").replace(" ", "_")
        try:
            normalized.append(enum_type(raw).value)
        except ValueError as exc:
            raise ValueError(f"Invalid {enum_type.__name__}: {value!r}") from exc
    return tuple(dict.fromkeys(normalized))


def _append_datetime_range(
    clauses: list[str],
    parameters: list[object],
    column: str,
    start_at: datetime | None,
    end_at: datetime | None,
) -> None:
    start = None if start_at is None else _as_utc(start_at, "start_at")
    end = None if end_at is None else _as_utc(end_at, "end_at")
    if start is not None and end is not None and end <= start:
        raise ValueError("end_at must be after start_at")
    if start is not None:
        clauses.append(f"{column} >= ?")
        parameters.append(start.isoformat())
    if end is not None:
        clauses.append(f"{column} < ?")
        parameters.append(end.isoformat())


def _placeholders(values: Sequence[object]) -> str:
    return ", ".join("?" for _ in values)


def _limit(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("limit must be a positive integer")
    return min(value, 1000)


__all__ = ["CareerRepository"]
