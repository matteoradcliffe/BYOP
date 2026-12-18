from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from app.application.bootstrap import create_command_service
from app.application.commands import PersonalOpsCommandService
from app.core.actors import ActorContext, AuthorizationError
from app.core.commands import CommandResponse
from app.core.config import AppSettings
from app.core.logging import configure_logging
from app.modules.shpe.models import (
    ContactCategory,
    EventStatus,
    EventType,
    TaskPriority,
    TaskStatus,
)
from app.modules.shpe.presentation import (
    render_contact_result,
    render_event_result,
    render_task_result,
    render_template_application,
)
from app.modules.shpe.service import (
    SHPEApplicationService,
    SHPENotFoundError,
    UnknownChecklistTemplateError,
)


SHPE_COMMANDS = frozenset({"shpe"})


def register_shpe_commands(subparsers: argparse._SubParsersAction) -> None:
    shpe = subparsers.add_parser("shpe", help="Manage SHPE events and responsibilities")
    shpe_subcommands = shpe.add_subparsers(dest="shpe_section")
    shpe_subcommands.add_parser("week", help="Show the next seven days")
    shpe_subcommands.add_parser("events", help="Show upcoming events")
    shpe_subcommands.add_parser("tasks", help="Show outstanding tasks")

    event = shpe_subcommands.add_parser("event", help="Manage SHPE events")
    event_actions = event.add_subparsers(dest="shpe_action", required=True)
    event_add = event_actions.add_parser("add", help="Create an event")
    _add_event_fields(event_add, required_schedule=True)
    event_add.add_argument(
        "--template", help="Optional checklist template to apply explicitly"
    )

    event_show = event_actions.add_parser("show", help="Show one event")
    event_show.add_argument("event_id", type=_positive_id)
    event_update = event_actions.add_parser("update", help="Update one event")
    event_update.add_argument("event_id", type=_positive_id)
    _add_event_fields(event_update, required_schedule=False)
    for action in ("complete", "cancel"):
        parser = event_actions.add_parser(action, help=f"{action.title()} one event")
        parser.add_argument("event_id", type=_positive_id)

    task = shpe_subcommands.add_parser("task", help="Manage SHPE tasks")
    task_actions = task.add_subparsers(dest="shpe_action", required=True)
    task_add = task_actions.add_parser("add", help="Create a task")
    _add_task_fields(task_add, require_title=True)
    task_update = task_actions.add_parser("update", help="Update one task")
    task_update.add_argument("task_id", type=_positive_id)
    _add_task_fields(task_update, require_title=False)
    task_complete = task_actions.add_parser("complete", help="Complete one task")
    task_complete.add_argument("task_id", type=_positive_id)

    template = shpe_subcommands.add_parser(
        "template", help="Inspect or apply checklist templates"
    )
    template_actions = template.add_subparsers(dest="shpe_action", required=True)
    template_actions.add_parser("list", help="List configured templates")
    template_apply = template_actions.add_parser("apply", help="Apply a template")
    template_apply.add_argument("event_id", type=_positive_id)
    template_apply.add_argument("template_name")

    contact = shpe_subcommands.add_parser("contact", help="Manage lightweight contacts")
    contact_actions = contact.add_subparsers(dest="shpe_action", required=True)
    contact_add = contact_actions.add_parser("add", help="Create a contact")
    contact_add.add_argument("--name", required=True)
    contact_add.add_argument("--organization", default="")
    contact_add.add_argument(
        "--category",
        choices=[value.value for value in ContactCategory],
        default=ContactCategory.OTHER.value,
    )
    contact_add.add_argument("--role", default="")
    contact_add.add_argument("--email", default="")
    contact_add.add_argument("--phone", default="")
    contact_add.add_argument("--notes", default="")
    contact_actions.add_parser("list", help="List active contacts")


def run_shpe_command(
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
        shpe_service = commands.shpe_service
        if shpe_service is None:
            raise ValueError("The SHPE module is disabled")
        response = _dispatch(args, commands, shpe_service)
    except (
        AuthorizationError,
        SHPENotFoundError,
        UnknownChecklistTemplateError,
        ValueError,
        OSError,
        sqlite3.Error,
    ) as exc:
        print(f"SHPE error: {exc}", file=sys.stderr)
        return 2
    print(response.as_text())
    return 0


def _dispatch(
    args: argparse.Namespace,
    commands: PersonalOpsCommandService,
    service: SHPEApplicationService,
) -> CommandResponse:
    section = getattr(args, "shpe_section", None)
    if section is None:
        return commands.shpe()
    if section == "week":
        return commands.shpe_week()
    if section == "events":
        return commands.shpe_events()
    if section == "tasks":
        return commands.shpe_tasks()

    actor = ActorContext.local_cli()
    action = args.shpe_action
    if section == "event":
        return _dispatch_event(args, action, actor, service)
    if section == "task":
        return _dispatch_task(args, action, actor, service)
    if section == "template":
        if action == "list":
            names = sorted(service.config.checklist_templates)
            return CommandResponse(
                (
                    "**SHPE Checklist Templates**",
                    "\n".join(f"- {name}" for name in names)
                    if names
                    else "No checklist templates are configured.",
                )
            )
        result = service.apply_checklist_template(
            actor, args.event_id, args.template_name
        )
        return render_template_application(result)
    if section == "contact":
        if action == "add":
            contact = service.create_contact(
                actor,
                name=args.name,
                organization=args.organization,
                category=args.category,
                role=args.role,
                email=args.email,
                phone=args.phone,
                notes=args.notes,
            )
            return render_contact_result(contact, action="created")
        contacts = service.list_contacts(actor)
        return CommandResponse(
            (
                "**SHPE Contacts**",
                "\n".join(
                    f"- #{contact.id} {contact.name}"
                    + (f" - {contact.organization}" if contact.organization else "")
                    for contact in contacts
                )
                if contacts
                else "No active SHPE contacts were found.",
            )
        )
    raise ValueError("Unknown SHPE command")


def _dispatch_event(
    args: argparse.Namespace,
    action: str,
    actor: ActorContext,
    service: SHPEApplicationService,
) -> CommandResponse:
    if action == "add":
        if args.template is not None and service.config.template(args.template) is None:
            raise UnknownChecklistTemplateError(
                f"Unknown SHPE checklist template: {args.template!r}"
            )
        starts_at, ends_at = _event_schedule(args, service.timezone)
        event = service.create_event(
            actor,
            name=args.name,
            starts_at=starts_at,
            ends_at=ends_at,
            event_type=args.event_type,
            status=args.status,
            location=args.location,
            description=args.description,
            notes=args.notes,
            expected_attendance=args.expected_attendance,
        )
        response = render_event_result(
            event, action="created", timezone_name=service.timezone_name
        )
        if args.template is not None:
            applied = service.apply_checklist_template(actor, event.id, args.template)
            response = CommandResponse(
                response.blocks + render_template_application(applied).blocks
            )
        return response
    if action == "show":
        event = service.get_event(actor, args.event_id)
        return render_event_result(
            event, action="details", timezone_name=service.timezone_name
        )
    if action == "complete":
        event = service.complete_event(actor, args.event_id)
        return render_event_result(
            event, action="completed", timezone_name=service.timezone_name
        )
    if action == "cancel":
        event = service.cancel_event(actor, args.event_id)
        return render_event_result(
            event, action="cancelled", timezone_name=service.timezone_name
        )

    existing = service.get_event(actor, args.event_id)
    changes = _event_changes(args, existing, service.timezone)
    event = service.update_event(actor, args.event_id, **changes)
    return render_event_result(
        event, action="updated", timezone_name=service.timezone_name
    )


def _dispatch_task(
    args: argparse.Namespace,
    action: str,
    actor: ActorContext,
    service: SHPEApplicationService,
) -> CommandResponse:
    if action == "complete":
        task = service.complete_task(actor, args.task_id)
        return render_task_result(
            task,
            action="completed",
            timezone_name=service.timezone_name,
            now=task.updated_at,
        )
    due_at = _task_due_at(args, service.timezone)
    if action == "add":
        task = service.create_task(
            actor,
            title=args.title,
            description=args.description,
            event_id=args.event_id,
            owner=args.owner,
            owner_contact_id=args.owner_contact_id,
            due_at=due_at,
            priority=args.priority,
            status=args.status,
            notes=args.notes,
        )
        rendered_action = "created"
    else:
        changes = {
            key: value
            for key, value in {
                "title": args.title,
                "description": args.description,
                "event_id": args.event_id,
                "owner": args.owner,
                "owner_contact_id": args.owner_contact_id,
                "due_at": due_at,
                "priority": args.priority,
                "status": args.status,
                "notes": args.notes,
            }.items()
            if value is not None
        }
        task = service.update_task(actor, args.task_id, **changes)
        rendered_action = "updated"
    return render_task_result(
        task,
        action=rendered_action,
        timezone_name=service.timezone_name,
        now=task.updated_at,
    )


def _add_event_fields(parser: argparse.ArgumentParser, *, required_schedule: bool) -> None:
    parser.add_argument("--name", required=required_schedule)
    parser.add_argument("--date", required=required_schedule, type=_date)
    parser.add_argument("--start", required=required_schedule, type=_time)
    parser.add_argument("--end", required=required_schedule, type=_time)
    parser.add_argument(
        "--type",
        dest="event_type",
        choices=[value.value for value in EventType],
        default=EventType.OTHER.value if required_schedule else None,
    )
    parser.add_argument(
        "--status",
        choices=[value.value for value in EventStatus],
        default=EventStatus.PLANNING.value if required_schedule else None,
    )
    parser.add_argument("--location", default="" if required_schedule else None)
    parser.add_argument("--description", default="" if required_schedule else None)
    parser.add_argument("--notes", default="" if required_schedule else None)
    parser.add_argument("--expected-attendance", type=_non_negative_int)


def _add_task_fields(parser: argparse.ArgumentParser, *, require_title: bool) -> None:
    parser.add_argument("--title", required=require_title)
    parser.add_argument("--description", default="" if require_title else None)
    parser.add_argument("--event-id", type=_positive_id)
    parser.add_argument("--owner", default="" if require_title else None)
    parser.add_argument("--owner-contact-id", type=_positive_id)
    parser.add_argument("--due", type=_date)
    parser.add_argument("--due-time", type=_time)
    parser.add_argument(
        "--priority",
        choices=[value.value for value in TaskPriority],
        default=TaskPriority.NORMAL.value if require_title else None,
    )
    parser.add_argument(
        "--status",
        choices=[value.value for value in TaskStatus],
        default=TaskStatus.TODO.value if require_title else None,
    )
    parser.add_argument("--notes", default="" if require_title else None)


def _event_schedule(
    args: argparse.Namespace, timezone: ZoneInfo
) -> tuple[datetime, datetime]:
    start = datetime.combine(args.date, args.start, tzinfo=timezone)
    end = datetime.combine(args.date, args.end, tzinfo=timezone)
    return start, end


def _event_changes(
    args: argparse.Namespace,
    existing,
    timezone: ZoneInfo,
) -> dict[str, object]:
    changes = {
        key: value
        for key, value in {
            "name": args.name,
            "event_type": args.event_type,
            "status": args.status,
            "location": args.location,
            "description": args.description,
            "notes": args.notes,
            "expected_attendance": args.expected_attendance,
        }.items()
        if value is not None
    }
    if args.date is not None or args.start is not None or args.end is not None:
        local_start = existing.starts_at.astimezone(timezone)
        local_end = existing.ends_at.astimezone(timezone)
        event_date = args.date or local_start.date()
        start_time = args.start or local_start.timetz().replace(tzinfo=None)
        end_time = args.end or local_end.timetz().replace(tzinfo=None)
        changes["starts_at"] = datetime.combine(event_date, start_time, tzinfo=timezone)
        changes["ends_at"] = datetime.combine(event_date, end_time, tzinfo=timezone)
    if not changes:
        raise ValueError("At least one event field must be updated")
    return changes


def _task_due_at(args: argparse.Namespace, timezone: ZoneInfo) -> datetime | None:
    if args.due is None:
        if args.due_time is not None:
            raise ValueError("--due-time requires --due")
        return None
    due_time = args.due_time or time(23, 59)
    return datetime.combine(args.due, due_time, tzinfo=timezone)


def _date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Expected date in YYYY-MM-DD format") from exc


def _time(value: str) -> time:
    try:
        parsed = time.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Expected time in HH:MM format") from exc
    if parsed.tzinfo is not None:
        raise argparse.ArgumentTypeError("Time must not include a timezone")
    return parsed


def _positive_id(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("ID must be a positive integer")
    return parsed


def _non_negative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("Value must be zero or positive")
    return parsed


__all__ = ["SHPE_COMMANDS", "register_shpe_commands", "run_shpe_command"]
