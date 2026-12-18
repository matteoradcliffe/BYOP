from __future__ import annotations

from app.application.commands import PersonalOpsCommandService
from app.core.commands import DiscordCommandRegistrar


def register_shpe_discord_commands(
    registrar: DiscordCommandRegistrar,
    service: PersonalOpsCommandService,
) -> None:
    registrar.register_actor_command(
        name="shpe",
        description="Show the current SHPE operations overview",
        handler=service.shpe,
    )
    registrar.register_actor_command(
        name="shpe-week",
        description="Show SHPE events and tasks needing attention this week",
        handler=service.shpe_week,
    )
    registrar.register_actor_command(
        name="shpe-events",
        description="Show upcoming SHPE events",
        handler=service.shpe_events,
    )
    registrar.register_actor_command(
        name="shpe-tasks",
        description="Show outstanding SHPE tasks",
        handler=service.shpe_tasks,
    )
    registrar.register_actor_integer_command(
        name="shpe-task-complete",
        description="Mark one SHPE task complete",
        option_name="task_id",
        option_description="Numeric SHPE task ID",
        handler=service.shpe_task_complete,
    )


__all__ = ["register_shpe_discord_commands"]
