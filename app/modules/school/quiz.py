from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from .config import SampleQuestionConfig
from .models import CertificationObjective, CertificationTrack, QuizAttempt


class NoQuizQuestionsError(LookupError):
    """Raised when no local question matches the requested certification."""


class QuizQuestionNotFoundError(LookupError):
    """Raised when an answer references an unavailable local question."""


@dataclass(frozen=True, slots=True)
class QuizOption:
    label: str
    text: str


@dataclass(frozen=True, slots=True)
class QuizQuestion:
    key: str
    certification: str
    objective: str
    prompt: str
    options: tuple[QuizOption, ...]
    explanation: str
    difficulty: str
    correct_option: str = field(repr=False)
    certification_track_id: int | None = None

    def __post_init__(self) -> None:
        labels = tuple(option.label for option in self.options)
        if self.correct_option not in labels:
            raise ValueError("correct_option must match a question option")
        if self.certification_track_id is not None and (
            isinstance(self.certification_track_id, bool)
            or not isinstance(self.certification_track_id, int)
            or self.certification_track_id < 1
        ):
            raise ValueError("certification_track_id must be a positive integer or null")


@dataclass(frozen=True, slots=True)
class QuizResult:
    question: QuizQuestion
    selected_option: str
    correct: bool
    explanation: str
    attempt: QuizAttempt


class CertificationQuestionProvider(Protocol):
    def questions_for(
        self,
        track: CertificationTrack,
        objective: CertificationObjective | None = None,
    ) -> tuple[QuizQuestion, ...]: ...

    def get_question(self, question_key: str) -> QuizQuestion | None: ...


class LocalCertificationQuestionProvider:
    """Offline provider backed only by original questions in local configuration."""

    def __init__(self, questions: Iterable[SampleQuestionConfig]) -> None:
        values = tuple(_from_config(question) for question in questions)
        if len({question.key for question in values}) != len(values):
            raise ValueError("quiz question keys cannot be duplicated")
        self._questions = values
        self._by_key = {question.key: question for question in values}

    def questions_for(
        self,
        track: CertificationTrack,
        objective: CertificationObjective | None = None,
    ) -> tuple[QuizQuestion, ...]:
        track_names = {_match_key(track.name)}
        if track.exam_code:
            track_names.add(_match_key(track.exam_code))
        objective_names: set[str] | None = None
        if objective is not None:
            if objective.certification_track_id != track.id:
                return ()
            objective_names = {_match_key(objective.title)}
            if objective.objective_code:
                objective_names.add(_match_key(objective.objective_code))
        return tuple(
            question
            for question in self._questions
            if _match_key(question.certification) in track_names
            and (
                objective_names is None
                or _match_key(question.objective) in objective_names
            )
        )

    def get_question(self, question_key: str) -> QuizQuestion | None:
        return self._by_key.get(_question_key(question_key))


def choose_question(
    questions: Sequence[QuizQuestion],
    attempts: Sequence[QuizAttempt],
) -> QuizQuestion:
    """Pick least-practiced question deterministically, then oldest attempted."""

    if not questions:
        raise NoQuizQuestionsError(
            "No offline practice questions are configured for this selection"
        )
    relevant_keys = {question.key for question in questions}
    counts = {key: 0 for key in relevant_keys}
    latest = {key: None for key in relevant_keys}
    for attempt in attempts:
        if attempt.question_key not in relevant_keys:
            continue
        counts[attempt.question_key] += 1
        current = latest[attempt.question_key]
        if current is None or attempt.answered_at > current:
            latest[attempt.question_key] = attempt.answered_at
    return min(
        questions,
        key=lambda question: (
            counts[question.key],
            latest[question.key] is not None,
            latest[question.key],
            question.key,
        ),
    )


def normalize_selected_option(question: QuizQuestion, value: object) -> str:
    """Accept configured labels or a human-friendly one-based option number."""

    labels = tuple(option.label for option in question.options)
    if isinstance(value, bool):
        raise ValueError("selected_option must be an option label or number")
    if isinstance(value, int):
        index = value - 1
        if 0 <= index < len(labels):
            return labels[index]
        raise ValueError("selected_option number is outside the available options")
    normalized = str(value).strip().upper()
    if normalized in labels:
        return normalized
    if normalized.isdigit():
        index = int(normalized) - 1
        if 0 <= index < len(labels):
            return labels[index]
    raise ValueError("selected_option must match a displayed option label or number")


def _from_config(config: SampleQuestionConfig) -> QuizQuestion:
    options = tuple(
        QuizOption(chr(ord("A") + index), text)
        for index, text in enumerate(config.options)
    )
    return QuizQuestion(
        key=config.key,
        certification=config.certification,
        objective=config.objective,
        prompt=config.prompt,
        options=options,
        correct_option=options[config.correct_option].label,
        explanation=config.explanation,
        difficulty=config.difficulty,
    )


def _match_key(value: str) -> str:
    return "".join(character for character in value.casefold() if character.isalnum())


def _question_key(value: object) -> str:
    normalized = "_".join(str(value).casefold().replace("-", " ").split())
    if not normalized:
        raise ValueError("question_key cannot be empty")
    return normalized


__all__ = [
    "CertificationQuestionProvider",
    "LocalCertificationQuestionProvider",
    "NoQuizQuestionsError",
    "QuizOption",
    "QuizQuestion",
    "QuizQuestionNotFoundError",
    "QuizResult",
    "choose_question",
    "normalize_selected_option",
]
