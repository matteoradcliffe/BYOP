from __future__ import annotations

import asyncio
import logging

from app.core.actors import ActorContext, ActorSource
from app.integrations.email import EmailError

from .email import EmailApplicationService


LOGGER = logging.getLogger(__name__)


async def refresh_starred_email_once(
    service: EmailApplicationService,
    actor: ActorContext,
) -> None:
    try:
        await asyncio.to_thread(service.sync_starred, actor)
    except EmailError as exc:
        service.record_starred_failure(exc.code)
        LOGGER.warning("Starred Gmail refresh failed safely: %s", exc.code)
    except Exception as exc:
        service.record_starred_failure("unexpected_error")
        LOGGER.warning("Starred Gmail refresh failed safely: %s", type(exc).__name__)


async def run_starred_email_worker(
    service: EmailApplicationService | None,
    owner_user_id: str,
) -> None:
    if service is None or not service.config.starred.enabled:
        return
    actor = ActorContext(str(owner_user_id), "Personal Ops", ActorSource.DISCORD)
    while True:
        await refresh_starred_email_once(service, actor)
        await asyncio.sleep(service.config.starred.poll_interval_seconds)


__all__ = ["refresh_starred_email_once", "run_starred_email_worker"]
