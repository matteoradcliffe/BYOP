from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import TypeVar

from app.core.database import SQLiteDatabase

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


EnumType = TypeVar("EnumType", bound=StrEnum)
_OPEN_ASSIGNMENT_STATUSES = (
    AssignmentStatus.NOT_STARTED,
    AssignmentStatus.IN_PROGRESS,
    AssignmentStatus.SUBMITTED,
)


class SchoolRepository(SQLiteDatabase):
    """SQLite persistence owned exclusively by the School module."""

    def create_course(self, course: Course) -> Course:
        _require_new(course.id, "course")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO school_courses (
                    code, name, term, instructor, location, importance, notes,
                    active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._course_values(course),
            )
        return replace(course, id=int(cursor.lastrowid))

    def get_course(self, course_id: int) -> Course | None:
        row = self._get_row("school_courses", course_id)
        return None if row is None else self._row_to_course(row)

    def update_course(self, course: Course) -> Course | None:
        _require_existing(course.id, "course")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE school_courses SET
                    code = ?, name = ?, term = ?, instructor = ?, location = ?,
                    importance = ?, notes = ?, active = ?, updated_at = ?
                WHERE id = ?
                """,
                (*self._course_values(course)[:8], course.updated_at.isoformat(), course.id),
            )
        return course if cursor.rowcount == 1 else None

    def delete_course(self, course_id: int) -> bool:
        return self._delete("school_courses", course_id)

    def list_courses(
        self,
        *,
        active_only: bool | None = True,
        term: str | None = None,
        limit: int = 200,
    ) -> list[Course]:
        clauses: list[str] = []
        parameters: list[object] = []
        if active_only is not None and not isinstance(active_only, bool):
            raise ValueError("active_only must be true, false, or null")
        if active_only:
            clauses.append("active = ?")
            parameters.append(1)
        if term is not None:
            clauses.append("term = ? COLLATE NOCASE")
            parameters.append(_required_text(term, "term"))
        parameters.append(_limit(limit))
        rows = self._select(
            "school_courses",
            clauses,
            "active DESC, term COLLATE NOCASE ASC, code COLLATE NOCASE ASC, id ASC",
            parameters,
        )
        return [self._row_to_course(row) for row in rows]

    def create_assignment(self, assignment: Assignment) -> Assignment:
        _require_new(assignment.id, "assignment")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO school_assignments (
                    course_id, title, due_at, due_date, description, status,
                    priority, estimated_minutes, actual_minutes, grade, notes,
                    completed_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._assignment_values(assignment),
            )
        return replace(assignment, id=int(cursor.lastrowid))

    def get_assignment(self, assignment_id: int) -> Assignment | None:
        row = self._get_row("school_assignments", assignment_id)
        return None if row is None else self._row_to_assignment(row)

    def update_assignment(self, assignment: Assignment) -> Assignment | None:
        _require_existing(assignment.id, "assignment")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE school_assignments SET
                    course_id = ?, title = ?, due_at = ?, due_date = ?,
                    description = ?, status = ?, priority = ?,
                    estimated_minutes = ?, actual_minutes = ?, grade = ?,
                    notes = ?, completed_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    *self._assignment_values(assignment)[:12],
                    assignment.updated_at.isoformat(),
                    assignment.id,
                ),
            )
        return assignment if cursor.rowcount == 1 else None

    def delete_assignment(self, assignment_id: int) -> bool:
        return self._delete("school_assignments", assignment_id)

    def list_assignments(
        self,
        *,
        course_id: int | None = None,
        statuses: Sequence[AssignmentStatus | str] | None = None,
        limit: int = 500,
    ) -> list[Assignment]:
        clauses: list[str] = []
        parameters: list[object] = []
        if course_id is not None:
            clauses.append("course_id = ?")
            parameters.append(_positive_id(course_id))
        if statuses is not None:
            values = _enum_values(AssignmentStatus, statuses)
            if not values:
                return []
            clauses.append(f"status IN ({_placeholders(values)})")
            parameters.extend(values)
        parameters.append(_limit(limit))
        rows = self._select(
            "school_assignments",
            clauses,
            """
            COALESCE(substr(due_at, 1, 10), due_date) ASC,
            due_at IS NULL ASC,
            due_at ASC,
            CASE priority
                WHEN 'urgent' THEN 0 WHEN 'high' THEN 1
                WHEN 'normal' THEN 2 WHEN 'low' THEN 3 ELSE 4
            END,
            title COLLATE NOCASE ASC,
            id ASC
            """,
            parameters,
        )
        return [self._row_to_assignment(row) for row in rows]

    def list_outstanding_assignments(
        self, *, course_id: int | None = None, limit: int = 500
    ) -> list[Assignment]:
        return self.list_assignments(
            course_id=course_id,
            statuses=_OPEN_ASSIGNMENT_STATUSES,
            limit=limit,
        )

    def create_exam(self, exam: Exam) -> Exam:
        _require_new(exam.id, "exam")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO school_exams (
                    course_id, title, exam_at, location, status, importance,
                    notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._exam_values(exam),
            )
        return replace(exam, id=int(cursor.lastrowid))

    def get_exam(self, exam_id: int) -> Exam | None:
        row = self._get_row("school_exams", exam_id)
        return None if row is None else self._row_to_exam(row)

    def update_exam(self, exam: Exam) -> Exam | None:
        _require_existing(exam.id, "exam")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE school_exams SET
                    course_id = ?, title = ?, exam_at = ?, location = ?,
                    status = ?, importance = ?, notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (*self._exam_values(exam)[:7], exam.updated_at.isoformat(), exam.id),
            )
        return exam if cursor.rowcount == 1 else None

    def delete_exam(self, exam_id: int) -> bool:
        return self._delete("school_exams", exam_id)

    def list_exams(
        self,
        *,
        course_id: int | None = None,
        statuses: Sequence[ExamStatus | str] | None = None,
        start_at: datetime | None = None,
        end_at: datetime | None = None,
        limit: int = 200,
    ) -> list[Exam]:
        clauses: list[str] = []
        parameters: list[object] = []
        if course_id is not None:
            clauses.append("course_id = ?")
            parameters.append(_positive_id(course_id))
        if statuses is not None:
            values = _enum_values(ExamStatus, statuses)
            if not values:
                return []
            clauses.append(f"status IN ({_placeholders(values)})")
            parameters.extend(values)
        _append_datetime_range(clauses, parameters, "exam_at", start_at, end_at)
        parameters.append(_limit(limit))
        rows = self._select(
            "school_exams",
            clauses,
            "exam_at ASC, importance DESC, title COLLATE NOCASE ASC, id ASC",
            parameters,
        )
        return [self._row_to_exam(row) for row in rows]

    def list_upcoming_exams(
        self,
        now: datetime,
        *,
        until: datetime | None = None,
        limit: int = 100,
    ) -> list[Exam]:
        return self.list_exams(
            statuses=(ExamStatus.PLANNED,),
            start_at=now,
            end_at=until,
            limit=limit,
        )

    def create_certification_track(
        self, track: CertificationTrack
    ) -> CertificationTrack:
        _require_new(track.id, "certification track")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO certification_tracks (
                    name, provider, exam_code, target_date, status, importance,
                    notes, passed_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._track_values(track),
            )
        return replace(track, id=int(cursor.lastrowid))

    def get_certification_track(
        self, certification_track_id: int
    ) -> CertificationTrack | None:
        row = self._get_row("certification_tracks", certification_track_id)
        return None if row is None else self._row_to_track(row)

    def update_certification_track(
        self, track: CertificationTrack
    ) -> CertificationTrack | None:
        _require_existing(track.id, "certification track")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE certification_tracks SET
                    name = ?, provider = ?, exam_code = ?, target_date = ?,
                    status = ?, importance = ?, notes = ?, passed_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (*self._track_values(track)[:8], track.updated_at.isoformat(), track.id),
            )
        return track if cursor.rowcount == 1 else None

    def delete_certification_track(self, certification_track_id: int) -> bool:
        return self._delete("certification_tracks", certification_track_id)

    def list_certification_tracks(
        self,
        *,
        statuses: Sequence[CertificationStatus | str] | None = None,
        limit: int = 200,
    ) -> list[CertificationTrack]:
        clauses: list[str] = []
        parameters: list[object] = []
        if statuses is not None:
            values = _enum_values(CertificationStatus, statuses)
            if not values:
                return []
            clauses.append(f"status IN ({_placeholders(values)})")
            parameters.extend(values)
        parameters.append(_limit(limit))
        rows = self._select(
            "certification_tracks",
            clauses,
            """
            target_date IS NULL ASC,
            target_date ASC,
            importance DESC,
            name COLLATE NOCASE ASC,
            id ASC
            """,
            parameters,
        )
        return [self._row_to_track(row) for row in rows]

    def create_objective(
        self, objective: CertificationObjective
    ) -> CertificationObjective:
        _require_new(objective.id, "certification objective")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO certification_objectives (
                    certification_track_id, title, objective_code, description,
                    weight, mastery, notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._objective_values(objective),
            )
        return replace(objective, id=int(cursor.lastrowid))

    def get_objective(self, objective_id: int) -> CertificationObjective | None:
        row = self._get_row("certification_objectives", objective_id)
        return None if row is None else self._row_to_objective(row)

    def update_objective(
        self, objective: CertificationObjective
    ) -> CertificationObjective | None:
        _require_existing(objective.id, "certification objective")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE certification_objectives SET
                    certification_track_id = ?, title = ?, objective_code = ?,
                    description = ?, weight = ?, mastery = ?, notes = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    *self._objective_values(objective)[:7],
                    objective.updated_at.isoformat(),
                    objective.id,
                ),
            )
        return objective if cursor.rowcount == 1 else None

    def delete_objective(self, objective_id: int) -> bool:
        return self._delete("certification_objectives", objective_id)

    def list_objectives(
        self,
        *,
        certification_track_id: int | None = None,
        mastery_levels: Sequence[MasteryLevel | str] | None = None,
        limit: int = 500,
    ) -> list[CertificationObjective]:
        clauses: list[str] = []
        parameters: list[object] = []
        if certification_track_id is not None:
            clauses.append("certification_track_id = ?")
            parameters.append(_positive_id(certification_track_id))
        if mastery_levels is not None:
            values = _enum_values(MasteryLevel, mastery_levels)
            if not values:
                return []
            clauses.append(f"mastery IN ({_placeholders(values)})")
            parameters.extend(values)
        parameters.append(_limit(limit))
        rows = self._select(
            "certification_objectives",
            clauses,
            """
            certification_track_id ASC,
            CASE mastery
                WHEN 'not_started' THEN 0 WHEN 'learning' THEN 1
                WHEN 'practicing' THEN 2 WHEN 'comfortable' THEN 3
                WHEN 'mastered' THEN 4 ELSE 5
            END,
            objective_code IS NULL ASC,
            objective_code COLLATE NOCASE ASC,
            title COLLATE NOCASE ASC,
            id ASC
            """,
            parameters,
        )
        return [self._row_to_objective(row) for row in rows]

    def create_study_session(self, session: StudySession) -> StudySession:
        _require_new(session.id, "study session")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO study_sessions (
                    started_at, duration_minutes, activity_type, course_id,
                    certification_track_id, certification_objective_id, notes,
                    confidence_after, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._session_values(session),
            )
        return replace(session, id=int(cursor.lastrowid))

    def get_study_session(self, study_session_id: int) -> StudySession | None:
        row = self._get_row("study_sessions", study_session_id)
        return None if row is None else self._row_to_session(row)

    def update_study_session(self, session: StudySession) -> StudySession | None:
        _require_existing(session.id, "study session")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE study_sessions SET
                    started_at = ?, duration_minutes = ?, activity_type = ?,
                    course_id = ?, certification_track_id = ?,
                    certification_objective_id = ?, notes = ?, confidence_after = ?
                WHERE id = ?
                """,
                (*self._session_values(session)[:8], session.id),
            )
        return session if cursor.rowcount == 1 else None

    def delete_study_session(self, study_session_id: int) -> bool:
        return self._delete("study_sessions", study_session_id)

    def list_study_sessions(
        self,
        *,
        start_at: datetime | None = None,
        end_at: datetime | None = None,
        course_id: int | None = None,
        certification_track_id: int | None = None,
        certification_objective_id: int | None = None,
        limit: int = 500,
        newest_first: bool = True,
    ) -> list[StudySession]:
        clauses: list[str] = []
        parameters: list[object] = []
        _append_datetime_range(clauses, parameters, "started_at", start_at, end_at)
        for column, value in (
            ("course_id", course_id),
            ("certification_track_id", certification_track_id),
            ("certification_objective_id", certification_objective_id),
        ):
            if value is not None:
                clauses.append(f"{column} = ?")
                parameters.append(_positive_id(value))
        direction = _direction(newest_first)
        parameters.append(_limit(limit))
        rows = self._select(
            "study_sessions",
            clauses,
            f"started_at {direction}, id {direction}",
            parameters,
        )
        return [self._row_to_session(row) for row in rows]

    def create_quiz_attempt(self, attempt: QuizAttempt) -> QuizAttempt:
        _require_new(attempt.id, "quiz attempt")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO school_quiz_attempts (
                    certification_track_id, certification_objective_id,
                    question_key, correct, answered_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                self._quiz_values(attempt),
            )
        return replace(attempt, id=int(cursor.lastrowid))

    def get_quiz_attempt(self, quiz_attempt_id: int) -> QuizAttempt | None:
        row = self._get_row("school_quiz_attempts", quiz_attempt_id)
        return None if row is None else self._row_to_quiz(row)

    def update_quiz_attempt(self, attempt: QuizAttempt) -> QuizAttempt | None:
        _require_existing(attempt.id, "quiz attempt")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE school_quiz_attempts SET
                    certification_track_id = ?, certification_objective_id = ?,
                    question_key = ?, correct = ?, answered_at = ?
                WHERE id = ?
                """,
                (*self._quiz_values(attempt)[:5], attempt.id),
            )
        return attempt if cursor.rowcount == 1 else None

    def delete_quiz_attempt(self, quiz_attempt_id: int) -> bool:
        return self._delete("school_quiz_attempts", quiz_attempt_id)

    def list_quiz_attempts(
        self,
        *,
        certification_track_id: int | None = None,
        certification_objective_id: int | None = None,
        correct: bool | None = None,
        start_at: datetime | None = None,
        end_at: datetime | None = None,
        limit: int = 500,
        newest_first: bool = True,
    ) -> list[QuizAttempt]:
        clauses: list[str] = []
        parameters: list[object] = []
        for column, value in (
            ("certification_track_id", certification_track_id),
            ("certification_objective_id", certification_objective_id),
        ):
            if value is not None:
                clauses.append(f"{column} = ?")
                parameters.append(_positive_id(value))
        if correct is not None:
            if not isinstance(correct, bool):
                raise ValueError("correct must be true, false, or null")
            clauses.append("correct = ?")
            parameters.append(int(correct))
        _append_datetime_range(clauses, parameters, "answered_at", start_at, end_at)
        direction = _direction(newest_first)
        parameters.append(_limit(limit))
        rows = self._select(
            "school_quiz_attempts",
            clauses,
            f"answered_at {direction}, id {direction}",
            parameters,
        )
        return [self._row_to_quiz(row) for row in rows]

    def _get_row(self, table: str, record_id: int) -> sqlite3.Row | None:
        _positive_id(record_id)
        with self.connect() as connection:
            return connection.execute(
                f"SELECT * FROM {table} WHERE id = ?", (record_id,)
            ).fetchone()

    def _delete(self, table: str, record_id: int) -> bool:
        _positive_id(record_id)
        with self.connect() as connection:
            cursor = connection.execute(
                f"DELETE FROM {table} WHERE id = ?", (record_id,)
            )
        return cursor.rowcount == 1

    def _select(
        self,
        table: str,
        clauses: Sequence[str],
        order_by: str,
        parameters: Sequence[object],
    ) -> list[sqlite3.Row]:
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.connect() as connection:
            return connection.execute(
                f"SELECT * FROM {table} {where} ORDER BY {order_by} LIMIT ?",
                parameters,
            ).fetchall()

    @staticmethod
    def _course_values(course: Course) -> tuple[object, ...]:
        return (
            course.code,
            course.name,
            course.term,
            course.instructor,
            course.location,
            course.importance,
            course.notes,
            int(course.active),
            course.created_at.isoformat(),
            course.updated_at.isoformat(),
        )

    @staticmethod
    def _assignment_values(assignment: Assignment) -> tuple[object, ...]:
        return (
            assignment.course_id,
            assignment.title,
            _datetime_or_none(assignment.due_at),
            assignment.due_date.isoformat() if assignment.due_date is not None else None,
            assignment.description,
            assignment.status.value,
            assignment.priority.value,
            assignment.estimated_minutes,
            assignment.actual_minutes,
            assignment.grade,
            assignment.notes,
            _datetime_or_none(assignment.completed_at),
            assignment.created_at.isoformat(),
            assignment.updated_at.isoformat(),
        )

    @staticmethod
    def _exam_values(exam: Exam) -> tuple[object, ...]:
        return (
            exam.course_id,
            exam.title,
            exam.exam_at.isoformat(),
            exam.location,
            exam.status.value,
            exam.importance,
            exam.notes,
            exam.created_at.isoformat(),
            exam.updated_at.isoformat(),
        )

    @staticmethod
    def _track_values(track: CertificationTrack) -> tuple[object, ...]:
        return (
            track.name,
            track.provider,
            track.exam_code,
            track.target_date.isoformat() if track.target_date is not None else None,
            track.status.value,
            track.importance,
            track.notes,
            _datetime_or_none(track.passed_at),
            track.created_at.isoformat(),
            track.updated_at.isoformat(),
        )

    @staticmethod
    def _objective_values(objective: CertificationObjective) -> tuple[object, ...]:
        return (
            objective.certification_track_id,
            objective.title,
            objective.objective_code,
            objective.description,
            objective.weight,
            objective.mastery.value,
            objective.notes,
            objective.created_at.isoformat(),
            objective.updated_at.isoformat(),
        )

    @staticmethod
    def _session_values(session: StudySession) -> tuple[object, ...]:
        return (
            session.started_at.isoformat(),
            session.duration_minutes,
            session.activity_type,
            session.course_id,
            session.certification_track_id,
            session.certification_objective_id,
            session.notes,
            session.confidence_after,
            session.created_at.isoformat(),
        )

    @staticmethod
    def _quiz_values(attempt: QuizAttempt) -> tuple[object, ...]:
        return (
            attempt.certification_track_id,
            attempt.certification_objective_id,
            attempt.question_key,
            int(attempt.correct),
            attempt.answered_at.isoformat(),
            attempt.created_at.isoformat(),
        )

    @staticmethod
    def _row_to_course(row: sqlite3.Row) -> Course:
        return Course(
            id=row["id"],
            code=row["code"],
            name=row["name"],
            term=row["term"],
            instructor=row["instructor"],
            location=row["location"],
            importance=row["importance"],
            notes=row["notes"],
            active=bool(row["active"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    @staticmethod
    def _row_to_assignment(row: sqlite3.Row) -> Assignment:
        return Assignment(
            id=row["id"],
            course_id=row["course_id"],
            title=row["title"],
            due_at=_datetime_from_optional(row["due_at"]),
            due_date=_date_from_optional(row["due_date"]),
            description=row["description"],
            status=row["status"],
            priority=row["priority"],
            estimated_minutes=row["estimated_minutes"],
            actual_minutes=row["actual_minutes"],
            grade=row["grade"],
            notes=row["notes"],
            completed_at=_datetime_from_optional(row["completed_at"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    @staticmethod
    def _row_to_exam(row: sqlite3.Row) -> Exam:
        return Exam(
            id=row["id"],
            course_id=row["course_id"],
            title=row["title"],
            exam_at=datetime.fromisoformat(row["exam_at"]),
            location=row["location"],
            status=row["status"],
            importance=row["importance"],
            notes=row["notes"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    @staticmethod
    def _row_to_track(row: sqlite3.Row) -> CertificationTrack:
        return CertificationTrack(
            id=row["id"],
            name=row["name"],
            provider=row["provider"],
            exam_code=row["exam_code"],
            target_date=_date_from_optional(row["target_date"]),
            status=row["status"],
            importance=row["importance"],
            notes=row["notes"],
            passed_at=_datetime_from_optional(row["passed_at"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    @staticmethod
    def _row_to_objective(row: sqlite3.Row) -> CertificationObjective:
        return CertificationObjective(
            id=row["id"],
            certification_track_id=row["certification_track_id"],
            title=row["title"],
            objective_code=row["objective_code"],
            description=row["description"],
            weight=row["weight"],
            mastery=row["mastery"],
            notes=row["notes"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    @staticmethod
    def _row_to_session(row: sqlite3.Row) -> StudySession:
        return StudySession(
            id=row["id"],
            started_at=datetime.fromisoformat(row["started_at"]),
            duration_minutes=row["duration_minutes"],
            activity_type=row["activity_type"],
            course_id=row["course_id"],
            certification_track_id=row["certification_track_id"],
            certification_objective_id=row["certification_objective_id"],
            notes=row["notes"],
            confidence_after=row["confidence_after"],
            created_at=datetime.fromisoformat(row["created_at"]),
        )

    @staticmethod
    def _row_to_quiz(row: sqlite3.Row) -> QuizAttempt:
        return QuizAttempt(
            id=row["id"],
            certification_track_id=row["certification_track_id"],
            certification_objective_id=row["certification_objective_id"],
            question_key=row["question_key"],
            correct=bool(row["correct"]),
            answered_at=datetime.fromisoformat(row["answered_at"]),
            created_at=datetime.fromisoformat(row["created_at"]),
        )


def _require_new(record_id: int | None, label: str) -> None:
    if record_id is not None:
        raise ValueError(f"A new {label} cannot already have an ID")


def _require_existing(record_id: int | None, label: str) -> int:
    if record_id is None:
        raise ValueError(f"Cannot update a {label} without an ID")
    return _positive_id(record_id)


def _positive_id(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("IDs must be positive integers")
    return value


def _required_text(value: object, field_name: str) -> str:
    normalized = " ".join(str(value).split()).strip()
    if not normalized:
        raise ValueError(f"{field_name} cannot be empty")
    return normalized


def _limit(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("limit must be a positive integer")
    return min(value, 1000)


def _direction(newest_first: bool) -> str:
    if not isinstance(newest_first, bool):
        raise ValueError("newest_first must be true or false")
    return "DESC" if newest_first else "ASC"


def _enum_values(
    enum_type: type[EnumType],
    values: Sequence[EnumType | str],
) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise ValueError("status filters must be a sequence")
    normalized: list[str] = []
    for value in values:
        if isinstance(value, enum_type):
            member = value
        else:
            key = str(value).strip().casefold().replace("-", "_").replace(" ", "_")
            try:
                member = enum_type(key)
            except ValueError as exc:
                raise ValueError(f"Invalid {enum_type.__name__}: {value!r}") from exc
        if member.value not in normalized:
            normalized.append(member.value)
    return tuple(normalized)


def _placeholders(values: Sequence[object]) -> str:
    return ", ".join("?" for _ in values)


def _as_utc(value: datetime, field_name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")
    return value.astimezone(UTC)


def _append_datetime_range(
    clauses: list[str],
    parameters: list[object],
    column: str,
    start_at: datetime | None,
    end_at: datetime | None,
) -> None:
    start = None if start_at is None else _as_utc(start_at, "start_at")
    end = None if end_at is None else _as_utc(end_at, "end_at")
    if start is not None and end is not None and end <= start:
        raise ValueError("end_at must be after start_at")
    if start is not None:
        clauses.append(f"{column} >= ?")
        parameters.append(start.isoformat())
    if end is not None:
        clauses.append(f"{column} < ?")
        parameters.append(end.isoformat())


def _datetime_or_none(value: datetime | None) -> str | None:
    return None if value is None else _as_utc(value, "datetime").isoformat()


def _datetime_from_optional(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def _date_from_optional(value: str | None) -> date | None:
    return None if value is None else date.fromisoformat(value)


__all__ = ["SchoolRepository"]
