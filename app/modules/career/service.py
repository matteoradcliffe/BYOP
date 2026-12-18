from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from typing import TypeVar
from zoneinfo import ZoneInfo

from app.core.actors import ActorContext, OwnerAuthorizationPolicy

from .config import CareerConfig
from .models import (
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
    InterviewStatus,
    InterviewType,
    OpportunityStatus,
    OpportunityType,
    PreparationStatus,
    WorkMode,
)
from .prioritization import CareerPriority, CareerPriorityEngine
from .repository import CareerRepository


EnumType = TypeVar("EnumType", bound=StrEnum)

_TERMINAL_APPLICATION_STATUSES = {
    ApplicationStatus.ACCEPTED,
    ApplicationStatus.REJECTED,
    ApplicationStatus.WITHDRAWN,
    ApplicationStatus.GHOSTED,
    ApplicationStatus.CLOSED,
}
_ACTIVE_APPLICATION_STATUSES = tuple(
    status
    for status in ApplicationStatus
    if status not in _TERMINAL_APPLICATION_STATUSES
)
_STALE_APPLICATION_STATUSES = tuple(
    status
    for status in _ACTIVE_APPLICATION_STATUSES
    if status is not ApplicationStatus.PREPARING
)
_OPEN_OPPORTUNITY_STATUSES = tuple(
    status
    for status in OpportunityStatus
    if status not in {
        OpportunityStatus.CLOSED,
        OpportunityStatus.NO_LONGER_INTERESTED,
    }
)


class CareerNotFoundError(LookupError):
    """Raised when a requested Career-owned record does not exist."""


@dataclass(frozen=True, slots=True)
class CareerApplicationView:
    application: CareerApplication
    opportunity: CareerOpportunity
    last_activity_at: datetime | None = None
    inactive_days: int | None = None


@dataclass(frozen=True, slots=True)
class CareerInterviewView:
    interview: CareerInterview
    application: CareerApplication
    opportunity: CareerOpportunity
    interviewer: CareerContact | None = None


@dataclass(frozen=True, slots=True)
class CareerOverview:
    generated_at: datetime
    timezone_name: str
    active_applications: tuple[CareerApplicationView, ...]
    next_interview: CareerInterviewView | None
    overdue_followup_count: int
    top_priorities: tuple[CareerPriority, ...]


class CareerApplicationService:
    """Authorized Career workflows over Career-owned local persistence."""

    def __init__(
        self,
        repository: CareerRepository,
        authorization: OwnerAuthorizationPolicy,
        timezone_name: str,
        *,
        config: CareerConfig,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.repository = repository
        self.authorization = authorization
        self.timezone_name = timezone_name
        self.timezone = ZoneInfo(timezone_name)
        self.config = config
        self.clock = clock or (lambda: datetime.now(UTC))
        self.priority_engine = CareerPriorityEngine(
            stale_application_days=config.stale_application_days,
            follow_up_due_soon_days=config.follow_up_due_soon_days,
            interview_urgent_hours=config.interview_urgent_hours,
            opportunity_deadline_warning_days=(
                config.opportunity_deadline_warning_days
            ),
        )

    def current_time(self) -> datetime:
        return self._now().astimezone(self.timezone)

    # Opportunities
    def create_opportunity(
        self,
        actor: ActorContext,
        *,
        company: str,
        role_title: str,
        opportunity_type: OpportunityType | str,
        source: str,
        location: str | None = None,
        work_mode: WorkMode | str | None = None,
        source_url: str | None = None,
        external_reference: str | None = None,
        compensation_notes: str = "",
        description_notes: str = "",
        deadline: date | None = None,
        interest_level: str = "medium",
        status: OpportunityStatus | str = OpportunityStatus.INTERESTED,
    ) -> CareerOpportunity:
        self.authorization.require_mutation(actor)
        now = self._now()
        return self.repository.create_opportunity(
            CareerOpportunity(
                company=company,
                role_title=role_title,
                opportunity_type=opportunity_type,
                source=source,
                location=location,
                work_mode=work_mode,
                source_url=source_url,
                external_reference=external_reference,
                compensation_notes=compensation_notes,
                description_notes=description_notes,
                deadline=deadline,
                interest_level=interest_level,
                status=status,
                created_at=now,
                updated_at=now,
            )
        )

    def get_opportunity(
        self, actor: ActorContext, opportunity_id: int
    ) -> CareerOpportunity:
        self.authorization.require_read(actor)
        return self._get_opportunity(opportunity_id)

    def update_opportunity(
        self, actor: ActorContext, opportunity_id: int, **changes: object
    ) -> CareerOpportunity:
        self.authorization.require_mutation(actor)
        existing = self._get_opportunity(opportunity_id)
        self._validate_changes(
            changes,
            {
                "company",
                "role_title",
                "opportunity_type",
                "location",
                "work_mode",
                "source",
                "source_url",
                "external_reference",
                "compensation_notes",
                "description_notes",
                "deadline",
                "interest_level",
                "status",
            },
            "opportunity",
        )
        updated = replace(existing, **changes, updated_at=self._now())
        persisted = self.repository.update_opportunity(updated)
        if persisted is None:
            raise CareerNotFoundError(f"Opportunity {opportunity_id} was not found")
        return persisted

    def close_opportunity(
        self, actor: ActorContext, opportunity_id: int
    ) -> CareerOpportunity:
        return self.update_opportunity(
            actor,
            opportunity_id,
            status=OpportunityStatus.CLOSED,
        )

    def list_opportunities(
        self,
        actor: ActorContext,
        *,
        include_closed: bool = False,
        limit: int = 100,
    ) -> tuple[CareerOpportunity, ...]:
        self.authorization.require_read(actor)
        statuses = None if include_closed else _OPEN_OPPORTUNITY_STATUSES
        return tuple(
            self.repository.list_opportunities(
                statuses=statuses,
                limit=self._limit(limit),
            )
        )

    # Artifact metadata only
    def create_artifact(
        self,
        actor: ActorContext,
        *,
        artifact_type: ArtifactType | str,
        label: str,
        version: str,
        file_reference: str | None = None,
        notes: str = "",
    ) -> CareerArtifact:
        self.authorization.require_mutation(actor)
        now = self._now()
        return self.repository.create_artifact(
            CareerArtifact(
                artifact_type=artifact_type,
                label=label,
                version=version,
                file_reference=file_reference,
                notes=notes,
                created_at=now,
                updated_at=now,
            )
        )

    def get_artifact(self, actor: ActorContext, artifact_id: int) -> CareerArtifact:
        self.authorization.require_read(actor)
        return self._get_artifact(artifact_id)

    def list_artifacts(
        self,
        actor: ActorContext,
        *,
        artifact_type: ArtifactType | str | None = None,
        limit: int = 100,
    ) -> tuple[CareerArtifact, ...]:
        self.authorization.require_read(actor)
        return tuple(
            self.repository.list_artifacts(
                artifact_types=(artifact_type,) if artifact_type is not None else None,
                limit=self._limit(limit),
            )
        )

    # Applications and append-only meaningful history
    def start_application(
        self,
        actor: ActorContext,
        opportunity_id: int,
        *,
        next_action: str | None = None,
        next_action_due_at: datetime | None = None,
        resume_artifact_id: int | None = None,
        cover_letter_artifact_id: int | None = None,
        notes: str = "",
    ) -> CareerApplication:
        self.authorization.require_mutation(actor)
        opportunity = self._get_opportunity(opportunity_id)
        if opportunity.status in {
            OpportunityStatus.CLOSED,
            OpportunityStatus.NO_LONGER_INTERESTED,
        }:
            raise ValueError("A closed opportunity cannot start an application")
        self._validate_application_artifacts(
            resume_artifact_id,
            cover_letter_artifact_id,
        )
        now = self._now()
        application = CareerApplication(
            opportunity_id=opportunity_id,
            status=ApplicationStatus.PREPARING,
            next_action=next_action,
            next_action_due_at=next_action_due_at,
            resume_artifact_id=resume_artifact_id,
            cover_letter_artifact_id=cover_letter_artifact_id,
            notes=notes,
            created_at=now,
            updated_at=now,
        )
        created, _ = self.repository.create_application_with_event(
            application,
            event_type=ApplicationEventType.STARTED,
            occurred_at=now,
        )
        if opportunity.status is not OpportunityStatus.PREPARING:
            self.repository.update_opportunity(
                replace(
                    opportunity,
                    status=OpportunityStatus.PREPARING,
                    updated_at=now,
                )
            )
        return created

    def get_application(
        self, actor: ActorContext, application_id: int
    ) -> CareerApplication:
        self.authorization.require_read(actor)
        return self._get_application(application_id)

    def submit_application(
        self,
        actor: ActorContext,
        application_id: int,
        *,
        applied_at: datetime | None = None,
        note: str | None = None,
    ) -> CareerApplication:
        self.authorization.require_mutation(actor)
        existing = self._get_application(application_id)
        if existing.status is not ApplicationStatus.PREPARING:
            raise ValueError("Only a preparing application can be submitted")
        now = self._now()
        submitted_at = now if applied_at is None else applied_at
        updated = replace(
            existing,
            status=ApplicationStatus.SUBMITTED,
            applied_at=submitted_at,
            updated_at=now,
        )
        result = self.repository.transition_application(
            updated,
            event_type=ApplicationEventType.SUBMITTED,
            occurred_at=now,
            note=note,
        )
        if result is None:
            raise CareerNotFoundError(f"Application {application_id} was not found")
        persisted, _ = result
        opportunity = self._get_opportunity(existing.opportunity_id)
        if opportunity.status is not OpportunityStatus.APPLIED:
            self.repository.update_opportunity(
                replace(
                    opportunity,
                    status=OpportunityStatus.APPLIED,
                    updated_at=now,
                )
            )
        return persisted

    def transition_application(
        self,
        actor: ActorContext,
        application_id: int,
        status: ApplicationStatus | str,
        *,
        note: str | None = None,
    ) -> CareerApplication:
        self.authorization.require_mutation(actor)
        existing = self._get_application(application_id)
        target = _enum(ApplicationStatus, status)
        if existing.status in _TERMINAL_APPLICATION_STATUSES:
            raise ValueError("A terminal application cannot change status")
        if target is existing.status:
            raise ValueError("The application already has that status")
        if target is ApplicationStatus.PREPARING:
            raise ValueError("An application cannot transition back to preparing")
        if target is ApplicationStatus.SUBMITTED:
            return self.submit_application(actor, application_id, note=note)
        now = self._now()
        updated = replace(
            existing,
            status=target,
            applied_at=existing.applied_at or now,
            updated_at=now,
        )
        event_type = _transition_event_type(target)
        result = self.repository.transition_application(
            updated,
            event_type=event_type,
            occurred_at=now,
            note=note,
        )
        if result is None:
            raise CareerNotFoundError(f"Application {application_id} was not found")
        persisted, _ = result
        return persisted

    def update_application_stage(
        self,
        actor: ActorContext,
        application_id: int,
        status: ApplicationStatus | str,
        *,
        note: str | None = None,
    ) -> CareerApplication:
        return self.transition_application(
            actor,
            application_id,
            status,
            note=note,
        )

    def update_application_status(
        self,
        actor: ActorContext,
        application_id: int,
        status: ApplicationStatus | str,
        *,
        note: str | None = None,
    ) -> CareerApplication:
        return self.transition_application(
            actor,
            application_id,
            status,
            note=note,
        )

    def set_application_next_action(
        self,
        actor: ActorContext,
        application_id: int,
        *,
        next_action: str | None,
        next_action_due_at: datetime | None = None,
    ) -> CareerApplication:
        self.authorization.require_mutation(actor)
        existing = self._get_application(application_id)
        updated = replace(
            existing,
            next_action=next_action,
            next_action_due_at=next_action_due_at,
            updated_at=self._now(),
        )
        persisted = self.repository.update_application(updated)
        if persisted is None:
            raise CareerNotFoundError(f"Application {application_id} was not found")
        return persisted

    def associate_application_artifact(
        self,
        actor: ActorContext,
        application_id: int,
        *,
        resume_artifact_id: int | None = None,
        cover_letter_artifact_id: int | None = None,
    ) -> CareerApplication:
        self.authorization.require_mutation(actor)
        existing = self._get_application(application_id)
        resume = (
            existing.resume_artifact_id
            if resume_artifact_id is None
            else resume_artifact_id
        )
        cover_letter = (
            existing.cover_letter_artifact_id
            if cover_letter_artifact_id is None
            else cover_letter_artifact_id
        )
        self._validate_application_artifacts(resume, cover_letter)
        updated = replace(
            existing,
            resume_artifact_id=resume,
            cover_letter_artifact_id=cover_letter,
            updated_at=self._now(),
        )
        persisted = self.repository.update_application(updated)
        if persisted is None:
            raise CareerNotFoundError(f"Application {application_id} was not found")
        return persisted

    def list_active_applications(
        self,
        actor: ActorContext,
        *,
        limit: int = 100,
    ) -> tuple[CareerApplication, ...]:
        self.authorization.require_read(actor)
        return tuple(
            self.repository.list_applications(
                statuses=_ACTIVE_APPLICATION_STATUSES,
                limit=self._limit(limit),
            )
        )

    def application_history(
        self,
        actor: ActorContext,
        application_id: int,
        *,
        limit: int = 100,
    ) -> tuple[CareerApplicationEvent, ...]:
        self.authorization.require_read(actor)
        self._get_application(application_id)
        return tuple(
            self.repository.list_application_history(
                application_id,
                limit=self._limit(limit),
            )
        )

    def list_stale_applications(
        self,
        actor: ActorContext,
        *,
        limit: int = 100,
    ) -> tuple[CareerApplicationView, ...]:
        now = self._authorized_now(actor)
        cutoff_date = (
            now.astimezone(self.timezone).date()
            - timedelta(days=self.config.stale_application_days)
        )
        applications = tuple(self.repository.list_applications(
            statuses=_STALE_APPLICATION_STATUSES,
            limit=500,
        ))
        activity_by_application = self.repository.latest_application_activity(
            tuple(
                application.id
                for application in applications
                if application.id is not None
            )
        )
        views: list[CareerApplicationView] = []
        for application in applications:
            latest = activity_by_application.get(application.id)
            activity = latest or application.created_at
            local_activity_date = activity.astimezone(self.timezone).date()
            if local_activity_date > cutoff_date:
                continue
            inactive_days = (
                now.astimezone(self.timezone).date() - local_activity_date
            ).days
            views.append(
                CareerApplicationView(
                    application,
                    self._get_opportunity(application.opportunity_id),
                    activity.astimezone(self.timezone),
                    inactive_days,
                )
            )
        views.sort(
            key=lambda view: (
                -(view.inactive_days or 0),
                view.opportunity.company.casefold(),
                view.opportunity.role_title.casefold(),
                view.application.id or 0,
            )
        )
        return tuple(views[: self._limit(limit)])

    def active_application_views(
        self,
        actor: ActorContext,
        *,
        limit: int = 100,
    ) -> tuple[CareerApplicationView, ...]:
        self.authorization.require_read(actor)
        stale_by_id = {
            view.application.id: view
            for view in self.list_stale_applications(actor, limit=500)
        }
        views: list[CareerApplicationView] = []
        applications = tuple(self.repository.list_applications(
            statuses=_ACTIVE_APPLICATION_STATUSES,
            limit=self._limit(limit),
        ))
        activity_by_application = self.repository.latest_application_activity(
            tuple(
                application.id
                for application in applications
                if application.id is not None
            )
        )
        for application in applications:
            stale = stale_by_id.get(application.id)
            latest = activity_by_application.get(application.id)
            views.append(
                CareerApplicationView(
                    application,
                    self._get_opportunity(application.opportunity_id),
                    (
                        stale.last_activity_at
                        if stale is not None
                        else (
                            None
                            if latest is None
                            else latest.astimezone(self.timezone)
                        )
                    ),
                    None if stale is None else stale.inactive_days,
                )
            )
        return tuple(views)

    def application_views(
        self,
        actor: ActorContext,
        *,
        limit: int = 500,
    ) -> tuple[CareerApplicationView, ...]:
        """Return the complete application tracker, including terminal outcomes."""
        self.authorization.require_read(actor)
        applications = tuple(self.repository.list_applications(limit=self._limit(limit)))
        views = [
            CareerApplicationView(
                application,
                self._get_opportunity(application.opportunity_id),
            )
            for application in applications
        ]
        views.sort(
            key=lambda view: (
                -view.application.updated_at.timestamp(),
                view.opportunity.company.casefold(),
                view.opportunity.role_title.casefold(),
            )
        )
        return tuple(views)

    # Contacts and associations
    def create_contact(
        self,
        actor: ActorContext,
        *,
        name: str,
        contact_type: ContactType | str,
        company: str | None = None,
        role: str | None = None,
        email: str | None = None,
        phone: str | None = None,
        linkedin_url: str | None = None,
        notes: str = "",
        last_contact_at: datetime | None = None,
    ) -> CareerContact:
        self.authorization.require_mutation(actor)
        now = self._now()
        return self.repository.create_contact(
            CareerContact(
                name=name,
                contact_type=contact_type,
                company=company,
                role=role,
                email=email,
                phone=phone,
                linkedin_url=linkedin_url,
                notes=notes,
                last_contact_at=last_contact_at,
                created_at=now,
                updated_at=now,
            )
        )

    def get_contact(self, actor: ActorContext, contact_id: int) -> CareerContact:
        self.authorization.require_read(actor)
        return self._get_contact(contact_id)

    def update_contact(
        self, actor: ActorContext, contact_id: int, **changes: object
    ) -> CareerContact:
        self.authorization.require_mutation(actor)
        existing = self._get_contact(contact_id)
        self._validate_changes(
            changes,
            {
                "name",
                "company",
                "role",
                "email",
                "phone",
                "linkedin_url",
                "contact_type",
                "notes",
                "last_contact_at",
                "active",
            },
            "contact",
        )
        updated = replace(existing, **changes, updated_at=self._now())
        persisted = self.repository.update_contact(updated)
        if persisted is None:
            raise CareerNotFoundError(f"Contact {contact_id} was not found")
        return persisted

    def list_contacts(
        self,
        actor: ActorContext,
        *,
        active_only: bool | None = True,
        limit: int = 100,
    ) -> tuple[CareerContact, ...]:
        self.authorization.require_read(actor)
        return tuple(
            self.repository.list_contacts(
                active_only=active_only,
                limit=self._limit(limit),
            )
        )

    def associate_contact(
        self,
        actor: ActorContext,
        contact_id: int,
        *,
        relationship_type: ContactRelationship | str,
        opportunity_id: int | None = None,
        application_id: int | None = None,
        notes: str = "",
    ) -> CareerContactAssociation:
        self.authorization.require_mutation(actor)
        self._get_contact(contact_id)
        if opportunity_id is not None:
            self._get_opportunity(opportunity_id)
        if application_id is not None:
            self._get_application(application_id)
        now = self._now()
        return self.repository.create_contact_association(
            CareerContactAssociation(
                contact_id=contact_id,
                relationship_type=relationship_type,
                opportunity_id=opportunity_id,
                application_id=application_id,
                notes=notes,
                created_at=now,
            )
        )

    def list_contact_associations(
        self,
        actor: ActorContext,
        *,
        contact_id: int | None = None,
        opportunity_id: int | None = None,
        application_id: int | None = None,
        limit: int = 100,
    ) -> tuple[CareerContactAssociation, ...]:
        self.authorization.require_read(actor)
        return tuple(
            self.repository.list_contact_associations(
                contact_id=contact_id,
                opportunity_id=opportunity_id,
                application_id=application_id,
                limit=self._limit(limit),
            )
        )

    # Interviews and structured preparation metadata
    def schedule_interview(
        self,
        actor: ActorContext,
        application_id: int,
        *,
        interview_type: InterviewType | str,
        scheduled_at: datetime,
        duration_minutes: int | None = None,
        location_or_link: str | None = None,
        interviewer_contact_id: int | None = None,
        preparation_status: PreparationStatus | str = PreparationStatus.NOT_STARTED,
        preparation_notes: str = "",
    ) -> CareerInterview:
        self.authorization.require_mutation(actor)
        application = self._get_application(application_id)
        if application.status in _TERMINAL_APPLICATION_STATUSES:
            raise ValueError("A terminal application cannot schedule an interview")
        if interviewer_contact_id is not None:
            self._get_contact(interviewer_contact_id)
        now = self._now()
        interview = self.repository.create_interview(
            CareerInterview(
                application_id=application_id,
                interview_type=interview_type,
                scheduled_at=scheduled_at,
                duration_minutes=duration_minutes,
                location_or_link=location_or_link,
                interviewer_contact_id=interviewer_contact_id,
                status=InterviewStatus.SCHEDULED,
                preparation_status=preparation_status,
                preparation_notes=preparation_notes,
                created_at=now,
                updated_at=now,
            )
        )
        self.repository.append_application_event(
            CareerApplicationEvent(
                application_id=application_id,
                event_type=ApplicationEventType.INTERVIEW_SCHEDULED,
                occurred_at=now,
                created_at=now,
                note=f"Interview #{interview.id} scheduled",
            )
        )
        return interview

    def get_interview(
        self, actor: ActorContext, interview_id: int
    ) -> CareerInterview:
        self.authorization.require_read(actor)
        return self._get_interview(interview_id)

    def update_interview(
        self, actor: ActorContext, interview_id: int, **changes: object
    ) -> CareerInterview:
        self.authorization.require_mutation(actor)
        existing = self._get_interview(interview_id)
        self._validate_changes(
            changes,
            {
                "interview_type",
                "scheduled_at",
                "duration_minutes",
                "location_or_link",
                "interviewer_contact_id",
                "status",
                "preparation_status",
                "company_research",
                "role_research",
                "behavioral_stories",
                "technical_topics",
                "questions_to_ask",
                "logistics",
                "preparation_notes",
                "outcome_notes",
            },
            "interview",
        )
        if "interviewer_contact_id" in changes and changes["interviewer_contact_id"] is not None:
            self._get_contact(self._id(changes["interviewer_contact_id"], "contact_id"))
        updated = replace(existing, **changes, updated_at=self._now())
        persisted = self.repository.update_interview(updated)
        if persisted is None:
            raise CareerNotFoundError(f"Interview {interview_id} was not found")
        return persisted

    def reschedule_interview(
        self,
        actor: ActorContext,
        interview_id: int,
        scheduled_at: datetime,
        *,
        duration_minutes: int | None = None,
        note: str | None = None,
    ) -> CareerInterview:
        self.authorization.require_mutation(actor)
        existing = self._get_interview(interview_id)
        if existing.status is InterviewStatus.COMPLETED:
            raise ValueError("A completed interview cannot be rescheduled")
        now = self._now()
        updated = replace(
            existing,
            scheduled_at=scheduled_at,
            duration_minutes=(
                existing.duration_minutes
                if duration_minutes is None
                else duration_minutes
            ),
            status=InterviewStatus.SCHEDULED,
            updated_at=now,
        )
        persisted = self.repository.update_interview(updated)
        if persisted is None:
            raise CareerNotFoundError(f"Interview {interview_id} was not found")
        self.repository.append_application_event(
            CareerApplicationEvent(
                application_id=existing.application_id,
                event_type=ApplicationEventType.INTERVIEW_RESCHEDULED,
                occurred_at=now,
                created_at=now,
                note=note or f"Interview #{interview_id} rescheduled",
            )
        )
        return persisted

    def complete_interview(
        self,
        actor: ActorContext,
        interview_id: int,
        *,
        outcome_notes: str = "",
    ) -> CareerInterview:
        self.authorization.require_mutation(actor)
        existing = self._get_interview(interview_id)
        if existing.status is not InterviewStatus.SCHEDULED:
            raise ValueError("Only a scheduled interview can be completed")
        now = self._now()
        updated = replace(
            existing,
            status=InterviewStatus.COMPLETED,
            outcome_notes=outcome_notes,
            updated_at=now,
        )
        persisted = self.repository.update_interview(updated)
        if persisted is None:
            raise CareerNotFoundError(f"Interview {interview_id} was not found")
        self.repository.append_application_event(
            CareerApplicationEvent(
                application_id=existing.application_id,
                event_type=ApplicationEventType.INTERVIEW_COMPLETED,
                occurred_at=now,
                created_at=now,
                note=f"Interview #{interview_id} completed",
            )
        )
        return persisted

    def cancel_interview(
        self, actor: ActorContext, interview_id: int
    ) -> CareerInterview:
        return self.update_interview(
            actor,
            interview_id,
            status=InterviewStatus.CANCELLED,
        )

    def list_upcoming_interviews(
        self,
        actor: ActorContext,
        *,
        days: int = 180,
        limit: int = 100,
    ) -> tuple[CareerInterview, ...]:
        now = self._authorized_now(actor)
        return tuple(
            self.repository.list_interviews(
                statuses=(InterviewStatus.SCHEDULED,),
                start_at=now,
                end_at=now + timedelta(days=self._limit(days, maximum=366)),
                limit=self._limit(limit),
            )
        )

    def upcoming_interview_views(
        self,
        actor: ActorContext,
        *,
        days: int = 180,
        limit: int = 100,
    ) -> tuple[CareerInterviewView, ...]:
        interviews = self.list_upcoming_interviews(actor, days=days, limit=limit)
        return tuple(self._interview_view(interview) for interview in interviews)

    # Explicit follow-up commitments
    def create_followup(
        self,
        actor: ActorContext,
        *,
        title: str,
        due_at: datetime,
        application_id: int | None = None,
        contact_id: int | None = None,
        interview_id: int | None = None,
        notes: str = "",
    ) -> CareerFollowUp:
        self.authorization.require_mutation(actor)
        self._validate_followup_targets(
            application_id=application_id,
            contact_id=contact_id,
            interview_id=interview_id,
        )
        now = self._now()
        return self.repository.create_followup(
            CareerFollowUp(
                title=title,
                due_at=due_at,
                application_id=application_id,
                contact_id=contact_id,
                interview_id=interview_id,
                status=FollowUpStatus.PENDING,
                notes=notes,
                created_at=now,
                updated_at=now,
            )
        )

    def get_followup(self, actor: ActorContext, followup_id: int) -> CareerFollowUp:
        self.authorization.require_read(actor)
        return self._get_followup(followup_id)

    def list_actionable_followups(
        self,
        actor: ActorContext,
        *,
        limit: int = 100,
    ) -> tuple[CareerFollowUp, ...]:
        self.authorization.require_read(actor)
        return tuple(
            self.repository.list_followups(
                statuses=(FollowUpStatus.PENDING,),
                limit=self._limit(limit),
            )
        )

    def list_overdue_followups(
        self,
        actor: ActorContext,
        *,
        limit: int = 100,
    ) -> tuple[CareerFollowUp, ...]:
        now = self._authorized_now(actor)
        return tuple(
            self.repository.list_followups(
                statuses=(FollowUpStatus.PENDING,),
                due_end_at=now,
                limit=self._limit(limit),
            )
        )

    def list_due_today_followups(
        self,
        actor: ActorContext,
        *,
        limit: int = 100,
    ) -> tuple[CareerFollowUp, ...]:
        now = self._authorized_now(actor)
        today = now.astimezone(self.timezone).date()
        values = tuple(
            item
            for item in self.repository.list_followups(
                statuses=(FollowUpStatus.PENDING,),
                limit=500,
            )
            if item.due_at >= now
            and item.due_at.astimezone(self.timezone).date() == today
        )
        return values[: self._limit(limit)]

    def list_due_soon_followups(
        self,
        actor: ActorContext,
        *,
        days: int | None = None,
        limit: int = 100,
    ) -> tuple[CareerFollowUp, ...]:
        now = self._authorized_now(actor)
        resolved_days = (
            self.config.follow_up_due_soon_days
            if days is None
            else self._limit(days, maximum=90)
        )
        return tuple(
            self.repository.list_followups(
                statuses=(FollowUpStatus.PENDING,),
                due_start_at=now,
                due_end_at=now + timedelta(days=resolved_days),
                limit=self._limit(limit),
            )
        )

    def complete_followup(
        self, actor: ActorContext, followup_id: int
    ) -> CareerFollowUp:
        self.authorization.require_mutation(actor)
        existing = self._get_followup(followup_id)
        if existing.status is not FollowUpStatus.PENDING:
            raise ValueError("Only a pending follow-up can be completed")
        now = self._now()
        updated = replace(
            existing,
            status=FollowUpStatus.COMPLETED,
            completed_at=now,
            updated_at=now,
        )
        persisted = self.repository.update_followup(updated)
        if persisted is None:
            raise CareerNotFoundError(f"Follow-up {followup_id} was not found")
        if existing.application_id is not None:
            self.repository.append_application_event(
                CareerApplicationEvent(
                    application_id=existing.application_id,
                    event_type=ApplicationEventType.FOLLOW_UP_COMPLETED,
                    occurred_at=now,
                    created_at=now,
                    note=f"Follow-up #{followup_id} completed",
                )
            )
        return persisted

    def cancel_followup(
        self, actor: ActorContext, followup_id: int
    ) -> CareerFollowUp:
        self.authorization.require_mutation(actor)
        existing = self._get_followup(followup_id)
        if existing.status is not FollowUpStatus.PENDING:
            raise ValueError("Only a pending follow-up can be cancelled")
        updated = replace(
            existing,
            status=FollowUpStatus.CANCELLED,
            completed_at=None,
            updated_at=self._now(),
        )
        persisted = self.repository.update_followup(updated)
        if persisted is None:
            raise CareerNotFoundError(f"Follow-up {followup_id} was not found")
        return persisted

    # Aggregates and deterministic priorities
    def career_priorities(
        self,
        actor: ActorContext,
        *,
        limit: int | None = None,
    ) -> tuple[CareerPriority, ...]:
        now = self._authorized_now(actor)
        applications = tuple(
            self.repository.list_applications(
                statuses=_ACTIVE_APPLICATION_STATUSES,
                limit=500,
            )
        )
        persisted_activity = self.repository.latest_application_activity(
            tuple(
                application.id
                for application in applications
                if application.id is not None
            )
        )
        latest = {
            application.id: persisted_activity.get(
                application.id,
                application.created_at,
            )
            for application in applications
            if application.id is not None
        }
        return self.priority_engine.rank(
            opportunities=tuple(
                self.repository.list_opportunities(
                    statuses=_OPEN_OPPORTUNITY_STATUSES,
                    limit=500,
                )
            ),
            applications=applications,
            interviews=tuple(
                self.repository.list_interviews(
                    statuses=(InterviewStatus.SCHEDULED,),
                    start_at=now,
                    end_at=now + timedelta(days=366),
                    limit=500,
                )
            ),
            followups=tuple(
                self.repository.list_followups(
                    statuses=(FollowUpStatus.PENDING,),
                    limit=500,
                )
            ),
            contacts=tuple(
                self.repository.list_contacts(active_only=True, limit=500)
            ),
            latest_activity_by_application=latest,
            now=now,
            timezone=self.timezone,
            limit=(
                self.config.priority_limit
                if limit is None
                else self._limit(limit, maximum=50)
            ),
        )

    def overview(
        self,
        actor: ActorContext,
        *,
        application_limit: int = 500,
    ) -> CareerOverview:
        now = self._authorized_now(actor)
        applications = self.active_application_views(
            actor,
            limit=self._limit(application_limit),
        )
        interviews = self.upcoming_interview_views(actor, limit=1)
        overdue = self.list_overdue_followups(actor, limit=500)
        return CareerOverview(
            generated_at=now.astimezone(self.timezone),
            timezone_name=self.timezone_name,
            active_applications=applications,
            next_interview=interviews[0] if interviews else None,
            overdue_followup_count=len(overdue),
            top_priorities=self.career_priorities(actor, limit=3),
        )

    # Internal helpers
    def _interview_view(self, interview: CareerInterview) -> CareerInterviewView:
        application = self._get_application(interview.application_id)
        interviewer = (
            None
            if interview.interviewer_contact_id is None
            else self._get_contact(interview.interviewer_contact_id)
        )
        return CareerInterviewView(
            interview,
            application,
            self._get_opportunity(application.opportunity_id),
            interviewer,
        )

    def _validate_application_artifacts(
        self,
        resume_artifact_id: int | None,
        cover_letter_artifact_id: int | None,
    ) -> None:
        if resume_artifact_id is not None:
            artifact = self._get_artifact(resume_artifact_id)
            if artifact.artifact_type is not ArtifactType.RESUME:
                raise ValueError("resume_artifact_id must reference resume metadata")
        if cover_letter_artifact_id is not None:
            artifact = self._get_artifact(cover_letter_artifact_id)
            if artifact.artifact_type is not ArtifactType.COVER_LETTER:
                raise ValueError(
                    "cover_letter_artifact_id must reference cover-letter metadata"
                )

    def _validate_followup_targets(
        self,
        *,
        application_id: int | None,
        contact_id: int | None,
        interview_id: int | None,
    ) -> None:
        application = (
            None if application_id is None else self._get_application(application_id)
        )
        if contact_id is not None:
            self._get_contact(contact_id)
        if interview_id is not None:
            interview = self._get_interview(interview_id)
            if application is not None and interview.application_id != application.id:
                raise ValueError(
                    "The interview does not belong to the selected application"
                )

    def _event(
        self,
        existing: CareerApplication,
        event_type: ApplicationEventType,
        target: ApplicationStatus,
        now: datetime,
        note: str | None,
    ) -> CareerApplicationEvent:
        return CareerApplicationEvent(
            application_id=self._id(existing.id, "application_id"),
            event_type=event_type,
            from_status=existing.status,
            to_status=target,
            occurred_at=now,
            note=note,
            created_at=now,
        )

    def _get_opportunity(self, value: object) -> CareerOpportunity:
        identifier = self._id(value, "opportunity_id")
        item = self.repository.get_opportunity(identifier)
        if item is None:
            raise CareerNotFoundError(f"Opportunity {identifier} was not found")
        return item

    def _get_application(self, value: object) -> CareerApplication:
        identifier = self._id(value, "application_id")
        item = self.repository.get_application(identifier)
        if item is None:
            raise CareerNotFoundError(f"Application {identifier} was not found")
        return item

    def _get_artifact(self, value: object) -> CareerArtifact:
        identifier = self._id(value, "artifact_id")
        item = self.repository.get_artifact(identifier)
        if item is None:
            raise CareerNotFoundError(f"Artifact {identifier} was not found")
        return item

    def _get_contact(self, value: object) -> CareerContact:
        identifier = self._id(value, "contact_id")
        item = self.repository.get_contact(identifier)
        if item is None:
            raise CareerNotFoundError(f"Contact {identifier} was not found")
        return item

    def _get_interview(self, value: object) -> CareerInterview:
        identifier = self._id(value, "interview_id")
        item = self.repository.get_interview(identifier)
        if item is None:
            raise CareerNotFoundError(f"Interview {identifier} was not found")
        return item

    def _get_followup(self, value: object) -> CareerFollowUp:
        identifier = self._id(value, "followup_id")
        item = self.repository.get_followup(identifier)
        if item is None:
            raise CareerNotFoundError(f"Follow-up {identifier} was not found")
        return item

    def _now(self) -> datetime:
        value = self.clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Career clock must return a timezone-aware datetime")
        return value.astimezone(UTC)

    def _authorized_now(self, actor: ActorContext) -> datetime:
        self.authorization.require_read(actor)
        return self._now()

    @staticmethod
    def _id(value: object, field_name: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{field_name} must be a positive integer")
        return value

    @classmethod
    def _limit(cls, value: object, maximum: int = 1000) -> int:
        resolved = cls._id(value, "limit")
        if resolved > maximum:
            raise ValueError(f"limit must not exceed {maximum}")
        return resolved

    @staticmethod
    def _validate_changes(
        changes: dict[str, object],
        allowed: set[str],
        label: str,
    ) -> None:
        if not changes:
            raise ValueError(f"At least one {label} field must be updated")
        unknown = sorted(set(changes) - allowed)
        if unknown:
            raise ValueError(
                f"Unsupported {label} field(s): {', '.join(unknown)}"
            )


def _enum(enum_type: type[EnumType], value: EnumType | str) -> EnumType:
    if isinstance(value, enum_type):
        return value
    normalized = str(value).strip().casefold().replace("-", "_").replace(" ", "_")
    try:
        return enum_type(normalized)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in enum_type)
        raise ValueError(f"Expected one of: {allowed}") from exc


def _transition_event_type(status: ApplicationStatus) -> ApplicationEventType:
    mapping = {
        ApplicationStatus.OFFER: ApplicationEventType.OFFER_RECEIVED,
        ApplicationStatus.REJECTED: ApplicationEventType.REJECTION_RECEIVED,
        ApplicationStatus.WITHDRAWN: ApplicationEventType.WITHDRAWN,
    }
    return mapping.get(status, ApplicationEventType.STATUS_CHANGED)


__all__ = [
    "CareerApplicationService",
    "CareerApplicationView",
    "CareerInterviewView",
    "CareerNotFoundError",
    "CareerOverview",
]
