from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.core.commands import CommandResponse

from .models import (
    Assignment,
    CertificationObjective,
    CertificationTrack,
    Course,
    Exam,
    MasteryLevel,
    StudySession,
)
from .prioritization import StudyPriority
from .quiz import QuizQuestion, QuizResult
from .service import CertificationProgress, SchoolOverview


def render_school_overview(overview: SchoolOverview) -> CommandResponse:
    blocks = [
        "**School Overview**",
        (
            f"{len(overview.active_courses)} active course(s) - "
            f"{len(overview.outstanding_assignments)} assignment(s) shown - "
            f"{len(overview.upcoming_exams)} upcoming exam(s) - "
            f"{len(overview.active_certifications)} active certification track(s)"
        ),
    ]
    if overview.outstanding_assignments:
        blocks.append(
            _assignment_group(
                "Assignments",
                overview.outstanding_assignments,
                overview.timezone_name,
            )
        )
    if overview.upcoming_exams:
        blocks.append(
            _exam_group("Upcoming exams", overview.upcoming_exams, overview.timezone_name)
        )
    if overview.active_certifications:
        blocks.append(
            "**Certifications**\n"
            + "\n".join(
                _certification_progress_line(progress)
                for progress in overview.active_certifications[:5]
            )
        )
    if overview.top_priorities:
        blocks.append(
            _priority_group("Recommended focus", overview.top_priorities[:5])
        )
    if (
        not overview.outstanding_assignments
        and not overview.upcoming_exams
        and not overview.active_certifications
    ):
        blocks.append("No active School items were found.")
    return CommandResponse(tuple(blocks))


def render_assignments(
    assignments: Sequence[Assignment],
    *,
    title: str = "School - Assignments",
    timezone_name: str,
) -> CommandResponse:
    values = tuple(assignments)[:25]
    if not values:
        return CommandResponse((f"**{_text(title, 100)}**", "No matching assignments were found."))
    return CommandResponse(
        (
            f"**{_text(title, 100)}**",
            "\n".join(_assignment_line(item, timezone_name) for item in values),
        )
    )


def render_exams(
    exams: Sequence[Exam],
    *,
    title: str = "School - Upcoming Exams",
    timezone_name: str,
) -> CommandResponse:
    values = tuple(exams)[:25]
    if not values:
        return CommandResponse((f"**{_text(title, 100)}**", "No matching exams were found."))
    return CommandResponse(
        (
            f"**{_text(title, 100)}**",
            "\n".join(_exam_line(item, timezone_name) for item in values),
        )
    )


def render_study_priorities(
    priorities: Sequence[StudyPriority],
    *,
    title: str = "School - What to Work on Next",
    timezone_name: str | None = None,
) -> CommandResponse:
    del timezone_name  # Reasons are produced in the configured local timezone.
    values = tuple(priorities)[:20]
    if not values:
        return CommandResponse(
            (f"**{_text(title, 100)}**", "No current study priorities were found.")
        )
    return CommandResponse(
        (f"**{_text(title, 100)}**", _priority_lines(values))
    )


def render_certifications(
    progress: Sequence[CertificationProgress],
) -> CommandResponse:
    values = tuple(progress)[:15]
    if not values:
        return CommandResponse(
            ("**School - Certifications**", "No active certification tracks were found.")
        )
    return CommandResponse(
        (
            "**School - Certifications**",
            "\n".join(_certification_list_entry(item) for item in values),
            (
                "Mastery levels are manually recorded study notes; quiz history and "
                "study time do not change them automatically or claim exam readiness."
            ),
        )
    )


def render_course_result(course: Course, *, action: str = "details") -> CommandResponse:
    state = "Active" if course.active else "Inactive"
    details = [
        f"#{course.id} **{_text(course.code, 40)} - {_text(course.name, 140)}**",
        f"Term: {_text(course.term, 80)} - {state} - Importance: {course.importance}/5",
    ]
    if course.instructor:
        details.append(f"Instructor: {_text(course.instructor, 100)}")
    if course.location:
        details.append(f"Location: {_text(course.location, 100)}")
    if course.notes:
        details.append(f"Notes: {_text(course.notes, 300)}")
    return CommandResponse(
        (f"**School course {_text(action, 40).casefold()}**", "\n".join(details))
    )


def render_assignment_result(
    assignment: Assignment,
    *,
    action: str = "details",
    timezone_name: str,
) -> CommandResponse:
    return CommandResponse(
        (
            f"**School assignment {_text(action, 40).casefold()}**",
            _assignment_line(assignment, timezone_name, include_details=True),
        )
    )


def render_exam_result(
    exam: Exam,
    *,
    action: str = "details",
    timezone_name: str,
) -> CommandResponse:
    return CommandResponse(
        (
            f"**School exam {_text(action, 40).casefold()}**",
            _exam_line(exam, timezone_name, include_details=True),
        )
    )


def render_certification_result(
    value: CertificationTrack | CertificationProgress,
    *,
    action: str = "details",
) -> CommandResponse:
    progress = value if isinstance(value, CertificationProgress) else None
    track = progress.track if progress is not None else value
    blocks = [
        f"**School certification {_text(action, 40).casefold()}**",
        _certification_track_line(track),
    ]
    if progress is not None:
        blocks.extend(_certification_progress_blocks(progress))
    elif track.notes:
        blocks.append(f"Notes: {_text(track.notes, 300)}")
    return CommandResponse(tuple(blocks))


def render_objective_result(
    objective: CertificationObjective,
    *,
    action: str = "details",
) -> CommandResponse:
    code = f" ({_text(objective.objective_code, 60)})" if objective.objective_code else ""
    weight = f" - Weight: {_number(objective.weight)}" if objective.weight is not None else ""
    blocks = [
        f"**Certification objective {_text(action, 40).casefold()}**",
        (
            f"#{objective.id} **{_text(objective.title, 160)}**{code}\n"
            f"Track #{objective.certification_track_id} - "
            f"Manual mastery: {_label(objective.mastery.value)}{weight}"
        ),
    ]
    if objective.description:
        blocks.append(_text(objective.description, 400))
    if objective.notes:
        blocks.append(f"Notes: {_text(objective.notes, 300)}")
    blocks.append("Mastery changes only when you update it explicitly.")
    return CommandResponse(tuple(blocks))


def render_study_session_result(
    session: StudySession,
    *,
    action: str = "logged",
    timezone_name: str,
) -> CommandResponse:
    local = session.started_at.astimezone(ZoneInfo(timezone_name))
    target = (
        f"course #{session.course_id}"
        if session.course_id is not None
        else f"certification #{session.certification_track_id}"
    )
    if session.certification_objective_id is not None:
        target += f", objective #{session.certification_objective_id}"
    details = (
        f"#{session.id} **{_text(session.activity_type, 80)}** - "
        f"{session.duration_minutes} minutes - {target}\n"
        f"{_format_local_datetime(local)}"
    )
    if session.confidence_after is not None:
        details += f" - Confidence after: {session.confidence_after}/5"
    if session.notes:
        details += f"\nNotes: {_text(session.notes, 300)}"
    return CommandResponse(
        (f"**Study session {_text(action, 40).casefold()}**", details)
    )


def render_study_session(
    session: StudySession,
    *,
    action: str = "logged",
    timezone_name: str,
) -> CommandResponse:
    """Compatibility alias for interface adapters using the shorter name."""

    return render_study_session_result(
        session, action=action, timezone_name=timezone_name
    )


def render_study_sessions(
    sessions: Sequence[StudySession],
    *,
    timezone_name: str,
) -> CommandResponse:
    values = tuple(sessions)[:25]
    if not values:
        return CommandResponse(
            ("**School - Study History**", "No study sessions were found.")
        )
    zone = ZoneInfo(timezone_name)
    lines: list[str] = []
    for session in values:
        target = (
            f"course #{session.course_id}"
            if session.course_id is not None
            else f"certification #{session.certification_track_id}"
        )
        if session.certification_objective_id is not None:
            target += f", objective #{session.certification_objective_id}"
        line = (
            f"- #{session.id} **{_text(session.activity_type, 80)}** - "
            f"{session.duration_minutes} minutes - {target}\n"
            f"  {_format_local_datetime(session.started_at.astimezone(zone))}"
        )
        if session.confidence_after is not None:
            line += f" - Confidence after: {session.confidence_after}/5"
        if session.notes:
            line += f"\n  Notes: {_text(session.notes, 300)}"
        lines.append(line)
    return CommandResponse(("**School - Study History**", "\n".join(lines)))


def render_quiz_question(question: QuizQuestion) -> CommandResponse:
    options = "\n".join(
        f"{_text(option.label, 4)}. {_text(option.text, 300)}"
        for option in question.options
    )
    track = (
        f"\nCertification track ID: {question.certification_track_id}"
        if question.certification_track_id is not None
        else ""
    )
    return CommandResponse(
        (
            "**School - Offline Practice Question**",
            (
                f"**{_text(question.certification, 100)} - "
                f"{_text(question.objective, 120)}**\n"
                f"Difficulty: {_label(question.difficulty)}\n"
                f"Question key: `{_code_text(question.key, 80)}`{track}"
            ),
            _text(question.prompt, 600),
            options,
            (
                "This is an original, unofficial local practice question—not "
                "official certification exam-bank content. Answer with: "
                "TRACK_ID QUESTION_KEY CHOICE."
            ),
        )
    )


def render_quiz_result(result: QuizResult) -> CommandResponse:
    selected = _option_text(result.question, result.selected_option)
    correct = _option_text(result.question, result.question.correct_option)
    outcome = "Correct" if result.correct else "Incorrect"
    lines = [f"**{outcome}.**", f"Your answer: {selected}"]
    if not result.correct:
        lines.append(f"Correct answer: {correct}")
    lines.append(f"Explanation: {_text(result.explanation, 700)}")
    lines.append(
        "This original, unofficial practice attempt was logged; mastery was not changed automatically."
    )
    return CommandResponse(
        (
            "**School - Quiz Result**",
            "\n".join(lines),
        )
    )


def _assignment_group(
    title: str,
    assignments: Sequence[Assignment],
    timezone_name: str,
) -> str:
    return f"**{_text(title, 80)}**\n" + "\n".join(
        _assignment_line(item, timezone_name) for item in assignments[:10]
    )


def _assignment_line(
    assignment: Assignment,
    timezone_name: str,
    *,
    include_details: bool = False,
) -> str:
    due = _assignment_due(assignment, timezone_name)
    line = (
        f"- #{assignment.id} **{_text(assignment.title, 150)}** - {due} - "
        f"{_label(assignment.priority.value)} - {_label(assignment.status.value)}"
    )
    if assignment.estimated_minutes is not None:
        line += f" - {assignment.estimated_minutes} min estimated"
    if include_details:
        line += f"\nCourse #{assignment.course_id}"
        if assignment.actual_minutes is not None:
            line += f" - {assignment.actual_minutes} min logged"
        if assignment.grade:
            line += f" - Grade: {_text(assignment.grade, 60)}"
        if assignment.description:
            line += f"\n{_text(assignment.description, 400)}"
        if assignment.notes:
            line += f"\nNotes: {_text(assignment.notes, 300)}"
    return line


def _assignment_due(assignment: Assignment, timezone_name: str) -> str:
    if assignment.due_date is not None:
        return f"due {assignment.due_date.strftime('%a, %b %d')} (date only)"
    assert assignment.due_at is not None
    local = assignment.due_at.astimezone(ZoneInfo(timezone_name))
    return f"due {_format_local_datetime(local)}"


def _exam_group(title: str, exams: Sequence[Exam], timezone_name: str) -> str:
    return f"**{_text(title, 80)}**\n" + "\n".join(
        _exam_line(item, timezone_name) for item in exams[:10]
    )


def _exam_line(
    exam: Exam,
    timezone_name: str,
    *,
    include_details: bool = False,
) -> str:
    local = exam.exam_at.astimezone(ZoneInfo(timezone_name))
    location = f" - {_text(exam.location, 100)}" if exam.location else ""
    line = (
        f"- #{exam.id} **{_text(exam.title, 150)}** - "
        f"{_format_local_datetime(local)}{location} - {_label(exam.status.value)}"
    )
    if include_details:
        line += f"\nCourse #{exam.course_id} - Importance: {exam.importance}/5"
        if exam.notes:
            line += f"\nNotes: {_text(exam.notes, 300)}"
    return line


def _priority_group(title: str, priorities: Sequence[StudyPriority]) -> str:
    return f"**{_text(title, 80)}**\n{_priority_lines(priorities)}"


def _priority_lines(priorities: Sequence[StudyPriority]) -> str:
    lines: list[str] = []
    for index, priority in enumerate(priorities, start=1):
        reasons = "; ".join(_text(reason, 180) for reason in priority.reasons[:4])
        suffix = f" - {reasons}" if reasons else ""
        lines.append(f"{index}. **{_text(priority.title, 160)}**{suffix}")
    return "\n".join(lines)


def _certification_track_line(track: CertificationTrack) -> str:
    code = f" ({_text(track.exam_code, 60)})" if track.exam_code else ""
    target = (
        f" - Target: {track.target_date.strftime('%b %d, %Y')} (date only)"
        if track.target_date is not None
        else " - No target date"
    )
    return (
        f"#{track.id} **{_text(track.name, 150)}**{code} - "
        f"{_text(track.provider, 100)} - {_label(track.status.value)}{target}"
    )


def _certification_progress_line(progress: CertificationProgress) -> str:
    track = progress.track
    target = (
        track.target_date.strftime("%b %d, %Y")
        if track.target_date is not None
        else "no target date"
    )
    return (
        f"- #{track.id} **{_text(track.name, 140)}** - {_label(track.status.value)} - "
        f"target {target} - manually comfortable/mastered "
        f"{progress.comfortable_or_mastered_count}/{progress.objective_count}"
    )


def _certification_list_entry(progress: CertificationProgress) -> str:
    mastery_order = {level: index for index, level in enumerate(MasteryLevel)}
    actionable = sorted(
        (
            objective
            for objective in progress.objectives
            if objective.mastery is not MasteryLevel.MASTERED
        ),
        key=lambda objective: (
            mastery_order[objective.mastery],
            objective.title.casefold(),
            objective.id or 0,
        ),
    )
    if actionable:
        lowest = ", ".join(
            f"{_text(objective.title, 90)} ({_label(objective.mastery.value)})"
            for objective in actionable[:2]
        )
        objective_context = f"Lowest recorded mastery: {lowest}"
    elif progress.objectives:
        objective_context = "No objectives below the manually recorded Mastered state."
    else:
        objective_context = "No certification objectives have been recorded."

    last_studied = (
        progress.last_studied_at.strftime("%b %d, %Y")
        if progress.last_studied_at is not None
        else "never logged"
    )
    recent_context = (
        f"Recent study: {progress.recent_study_minutes} minutes - "
        f"Last studied: {last_studied} - "
        f"Quiz history: {progress.quiz_correct_count}/{progress.quiz_attempt_count} correct"
    )
    return "\n".join(
        (
            _certification_progress_line(progress),
            f"  {objective_context}",
            f"  {recent_context}",
        )
    )


def _certification_progress_blocks(progress: CertificationProgress) -> list[str]:
    counts = ", ".join(
        f"{_label(level.value)} {progress.mastery_counts.get(level, 0)}"
        for level in MasteryLevel
    )
    last_studied = (
        progress.last_studied_at.strftime("%b %d, %Y")
        if progress.last_studied_at is not None
        else "never logged"
    )
    return [
        (
            f"**Manually recorded objective mastery:** "
            f"{progress.comfortable_or_mastered_count}/{progress.objective_count} "
            "comfortable or mastered\n"
            f"{counts}"
        ),
        (
            f"Recent study: {progress.recent_study_minutes} minutes - "
            f"Last studied: {last_studied} - "
            f"Quiz history: {progress.quiz_correct_count}/{progress.quiz_attempt_count} correct"
        ),
        (
            "These are recorded study indicators, not an exam-readiness claim; "
            "quiz attempts and study sessions never change mastery automatically."
        ),
    ]


def _option_text(question: QuizQuestion, label: str) -> str:
    for option in question.options:
        if option.label == label:
            return f"{_text(option.label, 4)}. {_text(option.text, 300)}"
    return _text(label, 20)


def _format_local_datetime(value: datetime) -> str:
    return value.strftime("%a, %b %d at %I:%M %p").replace(" 0", " ")


def _label(value: str) -> str:
    return _text(value.replace("_", " ").title(), 100)


def _number(value: float) -> str:
    rounded = round(float(value), 2)
    return str(int(rounded)) if rounded.is_integer() else str(rounded)


def _text(value: object, limit: int) -> str:
    normalized = " ".join(str(value).split())
    if len(normalized) > limit:
        shortened = normalized[: max(1, limit - 3)]
        normalized = shortened.rsplit(" ", 1)[0] + "..."
    return re.sub(r"([\\`*_~|\[\]])", r"\\\1", normalized)


def _code_text(value: object, limit: int) -> str:
    normalized = " ".join(str(value).split()).replace("`", "")
    if len(normalized) > limit:
        shortened = normalized[: max(1, limit - 3)]
        normalized = shortened.rsplit(" ", 1)[0] + "..."
    return normalized


__all__ = [
    "render_assignment_result",
    "render_assignments",
    "render_certification_result",
    "render_certifications",
    "render_course_result",
    "render_exam_result",
    "render_exams",
    "render_objective_result",
    "render_quiz_question",
    "render_quiz_result",
    "render_school_overview",
    "render_study_priorities",
    "render_study_session",
    "render_study_session_result",
    "render_study_sessions",
]
