from __future__ import annotations

import argparse

from .calendar import (
    CALENDAR_COMMANDS,
    register_calendar_commands,
    run_calendar_command,
)
from .career import CAREER_COMMANDS, register_career_commands, run_career_command
from .discord_bot import (
    DISCORD_BOT_COMMANDS,
    register_discord_bot_command,
    run_discord_bot_command,
)
from .dashboard import (
    DASHBOARD_COMMANDS,
    register_dashboard_command,
    run_dashboard_command,
)
from .email import EMAIL_COMMANDS, register_email_commands, run_email_command
from .fitness import FITNESS_COMMANDS, register_fitness_commands, run_fitness_command
from .knowledge import KNOWLEDGE_COMMANDS, register_knowledge_commands, run_knowledge_command
from .news import NEWS_COMMANDS, register_news_commands, run_news_command
from .operations import OPERATIONS_COMMANDS, register_operations_commands, run_operations_command
from .reports import REPORT_COMMANDS, register_report_commands, run_report_command
from .school import SCHOOL_COMMANDS, register_school_commands, run_school_command
from .shpe import SHPE_COMMANDS, register_shpe_commands, run_shpe_command


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Personal Ops")
    subparsers = parser.add_subparsers(dest="command", required=True)
    register_news_commands(subparsers)
    register_report_commands(subparsers)
    register_shpe_commands(subparsers)
    register_fitness_commands(subparsers)
    register_calendar_commands(subparsers)
    register_career_commands(subparsers)
    register_school_commands(subparsers)
    register_email_commands(subparsers)
    register_knowledge_commands(subparsers)
    register_discord_bot_command(subparsers)
    register_dashboard_command(subparsers)
    register_operations_commands(subparsers)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command in NEWS_COMMANDS:
        return run_news_command(args)
    if args.command in REPORT_COMMANDS:
        return run_report_command(args)
    if args.command in SHPE_COMMANDS:
        return run_shpe_command(args)
    if args.command in FITNESS_COMMANDS:
        return run_fitness_command(args)
    if args.command in CALENDAR_COMMANDS:
        return run_calendar_command(args)
    if args.command in CAREER_COMMANDS:
        return run_career_command(args)
    if args.command in SCHOOL_COMMANDS:
        return run_school_command(args)
    if args.command in EMAIL_COMMANDS:
        return run_email_command(args)
    if args.command in KNOWLEDGE_COMMANDS:
        return run_knowledge_command(args)
    if args.command in DISCORD_BOT_COMMANDS:
        return run_discord_bot_command(args)
    if args.command in DASHBOARD_COMMANDS:
        return run_dashboard_command(args)
    if args.command in OPERATIONS_COMMANDS:
        return run_operations_command(args)
    raise RuntimeError(f"No handler registered for command: {args.command}")
