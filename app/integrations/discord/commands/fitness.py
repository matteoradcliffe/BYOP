from __future__ import annotations

from app.application.commands import PersonalOpsCommandService
from app.core.commands import DiscordCommandRegistrar


def register_fitness_discord_commands(
    registrar: DiscordCommandRegistrar,
    service: PersonalOpsCommandService,
) -> None:
    """Register private, actor-aware Fitness + Nutrition commands."""

    registrar.register_actor_command(
        name="fitness",
        description="Show today's fitness and nutrition overview",
        handler=service.fitness,
    )
    registrar.register_actor_optional_text_command(
        name="workout",
        description="Show a planned workout",
        option_name="when",
        option_description="Optional date or relative day, such as tomorrow",
        handler=service.workout,
    )
    registrar.register_actor_command(
        name="fitness-week",
        description="Show this week's fitness plan and progress",
        handler=service.fitness_week,
    )
    registrar.register_actor_text_command(
        name="food",
        description="Log food and estimate its nutrition",
        option_name="description",
        option_description="Food or meal description with useful quantities",
        handler=service.food,
    )
    registrar.register_actor_command(
        name="protein",
        description="Show today's protein progress",
        handler=service.protein,
    )
    registrar.register_actor_command(
        name="workout-complete",
        description="Mark today's planned workout complete",
        handler=service.workout_complete,
    )


__all__ = ["register_fitness_discord_commands"]
