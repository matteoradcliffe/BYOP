from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from app.application.bootstrap import create_command_service
from app.application.commands import PersonalOpsCommandService
from app.core.actors import ActorContext, AuthorizationError
from app.core.commands import CommandResponse
from app.core.config import AppSettings
from app.core.logging import configure_logging
from app.modules.career.presentation import (
    render_application_history,
    render_application_result,
    render_applications,
    render_artifact_result,
    render_artifacts,
    render_contact_association_result,
    render_contact_result,
    render_contacts,
    render_followup_result,
    render_followups,
    render_interview_result,
    render_interviews,
    render_opportunities,
    render_opportunity_result,
)

if TYPE_CHECKING:
    from app.modules.career.service import CareerApplicationService


CAREER_COMMANDS = frozenset({"career"})


def register_career_commands(subparsers: argparse._SubParsersAction) -> None:
    career = subparsers.add_parser(
        "career", help="Manage opportunities, applications, interviews, and follow-ups"
    )
    sections = career.add_subparsers(dest="career_section")

    opportunities = sections.add_parser(
        "opportunities", help="Show career opportunities"
    )
    opportunities.add_argument("--limit", type=_positive_int, default=20)
    opportunities.add_argument("--all", action="store_true")
    applications = sections.add_parser("applications", help="Show active applications")
    applications.add_argument("--limit", type=_positive_int, default=20)
    interviews = sections.add_parser("interviews", help="Show upcoming interviews")
    interviews.add_argument("--limit", type=_positive_int, default=20)
    followups = sections.add_parser("followups", help="Show actionable follow-ups")
    followups.add_argument("--limit", type=_positive_int, default=20)
    priorities = sections.add_parser("priorities", help="Show career actions to do next")
    priorities.add_argument("--limit", type=_positive_int)

    _register_opportunity_commands(sections)
    _register_application_commands(sections)
    _register_contact_commands(sections)
    _register_interview_commands(sections)
    _register_followup_commands(sections)
    _register_artifact_commands(sections)


def run_career_command(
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
        career_service = getattr(commands, "career_service", None)
        if career_service is None:
            raise ValueError("The Career module is disabled")
        response = _dispatch(args, commands, career_service)
    except (
        AuthorizationError,
        LookupError,
        ValueError,
        OSError,
        sqlite3.Error,
    ) as exc:
        print(f"Career error: {exc}", file=sys.stderr)
        return 2
    print(response.as_text())
    return 0


def _dispatch(
    args: argparse.Namespace,
    commands: PersonalOpsCommandService,
    service: CareerApplicationService,
) -> CommandResponse:
    section = getattr(args, "career_section", None)
    if section is None:
        return commands.career()
    if section == "applications" and args.limit == 20:
        return commands.applications()
    if section == "interviews" and args.limit == 20:
        return commands.interviews()
    if section == "followups" and args.limit == 20:
        return commands.followups()
    if section == "priorities" and args.limit is None:
        return commands.career_priorities()

    actor = ActorContext.local_cli()
    if section == "opportunities":
        values = service.list_opportunities(
            actor, include_closed=args.all, limit=args.limit
        )
        return render_opportunities(
            values,
            timezone_name=service.timezone_name,
        )
    if section == "applications":
        values = service.active_application_views(actor, limit=args.limit)
        return render_applications(values, timezone_name=service.timezone_name)
    if section == "interviews":
        values = service.upcoming_interview_views(actor, limit=args.limit)
        return render_interviews(values, timezone_name=service.timezone_name)
    if section == "followups":
        values = service.list_actionable_followups(actor, limit=args.limit)
        return render_followups(values, timezone_name=service.timezone_name)
    if section == "priorities":
        values = service.career_priorities(actor, limit=args.limit)
        from app.modules.career.presentation import render_career_priorities

        return render_career_priorities(values)
    if section == "opportunity":
        return _dispatch_opportunity(args, actor, service)
    if section == "application":
        return _dispatch_application(args, actor, service)
    if section == "contact":
        return _dispatch_contact(args, actor, service)
    if section == "interview":
        return _dispatch_interview(args, actor, service)
    if section == "followup":
        return _dispatch_followup(args, actor, service)
    if section == "artifact":
        return _dispatch_artifact(args, actor, service)
    raise ValueError("Unknown Career command")


def _register_opportunity_commands(sections: argparse._SubParsersAction) -> None:
    parser = sections.add_parser("opportunity", help="Manage opportunities")
    actions = parser.add_subparsers(dest="career_action", required=True)
    add = actions.add_parser("add", help="Create an opportunity")
    _add_opportunity_fields(add, defaults=True)
    update = actions.add_parser("update", help="Update an opportunity")
    update.add_argument("opportunity_id", type=_positive_id)
    _add_opportunity_fields(update, defaults=False)
    show = actions.add_parser("show", help="Show an opportunity")
    show.add_argument("opportunity_id", type=_positive_id)
    close = actions.add_parser("close", help="Close an opportunity")
    close.add_argument("opportunity_id", type=_positive_id)
    listing = actions.add_parser("list", help="List opportunities")
    listing.add_argument("--limit", type=_positive_int, default=20)
    listing.add_argument("--all", action="store_true")


def _register_application_commands(sections: argparse._SubParsersAction) -> None:
    parser = sections.add_parser("application", help="Manage applications")
    actions = parser.add_subparsers(dest="career_action", required=True)
    start = actions.add_parser("start", help="Start an application")
    start.add_argument("opportunity_id", type=_positive_id)
    start.add_argument("--next-action")
    start.add_argument("--next-action-due", type=_iso_datetime)
    start.add_argument("--resume-artifact-id", type=_positive_id)
    start.add_argument("--cover-letter-artifact-id", type=_positive_id)
    start.add_argument("--notes", default="")
    show = actions.add_parser("show", help="Show an application")
    show.add_argument("application_id", type=_positive_id)
    submit = actions.add_parser("submit", help="Mark an application submitted")
    submit.add_argument("application_id", type=_positive_id)
    submit.add_argument("--applied-at", type=_iso_datetime)
    submit.add_argument("--note")
    status = actions.add_parser("status", help="Record an application status change")
    status.add_argument("application_id", type=_positive_id)
    status.add_argument("status")
    status.add_argument("--note")
    action = actions.add_parser("action", help="Set an application's next action")
    action.add_argument("application_id", type=_positive_id)
    action.add_argument("next_action")
    action.add_argument("--due", type=_iso_datetime)
    history = actions.add_parser("history", help="Show application history")
    history.add_argument("application_id", type=_positive_id)
    history.add_argument("--limit", type=_positive_int, default=50)
    listing = actions.add_parser("list", help="List active applications")
    listing.add_argument("--limit", type=_positive_int, default=20)


def _register_contact_commands(sections: argparse._SubParsersAction) -> None:
    parser = sections.add_parser("contact", help="Manage professional contacts")
    actions = parser.add_subparsers(dest="career_action", required=True)
    add = actions.add_parser("add", help="Create a contact")
    _add_contact_fields(add, defaults=True)
    update = actions.add_parser("update", help="Update a contact")
    update.add_argument("contact_id", type=_positive_id)
    _add_contact_fields(update, defaults=False)
    show = actions.add_parser("show", help="Show a contact")
    show.add_argument("contact_id", type=_positive_id)
    listing = actions.add_parser("list", help="List contacts")
    listing.add_argument("--limit", type=_positive_int, default=20)
    link = actions.add_parser("link", help="Associate a contact with Career work")
    link.add_argument("contact_id", type=_positive_id)
    link.add_argument("--relationship", required=True)
    link.add_argument("--opportunity-id", type=_positive_id)
    link.add_argument("--application-id", type=_positive_id)
    link.add_argument("--notes", default="")


def _register_interview_commands(sections: argparse._SubParsersAction) -> None:
    parser = sections.add_parser("interview", help="Manage interviews")
    actions = parser.add_subparsers(dest="career_action", required=True)
    add = actions.add_parser("add", help="Schedule an interview")
    add.add_argument("application_id", type=_positive_id)
    _add_interview_fields(add, required_schedule=True)
    update = actions.add_parser("update", help="Update an interview")
    update.add_argument("interview_id", type=_positive_id)
    _add_interview_fields(update, required_schedule=False)
    show = actions.add_parser("show", help="Show an interview")
    show.add_argument("interview_id", type=_positive_id)
    reschedule = actions.add_parser("reschedule", help="Reschedule an interview")
    reschedule.add_argument("interview_id", type=_positive_id)
    reschedule.add_argument("scheduled_at", type=_iso_datetime)
    reschedule.add_argument("--duration-minutes", type=_positive_int)
    reschedule.add_argument("--note")
    prep = actions.add_parser("prep", help="Update structured interview preparation")
    prep.add_argument("interview_id", type=_positive_id)
    _add_preparation_fields(prep)
    complete = actions.add_parser("complete", help="Complete an interview")
    complete.add_argument("interview_id", type=_positive_id)
    complete.add_argument("--outcome-notes")
    complete.add_argument("--follow-up-due", type=_iso_datetime)
    cancel = actions.add_parser("cancel", help="Cancel an interview")
    cancel.add_argument("interview_id", type=_positive_id)


def _register_followup_commands(sections: argparse._SubParsersAction) -> None:
    parser = sections.add_parser("followup", help="Manage follow-up commitments")
    actions = parser.add_subparsers(dest="career_action", required=True)
    add = actions.add_parser("add", help="Create a follow-up")
    add.add_argument("--title", required=True)
    add.add_argument("--due-at", required=True, type=_iso_datetime)
    add.add_argument("--application-id", type=_positive_id)
    add.add_argument("--contact-id", type=_positive_id)
    add.add_argument("--interview-id", type=_positive_id)
    add.add_argument("--notes", default="")
    listing = actions.add_parser("list", help="List actionable follow-ups")
    listing.add_argument("--limit", type=_positive_int, default=20)
    for action, help_text in (
        ("complete", "Complete a follow-up"),
        ("cancel", "Cancel a follow-up"),
    ):
        command = actions.add_parser(action, help=help_text)
        command.add_argument("followup_id", type=_positive_id)


def _register_artifact_commands(sections: argparse._SubParsersAction) -> None:
    parser = sections.add_parser("artifact", help="Manage resume/file metadata")
    actions = parser.add_subparsers(dest="career_action", required=True)
    add = actions.add_parser("add", help="Create artifact metadata")
    add.add_argument("--type", dest="artifact_type", required=True)
    add.add_argument("--label", required=True)
    add.add_argument("--version", required=True)
    add.add_argument("--file-reference")
    add.add_argument("--notes", default="")
    show = actions.add_parser("show", help="Show artifact metadata")
    show.add_argument("artifact_id", type=_positive_id)
    listing = actions.add_parser("list", help="List artifact metadata")
    listing.add_argument("--type", dest="artifact_type")
    listing.add_argument("--limit", type=_positive_int, default=20)
    associate = actions.add_parser("associate", help="Attach an artifact to an application")
    associate.add_argument("application_id", type=_positive_id)
    associate.add_argument("artifact_id", type=_positive_id)
    associate.add_argument("--as", dest="usage", choices=("resume", "cover_letter"), required=True)


def _dispatch_opportunity(args, actor, service) -> CommandResponse:
    action = args.career_action
    if action == "add":
        item = service.create_opportunity(actor, **_opportunity_values(args, True))
        return render_opportunity_result(
            item, action="created", timezone_name=service.timezone_name
        )
    if action == "update":
        changes = _opportunity_values(args, False)
        _require_changes(changes, "opportunity")
        item = service.update_opportunity(actor, args.opportunity_id, **changes)
        return render_opportunity_result(
            item, action="updated", timezone_name=service.timezone_name
        )
    if action == "show":
        item = service.get_opportunity(actor, args.opportunity_id)
        return render_opportunity_result(item, timezone_name=service.timezone_name)
    if action == "close":
        item = service.close_opportunity(actor, args.opportunity_id)
        return render_opportunity_result(
            item, action="closed", timezone_name=service.timezone_name
        )
    values = service.list_opportunities(
        actor, include_closed=args.all, limit=args.limit
    )
    return render_opportunities(values, timezone_name=service.timezone_name)


def _dispatch_application(args, actor, service) -> CommandResponse:
    action = args.career_action
    if action == "start":
        item = service.start_application(
            actor,
            args.opportunity_id,
            next_action=args.next_action,
            next_action_due_at=_localize(args.next_action_due, service.timezone),
            resume_artifact_id=args.resume_artifact_id,
            cover_letter_artifact_id=args.cover_letter_artifact_id,
            notes=args.notes,
        )
        return render_application_result(
            item, action="started", timezone_name=service.timezone_name
        )
    if action == "show":
        item = service.get_application(actor, args.application_id)
        return render_application_result(item, timezone_name=service.timezone_name)
    if action == "submit":
        item = service.submit_application(
            actor,
            args.application_id,
            applied_at=_localize(args.applied_at, service.timezone),
            note=args.note,
        )
        return render_application_result(
            item, action="submitted", timezone_name=service.timezone_name
        )
    if action == "status":
        item = service.transition_application(
            actor,
            args.application_id,
            args.status,
            note=args.note,
        )
        return render_application_result(
            item, action="updated", timezone_name=service.timezone_name
        )
    if action == "action":
        item = service.set_application_next_action(
            actor,
            args.application_id,
            next_action=args.next_action,
            next_action_due_at=_localize(args.due, service.timezone),
        )
        return render_application_result(
            item, action="updated", timezone_name=service.timezone_name
        )
    if action == "history":
        values = service.application_history(
            actor, args.application_id, limit=args.limit
        )
        return render_application_history(values, timezone_name=service.timezone_name)
    values = service.active_application_views(actor, limit=args.limit)
    return render_applications(values, timezone_name=service.timezone_name)


def _dispatch_contact(args, actor, service) -> CommandResponse:
    action = args.career_action
    if action == "add":
        item = service.create_contact(actor, **_contact_values(args, True, service))
        return render_contact_result(item, action="created")
    if action == "update":
        changes = _contact_values(args, False, service)
        _require_changes(changes, "contact")
        item = service.update_contact(actor, args.contact_id, **changes)
        return render_contact_result(item, action="updated")
    if action == "show":
        return render_contact_result(service.get_contact(actor, args.contact_id))
    if action == "list":
        return render_contacts(service.list_contacts(actor, limit=args.limit))
    if args.opportunity_id is None and args.application_id is None:
        raise ValueError("A contact link requires --opportunity-id or --application-id")
    item = service.associate_contact(
        actor,
        args.contact_id,
        relationship_type=args.relationship,
        opportunity_id=args.opportunity_id,
        application_id=args.application_id,
        notes=args.notes,
    )
    return render_contact_association_result(item)


def _dispatch_interview(args, actor, service) -> CommandResponse:
    action = args.career_action
    if action == "add":
        values = _interview_values(args, False, service)
        scheduled = {
            name: values[name]
            for name in (
                "interview_type",
                "scheduled_at",
                "duration_minutes",
                "location_or_link",
                "interviewer_contact_id",
                "preparation_status",
                "preparation_notes",
            )
            if name in values
        }
        item = service.schedule_interview(
            actor, args.application_id, **scheduled
        )
        extra = {
            name: values[name]
            for name in (
                "company_research",
                "role_research",
                "behavioral_stories",
                "technical_topics",
                "questions_to_ask",
                "logistics",
                "outcome_notes",
            )
            if values.get(name)
        }
        if extra:
            item = service.update_interview(actor, item.id, **extra)
        return render_interview_result(
            item, action="scheduled", timezone_name=service.timezone_name
        )
    if action == "update":
        changes = _interview_values(args, False, service)
        _require_changes(changes, "interview")
        item = service.update_interview(actor, args.interview_id, **changes)
        return render_interview_result(
            item, action="updated", timezone_name=service.timezone_name
        )
    if action == "show":
        return render_interview_result(
            service.get_interview(actor, args.interview_id),
            timezone_name=service.timezone_name,
        )
    if action == "reschedule":
        item = service.reschedule_interview(
            actor,
            args.interview_id,
            _localize(args.scheduled_at, service.timezone),
            duration_minutes=args.duration_minutes,
            note=args.note,
        )
        return render_interview_result(
            item, action="rescheduled", timezone_name=service.timezone_name
        )
    if action == "prep":
        changes = _present(
            {name: getattr(args, name) for name in _PREPARATION_FIELDS}, False
        )
        _require_changes(changes, "interview preparation")
        item = service.update_interview(actor, args.interview_id, **changes)
        return render_interview_result(
            item, action="updated", timezone_name=service.timezone_name
        )
    if action == "complete":
        item = service.complete_interview(
            actor,
            args.interview_id,
            outcome_notes=args.outcome_notes or "",
        )
        if args.follow_up_due is not None:
            service.create_followup(
                actor,
                title="Interview follow-up",
                due_at=_localize(args.follow_up_due, service.timezone),
                application_id=item.application_id,
                interview_id=item.id,
            )
        return render_interview_result(
            item, action="completed", timezone_name=service.timezone_name
        )
    item = service.cancel_interview(actor, args.interview_id)
    return render_interview_result(
        item, action="cancelled", timezone_name=service.timezone_name
    )


def _dispatch_followup(args, actor, service) -> CommandResponse:
    action = args.career_action
    if action == "add":
        item = service.create_followup(
            actor,
            title=args.title,
            due_at=_localize(args.due_at, service.timezone),
            application_id=args.application_id,
            contact_id=args.contact_id,
            interview_id=args.interview_id,
            notes=args.notes,
        )
        return render_followup_result(
            item, action="created", timezone_name=service.timezone_name
        )
    if action == "list":
        values = service.list_actionable_followups(actor, limit=args.limit)
        return render_followups(values, timezone_name=service.timezone_name)
    operation = (
        service.complete_followup if action == "complete" else service.cancel_followup
    )
    item = operation(actor, args.followup_id)
    return render_followup_result(
        item, action=f"{action}d", timezone_name=service.timezone_name
    )


def _dispatch_artifact(args, actor, service) -> CommandResponse:
    action = args.career_action
    if action == "add":
        item = service.create_artifact(
            actor,
            artifact_type=args.artifact_type,
            label=args.label,
            version=args.version,
            file_reference=args.file_reference,
            notes=args.notes,
        )
        return render_artifact_result(item, action="created")
    if action == "show":
        return render_artifact_result(service.get_artifact(actor, args.artifact_id))
    if action == "list":
        return render_artifacts(
            service.list_artifacts(
                actor, artifact_type=args.artifact_type, limit=args.limit
            )
        )
    artifact_field = (
        "resume_artifact_id"
        if args.usage == "resume"
        else "cover_letter_artifact_id"
    )
    item = service.associate_application_artifact(
        actor,
        args.application_id,
        **{artifact_field: args.artifact_id},
    )
    return render_application_result(
        item, action="updated", timezone_name=service.timezone_name
    )


def _add_opportunity_fields(parser: argparse.ArgumentParser, *, defaults: bool) -> None:
    parser.add_argument("--company", required=defaults)
    parser.add_argument("--role-title", required=defaults)
    parser.add_argument("--type", dest="opportunity_type", required=defaults)
    parser.add_argument("--location")
    parser.add_argument("--work-mode")
    parser.add_argument("--source", required=defaults)
    parser.add_argument("--source-url")
    parser.add_argument("--external-reference")
    parser.add_argument("--compensation-notes", default="" if defaults else None)
    parser.add_argument("--description-notes", default="" if defaults else None)
    parser.add_argument("--deadline", type=_iso_date)
    parser.add_argument(
        "--interest-level",
        choices=("low", "medium", "high"),
        default="medium" if defaults else None,
    )
    parser.add_argument("--status", default="interested" if defaults else None)


def _add_contact_fields(parser: argparse.ArgumentParser, *, defaults: bool) -> None:
    parser.add_argument("--name", required=defaults)
    parser.add_argument("--company")
    parser.add_argument("--role-title", dest="role")
    parser.add_argument("--email")
    parser.add_argument("--phone")
    parser.add_argument("--linkedin-url")
    parser.add_argument("--type", dest="contact_type", default="other" if defaults else None)
    parser.add_argument("--notes", default="" if defaults else None)
    parser.add_argument("--last-contact-at", type=_iso_datetime)


_PREPARATION_FIELDS = (
    "preparation_status",
    "company_research",
    "role_research",
    "behavioral_stories",
    "technical_topics",
    "questions_to_ask",
    "logistics",
    "preparation_notes",
)


def _add_preparation_fields(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--preparation-status")
    parser.add_argument("--company-research")
    parser.add_argument("--role-research")
    parser.add_argument("--behavioral-stories")
    parser.add_argument("--technical-topics")
    parser.add_argument("--questions-to-ask")
    parser.add_argument("--logistics")
    parser.add_argument("--preparation-notes")


def _add_interview_fields(
    parser: argparse.ArgumentParser,
    *,
    required_schedule: bool,
) -> None:
    parser.add_argument("--type", dest="interview_type", required=required_schedule)
    if required_schedule:
        parser.add_argument("--scheduled-at", type=_iso_datetime, required=True)
    parser.add_argument("--duration-minutes", type=_positive_int)
    parser.add_argument("--location-or-link")
    parser.add_argument("--contact-id", dest="interviewer_contact_id", type=_positive_id)
    if not required_schedule:
        parser.add_argument("--outcome-notes")
    _add_preparation_fields(parser)


def _opportunity_values(args, include_none: bool) -> dict[str, object]:
    return _present(
        {
            name: getattr(args, name)
            for name in (
                "company",
                "role_title",
                "opportunity_type",
                "location",
                "work_mode",
                "source",
                "source_url",
                "external_reference",
                "compensation_notes",
                "description_notes",
                "deadline",
                "interest_level",
                "status",
            )
        },
        include_none,
    )


def _contact_values(args, include_none: bool, service) -> dict[str, object]:
    values = {
        name: getattr(args, name)
        for name in (
            "name",
            "company",
            "role",
            "email",
            "phone",
            "linkedin_url",
            "contact_type",
            "notes",
            "last_contact_at",
        )
    }
    for name in ("last_contact_at",):
        values[name] = _localize(values[name], service.timezone)
    return _present(values, include_none)


def _interview_values(args, include_none: bool, service) -> dict[str, object]:
    names = (
        "interview_type",
        "scheduled_at",
        "duration_minutes",
        "location_or_link",
        "interviewer_contact_id",
        "outcome_notes",
        *_PREPARATION_FIELDS,
    )
    values = {name: getattr(args, name, None) for name in names}
    for name in ("scheduled_at",):
        values[name] = _localize(values[name], service.timezone)
    return _present(values, include_none)


def _present(values: dict[str, object], include_none: bool) -> dict[str, object]:
    if include_none:
        return values
    return {key: value for key, value in values.items() if value is not None}


def _require_changes(changes: dict[str, object], noun: str) -> None:
    if not changes:
        raise ValueError(f"At least one {noun} field must be provided")


def _localize(value: object, timezone: ZoneInfo) -> object:
    if value is None or not isinstance(value, datetime):
        return value
    if value.tzinfo is None or value.utcoffset() is None:
        value = value.replace(tzinfo=timezone)
    return value.astimezone(UTC)


def _iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError("date must use YYYY-MM-DD") from None


def _iso_datetime(value: str) -> datetime:
    candidate = value.strip()
    if candidate.endswith("Z"):
        candidate = candidate[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(candidate)
    except ValueError:
        raise argparse.ArgumentTypeError(
            "datetime must use ISO format, for example 2026-08-10T10:00"
        ) from None


def _positive_id(value: str) -> int:
    return _bounded_int(value, "ID", minimum=1, maximum=2_147_483_647)


def _positive_int(value: str) -> int:
    return _bounded_int(value, "value", minimum=1, maximum=100_000)


def _bounded_int(value: str, label: str, *, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{label} must be an integer") from None
    if not minimum <= parsed <= maximum:
        raise argparse.ArgumentTypeError(
            f"{label} must be between {minimum} and {maximum}"
        )
    return parsed


__all__ = [
    "CAREER_COMMANDS",
    "register_career_commands",
    "run_career_command",
]
