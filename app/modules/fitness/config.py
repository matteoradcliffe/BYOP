from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from app.core.config import PROJECT_ROOT, load_yaml


WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
SUPPORTED_UNITS = frozenset({"g", "oz", "lb", "cup", "scoop", "slice", "item"})


@dataclass(frozen=True, slots=True)
class ExerciseDefinition:
    name: str
    sets: str | None = None
    reps: str | None = None
    notes: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _required_text(self.name, "exercise name"))
        object.__setattr__(self, "sets", _optional_text(self.sets))
        object.__setattr__(self, "reps", _optional_text(self.reps))
        object.__setattr__(self, "notes", self.notes.strip())


@dataclass(frozen=True, slots=True)
class WorkoutDefinition:
    display_name: str
    category: str
    exercises: tuple[ExerciseDefinition, ...] = ()
    counts_toward_weekly_goal: bool = True
    notes: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "display_name", _required_text(self.display_name, "display_name")
        )
        object.__setattr__(self, "category", normalize_key(self.category))
        exercises = tuple(self.exercises)
        if not all(isinstance(item, ExerciseDefinition) for item in exercises):
            raise ValueError("exercises must contain ExerciseDefinition values")
        exercise_names = [item.name.casefold() for item in exercises]
        if len(exercise_names) != len(set(exercise_names)):
            raise ValueError(f"Workout '{self.display_name}' has duplicate exercises")
        if not isinstance(self.counts_toward_weekly_goal, bool):
            raise ValueError("counts_toward_weekly_goal must be true or false")
        object.__setattr__(self, "exercises", exercises)
        object.__setattr__(self, "notes", self.notes.strip())


@dataclass(frozen=True, slots=True)
class ReferenceFood:
    key: str
    display_name: str
    aliases: tuple[str, ...]
    reference_amount: float
    reference_unit: str
    calories: float
    protein_g: float
    carbs_g: float
    fat_g: float
    unit_multipliers: dict[str, float]

    def __post_init__(self) -> None:
        key = normalize_key(self.key)
        display_name = _required_text(self.display_name, "food display_name")
        aliases = tuple(
            dict.fromkeys(
                _normalize_phrase(item)
                for item in (*self.aliases, display_name, key.replace("_", " "))
                if str(item).strip()
            )
        )
        if not aliases:
            raise ValueError(f"Reference food '{key}' must have at least one alias")
        reference_amount = _positive_number(
            self.reference_amount, f"{key}.reference_amount"
        )
        reference_unit = normalize_unit(self.reference_unit)
        unit_multipliers: dict[str, float] = {}
        for raw_unit, raw_multiplier in self.unit_multipliers.items():
            unit = normalize_unit(raw_unit)
            if unit in unit_multipliers:
                raise ValueError(f"Reference food '{key}' repeats unit '{unit}'")
            unit_multipliers[unit] = _positive_number(
                raw_multiplier, f"{key}.unit_multipliers.{unit}"
            )
        if reference_unit not in unit_multipliers:
            raise ValueError(
                f"Reference food '{key}' must support its reference unit "
                f"'{reference_unit}'"
            )
        if not math.isclose(
            reference_amount * unit_multipliers[reference_unit],
            1.0,
            rel_tol=0.02,
        ):
            raise ValueError(
                f"Reference food '{key}' unit multiplier does not match its "
                "reference serving"
            )
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "display_name", display_name)
        object.__setattr__(self, "aliases", aliases)
        object.__setattr__(self, "reference_amount", reference_amount)
        object.__setattr__(self, "reference_unit", reference_unit)
        for name in ("calories", "protein_g", "carbs_g", "fat_g"):
            object.__setattr__(
                self, name, _non_negative_number(getattr(self, name), f"{key}.{name}")
            )
        object.__setattr__(self, "unit_multipliers", unit_multipliers)

    def multiplier_for(self, amount: float, unit: str) -> float | None:
        multiplier = self.unit_multipliers.get(normalize_unit(unit))
        if multiplier is None:
            return None
        return _positive_number(amount, "amount") * multiplier


@dataclass(frozen=True, slots=True)
class FitnessProfile:
    height_inches: float | None = None
    weight_lb: float | None = None
    goals: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.height_inches is not None:
            object.__setattr__(
                self,
                "height_inches",
                _positive_number(self.height_inches, "profile.height_inches"),
            )
        if self.weight_lb is not None:
            object.__setattr__(
                self,
                "weight_lb",
                _positive_number(self.weight_lb, "profile.weight_lb"),
            )
        goals = tuple(_required_text(goal, "fitness goal") for goal in self.goals)
        if len({goal.casefold() for goal in goals}) != len(goals):
            raise ValueError("profile.goals cannot contain duplicates")
        object.__setattr__(self, "goals", goals)


@dataclass(frozen=True, slots=True)
class FitnessConfig:
    protein_target_grams: float
    nutrition_rules: tuple[str, ...]
    workout_definitions: dict[str, WorkoutDefinition]
    workout_schedule: dict[int, str]
    reference_foods: dict[str, ReferenceFood]
    profile: FitnessProfile = field(default_factory=FitnessProfile)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "protein_target_grams",
            _positive_number(self.protein_target_grams, "protein_target_grams"),
        )
        rules = tuple(_required_text(rule, "nutrition rule") for rule in self.nutrition_rules)
        if len({rule.casefold() for rule in rules}) != len(rules):
            raise ValueError("nutrition_rules cannot contain duplicates")
        definitions: dict[str, WorkoutDefinition] = {}
        for raw_key, definition in self.workout_definitions.items():
            key = normalize_key(raw_key)
            if key in definitions:
                raise ValueError(f"Duplicate workout definition '{key}'")
            if not isinstance(definition, WorkoutDefinition):
                raise ValueError("workout_definitions must contain WorkoutDefinition values")
            definitions[key] = definition
        if not definitions:
            raise ValueError("At least one workout definition is required")
        schedule: dict[int, str] = {}
        for raw_weekday, raw_workout_type in self.workout_schedule.items():
            weekday = _weekday_index(raw_weekday)
            workout_type = normalize_key(raw_workout_type)
            if workout_type not in definitions:
                raise ValueError(
                    f"Workout schedule references unknown definition '{workout_type}'"
                )
            if weekday in schedule:
                raise ValueError(f"Workout schedule repeats {WEEKDAYS[weekday]}")
            schedule[weekday] = workout_type
        foods: dict[str, ReferenceFood] = {}
        aliases: dict[str, str] = {}
        for raw_key, food in self.reference_foods.items():
            key = normalize_key(raw_key)
            if key != food.key:
                raise ValueError(f"Reference food key mismatch: '{key}' != '{food.key}'")
            if key in foods:
                raise ValueError(f"Duplicate reference food '{key}'")
            for alias in food.aliases:
                existing = aliases.get(alias)
                if existing is not None and existing != key:
                    raise ValueError(
                        f"Food alias '{alias}' is shared by '{existing}' and '{key}'"
                    )
                aliases[alias] = key
            foods[key] = food
        if not foods:
            raise ValueError("At least one reference food is required")
        if not isinstance(self.profile, FitnessProfile):
            raise ValueError("profile must be a FitnessProfile")
        object.__setattr__(self, "nutrition_rules", rules)
        object.__setattr__(self, "workout_definitions", definitions)
        object.__setattr__(self, "workout_schedule", schedule)
        object.__setattr__(self, "reference_foods", foods)

    def workout_type_for_weekday(self, weekday: int | str) -> str | None:
        return self.workout_schedule.get(_weekday_index(weekday))

    def workout_for_weekday(self, weekday: int | str) -> WorkoutDefinition | None:
        workout_type = self.workout_type_for_weekday(weekday)
        return (
            None
            if workout_type is None
            else self.workout_definitions.get(workout_type)
        )

    def workout_type_for_date(self, scheduled_date: date) -> str | None:
        if isinstance(scheduled_date, datetime) or not isinstance(
            scheduled_date, date
        ):
            raise ValueError("scheduled_date must be a date")
        return self.workout_type_for_weekday(scheduled_date.weekday())

    def workout_for_date(self, scheduled_date: date) -> WorkoutDefinition | None:
        workout_type = self.workout_type_for_date(scheduled_date)
        return (
            None
            if workout_type is None
            else self.workout_definitions.get(workout_type)
        )


def load_fitness_config(path: Path | None = None) -> FitnessConfig:
    raw = load_yaml(path or PROJECT_ROOT / "config" / "fitness.yaml")
    fitness = raw.get("fitness")
    if not isinstance(fitness, dict):
        raise ValueError("The 'fitness' configuration section must be a mapping")
    target = fitness.get("protein_target_grams")
    raw_rules = fitness.get("nutrition_rules", [])
    raw_definitions = fitness.get("workout_definitions", {})
    raw_schedule = fitness.get("workout_schedule", {})
    raw_foods = fitness.get("reference_foods", {})
    raw_profile = fitness.get("profile", {})
    if not isinstance(raw_rules, list):
        raise ValueError("fitness.nutrition_rules must be a list")
    if not isinstance(raw_definitions, dict):
        raise ValueError("fitness.workout_definitions must be a mapping")
    if not isinstance(raw_schedule, dict):
        raise ValueError("fitness.workout_schedule must be a mapping")
    if not isinstance(raw_foods, dict):
        raise ValueError("fitness.reference_foods must be a mapping")
    if not isinstance(raw_profile, dict):
        raise ValueError("fitness.profile must be a mapping")
    raw_goals = raw_profile.get("goals", [])
    if not isinstance(raw_goals, list):
        raise ValueError("fitness.profile.goals must be a list")

    definitions: dict[str, WorkoutDefinition] = {}
    for raw_key, value in raw_definitions.items():
        key = normalize_key(raw_key)
        if key in definitions:
            raise ValueError(f"Duplicate workout definition '{key}'")
        definitions[key] = _parse_workout_definition(raw_key, value)
    schedule: dict[int, str] = {}
    for raw_weekday, raw_workout_type in raw_schedule.items():
        weekday = _weekday_index(raw_weekday)
        if weekday in schedule:
            raise ValueError(f"Workout schedule repeats {WEEKDAYS[weekday]}")
        schedule[weekday] = normalize_key(str(raw_workout_type))
    foods: dict[str, ReferenceFood] = {}
    for raw_key, value in raw_foods.items():
        key = normalize_key(raw_key)
        if key in foods:
            raise ValueError(f"Duplicate reference food '{key}'")
        foods[key] = _parse_reference_food(raw_key, value)
    return FitnessConfig(
        protein_target_grams=target,
        nutrition_rules=tuple(raw_rules),
        workout_definitions=definitions,
        workout_schedule=schedule,
        reference_foods=foods,
        profile=FitnessProfile(
            height_inches=raw_profile.get("height_inches"),
            weight_lb=raw_profile.get("weight_lb"),
            goals=tuple(raw_goals),
        ),
    )


def normalize_key(value: object) -> str:
    normalized = "_".join(
        str(value).strip().casefold().replace("-", " ").replace("/", " ").split()
    )
    if not normalized:
        raise ValueError("Configuration keys cannot be empty")
    if not all(character.isalnum() or character == "_" for character in normalized):
        raise ValueError(f"Invalid configuration key: {value!r}")
    return normalized


def normalize_unit(value: object) -> str:
    normalized = str(value).strip().casefold().rstrip(".")
    aliases = {
        "gram": "g",
        "grams": "g",
        "ounce": "oz",
        "ounces": "oz",
        "pound": "lb",
        "pounds": "lb",
        "lbs": "lb",
        "cups": "cup",
        "scoops": "scoop",
        "slices": "slice",
        "items": "item",
    }
    normalized = aliases.get(normalized, normalized)
    if normalized not in SUPPORTED_UNITS:
        raise ValueError(f"Unsupported nutrition unit: {value!r}")
    return normalized


def _parse_workout_definition(key: object, value: Any) -> WorkoutDefinition:
    if not isinstance(value, dict):
        raise ValueError(f"Workout definition '{key}' must be a mapping")
    raw_exercises = value.get("exercises", [])
    if not isinstance(raw_exercises, list):
        raise ValueError(f"Workout definition '{key}' exercises must be a list")
    exercises = tuple(_parse_exercise(key, item) for item in raw_exercises)
    counts = value.get("counts_toward_weekly_goal", True)
    if not isinstance(counts, bool):
        raise ValueError(
            f"Workout definition '{key}' counts_toward_weekly_goal must be true or false"
        )
    return WorkoutDefinition(
        display_name=str(value.get("display_name", "")),
        category=str(value.get("category", "")),
        exercises=exercises,
        counts_toward_weekly_goal=counts,
        notes=str(value.get("notes", "")),
    )


def _parse_exercise(workout_key: object, value: Any) -> ExerciseDefinition:
    if isinstance(value, str):
        return ExerciseDefinition(value)
    if not isinstance(value, dict):
        raise ValueError(f"Workout definition '{workout_key}' has an invalid exercise")
    return ExerciseDefinition(
        name=str(value.get("name", "")),
        sets=_optional_text(value.get("sets")),
        reps=_optional_text(value.get("reps")),
        notes=str(value.get("notes", "")),
    )


def _parse_reference_food(key: object, value: Any) -> ReferenceFood:
    if not isinstance(value, dict):
        raise ValueError(f"Reference food '{key}' must be a mapping")
    raw_aliases = value.get("aliases", [])
    raw_multipliers = value.get("unit_multipliers", {})
    if not isinstance(raw_aliases, list):
        raise ValueError(f"Reference food '{key}' aliases must be a list")
    if not isinstance(raw_multipliers, dict):
        raise ValueError(f"Reference food '{key}' unit_multipliers must be a mapping")
    return ReferenceFood(
        key=str(key),
        display_name=str(value.get("display_name", "")),
        aliases=tuple(str(alias) for alias in raw_aliases),
        reference_amount=value.get("reference_amount"),
        reference_unit=str(value.get("reference_unit", "")),
        calories=value.get("calories"),
        protein_g=value.get("protein_g"),
        carbs_g=value.get("carbs_g"),
        fat_g=value.get("fat_g"),
        unit_multipliers={str(unit): amount for unit, amount in raw_multipliers.items()},
    )


def _weekday_index(value: object) -> int:
    if isinstance(value, bool):
        raise ValueError("weekday must be Monday-Sunday or an integer from 0 to 6")
    if isinstance(value, int):
        if 0 <= value <= 6:
            return value
        raise ValueError("weekday integers must be from 0 to 6")
    normalized = str(value).strip().casefold()
    aliases = {day: index for index, day in enumerate(WEEKDAYS)}
    aliases.update({day[:3]: index for index, day in enumerate(WEEKDAYS)})
    if normalized not in aliases:
        raise ValueError(f"Unknown weekday: {value!r}")
    return aliases[normalized]


def _normalize_phrase(value: object) -> str:
    return " ".join(str(value).strip().casefold().replace("-", " ").split())


def _required_text(value: object, field_name: str) -> str:
    normalized = " ".join(str(value).split()).strip()
    if not normalized:
        raise ValueError(f"{field_name} cannot be empty")
    return normalized


def _optional_text(value: object | None) -> str | None:
    normalized = " ".join(str(value or "").split()).strip()
    return normalized or None


def _positive_number(value: object, field_name: str) -> float:
    number = _non_negative_number(value, field_name)
    if number <= 0:
        raise ValueError(f"{field_name} must be greater than zero")
    return number


def _non_negative_number(value: object, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a number")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{field_name} must be a finite non-negative number")
    return number


__all__ = [
    "ExerciseDefinition",
    "FitnessConfig",
    "FitnessProfile",
    "ReferenceFood",
    "SUPPORTED_UNITS",
    "WEEKDAYS",
    "WorkoutDefinition",
    "load_fitness_config",
    "normalize_key",
    "normalize_unit",
]
