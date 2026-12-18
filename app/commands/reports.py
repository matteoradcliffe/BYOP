from __future__ import annotations

import argparse
import sys

from app.application.bootstrap import create_command_service
from app.application.commands import PersonalOpsCommandService
from app.core.config import AppSettings
from app.core.logging import configure_logging


REPORT_COMMANDS = frozenset({"morning", "today", "priorities", "next", "news", "world"})


def register_report_commands(subparsers: argparse._SubParsersAction) -> None:
    subparsers.add_parser(
        "morning", help="Show the current Personal Ops morning report"
    )
    subparsers.add_parser("today", help="Show today's unified schedule and priorities")
    subparsers.add_parser("priorities", help="Show top cross-module priorities")
    subparsers.add_parser("next", help="Show one recommended next action")
    news = subparsers.add_parser(
        "news", help="Show recent stored market and world news"
    )
    news.add_argument(
        "query",
        nargs="?",
        help="Optional ticker, company, asset, topic, or keyword",
    )
    subparsers.add_parser("world", help="Show recent stored world news")


def run_report_command(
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
        if args.command == "news":
            response = commands.news(getattr(args, "query", None))
        elif args.command == "world":
            response = commands.world()
        elif args.command == "today":
            response = commands.today()
        elif args.command == "priorities":
            response = commands.priorities()
        elif args.command == "next":
            response = commands.next_action()
        else:
            response = commands.morning()
    except (ValueError, OSError) as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    print(response.as_text())
    return 0
