from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import TypeVar


class WorkoutStatus(StrEnum):
    SCHEDULED = "scheduled"
    COMPLETED = "completed"
    SKIPPED = "skipped"


class EstimationMethod(StrEnum):
    MANUAL = "manual"
    SIMPLE_ESTIMATE = "simple_estimate"
    FUTURE_EXTERNAL_SOURCE = "future_external_source"


class ConfidenceLevel(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class DuplicateWorkoutLogError(ValueError):
    """Raised when a scheduled date already has an activity log."""


EnumType = TypeVar("EnumType", bound=StrEnum)


def utc_now() -> datetime:
    return datetime.now(UTC)


def _as_utc(value: datetime, field_name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")
    return value.astimezone(UTC)


def _optional_utc(value: datetime | None, field_name: str) -> datetime | None:
    return None if value is None else _as_utc(value, field_name)


def _required_text(value: str, field_name: str) -> str:
    normalized = " ".join(value.split()).strip()
    if not normalized:
        raise ValueError(f"{field_name} cannot be empty")
    return normalized


def _optional_text(value: str | None) -> str | None:
    normalized = " ".join((value or "").split()).strip()
    return normalized or None


def _optional_id(value: int | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("id must be a positive integer")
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


def _optional_nutrition_value(value: float | int | None, field_name: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a non-negative number or null")
    normalized = float(value)
    if not math.isfinite(normalized) or normalized < 0:
        raise ValueError(f"{field_name} must be a finite non-negative number")
    return normalized


@dataclass(frozen=True, slots=True)
class WorkoutLog:
    workout_type: str
    scheduled_date: date
    status: WorkoutStatus | str = WorkoutStatus.SCHEDULED
    completed_at: datetime | None = None
    notes: str = ""
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _optional_id(self.id))
        workout_type = "_".join(
            _required_text(self.workout_type, "workout_type")
            .casefold()
            .replace("-", " ")
            .split()
        )
        if not all(character.isalnum() or character == "_" for character in workout_type):
            raise ValueError("workout_type must be an alphanumeric configuration key")
        object.__setattr__(self, "workout_type", workout_type)
        if isinstance(self.scheduled_date, datetime) or not isinstance(
            self.scheduled_date, date
        ):
            raise ValueError("scheduled_date must be a date")
        status = _coerce_enum(WorkoutStatus, self.status)
        completed_at = _optional_utc(self.completed_at, "completed_at")
        if status is WorkoutStatus.COMPLETED and completed_at is None:
            raise ValueError("completed workouts require completed_at")
        if status is not WorkoutStatus.COMPLETED and completed_at is not None:
            raise ValueError("completed_at is only valid for completed workouts")
        created_at = _as_utc(self.created_at, "created_at")
        updated_at = _as_utc(self.updated_at, "updated_at")
        if updated_at < created_at:
            raise ValueError("updated_at cannot be before created_at")
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "completed_at", completed_at)
        object.__setattr__(self, "notes", self.notes.strip())
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "updated_at", updated_at)


@dataclass(frozen=True, slots=True)
class Meal:
    logged_at: datetime
    description: str
    meal_type: str | None = None
    estimated_calories: float | None = None
    estimated_protein_g: float | None = None
    estimated_carbs_g: float | None = None
    estimated_fat_g: float | None = None
    estimation_method: EstimationMethod | str = EstimationMethod.SIMPLE_ESTIMATE
    confidence: ConfidenceLevel | str = ConfidenceLevel.LOW
    estimation_reason: str = ""
    notes: str = ""
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _optional_id(self.id))
        object.__setattr__(self, "logged_at", _as_utc(self.logged_at, "logged_at"))
        object.__setattr__(self, "description", _required_text(self.description, "description"))
        object.__setattr__(self, "meal_type", _optional_text(self.meal_type))
        for field_name in (
            "estimated_calories",
            "estimated_protein_g",
            "estimated_carbs_g",
            "estimated_fat_g",
        ):
            object.__setattr__(
                self,
                field_name,
                _optional_nutrition_value(getattr(self, field_name), field_name),
            )
        object.__setattr__(
            self,
            "estimation_method",
            _coerce_enum(EstimationMethod, self.estimation_method),
        )
        object.__setattr__(
            self, "confidence", _coerce_enum(ConfidenceLevel, self.confidence)
        )
        object.__setattr__(self, "estimation_reason", self.estimation_reason.strip())
        object.__setattr__(self, "notes", self.notes.strip())
        created_at = _as_utc(self.created_at, "created_at")
        updated_at = _as_utc(self.updated_at, "updated_at")
        if updated_at < created_at:
            raise ValueError("updated_at cannot be before created_at")
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "updated_at", updated_at)


__all__ = [
    "ConfidenceLevel",
    "DuplicateWorkoutLogError",
    "EstimationMethod",
    "Meal",
    "WorkoutLog",
    "WorkoutStatus",
    "utc_now",
]
