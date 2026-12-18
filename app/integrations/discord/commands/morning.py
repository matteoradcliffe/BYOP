from __future__ import annotations

from app.application.commands import PersonalOpsCommandService
from app.core.commands import DiscordCommandRegistrar


def register_morning_discord_command(
    registrar: DiscordCommandRegistrar,
    service: PersonalOpsCommandService,
) -> None:
    enabled_modules = getattr(service, "enabled_modules", frozenset({"news"}))
    registration = (
        registrar.register_actor_command
        if enabled_modules.intersection(
            {"career", "shpe", "fitness", "school", "calendar", "email", "knowledge", "intelligence"}
        )
        else registrar.register_command
    )
    registration(
        name="morning",
        description="Show today's Personal Ops morning report",
        handler=service.morning,
    )
