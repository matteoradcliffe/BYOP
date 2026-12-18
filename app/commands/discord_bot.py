from __future__ import annotations

import argparse
import getpass
import logging
import os
import sys
from collections.abc import Callable
from pathlib import Path

from app.application.bootstrap import create_command_service
from app.application.commands import PersonalOpsCommandService
from app.core.config import AppSettings, PROJECT_ROOT
from app.core.envfile import resolve_external_env_file, update_env_values
from app.core.logging import configure_logging
from app.integrations.discord.config import DiscordBotSettings


LOGGER = logging.getLogger(__name__)
DISCORD_BOT_COMMANDS = frozenset({"discord-bot"})


def register_discord_bot_command(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "discord-bot", help="Run the interactive Discord slash-command bot"
    )
    actions = parser.add_subparsers(dest="discord_bot_action")
    configure = actions.add_parser(
        "configure", help="Privately configure the owner-scoped Discord bot"
    )
    configure.add_argument(
        "--env-file",
        type=Path,
        help="Existing external env file (defaults to PERSONAL_OPS_ENV_FILE)",
    )


def run_discord_bot_command(
    args: argparse.Namespace,
    *,
    service: PersonalOpsCommandService | None = None,
    runner: Callable[[DiscordBotSettings, PersonalOpsCommandService], None] | None = None,
) -> int:
    if getattr(args, "discord_bot_action", None) == "configure":
        return _configure_discord_bot(args)
    try:
        settings = DiscordBotSettings.from_env()
    except ValueError as exc:
        print(f"Discord bot configuration error: {exc}", file=sys.stderr)
        return 2
    if not settings.token:
        print(
            "Discord bot configuration error: DISCORD_BOT_TOKEN is not configured.",
            file=sys.stderr,
        )
        return 2
    if not settings.owner_user_id:
        print(
            "Discord bot configuration error: PERSONAL_OPS_OWNER_DISCORD_ID is not configured.",
            file=sys.stderr,
        )
        return 2

    if service is None:
        try:
            app_settings = AppSettings.from_sources()
        except (ValueError, OSError) as exc:
            print(f"Configuration error: {exc}", file=sys.stderr)
            return 2
        configure_logging(app_settings)
        commands = create_command_service(app_settings=app_settings)
    else:
        commands = service
    if runner is None:
        from app.integrations.discord.bot import run_discord_bot

        runner = run_discord_bot
    try:
        runner(settings, commands)
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        LOGGER.error("Discord bot stopped unexpectedly (%s)", type(exc).__name__)
        print("Discord bot stopped unexpectedly. See the application log.", file=sys.stderr)
        return 1
    return 0


def _configure_discord_bot(args: argparse.Namespace) -> int:
    configured = args.env_file or os.getenv("PERSONAL_OPS_ENV_FILE", "").strip()
    if not configured:
        raise ValueError(
            "Set PERSONAL_OPS_ENV_FILE or pass --env-file with an external local path"
        )
    env_file = resolve_external_env_file(configured, PROJECT_ROOT)
    token = getpass.getpass("Discord bot token: ")
    owner_user_id = input("Owner Discord user ID: ").strip()
    guild_id = input(
        "Private/test guild ID (recommended; blank for global commands): "
    ).strip()
    settings = DiscordBotSettings.from_values(
        token=token,
        guild_id=guild_id,
        owner_user_id=owner_user_id,
    )
    if not settings.token:
        raise ValueError("DISCORD_BOT_TOKEN is required")
    if not settings.owner_user_id:
        raise ValueError("PERSONAL_OPS_OWNER_DISCORD_ID is required")
    update_env_values(
        env_file,
        {
            "DISCORD_BOT_TOKEN": settings.token,
            "DISCORD_GUILD_ID": "" if settings.guild_id is None else str(settings.guild_id),
            "PERSONAL_OPS_OWNER_DISCORD_ID": settings.owner_user_id,
        },
    )
    print("Discord bot configuration stored in the external local env file.")
    print("The bot token was accepted without being displayed.")
    print(
        "Command scope: private/test guild."
        if settings.guild_id is not None
        else "Command scope: global."
    )
    print("Live Discord connection has not been attempted.")
    return 0
