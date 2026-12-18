from __future__ import annotations

from app.application.commands import PersonalOpsCommandService
from app.core.commands import DiscordCommandRegistrar


def register_email_discord_commands(
    registrar: DiscordCommandRegistrar,
    service: PersonalOpsCommandService,
) -> None:
    """Register owner-authorized, private Email Assistant commands."""

    registrar.register_actor_command(
        name="email",
        description="Show the local Personal Ops email digest",
        handler=service.email,
    )
    registrar.register_actor_command(
        name="email-actions",
        description="Show extracted actions from synchronized email",
        handler=service.email_actions,
    )
    registrar.register_actor_integer_command(
        name="email-draft",
        description="Create a local draft suggestion from a stored message",
        option_name="message_id",
        option_description="Stored source message ID",
        handler=service.email_draft,
    )


__all__ = ["register_email_discord_commands"]
