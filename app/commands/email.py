from __future__ import annotations

import argparse
import sqlite3
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

from app.application.bootstrap import create_command_service
from app.application.commands import PersonalOpsCommandService
from app.core.actors import ActorContext, AuthorizationError
from app.core.config import AppSettings
from app.core.logging import configure_logging
from app.integrations.email import EmailError
from app.integrations.gmail import SampleEmailAuthenticator, SampleEmailReader


EMAIL_COMMANDS = frozenset({"email"})
EMAIL_SECTIONS = frozenset(
    {"digest", "actions", "status", "auth", "sync", "cleanup", "draft"}
)


def register_email_commands(subparsers: argparse._SubParsersAction) -> None:
    email = subparsers.add_parser(
        "email",
        help="Show the local email digest and manage read-only email workflows",
    )
    sections = email.add_subparsers(dest="email_section")
    sections.add_parser("digest", help="Show the local email digest")
    sections.add_parser("actions", help="Show extracted email actions")
    sections.add_parser("status", help="Show safe email provider status")
    sections.add_parser("auth", help="Explicitly authorize read-only Gmail locally")
    sync = sections.add_parser("sync", help="Synchronize a bounded recent email window")
    sync.add_argument(
        "--sample",
        action="store_true",
        help="Use deterministic offline sample messages",
    )
    sections.add_parser("cleanup", help="Apply local email retention cleanup")
    _register_draft_commands(sections)


def run_email_command(
    args: argparse.Namespace,
    service: PersonalOpsCommandService | None = None,
) -> int:
    try:
        if service is None:
            settings = AppSettings.from_sources()
            configure_logging(settings)
            if (
                getattr(args, "email_section", None) == "sync"
                and bool(getattr(args, "sample", False))
            ):
                with tempfile.TemporaryDirectory(
                    prefix="personal-ops-email-sample-"
                ) as sample_directory:
                    sample_reader = SampleEmailReader()
                    sample_settings = replace(
                        settings,
                        database_path=Path(sample_directory) / "email-sample.db",
                    )
                    commands = create_command_service(
                        app_settings=sample_settings,
                        email_reader=sample_reader,
                        email_authenticator=SampleEmailAuthenticator(),
                        clock=sample_reader.clock,
                    )
                    response = _dispatch(
                        args, commands, ActorContext.local_cli()
                    )
            else:
                commands = create_command_service(app_settings=settings)
                response = _dispatch(args, commands, ActorContext.local_cli())
        else:
            commands = service
            response = _dispatch(args, commands, ActorContext.local_cli())
    except (
        AuthorizationError,
        EmailError,
        LookupError,
        ValueError,
        OSError,
        sqlite3.Error,
    ) as exc:
        print(f"Email error: {exc}", file=sys.stderr)
        return 2
    print(response.as_text())
    return 0


def _register_draft_commands(sections: argparse._SubParsersAction) -> None:
    draft = sections.add_parser(
        "draft", help="Manage local-only email draft suggestions"
    )
    actions = draft.add_subparsers(dest="email_draft_action", required=True)

    create = actions.add_parser(
        "create", help="Create a local draft suggestion from a stored message"
    )
    create.add_argument("source_message_id", type=_positive_id)

    show = actions.add_parser("show", help="Show a local draft suggestion")
    show.add_argument("draft_id", type=_positive_id)

    edit = actions.add_parser("edit", help="Edit a local draft suggestion")
    edit.add_argument("draft_id", type=_positive_id)
    edit.add_argument("--subject")
    edit.add_argument("--body", "--body-text", dest="body_text")

    discard = actions.add_parser("discard", help="Discard a local draft suggestion")
    discard.add_argument("draft_id", type=_positive_id)


def _dispatch(
    args: argparse.Namespace,
    commands: PersonalOpsCommandService,
    actor: ActorContext,
):
    section = getattr(args, "email_section", None)
    if section in {None, "digest"}:
        return commands.email(actor)
    if section == "actions":
        return commands.email_actions(actor)
    if section == "status":
        return commands.email_status(actor)
    if section == "auth":
        return commands.email_auth(actor)
    if section == "sync":
        return commands.email_sync(actor)
    if section == "cleanup":
        return commands.email_cleanup(actor)
    if section != "draft":
        raise ValueError("Unknown Email command")

    action = args.email_draft_action
    if action == "create":
        return commands.email_draft(actor, args.source_message_id)
    if action == "show":
        return commands.email_draft_show(actor, args.draft_id)
    if action == "edit":
        if args.subject is None and args.body_text is None:
            raise ValueError("Draft edit requires --subject or --body")
        return commands.email_draft_edit(
            actor,
            args.draft_id,
            subject=args.subject,
            body_text=args.body_text,
        )
    if action == "discard":
        return commands.email_draft_discard(actor, args.draft_id)
    raise ValueError("Unknown Email draft command")


def _positive_id(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("ID must be an integer") from None
    if not 1 <= parsed <= 2_147_483_647:
        raise argparse.ArgumentTypeError(
            "ID must be between 1 and 2147483647"
        )
    return parsed


__all__ = [
    "EMAIL_COMMANDS",
    "EMAIL_SECTIONS",
    "register_email_commands",
    "run_email_command",
]
