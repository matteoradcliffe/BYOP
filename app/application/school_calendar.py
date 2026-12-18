from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.actors import ActorContext
from app.integrations.calendar import CalendarError, CalendarEvent
from app.modules.school.config import PlanningDayConfig

from .calendar import CalendarApplicationService, calendar_event_bounds


LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class StudyWindow:
    starts_at: datetime
    ends_at: datetime

    def __post_init__(self) -> None:
        if (
            self.starts_at.tzinfo is None
            or self.starts_at.utcoffset() is None
            or self.ends_at.tzinfo is None
            or self.ends_at.utcoffset() is None
        ):
            raise ValueError("Study-window boundaries must be timezone-aware")
        if self.ends_at.astimezone(UTC) <= self.starts_at.astimezone(UTC):
            raise ValueError("A study window must end after it starts")

    @property
    def duration_minutes(self) -> int:
        elapsed = self.ends_at.astimezone(UTC) - self.starts_at.astimezone(UTC)
        return int(elapsed.total_seconds() // 60)


@dataclass(frozen=True, slots=True)
class StudyWindowContext:
    local_date: date
    timezone_name: str
    windows: tuple[StudyWindow, ...] = ()
    status: str = "available"

    def __post_init__(self) -> None:
        if isinstance(self.local_date, datetime) or not isinstance(self.local_date, date):
            raise ValueError("local_date must be a date")
        if not self.timezone_name.strip():
            raise ValueError("timezone_name cannot be empty")
        if self.status not in {"available", "unavailable", "disabled"}:
            raise ValueError("Unsupported study-window status")


class SchoolCalendarPlanner:
    """Subtract read-only Calendar commitments from configured planning hours."""

    def __init__(
        self,
        calendar_service: CalendarApplicationService,
        planning_day: PlanningDayConfig,
    ) -> None:
        self.calendar_service = calendar_service
        self.planning_day = planning_day
        self.timezone = ZoneInfo(calendar_service.timezone_name)

    def context_for_date(
        self,
        actor: ActorContext,
        local_date: date,
    ) -> StudyWindowContext:
        try:
            windows = self.available_windows(actor, local_date)
        except CalendarError as exc:
            LOGGER.warning(
                "Calendar context omitted from School planning: %s",
                type(exc).__name__,
            )
            return StudyWindowContext(
                local_date,
                self.calendar_service.timezone_name,
                status="unavailable",
            )
        return StudyWindowContext(
            local_date,
            self.calendar_service.timezone_name,
            windows,
        )

    def available_windows(
        self,
        actor: ActorContext,
        local_date: date,
    ) -> tuple[StudyWindow, ...]:
        if isinstance(local_date, datetime) or not isinstance(local_date, date):
            raise ValueError("local_date must be a date")

        local_start = datetime.combine(
            local_date,
            self.planning_day.start,
            tzinfo=self.timezone,
        )
        local_end = datetime.combine(
            local_date,
            self.planning_day.end,
            tzinfo=self.timezone,
        )
        return study_windows_between(
            self.calendar_service.events_for_date(actor, local_date),
            local_start,
            local_end,
            self.timezone,
            self.planning_day.minimum_window_minutes,
        )


def study_windows_between(
    events: Iterable[CalendarEvent],
    start: datetime,
    end: datetime,
    timezone: ZoneInfo,
    minimum_minutes: int,
) -> tuple[StudyWindow, ...]:
    """Subtract busy events from an aware interval using elapsed time."""
    planning_start, planning_end = start.astimezone(UTC), end.astimezone(UTC)
    busy: list[tuple[datetime, datetime]] = []
    for event in events:
        event_start, event_end = calendar_event_bounds(event, timezone)
        clipped_start = max(planning_start, event_start)
        clipped_end = min(planning_end, event_end)
        if clipped_start < clipped_end:
            busy.append((clipped_start, clipped_end))

    gaps = []
    cursor = planning_start
    for busy_start, busy_end in sorted(busy):
        if cursor < busy_start:
            gaps.append((cursor, busy_start))
        cursor = max(cursor, busy_end)
    gaps.append((cursor, planning_end))
    minimum = timedelta(minutes=minimum_minutes)
    return tuple(
        StudyWindow(gap_start.astimezone(timezone), gap_end.astimezone(timezone))
        for gap_start, gap_end in gaps
        if gap_end - gap_start >= minimum
    )


def disabled_study_window_context(
    local_date: date,
    timezone_name: str,
) -> StudyWindowContext:
    return StudyWindowContext(local_date, timezone_name, status="disabled")


__all__ = [
    "SchoolCalendarPlanner",
    "StudyWindow",
    "StudyWindowContext",
    "disabled_study_window_context",
    "study_windows_between",
]
