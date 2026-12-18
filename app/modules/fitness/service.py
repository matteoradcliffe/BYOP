from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Protocol, TypeVar
from zoneinfo import ZoneInfo

from app.core.actors import ActorContext, OwnerAuthorizationPolicy
from app.core.time import local_day_bounds as shared_local_day_bounds

from .config import FitnessConfig, WorkoutDefinition
from .estimator import NutritionEstimate, NutritionEstimator
from .models import (
    ConfidenceLevel,
    DuplicateWorkoutLogError,
    EstimationMethod,
    Meal,
    WorkoutLog,
    WorkoutStatus,
)


class FitnessRepositoryProtocol(Protocol):
    def create_workout_log(self, workout: WorkoutLog) -> WorkoutLog: ...

    def get_workout_log(self, workout_log_id: int) -> WorkoutLog | None: ...

    def get_workout_log_for_date(self, scheduled_date: date) -> WorkoutLog | None: ...

    def update_workout_log(self, workout: WorkoutLog) -> WorkoutLog | None: ...

    def delete_workout_log(self, workout_log_id: int) -> bool: ...

    def list_workout_logs(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int | None = None,
        newest_first: bool = False,
    ) -> Sequence[WorkoutLog]: ...

    def create_meal(self, meal: Meal) -> Meal: ...

    def get_meal(self, meal_id: int) -> Meal | None: ...

    def update_meal(self, meal: Meal) -> Meal | None: ...

    def delete_meal(self, meal_id: int) -> bool: ...

    def list_meals(
        self,
        *,
        start_at: datetime | None = None,
        end_at: datetime | None = None,
        limit: int | None = None,
    ) -> Sequence[Meal]: ...


class FitnessNotFoundError(LookupError):
    """Raised when a requested workout or meal log does not exist."""


class NoWorkoutConfiguredError(ValueError):
    """Raised when an operation needs a workout that is not configured."""


@dataclass(frozen=True, slots=True)
class WorkoutDay:
    scheduled_date: date
    workout_type: str | None
    definition: WorkoutDefinition | None
    log: WorkoutLog | None

    @property
    def status(self) -> WorkoutStatus | None:
        if self.log is not None:
            return self.log.status
        if self.workout_type is not None:
            return WorkoutStatus.SCHEDULED
        return None

    @property
    def counts_toward_weekly_goal(self) -> bool:
        return bool(
            self.definition is not None
            and self.definition.counts_toward_weekly_goal
        )


@dataclass(frozen=True, slots=True)
class FitnessWeekView:
    week_start: date
    week_end: date
    days: tuple[WorkoutDay, ...]
    completed_count: int
    scheduled_count: int

    @property
    def completion_ratio(self) -> float:
        if self.scheduled_count == 0:
            return 0.0
        return self.completed_count / self.scheduled_count


@dataclass(frozen=True, slots=True)
class DailyNutrition:
    local_date: date
    timezone_name: str
    meals: tuple[Meal, ...]
    protein_target_grams: float
    calories: float
    protein_grams: float
    carbs_grams: float
    fat_grams: float
    unknown_calorie_count: int
    unknown_protein_count: int
    unknown_carb_count: int
    unknown_fat_count: int
    contains_estimates: bool
    has_low_confidence: bool

    @property
    def protein_remaining_grams(self) -> float:
        return max(0.0, self.protein_target_grams - self.protein_grams)

    @property
    def protein_target_reached(self) -> bool:
        return self.protein_grams >= self.protein_target_grams


@dataclass(frozen=True, slots=True)
class FitnessOverview:
    generated_at: datetime
    timezone_name: str
    today: WorkoutDay
    week: FitnessWeekView
    nutrition: DailyNutrition


_UNSET = object()
Number = TypeVar("Number", int, float)


class FitnessApplicationService:
    """Authorized, interface-neutral workout and nutrition workflows."""

    def __init__(
        self,
        repository: FitnessRepositoryProtocol,
        config: FitnessConfig,
        estimator: NutritionEstimator,
        authorization: OwnerAuthorizationPolicy,
        timezone_name: str,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.repository = repository
        self.config = config
        self.estimator = estimator
        self.authorization = authorization
        self.timezone_name = timezone_name
        self.timezone = ZoneInfo(timezone_name)
        self.clock = clock or (lambda: datetime.now(UTC))

    def current_time(self) -> datetime:
        return self._now().astimezone(self.timezone)

    def get_today_workout(self, actor: ActorContext) -> WorkoutDay:
        return self.get_workout(actor, self._today())

    def get_tomorrow_workout(self, actor: ActorContext) -> WorkoutDay:
        return self.get_workout(actor, self._today() + timedelta(days=1))

    def get_workout(self, actor: ActorContext, scheduled_date: date) -> WorkoutDay:
        self.authorization.require_read(actor)
        scheduled_date = self._date(scheduled_date, "scheduled_date")
        log = self.repository.get_workout_log_for_date(scheduled_date)
        return self._workout_day(scheduled_date, log)

    def week(
        self,
        actor: ActorContext,
        *,
        reference_date: date | None = None,
    ) -> FitnessWeekView:
        self.authorization.require_read(actor)
        reference = self._date(reference_date or self._today(), "reference_date")
        week_start = reference - timedelta(days=reference.weekday())
        week_end = week_start + timedelta(days=6)
        logs = self.repository.list_workout_logs(
            start_date=week_start,
            end_date=week_end,
        )
        logs_by_date = {log.scheduled_date: log for log in logs}
        days = tuple(
            self._workout_day(
                week_start + timedelta(days=offset),
                logs_by_date.get(week_start + timedelta(days=offset)),
            )
            for offset in range(7)
        )
        counted = tuple(day for day in days if day.counts_toward_weekly_goal)
        return FitnessWeekView(
            week_start=week_start,
            week_end=week_end,
            days=days,
            completed_count=sum(
                day.status == WorkoutStatus.COMPLETED for day in counted
            ),
            scheduled_count=len(counted),
        )

    def complete_workout(
        self,
        actor: ActorContext,
        *,
        scheduled_date: date | None = None,
        workout_type: str | None = None,
        notes: str = "",
    ) -> WorkoutLog:
        return self._record_workout(
            actor,
            scheduled_date=scheduled_date,
            workout_type=workout_type,
            status=WorkoutStatus.COMPLETED,
            notes=notes,
        )

    def skip_workout(
        self,
        actor: ActorContext,
        *,
        scheduled_date: date | None = None,
        workout_type: str | None = None,
        notes: str = "",
    ) -> WorkoutLog:
        return self._record_workout(
            actor,
            scheduled_date=scheduled_date,
            workout_type=workout_type,
            status=WorkoutStatus.SKIPPED,
            notes=notes,
        )

    def workout_history(
        self,
        actor: ActorContext,
        *,
        limit: int = 20,
    ) -> tuple[WorkoutLog, ...]:
        self.authorization.require_read(actor)
        limit = self._positive_int(limit, "limit")
        logs = self.repository.list_workout_logs(
            limit=limit,
            newest_first=True,
        )
        return tuple(
            sorted(
                logs,
                key=lambda log: (log.scheduled_date, log.id or 0),
                reverse=True,
            )[:limit]
        )

    def update_workout_log(
        self,
        actor: ActorContext,
        workout_log_id: int,
        **changes: object,
    ) -> WorkoutLog:
        self.authorization.require_mutation(actor)
        workout_log_id = self._positive_id(workout_log_id, "workout_log_id")
        existing = self._get_workout_log(workout_log_id)
        allowed = {"workout_type", "scheduled_date", "status", "notes"}
        self._validate_changes(changes, allowed, "workout log")
        if "scheduled_date" in changes:
            scheduled_date = self._date(changes["scheduled_date"], "scheduled_date")
            conflict = self.repository.get_workout_log_for_date(scheduled_date)
            if conflict is not None and conflict.id != existing.id:
                raise DuplicateWorkoutLogError(
                    f"A workout log already exists for {scheduled_date.isoformat()}"
                )
            changes["scheduled_date"] = scheduled_date
        now = self._now()
        status = self._workout_status(changes.get("status", existing.status))
        changes["status"] = status
        changes["completed_at"] = (
            existing.completed_at or now
            if status == WorkoutStatus.COMPLETED
            else None
        )
        updated = replace(existing, **changes, updated_at=now)
        persisted = self.repository.update_workout_log(updated)
        if persisted is None:
            raise FitnessNotFoundError(
                f"Workout log {workout_log_id} was not found"
            )
        return persisted

    def delete_workout_log(
        self, actor: ActorContext, workout_log_id: int
    ) -> None:
        self.authorization.require_mutation(actor)
        workout_log_id = self._positive_id(workout_log_id, "workout_log_id")
        if not self.repository.delete_workout_log(workout_log_id):
            raise FitnessNotFoundError(
                f"Workout log {workout_log_id} was not found"
            )

    def log_meal(
        self,
        actor: ActorContext,
        *,
        description: str,
        meal_type: str = "",
        notes: str = "",
        logged_at: datetime | None = None,
    ) -> Meal:
        self.authorization.require_mutation(actor)
        description = self._required_text(description, "description")
        # Estimation intentionally happens before constructing or persisting a row.
        estimate = self.estimator.estimate(description)
        now = self._now()
        meal = self._meal_from_estimate(
            estimate,
            description=description,
            meal_type=meal_type,
            notes=notes,
            logged_at=self._timestamp(logged_at or now, "logged_at"),
            created_at=now,
        )
        return self.repository.create_meal(meal)

    def log_manual_meal(
        self,
        actor: ActorContext,
        *,
        description: str,
        protein_g: float | None = None,
        carbs_g: float | None = None,
        fat_g: float | None = None,
        calories: float | None = None,
        meal_type: str = "",
        notes: str = "",
        logged_at: datetime | None = None,
    ) -> Meal:
        self.authorization.require_mutation(actor)
        description = self._required_text(description, "description")
        values = self._manual_values(
            protein_g=protein_g,
            carbs_g=carbs_g,
            fat_g=fat_g,
            calories=calories,
        )
        if not any(value is not None for value in values.values()):
            raise ValueError("At least one manual nutrition value is required")
        now = self._now()
        meal = Meal(
            description=description,
            meal_type=meal_type,
            logged_at=self._timestamp(logged_at or now, "logged_at"),
            estimated_protein_g=values["protein_g"],
            estimated_carbs_g=values["carbs_g"],
            estimated_fat_g=values["fat_g"],
            estimated_calories=values["calories"],
            estimation_method=EstimationMethod.MANUAL,
            confidence=ConfidenceLevel.HIGH,
            estimation_reason="Nutrition values were supplied manually.",
            notes=notes,
            created_at=now,
            updated_at=now,
        )
        return self.repository.create_meal(meal)

    def get_meal(self, actor: ActorContext, meal_id: int) -> Meal:
        self.authorization.require_read(actor)
        return self._get_meal(self._positive_id(meal_id, "meal_id"))

    def meals_for_date(
        self,
        actor: ActorContext,
        local_date: date | None = None,
    ) -> tuple[Meal, ...]:
        self.authorization.require_read(actor)
        local_date = self._date(local_date or self._today(), "local_date")
        start_at, end_at = self.local_day_bounds(local_date)
        meals = self.repository.list_meals(start_at=start_at, end_at=end_at)
        return tuple(sorted(meals, key=lambda meal: (meal.logged_at, meal.id or 0)))

    def daily_nutrition(
        self,
        actor: ActorContext,
        local_date: date | None = None,
    ) -> DailyNutrition:
        self.authorization.require_read(actor)
        local_date = self._date(local_date or self._today(), "local_date")
        start_at, end_at = self.local_day_bounds(local_date)
        meals = tuple(
            sorted(
                self.repository.list_meals(start_at=start_at, end_at=end_at),
                key=lambda meal: (meal.logged_at, meal.id or 0),
            )
        )
        return self._nutrition_summary(local_date, meals)

    def update_meal(
        self,
        actor: ActorContext,
        meal_id: int,
        *,
        description: str | object = _UNSET,
        meal_type: str | object = _UNSET,
        protein_g: float | None | object = _UNSET,
        carbs_g: float | None | object = _UNSET,
        fat_g: float | None | object = _UNSET,
        calories: float | None | object = _UNSET,
        notes: str | object = _UNSET,
        logged_at: datetime | object = _UNSET,
    ) -> Meal:
        self.authorization.require_mutation(actor)
        meal_id = self._positive_id(meal_id, "meal_id")
        existing = self._get_meal(meal_id)
        supplied = {
            "protein_g": protein_g,
            "carbs_g": carbs_g,
            "fat_g": fat_g,
            "calories": calories,
        }
        macro_changes = {key: value for key, value in supplied.items() if value is not _UNSET}
        if all(
            value is _UNSET
            for value in (
                description,
                meal_type,
                notes,
                logged_at,
                *supplied.values(),
            )
        ):
            raise ValueError("At least one meal field must be supplied")

        changes: dict[str, object] = {}
        if description is not _UNSET:
            changes["description"] = self._required_text(description, "description")
        if meal_type is not _UNSET:
            changes["meal_type"] = str(meal_type)
        if notes is not _UNSET:
            changes["notes"] = str(notes)
        if logged_at is not _UNSET:
            changes["logged_at"] = self._timestamp(logged_at, "logged_at")
        if macro_changes:
            normalized = {
                key: self._optional_nonnegative(value, key)
                for key, value in macro_changes.items()
            }
            field_names = {
                "protein_g": "estimated_protein_g",
                "carbs_g": "estimated_carbs_g",
                "fat_g": "estimated_fat_g",
                "calories": "estimated_calories",
            }
            if existing.estimation_method != EstimationMethod.MANUAL:
                # Confidence and method apply to the whole meal row. Once a rough
                # estimate is corrected manually, do not silently relabel the
                # untouched estimated fields as authoritative manual values.
                changes.update(
                    {field_name: None for field_name in field_names.values()}
                )
            changes.update(
                (field_names[key], value) for key, value in normalized.items()
            )
            changes.update(
                estimation_method=EstimationMethod.MANUAL,
                confidence=ConfidenceLevel.HIGH,
                estimation_reason="Nutrition values were corrected manually.",
            )
        elif description is not _UNSET and existing.estimation_method != EstimationMethod.MANUAL:
            # Re-estimate an automatically estimated meal when its food description changes.
            estimate = self.estimator.estimate(changes["description"])
            changes.update(self._estimate_changes(estimate))

        updated = replace(existing, **changes, updated_at=self._now())
        persisted = self.repository.update_meal(updated)
        if persisted is None:
            raise FitnessNotFoundError(f"Meal {meal_id} was not found")
        return persisted

    def delete_meal(self, actor: ActorContext, meal_id: int) -> None:
        self.authorization.require_mutation(actor)
        meal_id = self._positive_id(meal_id, "meal_id")
        if not self.repository.delete_meal(meal_id):
            raise FitnessNotFoundError(f"Meal {meal_id} was not found")

    def overview(self, actor: ActorContext) -> FitnessOverview:
        self.authorization.require_read(actor)
        now = self._now()
        today = now.astimezone(self.timezone).date()
        workout = self.get_workout(actor, today)
        week = self.week(actor, reference_date=today)
        nutrition = self.daily_nutrition(actor, today)
        return FitnessOverview(
            generated_at=now.astimezone(self.timezone),
            timezone_name=self.timezone_name,
            today=workout,
            week=week,
            nutrition=nutrition,
        )

    def local_day_bounds(self, local_date: date) -> tuple[datetime, datetime]:
        """Return DST-aware [start, end) UTC bounds for one configured local day."""

        local_date = self._date(local_date, "local_date")
        return shared_local_day_bounds(local_date, self.timezone)

    def _record_workout(
        self,
        actor: ActorContext,
        *,
        scheduled_date: date | None,
        workout_type: str | None,
        status: WorkoutStatus,
        notes: str,
    ) -> WorkoutLog:
        self.authorization.require_mutation(actor)
        scheduled_date = self._date(
            scheduled_date or self._today(), "scheduled_date"
        )
        if self.repository.get_workout_log_for_date(scheduled_date) is not None:
            raise DuplicateWorkoutLogError(
                f"A workout log already exists for {scheduled_date.isoformat()}"
            )
        configured_type, _ = self._configured_workout(scheduled_date)
        selected_type = (workout_type or configured_type or "").strip()
        if not selected_type:
            raise NoWorkoutConfiguredError(
                f"No workout is configured for {scheduled_date.isoformat()}"
            )
        now = self._now()
        workout = WorkoutLog(
            workout_type=selected_type,
            scheduled_date=scheduled_date,
            status=status,
            completed_at=now if status == WorkoutStatus.COMPLETED else None,
            notes=notes,
            created_at=now,
            updated_at=now,
        )
        try:
            return self.repository.create_workout_log(workout)
        except DuplicateWorkoutLogError:
            raise
        except ValueError as exc:
            if "unique" in str(exc).casefold() or "already" in str(exc).casefold():
                raise DuplicateWorkoutLogError(
                    f"A workout log already exists for {scheduled_date.isoformat()}"
                ) from exc
            raise

    def _workout_day(
        self, scheduled_date: date, log: WorkoutLog | None
    ) -> WorkoutDay:
        workout_type, definition = self._configured_workout(scheduled_date)
        if log is not None:
            workout_type = log.workout_type
            definition = self.config.workout_definitions.get(workout_type)
        return WorkoutDay(scheduled_date, workout_type, definition, log)

    def _configured_workout(
        self, scheduled_date: date
    ) -> tuple[str | None, WorkoutDefinition | None]:
        return (
            self.config.workout_type_for_date(scheduled_date),
            self.config.workout_for_date(scheduled_date),
        )

    def _nutrition_summary(
        self, local_date: date, meals: tuple[Meal, ...]
    ) -> DailyNutrition:
        def total(field: str) -> float:
            return sum(
                float(value)
                for meal in meals
                if (value := getattr(meal, field)) is not None
            )

        def unknown(field: str) -> int:
            return sum(getattr(meal, field) is None for meal in meals)

        return DailyNutrition(
            local_date=local_date,
            timezone_name=self.timezone_name,
            meals=meals,
            protein_target_grams=float(self.config.protein_target_grams),
            calories=total("estimated_calories"),
            protein_grams=total("estimated_protein_g"),
            carbs_grams=total("estimated_carbs_g"),
            fat_grams=total("estimated_fat_g"),
            unknown_calorie_count=unknown("estimated_calories"),
            unknown_protein_count=unknown("estimated_protein_g"),
            unknown_carb_count=unknown("estimated_carbs_g"),
            unknown_fat_count=unknown("estimated_fat_g"),
            contains_estimates=any(
                meal.estimation_method != EstimationMethod.MANUAL for meal in meals
            ),
            has_low_confidence=any(
                meal.confidence == ConfidenceLevel.LOW for meal in meals
            ),
        )

    def _meal_from_estimate(
        self,
        estimate: NutritionEstimate,
        *,
        description: str,
        meal_type: str,
        notes: str,
        logged_at: datetime,
        created_at: datetime,
    ) -> Meal:
        return Meal(
            description=description,
            meal_type=meal_type,
            logged_at=logged_at,
            estimated_calories=estimate.calories,
            estimated_protein_g=estimate.protein_g,
            estimated_carbs_g=estimate.carbs_g,
            estimated_fat_g=estimate.fat_g,
            estimation_method=estimate.estimation_method,
            confidence=estimate.confidence,
            estimation_reason=estimate.reason,
            notes=notes,
            created_at=created_at,
            updated_at=created_at,
        )

    @staticmethod
    def _estimate_changes(estimate: NutritionEstimate) -> dict[str, object]:
        return {
            "estimated_calories": estimate.calories,
            "estimated_protein_g": estimate.protein_g,
            "estimated_carbs_g": estimate.carbs_g,
            "estimated_fat_g": estimate.fat_g,
            "estimation_method": estimate.estimation_method,
            "confidence": estimate.confidence,
            "estimation_reason": estimate.reason,
        }

    def _get_workout_log(self, workout_log_id: int) -> WorkoutLog:
        try:
            workout = self.repository.get_workout_log(workout_log_id)
        except KeyError as exc:
            raise FitnessNotFoundError(
                f"Workout log {workout_log_id} was not found"
            ) from exc
        if workout is None:
            raise FitnessNotFoundError(
                f"Workout log {workout_log_id} was not found"
            )
        return workout

    def _get_meal(self, meal_id: int) -> Meal:
        try:
            meal = self.repository.get_meal(meal_id)
        except KeyError as exc:
            raise FitnessNotFoundError(f"Meal {meal_id} was not found") from exc
        if meal is None:
            raise FitnessNotFoundError(f"Meal {meal_id} was not found")
        return meal

    def _now(self) -> datetime:
        value = self.clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("clock must return a timezone-aware datetime")
        return value.astimezone(UTC)

    def _today(self) -> date:
        return self._now().astimezone(self.timezone).date()

    @staticmethod
    def _date(value: object, field_name: str) -> date:
        if isinstance(value, datetime) or not isinstance(value, date):
            raise ValueError(f"{field_name} must be a date")
        return value

    @staticmethod
    def _timestamp(value: object, field_name: str) -> datetime:
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(f"{field_name} must be a timezone-aware datetime")
        return value.astimezone(UTC)

    @staticmethod
    def _positive_id(value: object, field_name: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{field_name} must be a positive integer")
        return value

    @staticmethod
    def _positive_int(value: object, field_name: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{field_name} must be a positive integer")
        return value

    @staticmethod
    def _required_text(value: object, field_name: str) -> str:
        if not isinstance(value, str):
            raise ValueError(f"{field_name} must be text")
        normalized = " ".join(value.split()).strip()
        if not normalized:
            raise ValueError(f"{field_name} cannot be empty")
        return normalized

    @staticmethod
    def _workout_status(value: object) -> WorkoutStatus:
        if isinstance(value, WorkoutStatus):
            return value
        try:
            return WorkoutStatus(str(value).strip().casefold())
        except ValueError as exc:
            allowed = ", ".join(status.value for status in WorkoutStatus)
            raise ValueError(f"status must be one of: {allowed}") from exc

    @staticmethod
    def _validate_changes(
        changes: dict[str, object], allowed: set[str], record_name: str
    ) -> None:
        if not changes:
            raise ValueError(f"At least one {record_name} field must be supplied")
        unexpected = set(changes) - allowed
        if unexpected:
            names = ", ".join(sorted(unexpected))
            raise ValueError(f"Unsupported {record_name} update: {names}")

    @classmethod
    def _manual_values(
        cls,
        *,
        protein_g: object,
        carbs_g: object,
        fat_g: object,
        calories: object,
    ) -> dict[str, float | None]:
        return {
            "protein_g": cls._optional_nonnegative(protein_g, "protein_g"),
            "carbs_g": cls._optional_nonnegative(carbs_g, "carbs_g"),
            "fat_g": cls._optional_nonnegative(fat_g, "fat_g"),
            "calories": cls._optional_nonnegative(calories, "calories"),
        }

    @staticmethod
    def _optional_nonnegative(value: object, field_name: str) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{field_name} must be a nonnegative number or null")
        if value < 0:
            raise ValueError(f"{field_name} must be nonnegative")
        return float(value)


__all__ = [
    "DailyNutrition",
    "DuplicateWorkoutLogError",
    "FitnessApplicationService",
    "FitnessNotFoundError",
    "FitnessOverview",
    "FitnessRepositoryProtocol",
    "FitnessWeekView",
    "NoWorkoutConfiguredError",
    "WorkoutDay",
]
