"""Deliver the focused daily briefing and keep free news feeds current."""
from __future__ import annotations

import asyncio
from datetime import date, datetime
import json
import logging
from pathlib import Path
from zoneinfo import ZoneInfo

from app.core.actors import ActorContext, ActorSource
from app.modules.news.config import NewsSettings, load_topics, load_watchlist
from app.modules.news.factory import create_pipeline
from app.integrations.discord.daily_message import daily_message_payload
import discord

LOGGER = logging.getLogger(__name__)


def _load_last_briefing_date(path: Path) -> date | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return date.fromisoformat(payload["last_sent_date"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _save_last_briefing_date(path: Path, sent_date: date) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps({"last_sent_date": sent_date.isoformat()}, indent=2),
        encoding="utf-8",
    )
    temporary.replace(path)


def generated_inputs_ready(
    directory: Path,
    now: datetime,
    *,
    require_study_plan: bool,
) -> bool:
    """Return true only when every generated section used by Daily is current."""
    from app.modules.news.briefing import read_briefing

    if read_briefing(directory / "portfolio-news.json", now, compact=True) is None:
        return False
    if not require_study_plan:
        return True
    study_plan = directory / "study-plan.json"
    try:
        payload = json.loads(study_plan.read_text(encoding="utf-8"))
        modified = datetime.fromtimestamp(study_plan.stat().st_mtime, now.tzinfo)
    except (OSError, ValueError, TypeError):
        return False
    return isinstance(payload, dict) and isinstance(payload.get("events"), dict) and modified.date() == now.date()


def briefing_is_due(
    now: datetime,
    last_briefing_date,
    *,
    digest_hour: int,
    digest_minute: int,
    startup_pending: bool = False,
) -> bool:
    return (
        startup_pending
        or (now.hour, now.minute) >= (digest_hour, digest_minute)
    ) and last_briefing_date != now.date()


async def run_daily_briefing_worker(client, service, owner_user_id: str) -> None:
    if service.intelligence_service is None or not owner_user_id:
        return
    news_settings = NewsSettings.from_env()
    news_settings.database_path = service.news_service.database.path
    pipeline, _, _ = create_pipeline(news_settings, load_watchlist(), load_topics())
    timezone = ZoneInfo(news_settings.timezone)
    briefing_directory = Path(service.news_service.database.path).parent
    delivery_state_path = briefing_directory / "daily-briefing-state.json"
    # A manual `personal-ops on` is an explicit request to resume the service.
    # Keep the date empty so each explicit start sends one briefing immediately
    # instead of silently waiting until the scheduled time or tomorrow.
    last_briefing_date = _load_last_briefing_date(delivery_state_path)
    startup_briefing_pending = last_briefing_date is None
    waiting_for_generated_inputs = False
    while True:
        try:
            # Refresh RSS/SEC sources without sending separate alerts; the daily DM
            # is the single delivery channel the user asked for.
            try:
                await asyncio.to_thread(pipeline.check_once, send_alerts=False)
            except Exception as exc:
                LOGGER.warning(
                    "News refresh failed; continuing with the daily briefing (%s)",
                    type(exc).__name__,
                )
            now = datetime.now(timezone)
            if briefing_is_due(
                now,
                last_briefing_date,
                digest_hour=news_settings.digest_hour,
                digest_minute=news_settings.digest_minute,
                startup_pending=startup_briefing_pending,
            ):
                if not generated_inputs_ready(
                    briefing_directory,
                    now,
                    require_study_plan=service.calendar_service is not None,
                ):
                    if not waiting_for_generated_inputs:
                        LOGGER.info(
                            "Daily briefing waiting for today's study plan and portfolio briefing"
                        )
                        waiting_for_generated_inputs = True
                    await asyncio.sleep(max(60, news_settings.poll_interval_minutes * 60))
                    continue
                report = await asyncio.to_thread(service.daily, ActorContext(owner_user_id, "Owner", ActorSource.DISCORD))
                user = await client.fetch_user(int(owner_user_id))
                payload = daily_message_payload(report)
                messages = payload.pop("messages", None)
                if messages is None:
                    await user.send(**payload, allowed_mentions=discord.AllowedMentions.none())
                else:
                    for message in messages:
                        await user.send(**message, allowed_mentions=discord.AllowedMentions.none())
                last_briefing_date = now.date()
                _save_last_briefing_date(delivery_state_path, last_briefing_date)
                startup_briefing_pending = False
                waiting_for_generated_inputs = False
                LOGGER.info("Daily Today/Tomorrow briefing sent")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOGGER.warning("Daily briefing worker failed (%s)", type(exc).__name__)
        await asyncio.sleep(max(60, news_settings.poll_interval_minutes * 60))
