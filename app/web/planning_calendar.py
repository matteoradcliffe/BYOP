"""Read the dashboard's selected calendars for a bounded planning window."""

from dataclasses import dataclass
from datetime import datetime

from fastapi import Request

from app.integrations.calendar import CalendarAuthorizationRequiredError, CalendarError, CalendarEvent, CalendarInfo
from app.web.calendar_view import has_calendar_sources
from app.web.dependencies import runtime


@dataclass(frozen=True, slots=True)
class CalendarSnapshot:
    events: tuple[CalendarEvent, ...] = ()
    selected: tuple[CalendarInfo, ...] = ()
    notice: str = ""


def planning_calendar(request: Request, now: datetime, end: datetime) -> CalendarSnapshot:
    dashboard = runtime(request)
    service = dashboard.commands.calendar_service
    if dashboard.settings.offline:
        return CalendarSnapshot(notice="Calendar is unavailable in offline mode.")
    if service is None:
        return CalendarSnapshot(notice="Connect Calendar to check for free time.")
    try:
        selected = service.selected_calendars(dashboard.actor)
        if not has_calendar_sources(selected, service.selected_calendar_ids):
            return CalendarSnapshot(notice="Some selected calendars are unavailable. Check your calendar selection.")
        # Use the actual IDs for task links, including the calendar selected as “primary”.
        window = service.event_window(dashboard.actor, now, end, calendar_ids=tuple(item.id for item in selected))
        if window.limited:
            return CalendarSnapshot(notice="Calendar reached its event limit. Free time could not be verified.")
        return CalendarSnapshot(window.events, selected)
    except CalendarAuthorizationRequiredError:
        return CalendarSnapshot(notice="Reconnect Google Calendar to see available times.")
    except CalendarError:
        return CalendarSnapshot(notice="Calendar could not be checked. Try recalculating in a moment.")
