from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import TypeVar


class EventType(StrEnum):
    GBM = "gbm"
    SOCIAL = "social"
    WORKSHOP = "workshop"
    VOLUNTEER = "volunteer"
    FUNDRAISER = "fundraiser"
    ALUMNI_PANEL = "alumni_panel"
    FACULTY_PANEL = "faculty_panel"
    CAREER_EVENT = "career_event"
    CONVENTION = "convention"
    OTHER = "other"


class EventStatus(StrEnum):
    IDEA = "idea"
    PLANNING = "planning"
    CONFIRMED = "confirmed"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class TaskStatus(StrEnum):
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    DONE = "done"
    CANCELLED = "cancelled"


class TaskPriority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class ContactCategory(StrEnum):
    SPEAKER = "speaker"
    ALUMNI = "alumni"
    FACULTY = "faculty"
    SPONSOR = "sponsor"
    CAMPUS_PARTNER = "campus_partner"
    VOLUNTEER_PARTNER = "volunteer_partner"
    SHPE_OFFICER = "shpe_officer"
    OTHER = "other"


EnumType = TypeVar("EnumType", bound=StrEnum)


def utc_now() -> datetime:
    return datetime.now(UTC)


def _as_utc(value: datetime, field_name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")
    return value.astimezone(UTC)


def _optional_utc(value: datetime | None, field_name: str) -> datetime | None:
    return None if value is None else _as_utc(value, field_name)


def _coerce_enum(enum_type: type[EnumType], value: EnumType | str) -> EnumType:
    if isinstance(value, enum_type):
        return value
    normalized = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    try:
        return enum_type(normalized)
    except ValueError as exc:
        allowed = ", ".join(member.value for member in enum_type)
        raise ValueError(
            f"Invalid {enum_type.__name__} {value!r}; expected one of: {allowed}"
        ) from exc


def _required_text(value: str, field_name: str) -> str:
    normalized = " ".join(value.split()).strip()
    if not normalized:
        raise ValueError(f"{field_name} cannot be empty")
    return normalized


def _optional_id(value: int | None, field_name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or value < 1:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


@dataclass(frozen=True, slots=True)
class ShpeEvent:
    name: str
    starts_at: datetime
    ends_at: datetime
    event_type: EventType | str = EventType.OTHER
    status: EventStatus | str = EventStatus.PLANNING
    location: str = ""
    description: str = ""
    notes: str = ""
    expected_attendance: int | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _optional_id(self.id, "id"))
        object.__setattr__(self, "name", _required_text(self.name, "name"))
        object.__setattr__(self, "event_type", _coerce_enum(EventType, self.event_type))
        object.__setattr__(self, "status", _coerce_enum(EventStatus, self.status))
        object.__setattr__(self, "location", " ".join(self.location.split()).strip())
        object.__setattr__(self, "description", self.description.strip())
        object.__setattr__(self, "notes", self.notes.strip())
        starts_at = _as_utc(self.starts_at, "starts_at")
        ends_at = _as_utc(self.ends_at, "ends_at")
        created_at = _as_utc(self.created_at, "created_at")
        updated_at = _as_utc(self.updated_at, "updated_at")
        if ends_at <= starts_at:
            raise ValueError("ends_at must be after starts_at")
        if updated_at < created_at:
            raise ValueError("updated_at cannot be before created_at")
        if self.expected_attendance is not None and (
            isinstance(self.expected_attendance, bool)
            or self.expected_attendance < 0
        ):
            raise ValueError("expected_attendance must be zero or a positive integer")
        object.__setattr__(self, "starts_at", starts_at)
        object.__setattr__(self, "ends_at", ends_at)
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "updated_at", updated_at)


@dataclass(frozen=True, slots=True)
class ShpeContact:
    name: str
    organization: str = ""
    category: ContactCategory | str = ContactCategory.OTHER
    role: str = ""
    email: str = ""
    phone: str = ""
    notes: str = ""
    active: bool = True
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _optional_id(self.id, "id"))
        object.__setattr__(self, "name", _required_text(self.name, "name"))
        object.__setattr__(
            self, "organization", " ".join(self.organization.split()).strip()
        )
        object.__setattr__(
            self, "category", _coerce_enum(ContactCategory, self.category)
        )
        object.__setattr__(self, "role", " ".join(self.role.split()).strip())
        object.__setattr__(self, "email", self.email.strip())
        object.__setattr__(self, "phone", self.phone.strip())
        object.__setattr__(self, "notes", self.notes.strip())
        object.__setattr__(self, "active", bool(self.active))
        created_at = _as_utc(self.created_at, "created_at")
        updated_at = _as_utc(self.updated_at, "updated_at")
        if updated_at < created_at:
            raise ValueError("updated_at cannot be before created_at")
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "updated_at", updated_at)


@dataclass(frozen=True, slots=True)
class ShpeTask:
    title: str
    description: str = ""
    event_id: int | None = None
    owner: str = ""
    owner_contact_id: int | None = None
    due_at: datetime | None = None
    status: TaskStatus | str = TaskStatus.TODO
    priority: TaskPriority | str = TaskPriority.NORMAL
    template_key: str | None = None
    completed_at: datetime | None = None
    notes: str = ""
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _optional_id(self.id, "id"))
        object.__setattr__(self, "event_id", _optional_id(self.event_id, "event_id"))
        object.__setattr__(
            self,
            "owner_contact_id",
            _optional_id(self.owner_contact_id, "owner_contact_id"),
        )
        object.__setattr__(self, "title", _required_text(self.title, "title"))
        object.__setattr__(self, "description", self.description.strip())
        object.__setattr__(self, "owner", " ".join(self.owner.split()).strip())
        object.__setattr__(self, "status", _coerce_enum(TaskStatus, self.status))
        object.__setattr__(self, "priority", _coerce_enum(TaskPriority, self.priority))
        template_key = (self.template_key or "").strip() or None
        object.__setattr__(self, "template_key", template_key)
        object.__setattr__(self, "notes", self.notes.strip())
        object.__setattr__(self, "due_at", _optional_utc(self.due_at, "due_at"))
        object.__setattr__(
            self,
            "completed_at",
            _optional_utc(self.completed_at, "completed_at"),
        )
        created_at = _as_utc(self.created_at, "created_at")
        updated_at = _as_utc(self.updated_at, "updated_at")
        if updated_at < created_at:
            raise ValueError("updated_at cannot be before created_at")
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "updated_at", updated_at)


__all__ = [
    "ContactCategory",
    "EventStatus",
    "EventType",
    "ShpeContact",
    "ShpeEvent",
    "ShpeTask",
    "TaskPriority",
    "TaskStatus",
    "utc_now",
]
