from __future__ import annotations

from collections.abc import Callable

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger


class ApplicationScheduler:
    """Small shared wrapper around APScheduler for module-owned jobs."""

    def __init__(self, timezone: str) -> None:
        self._scheduler = BlockingScheduler(timezone=timezone)
        self.timezone = timezone

    def add_interval_job(
        self, job_id: str, minutes: int, callback: Callable[[], None]
    ) -> None:
        self._scheduler.add_job(
            callback,
            IntervalTrigger(minutes=minutes),
            id=job_id,
            max_instances=1,
            coalesce=True,
        )

    def add_daily_job(
        self, job_id: str, hour: int, minute: int, callback: Callable[[], None]
    ) -> None:
        self._scheduler.add_job(
            callback,
            CronTrigger(hour=hour, minute=minute, timezone=self.timezone),
            id=job_id,
            max_instances=1,
            coalesce=True,
        )

    def start(self) -> None:
        self._scheduler.start()
