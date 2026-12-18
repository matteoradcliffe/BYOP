from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import TypeVar


class AssignmentStatus(StrEnum):
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    SUBMITTED = "submitted"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class AssignmentPriority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class ExamStatus(StrEnum):
    PLANNED = "planned"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class CertificationStatus(StrEnum):
    PLANNED = "planned"
    STUDYING = "studying"
    SCHEDULED = "scheduled"
    PASSED = "passed"
    PAUSED = "paused"
    CANCELLED = "cancelled"


class MasteryLevel(StrEnum):
    NOT_STARTED = "not_started"
    LEARNING = "learning"
    PRACTICING = "practicing"
    COMFORTABLE = "comfortable"
    MASTERED = "mastered"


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


def _optional_text(value: object | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("optional text values must be text or null")
    normalized = " ".join(value.split()).strip()
    return normalized or None


def _notes(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("notes and descriptions must be text")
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
        raise ValueError(f"{field_name} must be a positive integer")
    return normalized


def _as_utc(value: datetime, field_name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be a timezone-aware datetime")
    return value.astimezone(UTC)


def _optional_utc(value: datetime | None, field_name: str) -> datetime | None:
    return None if value is None else _as_utc(value, field_name)


def _date(value: date | None, field_name: str) -> date | None:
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
        allowed = ", ".join(item.value for item in enum_type)
        raise ValueError(
            f"Invalid {enum_type.__name__} {value!r}; expected one of: {allowed}"
        ) from exc


def _bounded_int(
    value: int | None,
    field_name: str,
    *,
    minimum: int,
    maximum: int,
) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{field_name} must be an integer from {minimum} to {maximum}")
    return value


def _required_bounded_int(
    value: int | None,
    field_name: str,
    *,
    minimum: int,
    maximum: int,
) -> int:
    normalized = _bounded_int(
        value,
        field_name,
        minimum=minimum,
        maximum=maximum,
    )
    if normalized is None:
        raise ValueError(f"{field_name} must be an integer from {minimum} to {maximum}")
    return normalized


def _minutes(value: int | None, field_name: str, *, allow_zero: bool = False) -> int | None:
    if value is None:
        return None
    minimum = 0 if allow_zero else 1
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        qualifier = "non-negative" if allow_zero else "positive"
        raise ValueError(f"{field_name} must be a {qualifier} integer")
    return value


def _required_minutes(value: int | None, field_name: str) -> int:
    normalized = _minutes(value, field_name)
    if normalized is None:
        raise ValueError(f"{field_name} must be a positive integer")
    return normalized


def _weight(value: float | int | None) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("weight must be a positive number or null")
    normalized = float(value)
    if not math.isfinite(normalized) or normalized <= 0:
        raise ValueError("weight must be a finite positive number")
    return normalized


@dataclass(frozen=True, slots=True)
class Course:
    code: str
    name: str
    term: str
    instructor: str | None = None
    location: str | None = None
    importance: int = 3
    notes: str = ""
    active: bool = True
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(self, "code", _required_text(self.code, "code"))
        object.__setattr__(self, "name", _required_text(self.name, "name"))
        object.__setattr__(self, "term", _required_text(self.term, "term"))
        object.__setattr__(self, "instructor", _optional_text(self.instructor))
        object.__setattr__(self, "location", _optional_text(self.location))
        object.__setattr__(
            self,
            "importance",
            _required_bounded_int(
                self.importance, "importance", minimum=1, maximum=5
            ),
        )
        if not isinstance(self.active, bool):
            raise ValueError("active must be true or false")
        object.__setattr__(self, "notes", _notes(self.notes))
        created_at = _as_utc(self.created_at, "created_at")
        updated_at = _as_utc(self.updated_at, "updated_at")
        if updated_at < created_at:
            raise ValueError("updated_at cannot be before created_at")
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "updated_at", updated_at)


@dataclass(frozen=True, slots=True)
class Assignment:
    course_id: int
    title: str
    due_at: datetime | None = None
    due_date: date | None = None
    description: str = ""
    status: AssignmentStatus | str = AssignmentStatus.NOT_STARTED
    priority: AssignmentPriority | str = AssignmentPriority.NORMAL
    estimated_minutes: int | None = None
    actual_minutes: int | None = None
    grade: str | None = None
    notes: str = ""
    completed_at: datetime | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(
            self, "course_id", _required_id(self.course_id, "course_id")
        )
        object.__setattr__(self, "title", _required_text(self.title, "title"))
        object.__setattr__(self, "description", _notes(self.description))
        object.__setattr__(
            self, "status", _coerce_enum(AssignmentStatus, self.status)
        )
        object.__setattr__(
            self, "priority", _coerce_enum(AssignmentPriority, self.priority)
        )
        object.__setattr__(
            self,
            "estimated_minutes",
            _minutes(self.estimated_minutes, "estimated_minutes"),
        )
        object.__setattr__(
            self,
            "actual_minutes",
            _minutes(self.actual_minutes, "actual_minutes", allow_zero=True),
        )
        object.__setattr__(self, "grade", _optional_text(self.grade))
        object.__setattr__(self, "notes", _notes(self.notes))
        due_at = _optional_utc(self.due_at, "due_at")
        due_date = _date(self.due_date, "due_date")
        if (due_at is None) == (due_date is None):
            raise ValueError("An assignment requires exactly one timed or date-only deadline")
        completed_at = _optional_utc(self.completed_at, "completed_at")
        status = self.status
        if status is AssignmentStatus.COMPLETED and completed_at is None:
            raise ValueError("completed assignments require completed_at")
        if status is not AssignmentStatus.COMPLETED and completed_at is not None:
            raise ValueError("completed_at is only valid for completed assignments")
        created_at = _as_utc(self.created_at, "created_at")
        updated_at = _as_utc(self.updated_at, "updated_at")
        if updated_at < created_at:
            raise ValueError("updated_at cannot be before created_at")
        object.__setattr__(self, "due_at", due_at)
        object.__setattr__(self, "due_date", due_date)
        object.__setattr__(self, "completed_at", completed_at)
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "updated_at", updated_at)


@dataclass(frozen=True, slots=True)
class Exam:
    course_id: int
    title: str
    exam_at: datetime
    location: str | None = None
    status: ExamStatus | str = ExamStatus.PLANNED
    importance: int = 3
    notes: str = ""
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(
            self, "course_id", _required_id(self.course_id, "course_id")
        )
        object.__setattr__(self, "title", _required_text(self.title, "title"))
        object.__setattr__(self, "exam_at", _as_utc(self.exam_at, "exam_at"))
        object.__setattr__(self, "location", _optional_text(self.location))
        object.__setattr__(self, "status", _coerce_enum(ExamStatus, self.status))
        object.__setattr__(
            self,
            "importance",
            _required_bounded_int(
                self.importance, "importance", minimum=1, maximum=5
            ),
        )
        object.__setattr__(self, "notes", _notes(self.notes))
        created_at = _as_utc(self.created_at, "created_at")
        updated_at = _as_utc(self.updated_at, "updated_at")
        if updated_at < created_at:
            raise ValueError("updated_at cannot be before created_at")
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "updated_at", updated_at)


@dataclass(frozen=True, slots=True)
class CertificationTrack:
    name: str
    provider: str
    exam_code: str | None = None
    target_date: date | None = None
    status: CertificationStatus | str = CertificationStatus.PLANNED
    importance: int = 3
    notes: str = ""
    passed_at: datetime | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(self, "name", _required_text(self.name, "name"))
        object.__setattr__(self, "provider", _required_text(self.provider, "provider"))
        object.__setattr__(self, "exam_code", _optional_text(self.exam_code))
        object.__setattr__(
            self, "target_date", _date(self.target_date, "target_date")
        )
        object.__setattr__(
            self, "status", _coerce_enum(CertificationStatus, self.status)
        )
        object.__setattr__(
            self,
            "importance",
            _required_bounded_int(
                self.importance, "importance", minimum=1, maximum=5
            ),
        )
        object.__setattr__(self, "notes", _notes(self.notes))
        passed_at = _optional_utc(self.passed_at, "passed_at")
        if self.status is CertificationStatus.PASSED and passed_at is None:
            raise ValueError("passed certifications require passed_at")
        if self.status is not CertificationStatus.PASSED and passed_at is not None:
            raise ValueError("passed_at is only valid for passed certifications")
        created_at = _as_utc(self.created_at, "created_at")
        updated_at = _as_utc(self.updated_at, "updated_at")
        if updated_at < created_at:
            raise ValueError("updated_at cannot be before created_at")
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "updated_at", updated_at)
        object.__setattr__(self, "passed_at", passed_at)


@dataclass(frozen=True, slots=True)
class CertificationObjective:
    certification_track_id: int
    title: str
    objective_code: str | None = None
    description: str = ""
    weight: float | None = None
    mastery: MasteryLevel | str = MasteryLevel.NOT_STARTED
    notes: str = ""
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(
            self,
            "certification_track_id",
            _required_id(self.certification_track_id, "certification_track_id"),
        )
        object.__setattr__(self, "title", _required_text(self.title, "title"))
        object.__setattr__(self, "objective_code", _optional_text(self.objective_code))
        object.__setattr__(self, "description", _notes(self.description))
        object.__setattr__(self, "weight", _weight(self.weight))
        object.__setattr__(self, "mastery", _coerce_enum(MasteryLevel, self.mastery))
        object.__setattr__(self, "notes", _notes(self.notes))
        created_at = _as_utc(self.created_at, "created_at")
        updated_at = _as_utc(self.updated_at, "updated_at")
        if updated_at < created_at:
            raise ValueError("updated_at cannot be before created_at")
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "updated_at", updated_at)


@dataclass(frozen=True, slots=True)
class StudySession:
    started_at: datetime
    duration_minutes: int
    activity_type: str = "study"
    course_id: int | None = None
    certification_track_id: int | None = None
    certification_objective_id: int | None = None
    notes: str = ""
    confidence_after: int | None = None
    created_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        course_id = _positive_id(self.course_id, "course_id")
        track_id = _positive_id(
            self.certification_track_id, "certification_track_id"
        )
        objective_id = _positive_id(
            self.certification_objective_id, "certification_objective_id"
        )
        if (course_id is None) == (track_id is None):
            raise ValueError(
                "A study session must target exactly one course or certification"
            )
        if objective_id is not None and track_id is None:
            raise ValueError("An objective-specific session requires a certification")
        object.__setattr__(self, "course_id", course_id)
        object.__setattr__(self, "certification_track_id", track_id)
        object.__setattr__(self, "certification_objective_id", objective_id)
        object.__setattr__(self, "started_at", _as_utc(self.started_at, "started_at"))
        object.__setattr__(
            self,
            "duration_minutes",
            _required_minutes(self.duration_minutes, "duration_minutes"),
        )
        object.__setattr__(
            self, "activity_type", _required_text(self.activity_type, "activity_type")
        )
        object.__setattr__(self, "notes", _notes(self.notes))
        object.__setattr__(
            self,
            "confidence_after",
            _bounded_int(
                self.confidence_after,
                "confidence_after",
                minimum=1,
                maximum=5,
            ),
        )
        object.__setattr__(self, "created_at", _as_utc(self.created_at, "created_at"))


@dataclass(frozen=True, slots=True)
class QuizAttempt:
    certification_track_id: int
    question_key: str
    correct: bool
    answered_at: datetime
    certification_objective_id: int | None = None
    created_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(
            self,
            "certification_track_id",
            _required_id(self.certification_track_id, "certification_track_id"),
        )
        object.__setattr__(
            self,
            "certification_objective_id",
            _positive_id(
                self.certification_objective_id, "certification_objective_id"
            ),
        )
        object.__setattr__(
            self, "question_key", _required_text(self.question_key, "question_key")
        )
        if not isinstance(self.correct, bool):
            raise ValueError("correct must be true or false")
        object.__setattr__(
            self, "answered_at", _as_utc(self.answered_at, "answered_at")
        )
        object.__setattr__(self, "created_at", _as_utc(self.created_at, "created_at"))


__all__ = [
    "Assignment",
    "AssignmentPriority",
    "AssignmentStatus",
    "CertificationObjective",
    "CertificationStatus",
    "CertificationTrack",
    "Course",
    "Exam",
    "ExamStatus",
    "MasteryLevel",
    "QuizAttempt",
    "StudySession",
    "utc_now",
]
