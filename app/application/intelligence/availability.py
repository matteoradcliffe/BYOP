from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from .config import IntelligenceConfig
from .models import AvailabilityFit, AvailabilityMatch, TimelineItem, UnifiedActionItem


@dataclass(frozen=True, slots=True)
class FreeWindow:
    starts_at: datetime
    ends_at: datetime

    @property
    def duration_minutes(self) -> int:
        return int(
            (self.ends_at.astimezone(UTC) - self.starts_at.astimezone(UTC)).total_seconds()
            // 60
        )


class AvailabilityMatcher:
    """Conservative free-block matching; it never schedules or writes Calendar."""

    def __init__(self, timezone_name: str, config: IntelligenceConfig) -> None:
        self.timezone = ZoneInfo(timezone_name)
        self.config = config

    def free_windows(
        self,
        local_date: date,
        timeline: tuple[TimelineItem, ...],
        *,
        now: datetime,
    ) -> tuple[FreeWindow, ...]:
        start = datetime.combine(local_date, self.config.planning_day_start, self.timezone)
        end = datetime.combine(local_date, self.config.planning_day_end, self.timezone)
        if local_date == now.astimezone(self.timezone).date():
            start = max(start, now.astimezone(self.timezone))
        if start >= end:
            return ()
        busy = []
        for item in timeline:
            if item.all_day:
                if item.start_date <= local_date < item.end_date_exclusive:
                    return ()
                continue
            item_start = item.starts_at.astimezone(self.timezone)
            item_end = item.ends_at.astimezone(self.timezone)
            clipped_start = max(start, item_start)
            clipped_end = min(end, item_end)
            if clipped_start < clipped_end:
                busy.append((clipped_start, clipped_end))
        merged = []
        for item_start, item_end in sorted(busy):
            if not merged or item_start > merged[-1][1]:
                merged.append((item_start, item_end))
            else:
                merged[-1] = (merged[-1][0], max(merged[-1][1], item_end))
        windows = []
        cursor = start
        for item_start, item_end in merged:
            if item_start > cursor:
                windows.append(FreeWindow(cursor, item_start))
            cursor = max(cursor, item_end)
        if cursor < end:
            windows.append(FreeWindow(cursor, end))
        return tuple(
            window for window in windows
            if window.duration_minutes >= self.config.minimum_useful_window_minutes
        )

    def match(
        self,
        action: UnifiedActionItem,
        windows: tuple[FreeWindow, ...] | None,
        *,
        now: datetime,
    ) -> AvailabilityMatch:
        if action.estimated_minutes is None:
            return AvailabilityMatch(
                AvailabilityFit.EFFORT_UNKNOWN,
                "Estimated effort is unknown; no automatic scheduling was attempted.",
            )
        if windows is None:
            return AvailabilityMatch(
                AvailabilityFit.UNAVAILABLE,
                "Calendar availability is unavailable; the action remains ranked.",
            )
        largest = max((window.duration_minutes for window in windows), default=0)
        fitting = tuple(
            window for window in windows if window.duration_minutes >= action.estimated_minutes
        )
        if not fitting:
            return AvailabilityMatch(
                AvailabilityFit.NO_SINGLE_WINDOW,
                f"Estimated {action.estimated_minutes}m; largest free window today is {largest}m.",
                largest_window_minutes=largest,
            )
        selected = fitting[0]
        local_now = now.astimezone(self.timezone)
        fits_now = selected.starts_at <= local_now < selected.ends_at
        fit = AvailabilityFit.FITS_NOW if fits_now else AvailabilityFit.FITS_LATER
        label = "Fits the current free window" if fits_now else "Fits a free window later today"
        return AvailabilityMatch(
            fit,
            f"{label} ({selected.duration_minutes}m available for an estimated {action.estimated_minutes}m).",
            window_start=selected.starts_at,
            window_end=selected.ends_at,
            largest_window_minutes=largest,
        )


__all__ = ["AvailabilityMatcher", "FreeWindow"]
