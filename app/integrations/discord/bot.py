from __future__ import annotations

import asyncio
import logging

import discord
from discord import app_commands

from app.application.commands import PersonalOpsCommandService
from app.core.actors import ActorContext, ActorSource, AuthorizationError
from app.core.commands import (
    ActorHandler,
    ActorIntegerHandler,
    ActorOptionalTextHandler,
    ActorTextHandler,
    CommandResponse,
    NoArgumentHandler,
    OptionalTextHandler,
)

from .commands import (
    register_career_discord_commands,
    register_intelligence_discord_commands,
    register_news_discord_commands,
)
from .config import DiscordBotSettings


LOGGER = logging.getLogger(__name__)
GENERIC_COMMAND_ERROR = CommandResponse(
    ("That command is temporarily unavailable. Please try again later.",)
)
AUTHORIZATION_ERROR = CommandResponse(
    ("You are not authorized to use that Personal Ops command.",)
)
MODULE_COMMAND_REGISTRARS = (
    ("news", register_news_discord_commands),
    ("career", register_career_discord_commands),
    ("intelligence", register_intelligence_discord_commands),
)


class DiscordResponder:
    """Send every command as one private reply, using embeds or a full attachment."""

    async def send(
        self,
        interaction: discord.Interaction,
        result: CommandResponse,
        *,
        ephemeral: bool = False,
    ) -> None:
        from .daily_message import daily_message_payload
        payload = daily_message_payload(result)
        sender = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        messages = payload.pop("messages", None)
        if messages is None:
            await sender(**payload, ephemeral=ephemeral, allowed_mentions=discord.AllowedMentions.none())
            return
        await sender(**messages[0], ephemeral=ephemeral, allowed_mentions=discord.AllowedMentions.none())
        for message in messages[1:]:
            await interaction.followup.send(**message, ephemeral=ephemeral, allowed_mentions=discord.AllowedMentions.none())


class DiscordTreeRegistrar:
    """Translate application-neutral registrations into typed discord.py commands."""

    def __init__(
        self,
        tree: app_commands.CommandTree,
        *,
        guild: discord.Object | None = None,
        responder: DiscordResponder | None = None,
        owner_user_id: str | None = None,
    ) -> None:
        self.tree = tree
        self.guild = guild
        self.responder = responder or DiscordResponder()
        self.owner_user_id = owner_user_id

    def register_command(
        self,
        name: str,
        description: str,
        handler: NoArgumentHandler,
    ) -> None:
        async def callback(interaction: discord.Interaction) -> None:
            await self._execute(interaction, name, handler, ephemeral=True)

        command = app_commands.Command(
            name=name, description=description, callback=callback
        )
        self.tree.add_command(command, guild=self.guild)

    def register_optional_text_command(
        self,
        name: str,
        description: str,
        option_name: str,
        option_description: str,
        handler: OptionalTextHandler,
    ) -> None:
        async def callback(
            interaction: discord.Interaction, query: str | None = None
        ) -> None:
            await self._execute(interaction, name, handler, query, ephemeral=True)

        callback = app_commands.describe(query=option_description)(callback)
        if option_name != "query":
            callback = app_commands.rename(query=option_name)(callback)
        command = app_commands.Command(
            name=name, description=description, callback=callback
        )
        self.tree.add_command(command, guild=self.guild)

    def register_actor_command(
        self,
        name: str,
        description: str,
        handler: ActorHandler,
    ) -> None:
        async def callback(interaction: discord.Interaction) -> None:
            actor = self._actor_from_interaction(interaction)
            await self._execute(interaction, name, handler, actor, ephemeral=True)

        command = app_commands.Command(
            name=name, description=description, callback=callback
        )
        self.tree.add_command(command, guild=self.guild)

    def register_actor_integer_command(
        self,
        name: str,
        description: str,
        option_name: str,
        option_description: str,
        handler: ActorIntegerHandler,
    ) -> None:
        async def callback(interaction: discord.Interaction, item_id: int) -> None:
            actor = self._actor_from_interaction(interaction)
            await self._execute(
                interaction, name, handler, actor, item_id, ephemeral=True
            )

        callback = app_commands.describe(item_id=option_description)(callback)
        if option_name != "item_id":
            callback = app_commands.rename(item_id=option_name)(callback)
        command = app_commands.Command(
            name=name, description=description, callback=callback
        )
        self.tree.add_command(command, guild=self.guild)

    def register_actor_text_command(
        self,
        name: str,
        description: str,
        option_name: str,
        option_description: str,
        handler: ActorTextHandler,
    ) -> None:
        async def callback(interaction: discord.Interaction, text: str) -> None:
            actor = self._actor_from_interaction(interaction)
            await self._execute(
                interaction, name, handler, actor, text, ephemeral=True
            )

        callback = app_commands.describe(text=option_description)(callback)
        if option_name != "text":
            callback = app_commands.rename(text=option_name)(callback)
        command = app_commands.Command(
            name=name, description=description, callback=callback
        )
        self.tree.add_command(command, guild=self.guild)

    def register_actor_optional_text_command(
        self,
        name: str,
        description: str,
        option_name: str,
        option_description: str,
        handler: ActorOptionalTextHandler,
    ) -> None:
        async def callback(
            interaction: discord.Interaction, text: str | None = None
        ) -> None:
            actor = self._actor_from_interaction(interaction)
            await self._execute(
                interaction, name, handler, actor, text, ephemeral=True
            )

        callback = app_commands.describe(text=option_description)(callback)
        if option_name != "text":
            callback = app_commands.rename(text=option_name)(callback)
        command = app_commands.Command(
            name=name, description=description, callback=callback
        )
        self.tree.add_command(command, guild=self.guild)

    async def _execute(
        self,
        interaction: discord.Interaction,
        command_name: str,
        handler: (
            NoArgumentHandler
            | OptionalTextHandler
            | ActorHandler
            | ActorIntegerHandler
            | ActorTextHandler
            | ActorOptionalTextHandler
        ),
        *args: object,
        ephemeral: bool = False,
    ) -> None:
        try:
            if self.owner_user_id is not None and (
                not self.owner_user_id or str(interaction.user.id) != self.owner_user_id
            ):
                raise AuthorizationError("Only the configured owner can use Personal Ops")
            if not interaction.response.is_done():
                await interaction.response.defer(
                    thinking=True, ephemeral=ephemeral
                )
            result = await asyncio.to_thread(handler, *args)
            await self.responder.send(interaction, result, ephemeral=ephemeral)
        except AuthorizationError:
            actor = self._actor_from_interaction(interaction)
            LOGGER.warning(
                "Unauthorized Discord command: /%s actor=%s",
                command_name,
                actor.actor_id,
            )
            try:
                await self.responder.send(
                    interaction, AUTHORIZATION_ERROR, ephemeral=True
                )
            except Exception:
                LOGGER.exception(
                    "Could not send the authorization response for /%s",
                    command_name,
                )
        except Exception:
            LOGGER.exception("Discord slash command failed: /%s", command_name)
            try:
                await self.responder.send(
                    interaction, GENERIC_COMMAND_ERROR, ephemeral=ephemeral
                )
            except Exception:
                LOGGER.exception(
                    "Could not send the safe Discord error response for /%s",
                    command_name,
                )

    @staticmethod
    def _actor_from_interaction(interaction: discord.Interaction) -> ActorContext:
        user = interaction.user
        display_name = str(
            getattr(user, "display_name", None)
            or getattr(user, "name", None)
            or "Discord user"
        )
        return ActorContext(str(user.id), display_name, ActorSource.DISCORD)


class PersonalOpsDiscordClient(discord.Client):
    def __init__(
        self,
        settings: DiscordBotSettings,
        service: PersonalOpsCommandService,
    ) -> None:
        intents = discord.Intents.none()
        intents.guilds = True
        super().__init__(intents=intents)
        self._service = service
        self._career_service = getattr(service, "career_service", None)
        self._sheet_worker = None
        self._daily_worker = None
        self._starred_email_worker = None
        self._todo_worker = None
        self._reminder_worker = None
        self._club_worker = None
        self._bot_settings = settings
        self.guild = (
            discord.Object(id=settings.guild_id) if settings.guild_id is not None else None
        )
        self.tree = app_commands.CommandTree(self)
        registrar = DiscordTreeRegistrar(self.tree, guild=self.guild, owner_user_id=settings.owner_user_id)
        from app.integrations.discord.commands.goals import register_goals_commands
        register_goals_commands(registrar, settings.owner_user_id)
        from app.application.club_calendars import club_calendar_enabled
        self._clubs = None
        if club_calendar_enabled():
            from app.integrations.discord.commands.clubs import register_club_commands
            self._clubs = register_club_commands(registrar, settings.owner_user_id, service)
        def turn_off(actor):
            from pathlib import Path
            import os
            from app.core.actors import OwnerAuthorizationPolicy
            from app.core.commands import CommandResponse
            OwnerAuthorizationPolicy(owner_discord_id=settings.owner_user_id).require_mutation(actor)
            path = Path(os.environ['LOCALAPPDATA']) / 'PersonalOpsBase' / 'bot-paused'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
            return CommandResponse(('Turning off within 15 seconds. Run personal-ops on or use the Personal Ops On shortcut to start again.',), single_message=True)
        registrar.register_actor_command(name='off', description='Fully stop Personal Ops until you use personal-ops on or the On shortcut', handler=turn_off)

        enabled_modules = getattr(service, "enabled_modules", frozenset({"news"}))
        for module_name, register_commands in MODULE_COMMAND_REGISTRARS:
            if module_name in enabled_modules:
                register_commands(registrar, service)

    async def setup_hook(self) -> None:
        if self._clubs is not None:
            self._club_worker = asyncio.create_task(self._clubs.worker())
        synced = await self.tree.sync(guild=self.guild)
        scope = f"guild {self.guild.id}" if self.guild is not None else "global"
        LOGGER.info("Synchronized %d Discord command(s) in %s scope", len(synced), scope)
        from app.application.career_sheet_worker import run_sheet_worker
        self._sheet_worker = asyncio.create_task(run_sheet_worker(self._career_service))
        from app.application.daily_briefing_worker import run_daily_briefing_worker
        self._daily_worker = asyncio.create_task(
            run_daily_briefing_worker(self, self._service, self._bot_settings.owner_user_id)
        )
        from app.application.starred_email_worker import run_starred_email_worker
        self._starred_email_worker = asyncio.create_task(
            run_starred_email_worker(
                getattr(self._service, "email_service", None),
                self._bot_settings.owner_user_id,
            )
        )
        from app.application.personal_todo_worker import run_personal_todo_worker
        from app.integrations.discord.todo_reminder_actions import register_todo_reminder_actions
        register_todo_reminder_actions(self, self._service, self._bot_settings.owner_user_id)
        self._todo_worker = asyncio.create_task(
            run_personal_todo_worker(self, self._service, self._bot_settings.owner_user_id)
        )
        from app.application.background_reminders import run_background_reminder_worker
        self._reminder_worker = asyncio.create_task(
            run_background_reminder_worker(self, self._service, self._bot_settings.owner_user_id)
        )

    async def close(self) -> None:
        for task in (
            self._sheet_worker,
            self._daily_worker,
            self._starred_email_worker,
            self._todo_worker,
            self._reminder_worker,
            self._club_worker,
        ):
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        await super().close()

    async def on_ready(self) -> None:
        LOGGER.info("Discord bot connected as %s", self.user)


def run_discord_bot(
    settings: DiscordBotSettings,
    service: PersonalOpsCommandService,
) -> None:
    if not settings.token:
        raise ValueError("DISCORD_BOT_TOKEN is not configured")
    client = PersonalOpsDiscordClient(settings, service)
    client.run(settings.token, log_handler=None)
