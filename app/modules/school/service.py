from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from typing import TypeVar
from zoneinfo import ZoneInfo

from app.core.actors import ActorContext, OwnerAuthorizationPolicy

from .config import SchoolConfig
from .models import (
    Assignment,
    AssignmentPriority,
    AssignmentStatus,
    CertificationObjective,
    CertificationStatus,
    CertificationTrack,
    Course,
    Exam,
    ExamStatus,
    MasteryLevel,
    QuizAttempt,
    StudySession,
)
from .prioritization import SchoolPriorityEngine, StudyPriority
from .quiz import (
    CertificationQuestionProvider,
    LocalCertificationQuestionProvider,
    NoQuizQuestionsError,
    QuizQuestion,
    QuizQuestionNotFoundError,
    QuizResult,
    choose_question,
    normalize_selected_option,
)
from .repository import SchoolRepository


EnumType = TypeVar("EnumType", bound=StrEnum)
_OPEN_ASSIGNMENT_STATUSES = {
    AssignmentStatus.NOT_STARTED,
    AssignmentStatus.IN_PROGRESS,
    AssignmentStatus.SUBMITTED,
}
_ACTIVE_CERTIFICATION_STATUSES = {
    CertificationStatus.PLANNED,
    CertificationStatus.STUDYING,
    CertificationStatus.SCHEDULED,
    CertificationStatus.PAUSED,
}


class SchoolNotFoundError(LookupError):
    """Raised when a requested School-owned record does not exist."""


@dataclass(frozen=True, slots=True)
class CertificationProgress:
    track: CertificationTrack
    objectives: tuple[CertificationObjective, ...]
    mastery_counts: dict[MasteryLevel, int]
    comfortable_or_mastered_count: int
    recent_study_minutes: int
    last_studied_at: datetime | None
    quiz_attempt_count: int = 0
    quiz_correct_count: int = 0

    @property
    def objective_count(self) -> int:
        return len(self.objectives)


@dataclass(frozen=True, slots=True)
class SchoolOverview:
    generated_at: datetime
    timezone_name: str
    active_courses: tuple[Course, ...]
    outstanding_assignments: tuple[Assignment, ...]
    upcoming_exams: tuple[Exam, ...]
    active_certifications: tuple[CertificationProgress, ...]
    top_priorities: tuple[StudyPriority, ...]


class SchoolApplicationService:
    """Authorized School and certification workflows over module-owned storage."""

    def __init__(
        self,
        repository: SchoolRepository,
        authorization: OwnerAuthorizationPolicy,
        timezone_name: str,
        *,
        config: SchoolConfig,
        question_provider: CertificationQuestionProvider | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.repository = repository
        self.authorization = authorization
        self.timezone_name = timezone_name
        self.timezone = ZoneInfo(timezone_name)
        self.config = config
        self.question_provider = question_provider or LocalCertificationQuestionProvider(
            config.quiz_questions
        )
        self.clock = clock or (lambda: datetime.now(UTC))
        self.priority_engine = SchoolPriorityEngine(
            due_soon_days=config.due_soon_days,
            imminent_exam_days=config.imminent_exam_days,
            certification_target_days=config.certification_target_days,
            recent_study_days=config.recent_study_days,
        )

    def current_time(self) -> datetime:
        return self._now().astimezone(self.timezone)

    # Courses
    def create_course(
        self,
        actor: ActorContext,
        *,
        code: str,
        name: str,
        term: str,
        instructor: str | None = None,
        location: str | None = None,
        importance: int = 3,
        notes: str = "",
    ) -> Course:
        self.authorization.require_mutation(actor)
        now = self._now()
        return self.repository.create_course(
            Course(
                code=code,
                name=name,
                term=term,
                instructor=instructor,
                location=location,
                importance=importance,
                notes=notes,
                created_at=now,
                updated_at=now,
            )
        )

    def get_course(self, actor: ActorContext, course_id: int) -> Course:
        self.authorization.require_read(actor)
        return self._get_course(course_id)

    def update_course(
        self, actor: ActorContext, course_id: int, **changes: object
    ) -> Course:
        self.authorization.require_mutation(actor)
        existing = self._get_course(course_id)
        self._validate_changes(
            changes,
            {
                "code",
                "name",
                "term",
                "instructor",
                "location",
                "importance",
                "notes",
                "active",
            },
            "course",
        )
        updated = replace(existing, **changes, updated_at=self._now())
        persisted = self.repository.update_course(updated)
        if persisted is None:
            raise SchoolNotFoundError(f"Course {course_id} was not found")
        return persisted

    def deactivate_course(self, actor: ActorContext, course_id: int) -> Course:
        return self.update_course(actor, course_id, active=False)

    def list_courses(
        self,
        actor: ActorContext,
        *,
        active_only: bool | None = True,
        term: str | None = None,
        limit: int = 200,
    ) -> tuple[Course, ...]:
        self.authorization.require_read(actor)
        return tuple(
            self.repository.list_courses(
                active_only=active_only,
                term=term,
                limit=self._positive_int(limit, "limit"),
            )
        )

    # Assignments
    def create_assignment(
        self,
        actor: ActorContext,
        *,
        course_id: int,
        title: str,
        due_at: datetime | None = None,
        due_date: date | None = None,
        description: str = "",
        status: AssignmentStatus | str = AssignmentStatus.NOT_STARTED,
        priority: AssignmentPriority | str = AssignmentPriority.NORMAL,
        estimated_minutes: int | None = None,
        actual_minutes: int | None = None,
        grade: str | None = None,
        notes: str = "",
    ) -> Assignment:
        self.authorization.require_mutation(actor)
        self._get_course(course_id)
        now = self._now()
        resolved_status = _enum(AssignmentStatus, status)
        return self.repository.create_assignment(
            Assignment(
                course_id=course_id,
                title=title,
                due_at=due_at,
                due_date=due_date,
                description=description,
                status=resolved_status,
                priority=priority,
                estimated_minutes=estimated_minutes,
                actual_minutes=actual_minutes,
                grade=grade,
                notes=notes,
                completed_at=(now if resolved_status is AssignmentStatus.COMPLETED else None),
                created_at=now,
                updated_at=now,
            )
        )

    def get_assignment(
        self, actor: ActorContext, assignment_id: int
    ) -> Assignment:
        self.authorization.require_read(actor)
        return self._get_assignment(assignment_id)

    def update_assignment(
        self, actor: ActorContext, assignment_id: int, **changes: object
    ) -> Assignment:
        self.authorization.require_mutation(actor)
        existing = self._get_assignment(assignment_id)
        self._validate_changes(
            changes,
            {
                "course_id",
                "title",
                "due_at",
                "due_date",
                "description",
                "status",
                "priority",
                "estimated_minutes",
                "actual_minutes",
                "grade",
                "notes",
            },
            "assignment",
        )
        if "course_id" in changes:
            self._get_course(self._positive_id(changes["course_id"], "course_id"))
        if "due_at" in changes and "due_date" not in changes:
            changes["due_date"] = None
        if "due_date" in changes and "due_at" not in changes:
            changes["due_at"] = None
        now = self._now()
        status = (
            existing.status
            if "status" not in changes
            else _enum(AssignmentStatus, changes["status"])
        )
        if "status" in changes:
            changes["status"] = status
        changes["completed_at"] = (
            existing.completed_at or now
            if status is AssignmentStatus.COMPLETED
            else None
        )
        updated = replace(existing, **changes, updated_at=now)
        persisted = self.repository.update_assignment(updated)
        if persisted is None:
            raise SchoolNotFoundError(f"Assignment {assignment_id} was not found")
        return persisted

    def mark_assignment_in_progress(
        self, actor: ActorContext, assignment_id: int
    ) -> Assignment:
        return self.update_assignment(
            actor, assignment_id, status=AssignmentStatus.IN_PROGRESS
        )

    def mark_assignment_submitted(
        self, actor: ActorContext, assignment_id: int
    ) -> Assignment:
        return self.update_assignment(
            actor, assignment_id, status=AssignmentStatus.SUBMITTED
        )

    def mark_assignment_completed(
        self,
        actor: ActorContext,
        assignment_id: int,
        *,
        actual_minutes: int | None = None,
        grade: str | None = None,
        notes: str | None = None,
    ) -> Assignment:
        changes: dict[str, object] = {"status": AssignmentStatus.COMPLETED}
        if actual_minutes is not None:
            changes["actual_minutes"] = actual_minutes
        if grade is not None:
            changes["grade"] = grade
        if notes is not None:
            changes["notes"] = notes
        return self.update_assignment(actor, assignment_id, **changes)

    def list_outstanding_assignments(
        self,
        actor: ActorContext,
        *,
        course_id: int | None = None,
        limit: int = 100,
    ) -> tuple[Assignment, ...]:
        self.authorization.require_read(actor)
        if course_id is not None:
            self._get_course(course_id)
        assignments = self.repository.list_outstanding_assignments(
            course_id=course_id,
            limit=self._positive_int(limit, "limit"),
        )
        return tuple(sorted(assignments, key=self._assignment_key))

    def list_overdue_assignments(
        self,
        actor: ActorContext,
        *,
        limit: int = 100,
    ) -> tuple[Assignment, ...]:
        now = self._authorized_now(actor)
        values = (
            item
            for item in self.repository.list_outstanding_assignments(limit=500)
            if self._assignment_overdue(item, now)
        )
        return tuple(sorted(values, key=self._assignment_key))[
            : self._positive_int(limit, "limit")
        ]

    def list_due_soon_assignments(
        self,
        actor: ActorContext,
        *,
        days: int | None = None,
        limit: int = 100,
    ) -> tuple[Assignment, ...]:
        now = self._authorized_now(actor)
        resolved_days = self.config.due_soon_days if days is None else self._positive_int(days, "days")
        last_date = now.astimezone(self.timezone).date() + timedelta(days=resolved_days)
        values = (
            item
            for item in self.repository.list_outstanding_assignments(limit=500)
            if not self._assignment_overdue(item, now)
            and self._assignment_local_date(item) <= last_date
        )
        return tuple(sorted(values, key=self._assignment_key))[
            : self._positive_int(limit, "limit")
        ]

    # Exams
    def create_exam(
        self,
        actor: ActorContext,
        *,
        course_id: int,
        title: str,
        exam_at: datetime,
        location: str | None = None,
        status: ExamStatus | str = ExamStatus.PLANNED,
        importance: int = 3,
        notes: str = "",
    ) -> Exam:
        self.authorization.require_mutation(actor)
        self._get_course(course_id)
        now = self._now()
        return self.repository.create_exam(
            Exam(
                course_id=course_id,
                title=title,
                exam_at=exam_at,
                location=location,
                status=status,
                importance=importance,
                notes=notes,
                created_at=now,
                updated_at=now,
            )
        )

    def get_exam(self, actor: ActorContext, exam_id: int) -> Exam:
        self.authorization.require_read(actor)
        return self._get_exam(exam_id)

    def update_exam(
        self, actor: ActorContext, exam_id: int, **changes: object
    ) -> Exam:
        self.authorization.require_mutation(actor)
        existing = self._get_exam(exam_id)
        self._validate_changes(
            changes,
            {"course_id", "title", "exam_at", "location", "status", "importance", "notes"},
            "exam",
        )
        if "course_id" in changes:
            self._get_course(self._positive_id(changes["course_id"], "course_id"))
        updated = replace(existing, **changes, updated_at=self._now())
        persisted = self.repository.update_exam(updated)
        if persisted is None:
            raise SchoolNotFoundError(f"Exam {exam_id} was not found")
        return persisted

    def list_upcoming_exams(
        self,
        actor: ActorContext,
        *,
        days: int = 120,
        limit: int = 100,
    ) -> tuple[Exam, ...]:
        now = self._authorized_now(actor)
        resolved_days = self._positive_int(days, "days")
        return tuple(
            self.repository.list_upcoming_exams(
                now,
                until=now + timedelta(days=resolved_days),
                limit=self._positive_int(limit, "limit"),
            )
        )

    # Certification tracks and objectives
    def create_certification(
        self,
        actor: ActorContext,
        *,
        name: str,
        provider: str,
        exam_code: str | None = None,
        target_date: date | None = None,
        status: CertificationStatus | str = CertificationStatus.PLANNED,
        importance: int = 3,
        notes: str = "",
    ) -> CertificationTrack:
        self.authorization.require_mutation(actor)
        now = self._now()
        resolved_status = _enum(CertificationStatus, status)
        return self.repository.create_certification_track(
            CertificationTrack(
                name=name,
                provider=provider,
                exam_code=exam_code,
                target_date=target_date,
                status=resolved_status,
                importance=importance,
                notes=notes,
                passed_at=(now if resolved_status is CertificationStatus.PASSED else None),
                created_at=now,
                updated_at=now,
            )
        )

    def get_certification(
        self, actor: ActorContext, certification_id: int
    ) -> CertificationTrack:
        self.authorization.require_read(actor)
        return self._get_certification(certification_id)

    def update_certification(
        self, actor: ActorContext, certification_id: int, **changes: object
    ) -> CertificationTrack:
        self.authorization.require_mutation(actor)
        existing = self._get_certification(certification_id)
        self._validate_changes(
            changes,
            {"name", "provider", "exam_code", "target_date", "status", "importance", "notes"},
            "certification",
        )
        now = self._now()
        status = (
            existing.status
            if "status" not in changes
            else _enum(CertificationStatus, changes["status"])
        )
        if "status" in changes:
            changes["status"] = status
        changes["passed_at"] = (
            existing.passed_at or now
            if status is CertificationStatus.PASSED
            else None
        )
        updated = replace(existing, **changes, updated_at=now)
        persisted = self.repository.update_certification_track(updated)
        if persisted is None:
            raise SchoolNotFoundError(f"Certification {certification_id} was not found")
        return persisted

    def start_certification(
        self, actor: ActorContext, certification_id: int
    ) -> CertificationTrack:
        return self.update_certification(
            actor, certification_id, status=CertificationStatus.STUDYING
        )

    def pause_certification(
        self, actor: ActorContext, certification_id: int
    ) -> CertificationTrack:
        track = self.get_certification(actor, certification_id)
        if track.status not in {
            CertificationStatus.STUDYING,
            CertificationStatus.SCHEDULED,
        }:
            raise ValueError("Only an active certification can be paused")
        return self.update_certification(
            actor, certification_id, status=CertificationStatus.PAUSED
        )

    def resume_certification(
        self, actor: ActorContext, certification_id: int
    ) -> CertificationTrack:
        track = self.get_certification(actor, certification_id)
        if track.status is not CertificationStatus.PAUSED:
            raise ValueError("Only a paused certification can be resumed")
        return self.update_certification(
            actor, certification_id, status=CertificationStatus.STUDYING
        )

    def mark_certification_passed(
        self, actor: ActorContext, certification_id: int
    ) -> CertificationTrack:
        track = self.get_certification(actor, certification_id)
        if track.status is CertificationStatus.CANCELLED:
            raise ValueError("A cancelled certification cannot be marked passed")
        return self.update_certification(
            actor, certification_id, status=CertificationStatus.PASSED
        )

    def list_certifications(
        self,
        actor: ActorContext,
        *,
        include_closed: bool = False,
        limit: int = 100,
    ) -> tuple[CertificationTrack, ...]:
        self.authorization.require_read(actor)
        statuses = None if include_closed else tuple(_ACTIVE_CERTIFICATION_STATUSES)
        return tuple(
            self.repository.list_certification_tracks(
                statuses=statuses,
                limit=self._positive_int(limit, "limit"),
            )
        )

    def create_objective(
        self,
        actor: ActorContext,
        certification_id: int,
        *,
        title: str,
        objective_code: str | None = None,
        description: str = "",
        weight: float | None = None,
        mastery: MasteryLevel | str = MasteryLevel.NOT_STARTED,
        notes: str = "",
    ) -> CertificationObjective:
        self.authorization.require_mutation(actor)
        self._get_certification(certification_id)
        now = self._now()
        return self.repository.create_objective(
            CertificationObjective(
                certification_track_id=certification_id,
                title=title,
                objective_code=objective_code,
                description=description,
                weight=weight,
                mastery=mastery,
                notes=notes,
                created_at=now,
                updated_at=now,
            )
        )

    def get_objective(
        self, actor: ActorContext, objective_id: int
    ) -> CertificationObjective:
        self.authorization.require_read(actor)
        return self._get_objective(objective_id)

    def update_objective(
        self, actor: ActorContext, objective_id: int, **changes: object
    ) -> CertificationObjective:
        self.authorization.require_mutation(actor)
        existing = self._get_objective(objective_id)
        self._validate_changes(
            changes,
            {"title", "objective_code", "description", "weight", "mastery", "notes"},
            "objective",
        )
        updated = replace(existing, **changes, updated_at=self._now())
        persisted = self.repository.update_objective(updated)
        if persisted is None:
            raise SchoolNotFoundError(f"Certification objective {objective_id} was not found")
        return persisted

    def update_objective_mastery(
        self,
        actor: ActorContext,
        objective_id: int,
        mastery: MasteryLevel | str,
    ) -> CertificationObjective:
        return self.update_objective(actor, objective_id, mastery=mastery)

    def list_objectives(
        self, actor: ActorContext, certification_id: int, *, limit: int = 500
    ) -> tuple[CertificationObjective, ...]:
        self.authorization.require_read(actor)
        self._get_certification(certification_id)
        return tuple(
            self.repository.list_objectives(
                certification_track_id=certification_id,
                limit=self._positive_int(limit, "limit"),
            )
        )

    # Study, overview, and prioritization
    def log_study_session(
        self,
        actor: ActorContext,
        duration_minutes: int,
        *,
        course_id: int | None = None,
        certification_track_id: int | None = None,
        certification_objective_id: int | None = None,
        started_at: datetime | None = None,
        activity_type: str = "study",
        notes: str = "",
        confidence_after: int | None = None,
    ) -> StudySession:
        self.authorization.require_mutation(actor)
        if course_id is not None:
            self._get_course(course_id)
        if certification_track_id is not None:
            self._get_certification(certification_track_id)
        if certification_objective_id is not None:
            objective = self._get_objective(certification_objective_id)
            if objective.certification_track_id != certification_track_id:
                raise ValueError("The objective does not belong to the selected certification")
        now = self._now()
        return self.repository.create_study_session(
            StudySession(
                started_at=started_at or now,
                duration_minutes=duration_minutes,
                activity_type=activity_type,
                course_id=course_id,
                certification_track_id=certification_track_id,
                certification_objective_id=certification_objective_id,
                notes=notes,
                confidence_after=confidence_after,
                created_at=now,
            )
        )

    def list_study_sessions(
        self,
        actor: ActorContext,
        *,
        course_id: int | None = None,
        certification_track_id: int | None = None,
        certification_objective_id: int | None = None,
        limit: int = 100,
    ) -> tuple[StudySession, ...]:
        self.authorization.require_read(actor)
        return tuple(
            self.repository.list_study_sessions(
                course_id=course_id,
                certification_track_id=certification_track_id,
                certification_objective_id=certification_objective_id,
                limit=self._positive_int(limit, "limit"),
            )
        )

    def certification_progress(
        self, actor: ActorContext, certification_id: int
    ) -> CertificationProgress:
        self.authorization.require_read(actor)
        track = self._get_certification(certification_id)
        return self._certification_progress(track, self._now())

    def study_priorities(
        self, actor: ActorContext, *, limit: int | None = None
    ) -> tuple[StudyPriority, ...]:
        now = self._authorized_now(actor)
        resolved_limit = self.config.priority_limit if limit is None else self._positive_int(limit, "limit")
        tracks = tuple(
            self.repository.list_certification_tracks(
                statuses=tuple(_ACTIVE_CERTIFICATION_STATUSES), limit=200
            )
        )
        return self.priority_engine.rank(
            assignments=tuple(self.repository.list_outstanding_assignments(limit=500)),
            exams=tuple(self.repository.list_upcoming_exams(now, limit=200)),
            certification_tracks=tracks,
            objectives=tuple(self.repository.list_objectives(limit=1000)),
            study_sessions=tuple(self.repository.list_study_sessions(limit=1000)),
            quiz_attempts=tuple(self.repository.list_quiz_attempts(limit=1000)),
            now=now,
            timezone=self.timezone,
            limit=resolved_limit,
        )

    def overview(
        self,
        actor: ActorContext,
        *,
        assignment_limit: int = 3,
        exam_limit: int = 3,
        certification_limit: int = 3,
    ) -> SchoolOverview:
        now = self._authorized_now(actor)
        tracks = tuple(
            self.repository.list_certification_tracks(
                statuses=tuple(_ACTIVE_CERTIFICATION_STATUSES),
                limit=self._positive_int(certification_limit, "certification_limit"),
            )
        )
        return SchoolOverview(
            generated_at=now.astimezone(self.timezone),
            timezone_name=self.timezone_name,
            active_courses=tuple(self.repository.list_courses(active_only=True, limit=100)),
            outstanding_assignments=tuple(
                sorted(
                    self.repository.list_outstanding_assignments(limit=500),
                    key=self._assignment_key,
                )[: self._positive_int(assignment_limit, "assignment_limit")]
            ),
            upcoming_exams=tuple(
                self.repository.list_upcoming_exams(
                    now,
                    limit=self._positive_int(exam_limit, "exam_limit"),
                )
            ),
            active_certifications=tuple(
                self._certification_progress(track, now) for track in tracks
            ),
            top_priorities=self.study_priorities(actor),
        )

    # Offline quiz workflows
    def next_quiz_question(
        self,
        actor: ActorContext,
        certification_id: int | None = None,
        *,
        objective_id: int | None = None,
    ) -> QuizQuestion:
        self.authorization.require_read(actor)
        if certification_id is not None:
            track = self._get_certification(certification_id)
            objective = self._quiz_objective(track, objective_id)
            questions = self.question_provider.questions_for(track, objective)
            attempts = self.repository.list_quiz_attempts(
                certification_track_id=track.id, limit=1000
            )
            return replace(
                choose_question(questions, attempts),
                certification_track_id=track.id,
            )

        if objective_id is not None:
            raise ValueError("objective_id requires a certification_id")
        for track in self.repository.list_certification_tracks(
            statuses=tuple(_ACTIVE_CERTIFICATION_STATUSES), limit=200
        ):
            questions = self.question_provider.questions_for(track)
            if questions:
                attempts = self.repository.list_quiz_attempts(
                    certification_track_id=track.id, limit=1000
                )
                return replace(
                    choose_question(questions, attempts),
                    certification_track_id=track.id,
                )
        raise NoQuizQuestionsError(
            "No offline practice questions match an active certification"
        )

    def answer_quiz_question(
        self,
        actor: ActorContext,
        certification_id: int,
        question_key: str,
        selected_option: object,
        *,
        objective_id: int | None = None,
    ) -> QuizResult:
        self.authorization.require_mutation(actor)
        track = self._get_certification(certification_id)
        objective = self._quiz_objective(track, objective_id)
        question = self.question_provider.get_question(question_key)
        if question is None or question not in self.question_provider.questions_for(
            track, objective
        ):
            raise QuizQuestionNotFoundError(
                "The question is not available for the selected certification"
            )
        if objective is None:
            objective = self._matching_objective(track, question)
        question = replace(question, certification_track_id=track.id)
        selected = normalize_selected_option(question, selected_option)
        now = self._now()
        attempt = self.repository.create_quiz_attempt(
            QuizAttempt(
                certification_track_id=certification_id,
                certification_objective_id=(None if objective is None else objective.id),
                question_key=question.key,
                correct=selected == question.correct_option,
                answered_at=now,
                created_at=now,
            )
        )
        return QuizResult(
            question=question,
            selected_option=selected,
            correct=attempt.correct,
            explanation=question.explanation,
            attempt=attempt,
        )

    def quiz_history(
        self,
        actor: ActorContext,
        *,
        certification_id: int | None = None,
        limit: int = 100,
    ) -> tuple[QuizAttempt, ...]:
        self.authorization.require_read(actor)
        if certification_id is not None:
            self._get_certification(certification_id)
        return tuple(
            self.repository.list_quiz_attempts(
                certification_track_id=certification_id,
                limit=self._positive_int(limit, "limit"),
            )
        )

    # Internal helpers
    def _certification_progress(
        self, track: CertificationTrack, now: datetime
    ) -> CertificationProgress:
        objectives = tuple(
            self.repository.list_objectives(
                certification_track_id=track.id, limit=500
            )
        )
        counts = {level: 0 for level in MasteryLevel}
        for objective in objectives:
            counts[objective.mastery] += 1
        sessions = tuple(
            self.repository.list_study_sessions(
                certification_track_id=track.id, limit=1000
            )
        )
        cutoff = now - timedelta(days=self.config.recent_study_days)
        attempts = tuple(
            self.repository.list_quiz_attempts(
                certification_track_id=track.id, limit=1000
            )
        )
        last_studied = max(
            (session.started_at for session in sessions), default=None
        )
        return CertificationProgress(
            track=track,
            objectives=objectives,
            mastery_counts=counts,
            comfortable_or_mastered_count=(
                counts[MasteryLevel.COMFORTABLE] + counts[MasteryLevel.MASTERED]
            ),
            recent_study_minutes=sum(
                session.duration_minutes
                for session in sessions
                if session.started_at >= cutoff
            ),
            last_studied_at=(
                None
                if last_studied is None
                else last_studied.astimezone(self.timezone)
            ),
            quiz_attempt_count=len(attempts),
            quiz_correct_count=sum(attempt.correct for attempt in attempts),
        )

    def _quiz_objective(
        self, track: CertificationTrack, objective_id: int | None
    ) -> CertificationObjective | None:
        if objective_id is None:
            return None
        objective = self._get_objective(objective_id)
        if objective.certification_track_id != track.id:
            raise ValueError("The objective does not belong to the selected certification")
        return objective

    def _matching_objective(
        self, track: CertificationTrack, question: QuizQuestion
    ) -> CertificationObjective | None:
        key = _match_key(question.objective)
        matches = tuple(
            objective
            for objective in self.repository.list_objectives(
                certification_track_id=track.id, limit=500
            )
            if key
            in {
                _match_key(objective.title),
                _match_key(objective.objective_code or ""),
            }
        )
        return matches[0] if len(matches) == 1 else None

    def _get_course(self, course_id: object) -> Course:
        resolved = self._positive_id(course_id, "course_id")
        course = self.repository.get_course(resolved)
        if course is None:
            raise SchoolNotFoundError(f"Course {resolved} was not found")
        return course

    def _get_assignment(self, assignment_id: object) -> Assignment:
        resolved = self._positive_id(assignment_id, "assignment_id")
        assignment = self.repository.get_assignment(resolved)
        if assignment is None:
            raise SchoolNotFoundError(f"Assignment {resolved} was not found")
        return assignment

    def _get_exam(self, exam_id: object) -> Exam:
        resolved = self._positive_id(exam_id, "exam_id")
        exam = self.repository.get_exam(resolved)
        if exam is None:
            raise SchoolNotFoundError(f"Exam {resolved} was not found")
        return exam

    def _get_certification(self, certification_id: object) -> CertificationTrack:
        resolved = self._positive_id(certification_id, "certification_id")
        track = self.repository.get_certification_track(resolved)
        if track is None:
            raise SchoolNotFoundError(f"Certification {resolved} was not found")
        return track

    def _get_objective(self, objective_id: object) -> CertificationObjective:
        resolved = self._positive_id(objective_id, "objective_id")
        objective = self.repository.get_objective(resolved)
        if objective is None:
            raise SchoolNotFoundError(
                f"Certification objective {resolved} was not found"
            )
        return objective

    def _authorized_now(self, actor: ActorContext) -> datetime:
        self.authorization.require_read(actor)
        return self._now()

    def _now(self) -> datetime:
        value = self.clock()
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("School clock must return a timezone-aware datetime")
        return value.astimezone(UTC)

    def _assignment_overdue(self, item: Assignment, now: datetime) -> bool:
        if item.due_date is not None:
            return item.due_date < now.astimezone(self.timezone).date()
        assert item.due_at is not None
        return item.due_at < now

    def _assignment_local_date(self, item: Assignment) -> date:
        if item.due_date is not None:
            return item.due_date
        assert item.due_at is not None
        return item.due_at.astimezone(self.timezone).date()

    def _assignment_key(self, item: Assignment) -> tuple[object, ...]:
        local_date = self._assignment_local_date(item)
        timed_value = (
            datetime.combine(local_date, datetime.max.time(), tzinfo=self.timezone)
            if item.due_at is None
            else item.due_at.astimezone(self.timezone)
        )
        priority = {
            AssignmentPriority.URGENT: 0,
            AssignmentPriority.HIGH: 1,
            AssignmentPriority.NORMAL: 2,
            AssignmentPriority.LOW: 3,
        }[item.priority]
        return (timed_value, priority, item.title.casefold(), item.id or 0)

    @staticmethod
    def _validate_changes(
        changes: dict[str, object], allowed: set[str], label: str
    ) -> None:
        if not changes:
            raise ValueError(f"At least one {label} field must be updated")
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError(
                f"Unsupported {label} field(s): {', '.join(sorted(unknown))}"
            )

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


def _enum(enum_type: type[EnumType], value: object) -> EnumType:
    if isinstance(value, enum_type):
        return value
    normalized = str(value).strip().casefold().replace("-", "_").replace(" ", "_")
    try:
        return enum_type(normalized)
    except ValueError as exc:
        raise ValueError(f"Invalid {enum_type.__name__}: {value!r}") from exc


def _match_key(value: str) -> str:
    return "".join(character for character in value.casefold() if character.isalnum())


__all__ = [
    "CertificationProgress",
    "SchoolApplicationService",
    "SchoolNotFoundError",
    "SchoolOverview",
]
