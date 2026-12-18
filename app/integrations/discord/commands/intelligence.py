from __future__ import annotations

from app.application.commands import PersonalOpsCommandService
from app.core.commands import DiscordCommandRegistrar


def register_intelligence_discord_commands(
    registrar: DiscordCommandRegistrar,
    service: PersonalOpsCommandService,
) -> None:
    """Register read-only owner-private unified reports."""

    if hasattr(service, "daily"):
        registrar.register_actor_command(
            name="daily",
            description="Show today's and tomorrow's private briefing",
            handler=service.daily,
        )


__all__ = ["register_intelligence_discord_commands"]
