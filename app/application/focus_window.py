"""Find usable time starting now without suggesting work during another commitment."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.application.calendar import calendar_event_bounds
from app.application.week_planner import is_busy, is_focus_block
from app.integrations.calendar import CalendarEvent


TRANSITION = timedelta(minutes=5)


@dataclass(frozen=True, slots=True)
class FocusWindow:
    minutes: int
    busy: bool = False
    next_event: datetime | None = None
    active_blocks: tuple[CalendarEvent, ...] = ()


def available_now(now: datetime, minutes: int, events: tuple[CalendarEvent, ...]) -> FocusWindow:
    """Allow starting inside a focus block, but keep a buffer before the next commitment."""
    clock = now.astimezone(UTC)
    end = clock + timedelta(minutes=minutes)
    upcoming = None
    active = []
    for event in events:
        if not is_busy(event):
            continue
        start, stop = calendar_event_bounds(event, now.tzinfo)
        if stop <= clock:
            continue
        if start <= clock:
            if not is_focus_block(event):
                return FocusWindow(0, busy=True)
            active.append(event)
            end = min(end, stop)
        elif upcoming is None or start < upcoming:
            upcoming = start

    if upcoming is not None and upcoming - TRANSITION <= end:
        end = upcoming - TRANSITION
        upcoming = upcoming.astimezone(now.tzinfo)
    else:
        upcoming = None
    usable = max(0, (end - clock) // timedelta(minutes=1))
    return FocusWindow(usable, next_event=upcoming, active_blocks=tuple(active))
