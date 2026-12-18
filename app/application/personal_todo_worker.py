"""Deliver scheduled personal to-do reminders privately to the Discord owner."""
from __future__ import annotations

import asyncio
from datetime import datetime
import logging

import discord

from app.integrations.discord.todo_reminder_actions import reminder_action_view, todo_reminder_store

from .personal_todos import PersonalTodoStore


LOGGER = logging.getLogger(__name__)


async def deliver_todo_reminders_once(client, store: PersonalTodoStore, owner_user_id: str,
                                     now: datetime) -> None:
    if not owner_user_id:
        return
    items = await asyncio.to_thread(store.claim_due_reminders, now)
    for item in items:
        try:
            user = await client.fetch_user(int(owner_user_id))
            if not await asyncio.to_thread(store.reminder_is_current, item):
                await asyncio.to_thread(store.finish_reminder, item, None)
                continue
            title = discord.utils.escape_markdown(item.title)
            due = item.due_at.replace("T", " at ")
            message = f"To-do reminder: **{title}**\nDue {due} ({store.timezone.key})."
            if item.notes:
                message += f"\n{discord.utils.escape_markdown(item.notes[:500])}"
            await user.send(
                message, allowed_mentions=discord.AllowedMentions.none(),
                view=reminder_action_view(item.todo_id, item.reminder_revision),
            )
            await asyncio.to_thread(store.finish_reminder, item, now)
            LOGGER.info("Personal to-do reminder delivered")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await asyncio.to_thread(store.finish_reminder, item, None)
            LOGGER.warning("Personal to-do reminder failed; will retry (%s)", type(exc).__name__)


async def run_personal_todo_worker(client, service, owner_user_id: str) -> None:
    if not owner_user_id:
        return
    store = todo_reminder_store(service)
    if store is None:
        return
    await client.wait_until_ready()
    LOGGER.info("Personal to-do Discord reminder worker started")
    while True:
        try:
            await deliver_todo_reminders_once(client, store, owner_user_id, datetime.now(store.timezone))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOGGER.warning("Personal to-do worker failed (%s)", type(exc).__name__)
        await asyncio.sleep(30)
