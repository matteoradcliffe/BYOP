from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from enum import StrEnum
from math import inf
from zoneinfo import ZoneInfo

from .models import (
    Assignment,
    AssignmentPriority,
    CertificationObjective,
    CertificationStatus,
    CertificationTrack,
    Exam,
    MasteryLevel,
    QuizAttempt,
    StudySession,
)


class PriorityKind(StrEnum):
    ASSIGNMENT = "assignment"
    EXAM = "exam"
    CERTIFICATION_OBJECTIVE = "certification_objective"


@dataclass(frozen=True, slots=True)
class StudyPriority:
    """One explainable study recommendation.

    The internal sort key is deliberately excluded from comparisons and repr so
    interfaces expose the reasons, never a made-up numeric readiness score.
    """

    kind: PriorityKind
    reference_id: int
    title: str
    reasons: tuple[str, ...]
    estimated_minutes: int | None = None
    course_id: int | None = None
    certification_track_id: int | None = None
    certification_objective_id: int | None = None
    _sort_key: tuple[object, ...] = field(default=(), repr=False, compare=False)


_ASSIGNMENT_WEIGHT = {
    AssignmentPriority.URGENT: 0,
    AssignmentPriority.HIGH: 1,
    AssignmentPriority.NORMAL: 2,
    AssignmentPriority.LOW: 3,
}
_MASTERY_WEIGHT = {
    MasteryLevel.NOT_STARTED: 0,
    MasteryLevel.LEARNING: 1,
    MasteryLevel.PRACTICING: 2,
    MasteryLevel.COMFORTABLE: 3,
    MasteryLevel.MASTERED: 4,
}
_ACTIVE_CERTIFICATIONS = {
    CertificationStatus.STUDYING,
    CertificationStatus.SCHEDULED,
}


class SchoolPriorityEngine:
    """Rank school work deterministically from explicit local data."""

    def __init__(
        self,
        *,
        due_soon_days: int,
        imminent_exam_days: int,
        certification_target_days: int,
        recent_study_days: int,
    ) -> None:
        self.due_soon_days = due_soon_days
        self.imminent_exam_days = imminent_exam_days
        self.certification_target_days = certification_target_days
        self.recent_study_days = recent_study_days

    def rank(
        self,
        *,
        assignments: tuple[Assignment, ...] | list[Assignment],
        exams: tuple[Exam, ...] | list[Exam],
        certification_tracks: tuple[CertificationTrack, ...] | list[CertificationTrack],
        objectives: tuple[CertificationObjective, ...] | list[CertificationObjective],
        study_sessions: tuple[StudySession, ...] | list[StudySession] = (),
        quiz_attempts: tuple[QuizAttempt, ...] | list[QuizAttempt] = (),
        now: datetime,
        timezone: ZoneInfo | str,
        limit: int,
    ) -> tuple[StudyPriority, ...]:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be a positive integer")
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be a timezone-aware datetime")
        zone = timezone if isinstance(timezone, ZoneInfo) else ZoneInfo(timezone)
        local_now = now.astimezone(zone)
        today = local_now.date()
        ranked: list[StudyPriority] = []

        for assignment in assignments:
            days, deadline_value = _assignment_distance(assignment, local_now)
            tier = _assignment_tier(assignment, days, self.due_soon_days)
            reasons = [_assignment_due_reason(days, assignment, local_now)]
            if assignment.priority in {
                AssignmentPriority.HIGH,
                AssignmentPriority.URGENT,
            }:
                reasons.append(f"{assignment.priority.value.title()} priority")
            if assignment.estimated_minutes is not None:
                reasons.append(f"Estimated effort: {assignment.estimated_minutes} minutes")
            ranked.append(
                StudyPriority(
                    kind=PriorityKind.ASSIGNMENT,
                    reference_id=_record_id(assignment.id, "assignment"),
                    title=assignment.title,
                    reasons=tuple(reasons),
                    estimated_minutes=assignment.estimated_minutes,
                    course_id=assignment.course_id,
                    _sort_key=(
                        tier,
                        deadline_value,
                        _ASSIGNMENT_WEIGHT[assignment.priority],
                        -(assignment.estimated_minutes or 0),
                        assignment.title.casefold(),
                        assignment.id or 0,
                    ),
                )
            )

        for exam in exams:
            local_exam = exam.exam_at.astimezone(zone)
            days = (local_exam.date() - today).days
            tier = 2 if days <= self.imminent_exam_days else 7
            ranked.append(
                StudyPriority(
                    kind=PriorityKind.EXAM,
                    reference_id=_record_id(exam.id, "exam"),
                    title=exam.title,
                    reasons=(_exam_reason(days), f"Importance: {exam.importance}/5"),
                    course_id=exam.course_id,
                    _sort_key=(
                        tier,
                        -exam.importance,
                        local_exam.timestamp(),
                        0,
                        exam.title.casefold(),
                        exam.id or 0,
                    ),
                )
            )

        tracks = {
            track.id: track
            for track in certification_tracks
            if track.id is not None and track.status in _ACTIVE_CERTIFICATIONS
        }
        sessions_by_objective: dict[int, list[StudySession]] = {}
        for session in study_sessions:
            if session.certification_objective_id is not None:
                sessions_by_objective.setdefault(
                    session.certification_objective_id, []
                ).append(session)
        attempts_by_objective: dict[int, list[QuizAttempt]] = {}
        for attempt in quiz_attempts:
            if attempt.certification_objective_id is not None:
                attempts_by_objective.setdefault(
                    attempt.certification_objective_id, []
                ).append(attempt)

        for objective in objectives:
            track = tracks.get(objective.certification_track_id)
            if track is None or objective.mastery is MasteryLevel.MASTERED:
                continue
            target_days = (
                None if track.target_date is None else (track.target_date - today).days
            )
            near_target = (
                target_days is not None
                and target_days <= self.certification_target_days
            )
            tier = 5 if near_target else 8
            reasons = [f"{_label(objective.mastery.value)} objective in active {track.name} track"]
            if target_days is not None:
                reasons.append(_certification_target_reason(target_days))
            if track.importance >= 4:
                reasons.append(f"Track importance: {track.importance}/5")

            objective_sessions = sessions_by_objective.get(objective.id or -1, [])
            last_studied = max(
                (session.started_at for session in objective_sessions), default=None
            )
            if last_studied is None:
                reasons.append("No study logged for this objective")
                recency_key = -inf
            else:
                last_local_date = last_studied.astimezone(zone).date()
                days_since = max(0, (today - last_local_date).days)
                if days_since >= self.recent_study_days:
                    reasons.append(f"Not studied in {days_since} days")
                recency_key = last_studied.timestamp()

            objective_attempts = attempts_by_objective.get(objective.id or -1, [])
            latest_attempt = max(
                objective_attempts,
                key=lambda item: (item.answered_at, item.id or 0),
                default=None,
            )
            recent_incorrect = (
                latest_attempt is not None
                and not latest_attempt.correct
                and latest_attempt.answered_at
                >= now - timedelta(days=self.recent_study_days)
            )
            if recent_incorrect:
                reasons.append("Recent quiz answer was incorrect")

            ranked.append(
                StudyPriority(
                    kind=PriorityKind.CERTIFICATION_OBJECTIVE,
                    reference_id=_record_id(objective.id, "certification objective"),
                    title=f"{track.name}: {objective.title}",
                    reasons=tuple(reasons),
                    certification_track_id=track.id,
                    certification_objective_id=objective.id,
                    _sort_key=(
                        tier,
                        target_days if target_days is not None else inf,
                        -track.importance,
                        _MASTERY_WEIGHT[objective.mastery],
                        0 if recent_incorrect else 1,
                        recency_key,
                        -(objective.weight or 0),
                        objective.title.casefold(),
                        objective.id or 0,
                    ),
                )
            )

        return tuple(sorted(ranked, key=lambda item: item._sort_key)[:limit])


def _assignment_distance(
    assignment: Assignment, local_now: datetime
) -> tuple[int, float]:
    if assignment.due_date is not None:
        return (
            (assignment.due_date - local_now.date()).days,
            datetime.combine(
                assignment.due_date + timedelta(days=1),
                time.min,
                tzinfo=local_now.tzinfo,
            ).timestamp(),
        )
    assert assignment.due_at is not None
    local_due = assignment.due_at.astimezone(local_now.tzinfo)
    if local_due < local_now and local_due.date() == local_now.date():
        days = -1
    else:
        days = (local_due.date() - local_now.date()).days
    return days, local_due.timestamp()


def _assignment_tier(
    assignment: Assignment, days: int, due_soon_days: int
) -> int:
    if days < 0:
        return 0
    if days == 0:
        return 1
    if days <= due_soon_days and assignment.priority in {
        AssignmentPriority.HIGH,
        AssignmentPriority.URGENT,
    }:
        return 3
    return 4 if days <= due_soon_days else 6


def _assignment_due_reason(
    days: int, assignment: Assignment, local_now: datetime
) -> str:
    if days < 0:
        if assignment.due_date is None and assignment.due_at is not None:
            local_due = assignment.due_at.astimezone(local_now.tzinfo)
            calendar_days = max(0, (local_now.date() - local_due.date()).days)
            if calendar_days == 0:
                return "Overdue today"
            days = -calendar_days
        count = abs(days)
        return f"Overdue by {count} day{'s' if count != 1 else ''}"
    if days == 0:
        return "Due today"
    if days == 1:
        return "Due tomorrow"
    return f"Due in {days} days"


def _exam_reason(days: int) -> str:
    if days < 0:
        count = abs(days)
        return f"Exam date passed {count} day{'s' if count != 1 else ''} ago"
    if days == 0:
        return "Exam today"
    if days == 1:
        return "Exam tomorrow"
    return f"Exam in {days} days"


def _certification_target_reason(days: int) -> str:
    if days < 0:
        count = abs(days)
        return f"Certification target passed {count} day{'s' if count != 1 else ''} ago"
    if days == 0:
        return "Certification target today"
    if days == 1:
        return "Certification target tomorrow"
    return f"Certification target in {days} days"


def _record_id(value: int | None, label: str) -> int:
    if value is None:
        raise ValueError(f"Cannot prioritize an unpersisted {label}")
    return value


def _label(value: str) -> str:
    return value.replace("_", " ").title()


__all__ = ["PriorityKind", "SchoolPriorityEngine", "StudyPriority"]
