from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo


def local_day_bounds(
    local_date: date,
    timezone: ZoneInfo | str,
) -> tuple[datetime, datetime]:
    """Return DST-aware, half-open UTC bounds for one configured local day."""

    if isinstance(local_date, datetime) or not isinstance(local_date, date):
        raise ValueError("local_date must be a date")
    resolved_timezone = ZoneInfo(timezone) if isinstance(timezone, str) else timezone
    if not isinstance(resolved_timezone, ZoneInfo):
        raise TypeError("timezone must be a ZoneInfo or timezone name")
    start = datetime.combine(local_date, time.min, tzinfo=resolved_timezone)
    end = datetime.combine(
        local_date + timedelta(days=1),
        time.min,
        tzinfo=resolved_timezone,
    )
    return start.astimezone(UTC), end.astimezone(UTC)


__all__ = ["local_day_bounds"]
