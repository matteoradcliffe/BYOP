from __future__ import annotations

from app.application.commands import PersonalOpsCommandService
from app.core.commands import DiscordCommandRegistrar


def register_news_discord_commands(
    registrar: DiscordCommandRegistrar,
    service: PersonalOpsCommandService,
) -> None:
    registrar.register_optional_text_command(
        name="portfolio",
        description="Show news about your investments",
        option_name="query",
        option_description="Optional ticker or company",
        handler=service.portfolio,
    )
    registrar.register_command(
        name="world",
        description="Show important recent stored world news",
        handler=service.world,
    )
