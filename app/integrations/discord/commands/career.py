from __future__ import annotations

from app.application.commands import PersonalOpsCommandService
from app.core.commands import DiscordCommandRegistrar


def register_career_discord_commands(
    registrar: DiscordCommandRegistrar,
    service: PersonalOpsCommandService,
) -> None:
    """Register owner-private Career Manager read commands."""

    registrar.register_actor_command(
        name="applications",
        description="Show applications, interviews and follow-ups",
        handler=service.applications,
    )


__all__ = ["register_career_discord_commands"]
