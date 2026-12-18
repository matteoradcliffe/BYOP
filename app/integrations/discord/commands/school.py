from __future__ import annotations

from app.application.commands import PersonalOpsCommandService
from app.core.commands import DiscordCommandRegistrar


def register_school_discord_commands(
    registrar: DiscordCommandRegistrar,
    service: PersonalOpsCommandService,
) -> None:
    """Register owner-private School + Certification commands."""

    registrar.register_actor_command(
        name="school",
        description="Show the current School and certification overview",
        handler=service.school,
    )
    registrar.register_actor_command(
        name="assignments",
        description="Show outstanding assignments in useful order",
        handler=service.assignments,
    )
    registrar.register_actor_command(
        name="exams",
        description="Show upcoming exams",
        handler=service.exams,
    )
    registrar.register_actor_command(
        name="study",
        description="Show what to study or work on next",
        handler=service.study,
    )
    registrar.register_actor_command(
        name="certifications",
        description="Show active certification progress",
        handler=service.certifications,
    )
    registrar.register_actor_optional_text_command(
        name="quiz",
        description="Show an original offline certification practice question",
        option_name="certification",
        option_description="Optional certification name or numeric track ID",
        handler=service.quiz,
    )
    registrar.register_actor_text_command(
        name="quiz-answer",
        description="Answer a displayed offline practice question",
        option_name="response",
        option_description="Track ID, question key, and answer choice",
        handler=service.quiz_answer,
    )


__all__ = ["register_school_discord_commands"]
