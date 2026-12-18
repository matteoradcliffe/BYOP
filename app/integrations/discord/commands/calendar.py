from __future__ import annotations

from app.application.commands import PersonalOpsCommandService
from app.core.commands import DiscordCommandRegistrar


def register_calendar_discord_commands(
    registrar: DiscordCommandRegistrar,
    service: PersonalOpsCommandService,
) -> None:
    """Register owner-private, read-only Calendar commands."""

    registrar.register_actor_command(
        name="calendar",
        description="Show today's selected Calendar events",
        handler=service.calendar,
    )
    registrar.register_actor_command(
        name="calendar-tomorrow",
        description="Show tomorrow's selected Calendar events",
        handler=service.calendar_tomorrow,
    )
    registrar.register_actor_command(
        name="calendar-week",
        description="Show the next seven days of selected Calendar events",
        handler=service.calendar_week,
    )


__all__ = ["register_calendar_discord_commands"]
