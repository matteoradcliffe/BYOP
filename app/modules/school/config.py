from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time
from pathlib import Path
import re
from typing import Any

from app.core.config import PROJECT_ROOT, load_yaml


_DIFFICULTIES = frozenset({"introductory", "intermediate", "advanced"})


@dataclass(frozen=True, slots=True)
class PlanningDayConfig:
    start: time
    end: time
    minimum_window_minutes: int

    def __post_init__(self) -> None:
        start = _naive_time(self.start, "planning_day.start")
        end = _naive_time(self.end, "planning_day.end")
        minimum = _bounded_int(
            self.minimum_window_minutes,
            "planning_day.minimum_window_minutes",
            minimum=1,
            maximum=24 * 60,
        )
        if end <= start:
            raise ValueError("planning_day.end must be after planning_day.start")
        span_minutes = (
            datetime.combine(datetime.min.date(), end)
            - datetime.combine(datetime.min.date(), start)
        ).seconds // 60
        if minimum > span_minutes:
            raise ValueError(
                "planning_day.minimum_window_minutes cannot exceed the planning day"
            )
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)
        object.__setattr__(self, "minimum_window_minutes", minimum)


@dataclass(frozen=True, slots=True)
class SampleQuestionConfig:
    """One original offline practice question; never official exam-bank content."""

    key: str
    certification: str
    objective: str
    prompt: str
    options: tuple[str, ...]
    correct_option: int
    explanation: str
    difficulty: str = "introductory"

    def __post_init__(self) -> None:
        key = _key(self.key, "quiz question key")
        certification = _required_text(self.certification, "quiz certification")
        objective = _required_text(self.objective, "quiz objective")
        prompt = _required_text(self.prompt, "quiz prompt")
        explanation = _required_text(self.explanation, "quiz explanation")
        options = tuple(
            _required_text(text, f"quiz option {index + 1}")
            for index, text in enumerate(self.options)
        )
        if not 2 <= len(options) <= 8:
            raise ValueError("quiz questions require between 2 and 8 options")
        if len({option.casefold() for option in options}) != len(options):
            raise ValueError(f"quiz question '{key}' repeats an option")
        correct_option = _bounded_int(
            self.correct_option,
            "quiz correct_option",
            minimum=0,
            maximum=len(options) - 1,
        )
        difficulty = _key(self.difficulty, "quiz difficulty")
        if difficulty not in _DIFFICULTIES:
            allowed = ", ".join(sorted(_DIFFICULTIES))
            raise ValueError(f"quiz difficulty must be one of: {allowed}")
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "certification", certification)
        object.__setattr__(self, "objective", objective)
        object.__setattr__(self, "prompt", prompt)
        object.__setattr__(self, "options", options)
        object.__setattr__(self, "correct_option", correct_option)
        object.__setattr__(self, "explanation", explanation)
        object.__setattr__(self, "difficulty", difficulty)


@dataclass(frozen=True, slots=True)
class SchoolConfig:
    due_soon_days: int
    imminent_exam_days: int
    certification_target_days: int
    recent_study_days: int
    priority_limit: int
    morning_max_items: int
    planning_day: PlanningDayConfig
    quiz_questions: tuple[SampleQuestionConfig, ...] = ()

    def __post_init__(self) -> None:
        bounds = {
            "due_soon_days": (1, 90),
            "imminent_exam_days": (1, 180),
            "certification_target_days": (1, 730),
            "recent_study_days": (1, 365),
            "priority_limit": (1, 20),
            "morning_max_items": (1, 10),
        }
        for field_name, (minimum, maximum) in bounds.items():
            object.__setattr__(
                self,
                field_name,
                _bounded_int(
                    getattr(self, field_name),
                    field_name,
                    minimum=minimum,
                    maximum=maximum,
                ),
            )
        if not isinstance(self.planning_day, PlanningDayConfig):
            raise ValueError("planning_day must be a PlanningDayConfig")
        questions = tuple(self.quiz_questions)
        if not all(isinstance(item, SampleQuestionConfig) for item in questions):
            raise ValueError("quiz_questions must contain SampleQuestionConfig values")
        keys = [item.key for item in questions]
        if len(keys) != len(set(keys)):
            raise ValueError("quiz question keys cannot be duplicated")
        object.__setattr__(self, "quiz_questions", questions)


def load_school_config(path: Path | None = None) -> SchoolConfig:
    raw = load_yaml(path or PROJECT_ROOT / "config" / "school.yaml")
    school = raw.get("school")
    if not isinstance(school, dict):
        raise ValueError("The 'school' configuration section must be a mapping")
    planning = school.get("planning_day")
    if not isinstance(planning, dict):
        raise ValueError("school.planning_day must be a mapping")
    raw_quiz = school.get("quiz_questions", [])
    if not isinstance(raw_quiz, list):
        raise ValueError("school.quiz_questions must be a list")
    return SchoolConfig(
        due_soon_days=school.get("due_soon_days"),
        imminent_exam_days=school.get("imminent_exam_days"),
        certification_target_days=school.get("certification_target_days"),
        recent_study_days=school.get("recent_study_days"),
        priority_limit=school.get("priority_limit"),
        morning_max_items=school.get("morning_max_items"),
        planning_day=PlanningDayConfig(
            start=_parse_time(planning.get("start"), "school.planning_day.start"),
            end=_parse_time(planning.get("end"), "school.planning_day.end"),
            minimum_window_minutes=planning.get("minimum_window_minutes"),
        ),
        quiz_questions=tuple(_parse_question(item) for item in raw_quiz),
    )


def _parse_question(value: Any) -> SampleQuestionConfig:
    if not isinstance(value, dict):
        raise ValueError("school.quiz_questions entries must be mappings")
    raw_options = value.get("options")
    if not isinstance(raw_options, list):
        raise ValueError("school quiz question options must be a list")
    return SampleQuestionConfig(
        key=value.get("key"),
        certification=value.get("certification"),
        objective=value.get("objective"),
        prompt=value.get("prompt"),
        options=tuple(raw_options),
        correct_option=value.get("correct_option"),
        explanation=value.get("explanation"),
        difficulty=value.get("difficulty", "introductory"),
    )


def _parse_time(value: object, field_name: str) -> time:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must use HH:MM format")
    try:
        parsed = time.fromisoformat(value.strip())
    except ValueError:
        raise ValueError(f"{field_name} must use HH:MM format") from None
    if parsed.tzinfo is not None or parsed.second or parsed.microsecond:
        raise ValueError(f"{field_name} must use HH:MM format")
    return parsed


def _naive_time(value: object, field_name: str) -> time:
    if not isinstance(value, time) or value.tzinfo is not None:
        raise ValueError(f"{field_name} must be a local time without a timezone")
    return value


def _bounded_int(
    value: object,
    field_name: str,
    *,
    minimum: int,
    maximum: int,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer")
    if not minimum <= value <= maximum:
        raise ValueError(f"{field_name} must be from {minimum} to {maximum}")
    return value


def _required_text(value: object, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text")
    normalized = " ".join(value.split()).strip()
    if not normalized:
        raise ValueError(f"{field_name} cannot be empty")
    return normalized


def _key(value: object, field_name: str) -> str:
    normalized = re.sub(
        r"[^a-z0-9]+",
        "_",
        _required_text(value, field_name).casefold(),
    ).strip("_")
    if not normalized:
        raise ValueError(f"{field_name} must contain a letter or number")
    return normalized


__all__ = [
    "PlanningDayConfig",
    "SampleQuestionConfig",
    "SchoolConfig",
    "load_school_config",
]
