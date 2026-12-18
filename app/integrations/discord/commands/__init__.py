"""Feature-scoped Discord slash-command registration."""

from .calendar import register_calendar_discord_commands
from .career import register_career_discord_commands
from .email import register_email_discord_commands
from .fitness import register_fitness_discord_commands
from .knowledge import register_knowledge_discord_commands
from .intelligence import register_intelligence_discord_commands
from .morning import register_morning_discord_command
from .news import register_news_discord_commands
from .school import register_school_discord_commands
from .shpe import register_shpe_discord_commands

__all__ = [
    "register_calendar_discord_commands",
    "register_career_discord_commands",
    "register_email_discord_commands",
    "register_fitness_discord_commands",
    "register_knowledge_discord_commands",
    "register_intelligence_discord_commands",
    "register_morning_discord_command",
    "register_news_discord_commands",
    "register_school_discord_commands",
    "register_shpe_discord_commands",
]
