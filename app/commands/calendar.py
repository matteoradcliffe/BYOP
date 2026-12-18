from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.application.bootstrap import create_command_service
from app.application.commands import PersonalOpsCommandService
from app.core.config import AppSettings, load_application_environment
from app.core.logging import configure_logging
from app.integrations.calendar import CalendarError


CALENDAR_COMMANDS = frozenset({"calendar"})
CALENDAR_SECTIONS = (
    "today",
    "tomorrow",
    "week",
    "next",
    "calendars",
    "status",
    "auth",
    "write-auth",
    "write-status",
    "connect-personal",
)


def register_calendar_commands(subparsers: argparse._SubParsersAction) -> None:
    calendar = subparsers.add_parser(
        "calendar", help="Read selected Google Calendar schedules"
    )
    sections = calendar.add_subparsers(dest="calendar_section")
    sections.add_parser("today", help="Show today's schedule")
    sections.add_parser("tomorrow", help="Show tomorrow's schedule")
    sections.add_parser("week", help="Show the next seven days")
    sections.add_parser("next", help="Show the next event")
    sections.add_parser("calendars", help="List accessible calendars")
    sections.add_parser("status", help="Show safe Calendar configuration status")
    sections.add_parser("auth", help="Explicitly authorize Google Calendar locally")
    sections.add_parser("write-status", help="Check the separate dashboard editing grant")
    sections.add_parser("write-auth", help="Authorize dashboard event editing in your browser")
    personal = sections.add_parser("connect-personal", help="Connect a Personal-mode Google Desktop client")
    personal.add_argument("credentials", type=Path, help="Downloaded Desktop credentials JSON")


def run_calendar_command(
    args: argparse.Namespace,
    service: PersonalOpsCommandService | None = None,
) -> int:
    section = getattr(args, "calendar_section", None)
    try:
        if section in {"write-status", "write-auth"}:
            return _calendar_write_grant(section, AppSettings.from_sources())
        if section == "connect-personal":
            from app.operations.calendar_reconnect import connect_personal_calendar

            env_file = load_application_environment()
            settings = AppSettings.from_sources(env_file=env_file)
            _require_live_google(settings)
            connect_personal_calendar(args.credentials, settings, env_file)
            print("Calendar read access is verified and the new Google client is configured. Restart the dashboard to use it.")
            return 0
        if service is None:
            settings = AppSettings.from_sources()
            configure_logging(settings)
            commands = create_command_service(app_settings=settings)
        else:
            commands = service
        response = _dispatch(section, commands)
    except (CalendarError, ValueError, OSError) as exc:
        print(f"Calendar error: {exc}", file=sys.stderr)
        return 2
    print(response.as_text())
    return 0


def _calendar_write_grant(section: str, settings: AppSettings) -> int:
    from app.integrations.calendar.google_write import GoogleCalendarWriter

    _require_live_google(settings)
    writer = GoogleCalendarWriter(
        settings.google_calendar_credentials_path, settings.google_calendar_token_path, settings.timezone,
    )
    status = writer.authorize() if section == "write-auth" else writer.status()
    print(f"Calendar editing configured: {'Yes' if status.credentials_configured else 'No'}")
    print(f"Calendar editing authorized: {'Yes' if status.authorized else 'No'}")
    if status.detail:
        print(status.detail)
    return 0 if section == "write-status" or status.authorized else 2


def _require_live_google(settings: AppSettings) -> None:
    if settings.offline or not settings.module_enabled("calendar") or settings.calendar_provider != "google":
        raise ValueError("Enable the live Google Calendar integration before authorizing it.")


def _dispatch(
    section: str | None,
    commands: PersonalOpsCommandService,
):
    if section in {None, "today"}:
        return commands.calendar()
    handlers = {
        "tomorrow": commands.calendar_tomorrow,
        "week": commands.calendar_week,
        "next": commands.calendar_next,
        "calendars": commands.calendar_calendars,
        "status": commands.calendar_status,
        "auth": commands.calendar_auth,
    }
    try:
        handler = handlers[section]
    except KeyError as exc:
        raise ValueError("Unknown Calendar command") from exc
    return handler()


__all__ = [
    "CALENDAR_COMMANDS",
    "CALENDAR_SECTIONS",
    "register_calendar_commands",
    "run_calendar_command",
]
