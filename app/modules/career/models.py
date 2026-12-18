from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import TypeVar


class OpportunityType(StrEnum):
    INTERNSHIP = "internship"
    FULL_TIME = "full_time"
    PART_TIME = "part_time"
    RESEARCH = "research"
    FELLOWSHIP = "fellowship"
    SCHOLARSHIP = "scholarship"
    NETWORKING_OPPORTUNITY = "networking_opportunity"
    OTHER = "other"


class WorkMode(StrEnum):
    ON_SITE = "on_site"
    HYBRID = "hybrid"
    REMOTE = "remote"
    FLEXIBLE = "flexible"
    OTHER = "other"


class InterestLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class OpportunityStatus(StrEnum):
    INTERESTED = "interested"
    RESEARCHING = "researching"
    PREPARING = "preparing"
    APPLIED = "applied"
    CLOSED = "closed"
    NO_LONGER_INTERESTED = "no_longer_interested"


class ApplicationStatus(StrEnum):
    """The single canonical application lifecycle and visible pipeline stage."""

    PREPARING = "preparing"
    SUBMITTED = "submitted"
    RECRUITER_SCREEN = "recruiter_screen"
    INTERVIEW = "interview"
    TECHNICAL_INTERVIEW = "technical_interview"
    FINAL_ROUND = "final_round"
    OFFER = "offer"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"
    GHOSTED = "ghosted"
    CLOSED = "closed"


ACTIVE_APPLICATION_STATUSES = frozenset(
    {
        ApplicationStatus.PREPARING,
        ApplicationStatus.SUBMITTED,
        ApplicationStatus.RECRUITER_SCREEN,
        ApplicationStatus.INTERVIEW,
        ApplicationStatus.TECHNICAL_INTERVIEW,
        ApplicationStatus.FINAL_ROUND,
        ApplicationStatus.OFFER,
    }
)
TERMINAL_APPLICATION_STATUSES = frozenset(ApplicationStatus) - ACTIVE_APPLICATION_STATUSES


class ApplicationEventType(StrEnum):
    STARTED = "started"
    SUBMITTED = "submitted"
    STATUS_CHANGED = "status_changed"
    RECRUITER_CONTACTED = "recruiter_contacted"
    INTERVIEW_SCHEDULED = "interview_scheduled"
    INTERVIEW_RESCHEDULED = "interview_rescheduled"
    INTERVIEW_COMPLETED = "interview_completed"
    FOLLOW_UP_COMPLETED = "follow_up_completed"
    OFFER_RECEIVED = "offer_received"
    REJECTION_RECEIVED = "rejection_received"
    WITHDRAWN = "withdrawn"


class ContactType(StrEnum):
    RECRUITER = "recruiter"
    INTERVIEWER = "interviewer"
    EMPLOYEE = "employee"
    ALUMNI = "alumni"
    MENTOR = "mentor"
    PROFESSOR = "professor"
    HIRING_MANAGER = "hiring_manager"
    NETWORKING_CONTACT = "networking_contact"
    OTHER = "other"


class ContactRelationship(StrEnum):
    RECRUITER = "recruiter"
    INTERVIEWER = "interviewer"
    REFERRER = "referrer"
    HIRING_MANAGER = "hiring_manager"
    EMPLOYEE = "employee"
    ALUMNI = "alumni"
    MENTOR = "mentor"
    OTHER = "other"


class InterviewType(StrEnum):
    RECRUITER_SCREEN = "recruiter_screen"
    BEHAVIORAL = "behavioral"
    TECHNICAL = "technical"
    CASE = "case"
    PANEL = "panel"
    FINAL = "final"
    NETWORKING = "networking"
    OTHER = "other"


class InterviewStatus(StrEnum):
    SCHEDULED = "scheduled"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class PreparationStatus(StrEnum):
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    READY = "ready"


class FollowUpStatus(StrEnum):
    PENDING = "pending"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class ArtifactType(StrEnum):
    RESUME = "resume"
    COVER_LETTER = "cover_letter"
    PORTFOLIO = "portfolio"
    TRANSCRIPT = "transcript"
    OTHER = "other"


EnumType = TypeVar("EnumType", bound=StrEnum)


def utc_now() -> datetime:
    return datetime.now(UTC)


def _required_text(value: object, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text")
    normalized = " ".join(value.split()).strip()
    if not normalized:
        raise ValueError(f"{field_name} cannot be empty")
    return normalized


def _optional_text(value: object | None, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text or null")
    normalized = " ".join(value.split()).strip()
    return normalized or None


def _notes(value: object, field_name: str = "notes") -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text")
    return value.strip()


def _positive_id(value: int | None, field_name: str = "id") -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _required_id(value: int | None, field_name: str) -> int:
    normalized = _positive_id(value, field_name)
    if normalized is None:
        raise ValueError(f"{field_name} is required")
    return normalized


def _as_utc(value: datetime, field_name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be a timezone-aware datetime")
    return value.astimezone(UTC)


def _optional_utc(value: datetime | None, field_name: str) -> datetime | None:
    return None if value is None else _as_utc(value, field_name)


def _optional_date(value: date | None, field_name: str) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError(f"{field_name} must be a date")
    return value


def _coerce_enum(enum_type: type[EnumType], value: EnumType | str) -> EnumType:
    if isinstance(value, enum_type):
        return value
    normalized = str(value).strip().casefold().replace("-", "_").replace(" ", "_")
    try:
        return enum_type(normalized)
    except ValueError as exc:
        allowed = ", ".join(member.value for member in enum_type)
        raise ValueError(
            f"Invalid {enum_type.__name__} {value!r}; expected one of: {allowed}"
        ) from exc


def _optional_enum(
    enum_type: type[EnumType], value: EnumType | str | None
) -> EnumType | None:
    return None if value is None else _coerce_enum(enum_type, value)


def _timestamps(created_at: datetime, updated_at: datetime) -> tuple[datetime, datetime]:
    created = _as_utc(created_at, "created_at")
    updated = _as_utc(updated_at, "updated_at")
    if updated < created:
        raise ValueError("updated_at cannot be before created_at")
    return created, updated


@dataclass(frozen=True, slots=True)
class CareerOpportunity:
    company: str
    role_title: str
    source: str
    opportunity_type: OpportunityType | str = OpportunityType.OTHER
    location: str | None = None
    work_mode: WorkMode | str | None = None
    source_url: str | None = None
    external_reference: str | None = None
    compensation_notes: str = ""
    description_notes: str = ""
    deadline: date | None = None
    interest_level: InterestLevel | str = InterestLevel.MEDIUM
    status: OpportunityStatus | str = OpportunityStatus.INTERESTED
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(self, "company", _required_text(self.company, "company"))
        object.__setattr__(
            self, "role_title", _required_text(self.role_title, "role_title")
        )
        object.__setattr__(self, "source", _required_text(self.source, "source"))
        object.__setattr__(
            self, "opportunity_type", _coerce_enum(OpportunityType, self.opportunity_type)
        )
        object.__setattr__(self, "location", _optional_text(self.location, "location"))
        object.__setattr__(self, "work_mode", _optional_enum(WorkMode, self.work_mode))
        object.__setattr__(
            self, "source_url", _optional_text(self.source_url, "source_url")
        )
        object.__setattr__(
            self,
            "external_reference",
            _optional_text(self.external_reference, "external_reference"),
        )
        object.__setattr__(
            self,
            "compensation_notes",
            _notes(self.compensation_notes, "compensation_notes"),
        )
        object.__setattr__(
            self,
            "description_notes",
            _notes(self.description_notes, "description_notes"),
        )
        object.__setattr__(self, "deadline", _optional_date(self.deadline, "deadline"))
        object.__setattr__(
            self, "interest_level", _coerce_enum(InterestLevel, self.interest_level)
        )
        object.__setattr__(self, "status", _coerce_enum(OpportunityStatus, self.status))
        created, updated = _timestamps(self.created_at, self.updated_at)
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "updated_at", updated)


@dataclass(frozen=True, slots=True)
class CareerArtifact:
    artifact_type: ArtifactType | str
    label: str
    version: str
    file_reference: str | None = None
    notes: str = ""
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(
            self, "artifact_type", _coerce_enum(ArtifactType, self.artifact_type)
        )
        object.__setattr__(self, "label", _required_text(self.label, "label"))
        object.__setattr__(self, "version", _required_text(self.version, "version"))
        object.__setattr__(
            self,
            "file_reference",
            _optional_text(self.file_reference, "file_reference"),
        )
        object.__setattr__(self, "notes", _notes(self.notes))
        created, updated = _timestamps(self.created_at, self.updated_at)
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "updated_at", updated)


@dataclass(frozen=True, slots=True)
class CareerApplication:
    opportunity_id: int
    status: ApplicationStatus | str = ApplicationStatus.PREPARING
    applied_at: datetime | None = None
    next_action: str | None = None
    next_action_due_at: datetime | None = None
    resume_artifact_id: int | None = None
    cover_letter_artifact_id: int | None = None
    notes: str = ""
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(
            self, "opportunity_id", _required_id(self.opportunity_id, "opportunity_id")
        )
        object.__setattr__(self, "status", _coerce_enum(ApplicationStatus, self.status))
        object.__setattr__(self, "applied_at", _optional_utc(self.applied_at, "applied_at"))
        next_action = _optional_text(self.next_action, "next_action")
        next_due = _optional_utc(self.next_action_due_at, "next_action_due_at")
        if next_due is not None and next_action is None:
            raise ValueError("next_action_due_at requires next_action")
        object.__setattr__(self, "next_action", next_action)
        object.__setattr__(self, "next_action_due_at", next_due)
        object.__setattr__(
            self,
            "resume_artifact_id",
            _positive_id(self.resume_artifact_id, "resume_artifact_id"),
        )
        object.__setattr__(
            self,
            "cover_letter_artifact_id",
            _positive_id(self.cover_letter_artifact_id, "cover_letter_artifact_id"),
        )
        object.__setattr__(self, "notes", _notes(self.notes))
        created, updated = _timestamps(self.created_at, self.updated_at)
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "updated_at", updated)


@dataclass(frozen=True, slots=True)
class CareerApplicationEvent:
    application_id: int
    event_type: ApplicationEventType | str
    occurred_at: datetime
    from_status: ApplicationStatus | str | None = None
    to_status: ApplicationStatus | str | None = None
    note: str | None = None
    created_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(
            self, "application_id", _required_id(self.application_id, "application_id")
        )
        event_type = _coerce_enum(ApplicationEventType, self.event_type)
        from_status = _optional_enum(ApplicationStatus, self.from_status)
        to_status = _optional_enum(ApplicationStatus, self.to_status)
        if from_status is not None and from_status is to_status:
            raise ValueError("from_status and to_status must differ")
        if event_type is ApplicationEventType.STATUS_CHANGED and (
            from_status is None or to_status is None
        ):
            raise ValueError("status_changed events require from_status and to_status")
        object.__setattr__(self, "event_type", event_type)
        object.__setattr__(self, "from_status", from_status)
        object.__setattr__(self, "to_status", to_status)
        object.__setattr__(self, "occurred_at", _as_utc(self.occurred_at, "occurred_at"))
        object.__setattr__(self, "note", _optional_text(self.note, "note"))
        object.__setattr__(self, "created_at", _as_utc(self.created_at, "created_at"))


@dataclass(frozen=True, slots=True)
class CareerContact:
    name: str
    company: str | None = None
    role: str | None = None
    email: str | None = None
    phone: str | None = None
    linkedin_url: str | None = None
    contact_type: ContactType | str = ContactType.OTHER
    notes: str = ""
    last_contact_at: datetime | None = None
    active: bool = True
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(self, "name", _required_text(self.name, "name"))
        for field_name in ("company", "role", "email", "phone", "linkedin_url"):
            object.__setattr__(
                self, field_name, _optional_text(getattr(self, field_name), field_name)
            )
        object.__setattr__(
            self, "contact_type", _coerce_enum(ContactType, self.contact_type)
        )
        object.__setattr__(self, "notes", _notes(self.notes))
        object.__setattr__(
            self,
            "last_contact_at",
            _optional_utc(self.last_contact_at, "last_contact_at"),
        )
        if not isinstance(self.active, bool):
            raise ValueError("active must be true or false")
        created, updated = _timestamps(self.created_at, self.updated_at)
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "updated_at", updated)


@dataclass(frozen=True, slots=True)
class CareerContactAssociation:
    contact_id: int
    relationship_type: ContactRelationship | str = ContactRelationship.OTHER
    opportunity_id: int | None = None
    application_id: int | None = None
    notes: str = ""
    created_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(self, "contact_id", _required_id(self.contact_id, "contact_id"))
        opportunity_id = _positive_id(self.opportunity_id, "opportunity_id")
        application_id = _positive_id(self.application_id, "application_id")
        if (opportunity_id is None) == (application_id is None):
            raise ValueError(
                "A contact association must target exactly one opportunity or application"
            )
        object.__setattr__(self, "opportunity_id", opportunity_id)
        object.__setattr__(self, "application_id", application_id)
        object.__setattr__(
            self,
            "relationship_type",
            _coerce_enum(ContactRelationship, self.relationship_type),
        )
        object.__setattr__(self, "notes", _notes(self.notes))
        object.__setattr__(self, "created_at", _as_utc(self.created_at, "created_at"))


@dataclass(frozen=True, slots=True)
class CareerInterview:
    application_id: int
    interview_type: InterviewType | str
    scheduled_at: datetime
    duration_minutes: int | None = None
    location_or_link: str | None = None
    interviewer_contact_id: int | None = None
    status: InterviewStatus | str = InterviewStatus.SCHEDULED
    preparation_status: PreparationStatus | str = PreparationStatus.NOT_STARTED
    company_research: str = ""
    role_research: str = ""
    behavioral_stories: str = ""
    technical_topics: str = ""
    questions_to_ask: str = ""
    logistics: str = ""
    preparation_notes: str = ""
    outcome_notes: str = ""
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(
            self, "application_id", _required_id(self.application_id, "application_id")
        )
        object.__setattr__(
            self, "interview_type", _coerce_enum(InterviewType, self.interview_type)
        )
        object.__setattr__(
            self, "scheduled_at", _as_utc(self.scheduled_at, "scheduled_at")
        )
        if self.duration_minutes is not None and (
            isinstance(self.duration_minutes, bool)
            or not isinstance(self.duration_minutes, int)
            or not 1 <= self.duration_minutes <= 24 * 60
        ):
            raise ValueError("duration_minutes must be from 1 to 1440 or null")
        object.__setattr__(
            self,
            "location_or_link",
            _optional_text(self.location_or_link, "location_or_link"),
        )
        object.__setattr__(
            self,
            "interviewer_contact_id",
            _positive_id(self.interviewer_contact_id, "interviewer_contact_id"),
        )
        object.__setattr__(self, "status", _coerce_enum(InterviewStatus, self.status))
        object.__setattr__(
            self,
            "preparation_status",
            _coerce_enum(PreparationStatus, self.preparation_status),
        )
        for field_name in (
            "company_research",
            "role_research",
            "behavioral_stories",
            "technical_topics",
            "questions_to_ask",
            "logistics",
            "preparation_notes",
            "outcome_notes",
        ):
            object.__setattr__(self, field_name, _notes(getattr(self, field_name), field_name))
        created, updated = _timestamps(self.created_at, self.updated_at)
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "updated_at", updated)


@dataclass(frozen=True, slots=True)
class CareerFollowUp:
    title: str
    due_at: datetime
    application_id: int | None = None
    contact_id: int | None = None
    interview_id: int | None = None
    status: FollowUpStatus | str = FollowUpStatus.PENDING
    completed_at: datetime | None = None
    notes: str = ""
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(self, "title", _required_text(self.title, "title"))
        object.__setattr__(self, "due_at", _as_utc(self.due_at, "due_at"))
        for field_name in ("application_id", "contact_id", "interview_id"):
            object.__setattr__(
                self, field_name, _positive_id(getattr(self, field_name), field_name)
            )
        status = _coerce_enum(FollowUpStatus, self.status)
        completed_at = _optional_utc(self.completed_at, "completed_at")
        if (status is FollowUpStatus.COMPLETED) != (completed_at is not None):
            raise ValueError("completed follow-ups require completed_at exclusively")
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "completed_at", completed_at)
        object.__setattr__(self, "notes", _notes(self.notes))
        created, updated = _timestamps(self.created_at, self.updated_at)
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "updated_at", updated)


__all__ = [
    "ACTIVE_APPLICATION_STATUSES",
    "ApplicationEventType",
    "ApplicationStatus",
    "ArtifactType",
    "CareerApplication",
    "CareerApplicationEvent",
    "CareerArtifact",
    "CareerContact",
    "CareerContactAssociation",
    "CareerFollowUp",
    "CareerInterview",
    "CareerOpportunity",
    "ContactRelationship",
    "ContactType",
    "FollowUpStatus",
    "InterestLevel",
    "InterviewStatus",
    "InterviewType",
    "OpportunityStatus",
    "OpportunityType",
    "PreparationStatus",
    "TERMINAL_APPLICATION_STATUSES",
    "WorkMode",
    "utc_now",
]
