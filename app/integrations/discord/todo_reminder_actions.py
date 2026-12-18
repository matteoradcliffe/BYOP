"""Private, restart-safe actions for Discord task reminders."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
import logging
from pathlib import Path
import re

import discord

from app.application.personal_todos import PersonalTodoStore


LOGGER = logging.getLogger(__name__)
_OPAQUE_ID = r"[0-9a-f]{32}"
_BUTTONS = {
    "done": ("Mark done", discord.ButtonStyle.success, "Task marked done."),
    "snooze": ("Snooze 1 hour", discord.ButtonStyle.secondary, "Reminder snoozed for 1 hour."),
}


@dataclass(frozen=True, slots=True)
class _ActionContext:
    owner_id: int
    store: PersonalTodoStore


def todo_reminder_store(service) -> PersonalTodoStore | None:
    directory = getattr(service, "briefing_directory", None)
    if directory is None:
        return None
    return PersonalTodoStore(Path(directory) / "personal-todos.json", service.briefing_timezone)


class TodoReminderAction(
    discord.ui.DynamicItem[discord.ui.Button],
    template=rf"^mops:reminder:(?P<action>done|snooze):(?P<todo_id>{_OPAQUE_ID}):(?P<revision>{_OPAQUE_ID})$",
):
    def __init__(self, action: str, todo_id: str, revision: str, *, item: discord.ui.Button | None = None) -> None:
        self.action = action
        self.todo_id = todo_id
        self.revision = revision
        if item is None:
            label, style, _ = _BUTTONS[action]
            item = discord.ui.Button(
                label=label, style=style, custom_id=f"mops:reminder:{action}:{todo_id}:{revision}",
            )
        super().__init__(item)

    @classmethod
    async def from_custom_id(cls, interaction, item, match: re.Match[str], /):
        return cls(match["action"], match["todo_id"], match["revision"], item=item)

    async def callback(self, interaction: discord.Interaction) -> None:
        context = getattr(interaction.client, "_todo_reminder_actions", None)
        if (
            context is None or interaction.user.id != context.owner_id
            or interaction.guild_id is not None
            or getattr(interaction.channel, "type", None) != discord.ChannelType.private
        ):
            await interaction.response.send_message("This reminder can only be changed by its owner in a direct message.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            updated = await asyncio.to_thread(
                context.store.apply_reminder_action, self.todo_id, self.revision, self.action, datetime.now(UTC),
            )
        except Exception as error:
            LOGGER.warning("Could not update the task reminder (%s).", type(error).__name__)
            await interaction.edit_original_response(content="The reminder could not be updated. Try again shortly.")
            return

        if updated is None:
            await interaction.edit_original_response(content="This reminder has changed. Open Priorities to see the current task.")
            return

        await interaction.edit_original_response(content=_BUTTONS[self.action][2])
        if interaction.message is not None:
            try:
                await interaction.message.edit(view=None)
            except discord.HTTPException as error:
                LOGGER.info("Could not clear the used task reminder buttons (%s).", type(error).__name__)


def register_todo_reminder_actions(client: discord.Client, service, owner_user_id: str) -> None:
    if not owner_user_id:
        return
    store = todo_reminder_store(service)
    if store is not None:
        client._todo_reminder_actions = _ActionContext(int(owner_user_id), store)
        client.add_dynamic_items(TodoReminderAction)


def reminder_action_view(todo_id: str, revision: str) -> discord.ui.View | None:
    if not all(isinstance(value, str) and re.fullmatch(_OPAQUE_ID, value) for value in (todo_id, revision)):
        return None
    view = discord.ui.View(timeout=None)
    for action in _BUTTONS:
        view.add_item(TodoReminderAction(action, todo_id, revision))
    return view
