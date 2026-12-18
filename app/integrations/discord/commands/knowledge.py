from __future__ import annotations

from app.application.commands import PersonalOpsCommandService
from app.core.commands import DiscordCommandRegistrar


def register_knowledge_discord_commands(
    registrar: DiscordCommandRegistrar,
    service: PersonalOpsCommandService,
) -> None:
    """Register owner-only, ephemeral evidence-grounded reads."""

    registrar.register_actor_text_command(
        name="knowledge",
        description="Ask a question using only stored Personal Knowledge evidence",
        option_name="query",
        option_description="Evidence-grounded question",
        handler=service.knowledge,
    )
    registrar.register_actor_text_command(
        name="story",
        description="Retrieve an evidence-backed interview story",
        option_name="theme",
        option_description="Leadership, teamwork, challenge, or another theme",
        handler=service.story,
    )
    registrar.register_actor_text_command(
        name="project",
        description="Retrieve cited evidence about a stored project",
        option_name="name",
        option_description="Project name or topic",
        handler=service.project,
    )
    registrar.register_actor_text_command(
        name="interview",
        description="Prepare cited interview talking points from stored evidence",
        option_name="topic",
        option_description="Behavioral, project, or technical-background topic",
        handler=service.interview,
    )


__all__ = ["register_knowledge_discord_commands"]
