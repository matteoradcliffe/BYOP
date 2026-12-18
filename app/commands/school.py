from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import date, datetime, time
from typing import TYPE_CHECKING

from app.application.bootstrap import create_command_service
from app.application.commands import PersonalOpsCommandService
from app.core.actors import ActorContext, AuthorizationError
from app.core.commands import CommandResponse
from app.core.config import AppSettings
from app.core.logging import configure_logging
from app.modules.school.models import (
    AssignmentPriority,
    AssignmentStatus,
    ExamStatus,
    MasteryLevel,
)

if TYPE_CHECKING:
    from app.modules.school.service import SchoolApplicationService


SCHOOL_COMMANDS = frozenset({"school"})


def register_school_commands(subparsers: argparse._SubParsersAction) -> None:
    school = subparsers.add_parser(
        "school", help="Manage courses, deadlines, certifications, and study plans"
    )
    sections = school.add_subparsers(dest="school_section")

    assignments = sections.add_parser(
        "assignments", help="Show outstanding assignments"
    )
    assignments.add_argument(
        "--view",
        choices=("outstanding", "overdue", "due-soon"),
        default="outstanding",
    )
    assignments.add_argument("--limit", type=_positive_int, default=20)

    exams = sections.add_parser("exams", help="Show upcoming exams")
    exams.add_argument("--days", type=_positive_int)
    exams.add_argument("--limit", type=_positive_int, default=20)

    sections.add_parser(
        "certifications", help="Show active certification progress"
    )
    _register_course_commands(sections)
    _register_assignment_commands(sections)
    _register_exam_commands(sections)
    _register_certification_commands(sections)
    _register_objective_commands(sections)
    _register_study_commands(sections)
    _register_quiz_commands(sections)


def run_school_command(
    args: argparse.Namespace,
    service: PersonalOpsCommandService | None = None,
) -> int:
    try:
        if service is None:
            settings = AppSettings.from_sources()
            configure_logging(settings)
            commands = create_command_service(app_settings=settings)
        else:
            commands = service
        school_service = getattr(commands, "school_service", None)
        if school_service is None:
            raise ValueError("The School module is disabled")
        response = _dispatch(args, commands, school_service)
    except (
        AuthorizationError,
        LookupError,
        ValueError,
        OSError,
        sqlite3.Error,
    ) as exc:
        print(f"School error: {exc}", file=sys.stderr)
        return 2
    print(response.as_text())
    return 0


def _dispatch(
    args: argparse.Namespace,
    commands: PersonalOpsCommandService,
    service: SchoolApplicationService,
) -> CommandResponse:
    section = getattr(args, "school_section", None)
    if section is None:
        return commands.school()
    if section == "assignments":
        if args.view == "outstanding" and args.limit == 20:
            return commands.assignments()
        actor = ActorContext.local_cli()
        if args.view == "overdue":
            assignments = service.list_overdue_assignments(actor, limit=args.limit)
            title = "School - Overdue Assignments"
        elif args.view == "due-soon":
            assignments = service.list_due_soon_assignments(actor, limit=args.limit)
            title = "School - Assignments Due Soon"
        else:
            assignments = service.list_outstanding_assignments(actor, limit=args.limit)
            title = "School - Outstanding Assignments"
        return _render_plural(
            "render_assignments",
            assignments,
            title=title,
            timezone_name=service.timezone_name,
        )
    if section == "exams":
        if args.days is None and args.limit == 20:
            return commands.exams()
        actor = ActorContext.local_cli()
        kwargs: dict[str, object] = {"limit": args.limit}
        if args.days is not None:
            kwargs["days"] = args.days
        exams = service.list_upcoming_exams(actor, **kwargs)
        return _render_plural(
            "render_exams",
            exams,
            title="School - Upcoming Exams",
            timezone_name=service.timezone_name,
        )
    if section == "certifications":
        return commands.certifications()

    actor = ActorContext.local_cli()
    if section == "course":
        return _dispatch_course(args, actor, service)
    if section == "assignment":
        return _dispatch_assignment(args, actor, service)
    if section == "exam":
        return _dispatch_exam(args, actor, service)
    if section == "cert":
        return _dispatch_certification(args, actor, service)
    if section == "objective":
        return _dispatch_objective(args, actor, service)
    if section == "study":
        return _dispatch_study(args, commands, actor, service)
    if section == "quiz":
        return _dispatch_quiz(args, actor, service)
    raise ValueError("Unknown School command")


def _register_course_commands(sections: argparse._SubParsersAction) -> None:
    course = sections.add_parser("course", help="Manage courses")
    actions = course.add_subparsers(dest="school_action", required=True)
    add = actions.add_parser("add", help="Create a course")
    _add_course_fields(add, defaults=True)
    update = actions.add_parser("update", help="Update a course")
    update.add_argument("course_id", type=_positive_id)
    _add_course_fields(update, defaults=False)
    show = actions.add_parser("show", help="Show one course")
    show.add_argument("course_id", type=_positive_id)
    list_parser = actions.add_parser("list", help="List courses")
    list_parser.add_argument("--all", action="store_true", dest="include_inactive")
    deactivate = actions.add_parser("deactivate", help="Deactivate one course")
    deactivate.add_argument("course_id", type=_positive_id)


def _register_assignment_commands(sections: argparse._SubParsersAction) -> None:
    assignment = sections.add_parser("assignment", help="Manage assignments")
    actions = assignment.add_subparsers(dest="school_action", required=True)
    add = actions.add_parser("add", help="Create an assignment")
    add.add_argument("--course-id", required=True, type=_positive_id)
    add.add_argument("--title", required=True)
    add.add_argument("--due", required=True, type=_iso_date)
    _add_assignment_fields(add, defaults=True, include_deadline=False)

    update = actions.add_parser("update", help="Update an assignment")
    update.add_argument("assignment_id", type=_positive_id)
    update.add_argument("--course-id", type=_positive_id)
    update.add_argument("--title")
    update.add_argument("--due", type=_iso_date)
    _add_assignment_fields(update, defaults=False, include_deadline=False)

    for action, help_text in (
        ("start", "Mark an assignment in progress"),
        ("submit", "Mark an assignment submitted"),
    ):
        parser = actions.add_parser(action, help=help_text)
        parser.add_argument("assignment_id", type=_positive_id)
    complete = actions.add_parser("complete", help="Mark an assignment completed")
    complete.add_argument("assignment_id", type=_positive_id)
    complete.add_argument("--actual-minutes", type=_non_negative_int)
    complete.add_argument("--grade")
    complete.add_argument("--notes")


def _register_exam_commands(sections: argparse._SubParsersAction) -> None:
    exam = sections.add_parser("exam", help="Manage exams")
    actions = exam.add_subparsers(dest="school_action", required=True)
    add = actions.add_parser("add", help="Create an exam")
    add.add_argument("--course-id", required=True, type=_positive_id)
    add.add_argument("--title", required=True)
    add.add_argument("--date", required=True, type=_iso_date)
    add.add_argument("--time", required=True, type=_local_time)
    _add_exam_fields(add, defaults=True)
    update = actions.add_parser("update", help="Update an exam")
    update.add_argument("exam_id", type=_positive_id)
    update.add_argument("--course-id", type=_positive_id)
    update.add_argument("--title")
    update.add_argument("--date", type=_iso_date)
    update.add_argument("--time", type=_local_time)
    _add_exam_fields(update, defaults=False)


def _register_certification_commands(sections: argparse._SubParsersAction) -> None:
    cert = sections.add_parser("cert", help="Manage certification tracks")
    actions = cert.add_subparsers(dest="school_action", required=True)
    add = actions.add_parser("add", help="Create a certification track")
    add.add_argument("--name", required=True)
    add.add_argument("--provider", required=True)
    _add_certification_fields(add, defaults=True)
    update = actions.add_parser("update", help="Update a certification track")
    update.add_argument("certification_id", type=_positive_id)
    update.add_argument("--name")
    update.add_argument("--provider")
    _add_certification_fields(update, defaults=False)
    show = actions.add_parser("show", help="Show certification progress")
    show.add_argument("certification_id", type=_positive_id)
    for action in ("start", "pause", "resume", "pass"):
        parser = actions.add_parser(action, help=f"{action.title()} a certification")
        parser.add_argument("certification_id", type=_positive_id)


def _register_objective_commands(sections: argparse._SubParsersAction) -> None:
    objective = sections.add_parser("objective", help="Manage certification objectives")
    actions = objective.add_subparsers(dest="school_action", required=True)
    add = actions.add_parser("add", help="Create an objective")
    add.add_argument("--cert-id", required=True, type=_positive_id)
    add.add_argument("--title", required=True)
    _add_objective_fields(add, defaults=True)
    update = actions.add_parser("update", help="Update an objective")
    update.add_argument("objective_id", type=_positive_id)
    update.add_argument("--title")
    _add_objective_fields(update, defaults=False)
    mastery = actions.add_parser("mastery", help="Update objective mastery")
    mastery.add_argument("objective_id", type=_positive_id)
    mastery.add_argument("mastery", choices=[item.value for item in MasteryLevel])
    list_parser = actions.add_parser("list", help="List certification objectives")
    list_parser.add_argument("--cert-id", required=True, type=_positive_id)


def _register_study_commands(sections: argparse._SubParsersAction) -> None:
    study = sections.add_parser("study", help="Show priorities or log study")
    study.add_argument("--limit", type=_positive_int)
    actions = study.add_subparsers(dest="school_action")
    log = actions.add_parser("log", help="Log a completed study session")
    target = log.add_mutually_exclusive_group(required=True)
    target.add_argument("--course-id", type=_positive_id)
    target.add_argument("--cert-id", type=_positive_id)
    log.add_argument("--objective-id", type=_positive_id)
    log.add_argument("--minutes", required=True, type=_positive_int)
    log.add_argument("--date", type=_iso_date)
    log.add_argument("--start", type=_local_time)
    log.add_argument("--activity", default="study")
    log.add_argument("--notes", default="")
    log.add_argument("--confidence", type=_one_to_five)
    history = actions.add_parser("history", help="Show recent study sessions")
    history.add_argument("--limit", type=_positive_int, default=20)


def _register_quiz_commands(sections: argparse._SubParsersAction) -> None:
    quiz = sections.add_parser("quiz", help="Practice with original offline questions")
    quiz.add_argument("--cert-id", type=_positive_id)
    quiz.add_argument("--objective-id", type=_positive_id)
    actions = quiz.add_subparsers(dest="school_action")
    answer = actions.add_parser("answer", help="Answer a displayed sample question")
    answer.add_argument("certification_id", type=_positive_id)
    answer.add_argument("question_key")
    answer.add_argument("choice")
    answer.add_argument("--objective-id", type=_positive_id)


def _dispatch_course(args, actor, service) -> CommandResponse:
    action = args.school_action
    if action == "add":
        course = service.create_course(actor, **_course_values(args, include_none=True))
        return _render_result("render_course_result", course, action="created")
    if action == "show":
        course = service.get_course(actor, args.course_id)
        return _render_result("render_course_result", course, action="details")
    if action == "list":
        courses = service.list_courses(
            actor, active_only=None if args.include_inactive else True
        )
        return _simple_list("School - Courses", courses)
    if action == "deactivate":
        course = service.deactivate_course(actor, args.course_id)
        return _render_result("render_course_result", course, action="deactivated")
    changes = _course_values(args, include_none=False)
    _require_changes(changes, "course")
    course = service.update_course(actor, args.course_id, **changes)
    return _render_result("render_course_result", course, action="updated")


def _dispatch_assignment(args, actor, service) -> CommandResponse:
    action = args.school_action
    if action == "start":
        assignment = service.mark_assignment_in_progress(actor, args.assignment_id)
        return _render_assignment(assignment, "started", service)
    if action == "submit":
        assignment = service.mark_assignment_submitted(actor, args.assignment_id)
        return _render_assignment(assignment, "submitted", service)
    if action == "complete":
        assignment = service.mark_assignment_completed(
            actor,
            args.assignment_id,
            actual_minutes=args.actual_minutes,
            grade=args.grade,
            notes=args.notes,
        )
        return _render_assignment(assignment, "completed", service)

    deadline = _assignment_deadline(args, service.timezone)
    if action == "add":
        values = _assignment_values(args, include_none=True)
        values.update(deadline)
        assignment = service.create_assignment(actor, **values)
        return _render_assignment(assignment, "created", service)
    changes = _assignment_values(args, include_none=False)
    changes.update(deadline)
    _require_changes(changes, "assignment")
    assignment = service.update_assignment(actor, args.assignment_id, **changes)
    return _render_assignment(assignment, "updated", service)


def _dispatch_exam(args, actor, service) -> CommandResponse:
    action = args.school_action
    schedule = _exam_schedule(args, service.timezone)
    values = _exam_values(args, include_none=action == "add")
    values.update(schedule)
    if action == "add":
        exam = service.create_exam(actor, **values)
        rendered_action = "created"
    else:
        _require_changes(values, "exam")
        exam = service.update_exam(actor, args.exam_id, **values)
        rendered_action = "updated"
    return _render_result(
        "render_exam_result",
        exam,
        action=rendered_action,
        timezone_name=service.timezone_name,
    )


def _dispatch_certification(args, actor, service) -> CommandResponse:
    action = args.school_action
    if action == "show":
        progress = service.certification_progress(actor, args.certification_id)
        return _render_result("render_certification_result", progress, action="details")
    operations = {
        "start": service.start_certification,
        "pause": service.pause_certification,
        "resume": service.resume_certification,
        "pass": service.mark_certification_passed,
    }
    if action in operations:
        certification = operations[action](actor, args.certification_id)
        rendered = {
            "start": "started",
            "pause": "paused",
            "resume": "resumed",
            "pass": "passed",
        }[action]
        return _render_result(
            "render_certification_result", certification, action=rendered
        )
    values = _certification_values(args, include_none=action == "add")
    if action == "add":
        certification = service.create_certification(actor, **values)
        rendered_action = "created"
    else:
        _require_changes(values, "certification")
        certification = service.update_certification(
            actor, args.certification_id, **values
        )
        rendered_action = "updated"
    return _render_result(
        "render_certification_result", certification, action=rendered_action
    )


def _dispatch_objective(args, actor, service) -> CommandResponse:
    action = args.school_action
    if action == "mastery":
        objective = service.update_objective_mastery(
            actor, args.objective_id, args.mastery
        )
        return _render_result("render_objective_result", objective, action="updated")
    if action == "list":
        objectives = service.list_objectives(actor, args.cert_id)
        return _simple_list("School - Certification Objectives", objectives)
    values = _objective_values(args, include_none=action == "add")
    if action == "add":
        objective = service.create_objective(actor, args.cert_id, **values)
        rendered_action = "created"
    else:
        _require_changes(values, "objective")
        objective = service.update_objective(actor, args.objective_id, **values)
        rendered_action = "updated"
    return _render_result(
        "render_objective_result", objective, action=rendered_action
    )


def _dispatch_study(args, commands, actor, service) -> CommandResponse:
    action = args.school_action
    if action is None:
        if args.limit is None:
            return commands.study()
        priorities = service.study_priorities(actor, limit=args.limit)
        return _render_plural(
            "render_study_priorities",
            priorities,
            title="School - What to Work on Next",
            timezone_name=service.timezone_name,
        )
    if action == "history":
        sessions = service.list_study_sessions(actor, limit=args.limit)
        return _render_plural(
            "render_study_sessions",
            sessions,
            timezone_name=service.timezone_name,
        )
    if args.objective_id is not None and args.cert_id is None:
        raise ValueError("--objective-id requires --cert-id")
    started_at = _optional_local_datetime(
        args.date,
        args.start,
        service.timezone,
        date_flag="--date",
        time_flag="--start",
    )
    session = service.log_study_session(
        actor,
        args.minutes,
        course_id=args.course_id,
        certification_track_id=args.cert_id,
        certification_objective_id=args.objective_id,
        started_at=started_at,
        activity_type=args.activity,
        notes=args.notes,
        confidence_after=args.confidence,
    )
    return _render_result(
        "render_study_session_result",
        session,
        action="logged",
        timezone_name=service.timezone_name,
    )


def _dispatch_quiz(args, actor, service) -> CommandResponse:
    if args.school_action == "answer":
        result = service.answer_quiz_question(
            actor,
            args.certification_id,
            args.question_key,
            args.choice,
            objective_id=args.objective_id,
        )
        return _render_result("render_quiz_result", result)
    if args.objective_id is not None and args.cert_id is None:
        raise ValueError("--objective-id requires --cert-id")
    question = service.next_quiz_question(
        actor,
        args.cert_id,
        objective_id=args.objective_id,
    )
    return _render_result("render_quiz_question", question)


def _add_course_fields(parser: argparse.ArgumentParser, *, defaults: bool) -> None:
    parser.add_argument("--code", required=defaults)
    parser.add_argument("--name", required=defaults)
    parser.add_argument("--term", required=defaults)
    parser.add_argument("--instructor", default=None)
    parser.add_argument("--location", default=None)
    parser.add_argument("--importance", type=_one_to_five, default=3 if defaults else None)
    parser.add_argument("--notes", default="" if defaults else None)


def _add_assignment_fields(
    parser: argparse.ArgumentParser,
    *,
    defaults: bool,
    include_deadline: bool,
) -> None:
    if include_deadline:
        parser.add_argument("--due", type=_iso_date)
    parser.add_argument("--due-time", type=_local_time)
    parser.add_argument("--description", default="" if defaults else None)
    parser.add_argument(
        "--status",
        choices=[item.value for item in AssignmentStatus],
        default=AssignmentStatus.NOT_STARTED.value if defaults else None,
    )
    parser.add_argument(
        "--priority",
        choices=[item.value for item in AssignmentPriority],
        default=AssignmentPriority.NORMAL.value if defaults else None,
    )
    parser.add_argument("--estimated-minutes", type=_positive_int)
    parser.add_argument("--actual-minutes", type=_non_negative_int)
    parser.add_argument("--grade")
    parser.add_argument("--notes", default="" if defaults else None)


def _add_exam_fields(parser: argparse.ArgumentParser, *, defaults: bool) -> None:
    parser.add_argument("--location", default=None)
    parser.add_argument(
        "--status",
        choices=[item.value for item in ExamStatus],
        default=ExamStatus.PLANNED.value if defaults else None,
    )
    parser.add_argument("--importance", type=_one_to_five, default=3 if defaults else None)
    parser.add_argument("--notes", default="" if defaults else None)


def _add_certification_fields(
    parser: argparse.ArgumentParser, *, defaults: bool
) -> None:
    parser.add_argument("--exam-code")
    parser.add_argument("--target-date", type=_iso_date)
    parser.add_argument("--importance", type=_one_to_five, default=3 if defaults else None)
    parser.add_argument("--notes", default="" if defaults else None)


def _add_objective_fields(parser: argparse.ArgumentParser, *, defaults: bool) -> None:
    parser.add_argument("--code", dest="objective_code")
    parser.add_argument("--description", default="" if defaults else None)
    parser.add_argument("--weight", type=_positive_number)
    parser.add_argument(
        "--mastery",
        choices=[item.value for item in MasteryLevel],
        default=MasteryLevel.NOT_STARTED.value if defaults else None,
    )
    parser.add_argument("--notes", default="" if defaults else None)


def _course_values(args, *, include_none: bool) -> dict[str, object]:
    return _present(
        {
            "code": args.code,
            "name": args.name,
            "term": args.term,
            "instructor": args.instructor,
            "location": args.location,
            "importance": args.importance,
            "notes": args.notes,
        },
        include_none,
    )


def _assignment_values(args, *, include_none: bool) -> dict[str, object]:
    return _present(
        {
            "course_id": args.course_id,
            "title": args.title,
            "description": args.description,
            "status": args.status,
            "priority": args.priority,
            "estimated_minutes": args.estimated_minutes,
            "actual_minutes": args.actual_minutes,
            "grade": args.grade,
            "notes": args.notes,
        },
        include_none,
    )


def _exam_values(args, *, include_none: bool) -> dict[str, object]:
    return _present(
        {
            "course_id": args.course_id,
            "title": args.title,
            "location": args.location,
            "status": args.status,
            "importance": args.importance,
            "notes": args.notes,
        },
        include_none,
    )


def _certification_values(args, *, include_none: bool) -> dict[str, object]:
    return _present(
        {
            "name": args.name,
            "provider": args.provider,
            "exam_code": args.exam_code,
            "target_date": args.target_date,
            "importance": args.importance,
            "notes": args.notes,
        },
        include_none,
    )


def _objective_values(args, *, include_none: bool) -> dict[str, object]:
    return _present(
        {
            "title": args.title,
            "objective_code": args.objective_code,
            "description": args.description,
            "weight": args.weight,
            "mastery": args.mastery,
            "notes": args.notes,
        },
        include_none,
    )


def _assignment_deadline(args, timezone) -> dict[str, object]:
    due = args.due
    due_time = args.due_time
    if due is None:
        if due_time is not None:
            raise ValueError("--due-time requires --due")
        return {}
    if due_time is None:
        return {"due_date": due, "due_at": None}
    return {
        "due_at": datetime.combine(due, due_time, tzinfo=timezone),
        "due_date": None,
    }


def _exam_schedule(args, timezone) -> dict[str, object]:
    exam_date = args.date
    exam_time = args.time
    if (exam_date is None) != (exam_time is None):
        raise ValueError("--date and --time must be provided together")
    if exam_date is None:
        return {}
    return {"exam_at": datetime.combine(exam_date, exam_time, tzinfo=timezone)}


def _optional_local_datetime(
    value_date: date | None,
    value_time: time | None,
    timezone,
    *,
    date_flag: str,
    time_flag: str,
) -> datetime | None:
    if (value_date is None) != (value_time is None):
        raise ValueError(f"{date_flag} and {time_flag} must be provided together")
    if value_date is None:
        return None
    return datetime.combine(value_date, value_time, tzinfo=timezone)


def _render_assignment(item, action: str, service) -> CommandResponse:
    return _render_result(
        "render_assignment_result",
        item,
        action=action,
        timezone_name=service.timezone_name,
    )


def _render_plural(renderer_name: str, values, **kwargs) -> CommandResponse:
    from app.modules.school import presentation

    renderer = getattr(presentation, renderer_name)
    return renderer(values, **kwargs)


def _render_result(renderer_name: str, value, **kwargs) -> CommandResponse:
    from app.modules.school import presentation

    renderer = getattr(presentation, renderer_name)
    return renderer(value, **kwargs)


def _simple_list(title: str, values) -> CommandResponse:
    items = tuple(values)
    if not items:
        return CommandResponse((f"**{title}**", "No matching items were found."))
    lines = []
    for item in items:
        identifier = getattr(item, "id", None)
        label = (
            getattr(item, "title", None)
            or getattr(item, "name", None)
            or getattr(item, "code", None)
            or type(item).__name__
        )
        prefix = f"#{identifier} " if identifier is not None else ""
        lines.append(f"- {prefix}{label}")
    return CommandResponse((f"**{title}**", "\n".join(lines)))


def _present(values: dict[str, object], include_none: bool) -> dict[str, object]:
    return (
        values
        if include_none
        else {key: value for key, value in values.items() if value is not None}
    )


def _require_changes(changes: dict[str, object], noun: str) -> None:
    if not changes:
        raise ValueError(f"At least one {noun} field must be updated")


def _iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError("Expected date in YYYY-MM-DD format") from None


def _local_time(value: str) -> time:
    try:
        parsed = time.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError("Expected time in HH:MM format") from None
    if parsed.tzinfo is not None or parsed.second or parsed.microsecond:
        raise argparse.ArgumentTypeError("Expected time in HH:MM format")
    return parsed


def _positive_id(value: str) -> int:
    return _bounded_cli_int(value, minimum=1, maximum=None, label="ID")


def _positive_int(value: str) -> int:
    return _bounded_cli_int(value, minimum=1, maximum=None, label="Value")


def _non_negative_int(value: str) -> int:
    return _bounded_cli_int(value, minimum=0, maximum=None, label="Value")


def _one_to_five(value: str) -> int:
    return _bounded_cli_int(value, minimum=1, maximum=5, label="Value")


def _bounded_cli_int(
    value: str,
    *,
    minimum: int,
    maximum: int | None,
    label: str,
) -> int:
    try:
        parsed = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{label} must be an integer") from None
    if parsed < minimum or (maximum is not None and parsed > maximum):
        if maximum is None:
            message = f"{label} must be at least {minimum}"
        else:
            message = f"{label} must be from {minimum} to {maximum}"
        raise argparse.ArgumentTypeError(message)
    return parsed


def _positive_number(value: str) -> float:
    try:
        parsed = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("Value must be a positive number") from None
    if parsed <= 0:
        raise argparse.ArgumentTypeError("Value must be a positive number")
    return parsed


__all__ = [
    "SCHOOL_COMMANDS",
    "register_school_commands",
    "run_school_command",
]
