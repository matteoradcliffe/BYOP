from __future__ import annotations

from datetime import date, datetime

from app.core.actors import ActorContext, ActorSource
from app.core.modules import MorningItem, MorningSection

from .models import (
    Assignment,
    AssignmentPriority,
    CertificationStatus,
    CertificationTrack,
    Exam,
)
from .prioritization import PriorityKind, StudyPriority
from .service import SchoolApplicationService


_MORNING_ACTOR = ActorContext(
    actor_id="school-morning",
    display_name="School morning contributor",
    source=ActorSource.SYSTEM,
)


class SchoolMorningContributor:
    """Build a concise, deterministic School section without Calendar coupling."""

    name = "school"
    title = "School"
    priority = 15

    def __init__(
        self,
        service: SchoolApplicationService,
        *,
        max_items: int | None = None,
    ) -> None:
        resolved_limit = (
            service.config.morning_max_items if max_items is None else max_items
        )
        if (
            isinstance(resolved_limit, bool)
            or not isinstance(resolved_limit, int)
            or not 1 <= resolved_limit <= 10
        ):
            raise ValueError("max_items must be an integer from 1 to 10")
        self.service = service
        self.max_items = resolved_limit

    def build_morning_section(self) -> MorningSection | None:
        now = self.service.current_time()
        today = now.date()
        fetch_limit = max(20, self.max_items * 4)
        items: list[MorningItem] = []
        seen: set[tuple[str, int]] = set()

        overdue = self.service.list_overdue_assignments(
            _MORNING_ACTOR, limit=fetch_limit
        )
        for assignment in overdue:
            self._add_assignment(
                items,
                seen,
                assignment,
                detail=_overdue_detail(assignment, now),
            )

        due_soon = self.service.list_due_soon_assignments(
            _MORNING_ACTOR, limit=fetch_limit
        )
        for assignment in due_soon:
            if _assignment_local_date(assignment, self.service.timezone) == today:
                self._add_assignment(
                    items,
                    seen,
                    assignment,
                    detail="Due today" + _effort_suffix(assignment),
                )

        exams = self.service.list_upcoming_exams(
            _MORNING_ACTOR,
            days=self.service.config.imminent_exam_days,
            limit=fetch_limit,
        )
        for exam in exams:
            self._add_exam(items, seen, exam, now)

        for assignment in due_soon:
            due_date = _assignment_local_date(assignment, self.service.timezone)
            if (
                due_date > today
                and assignment.priority
                in {AssignmentPriority.HIGH, AssignmentPriority.URGENT}
            ):
                days = (due_date - today).days
                due = "Due tomorrow" if days == 1 else f"Due in {days} days"
                self._add_assignment(
                    items,
                    seen,
                    assignment,
                    detail=(
                        f"{due} - {assignment.priority.value.title()} priority"
                        + _effort_suffix(assignment)
                    ),
                )

        certifications = self.service.list_certifications(_MORNING_ACTOR)
        for track in certifications:
            if _meaningful_certification(track, today, self.service.config.certification_target_days):
                self._add_certification(items, seen, track, today)

        priorities = self.service.study_priorities(
            _MORNING_ACTOR, limit=fetch_limit
        )
        for recommendation in priorities:
            key = _priority_key(recommendation)
            if key in seen:
                continue
            detail = recommendation.reasons[0] if recommendation.reasons else "Recommended focus"
            if len(recommendation.reasons) > 1:
                detail += " - " + recommendation.reasons[1]
            items.append(
                MorningItem(
                    title=f"Focus: {recommendation.title}",
                    detail=detail,
                )
            )
            seen.add(key)
            if len(items) >= self.max_items:
                break

        bounded = tuple(items[: self.max_items])
        if not bounded:
            return None
        return MorningSection(
            module=self.name,
            title=self.title,
            items=bounded,
            priority=self.priority,
        )

    def _add_assignment(
        self,
        items: list[MorningItem],
        seen: set[tuple[str, int]],
        assignment: Assignment,
        *,
        detail: str,
    ) -> None:
        if len(items) >= self.max_items:
            return
        key = (PriorityKind.ASSIGNMENT.value, _persisted_id(assignment.id))
        if key in seen:
            return
        items.append(MorningItem(title=assignment.title, detail=detail))
        seen.add(key)

    def _add_exam(
        self,
        items: list[MorningItem],
        seen: set[tuple[str, int]],
        exam: Exam,
        now: datetime,
    ) -> None:
        if len(items) >= self.max_items:
            return
        key = (PriorityKind.EXAM.value, _persisted_id(exam.id))
        if key in seen:
            return
        local_exam = exam.exam_at.astimezone(self.service.timezone)
        days = (local_exam.date() - now.date()).days
        if days == 0:
            when = "Exam today"
        elif days == 1:
            when = "Exam tomorrow"
        else:
            when = f"Exam in {days} days"
        when += f" at {local_exam.strftime('%I:%M %p').lstrip('0')}"
        items.append(MorningItem(title=exam.title, detail=when))
        seen.add(key)

    def _add_certification(
        self,
        items: list[MorningItem],
        seen: set[tuple[str, int]],
        track: CertificationTrack,
        today: date,
    ) -> None:
        if len(items) >= self.max_items:
            return
        key = ("certification", _persisted_id(track.id))
        if key in seen:
            return
        assert track.target_date is not None
        days = (track.target_date - today).days
        if days < 0:
            count = abs(days)
            detail = f"Target passed {count} day{'s' if count != 1 else ''} ago"
        elif days == 0:
            detail = "Certification target today"
        elif days == 1:
            detail = "Certification target tomorrow"
        else:
            detail = f"Certification target in {days} days"
        items.append(MorningItem(title=track.name, detail=detail))
        seen.add(key)


def _assignment_local_date(assignment: Assignment, timezone) -> date:
    if assignment.due_date is not None:
        return assignment.due_date
    assert assignment.due_at is not None
    return assignment.due_at.astimezone(timezone).date()


def _overdue_detail(assignment: Assignment, now: datetime) -> str:
    if assignment.due_date is not None:
        days = (now.date() - assignment.due_date).days
    else:
        assert assignment.due_at is not None
        local_due = assignment.due_at.astimezone(now.tzinfo)
        days = (now.date() - local_due.date()).days
    if days <= 0:
        detail = "Overdue today"
    else:
        detail = f"Overdue by {days} day{'s' if days != 1 else ''}"
    return detail + _effort_suffix(assignment)


def _effort_suffix(assignment: Assignment) -> str:
    if assignment.estimated_minutes is None:
        return ""
    return f" - {assignment.estimated_minutes} min estimated"


def _meaningful_certification(
    track: CertificationTrack,
    today: date,
    target_days: int,
) -> bool:
    if track.status not in {
        CertificationStatus.STUDYING,
        CertificationStatus.SCHEDULED,
    }:
        return False
    if track.target_date is None:
        return False
    return (track.target_date - today).days <= target_days


def _priority_key(priority: StudyPriority) -> tuple[str, int]:
    return (priority.kind.value, priority.reference_id)


def _persisted_id(value: int | None) -> int:
    if value is None:
        raise ValueError("Morning items must be persisted before display")
    return value


__all__ = ["SchoolMorningContributor"]
