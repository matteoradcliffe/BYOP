from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import re
from typing import Annotated
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query, Request

from app.core.time import local_day_bounds
from app.integrations.calendar import (
    CalendarAuthorizationRequiredError,
    CalendarConfigurationError,
    CalendarError,
    CalendarEvent,
)
from app.web.calendar_view import (
    FOCUS_DAY_END,
    FOCUS_DAY_START,
    FOCUS_DURATIONS,
    VIEWS,
    WEEKDAY_HEADERS,
    calendar_filter_key,
    calendar_focus_windows,
    calendar_url,
    focus_hours_label,
    has_calendar_sources,
    make_days,
    make_period,
)
from app.web.dependencies import page_context, runtime, templates, todo_link_context


router = APIRouter()


@dataclass(frozen=True, slots=True)
class CalendarViewLink:
    name: str
    label: str
    url: str


@dataclass(frozen=True, slots=True)
class CalendarFilterLink:
    label: str
    url: str
    active: bool


@router.get("/calendar")
def calendar_page(
    request: Request,
    view: str = "month",
    date_value: Annotated[str | None, Query(alias="date")] = None,
    calendar: str = "",
    focus_minutes: int = FOCUS_DURATIONS[1],
):
    if view not in VIEWS:
        raise HTTPException(400, "Choose Day, Week, Month, or Agenda.")
    calendar_filter = "" if calendar in {"", "all"} else calendar
    if calendar_filter and not re.fullmatch(r"[0-9a-f]{16}", calendar_filter):
        raise HTTPException(400, "Choose one of the available calendars.")
    if focus_minutes not in FOCUS_DURATIONS:
        raise HTTPException(400, "Choose a 25-, 50-, or 90-minute focus block.")

    dashboard = runtime(request)
    service = dashboard.commands.calendar_service
    timezone = service.timezone if service is not None else ZoneInfo(dashboard.settings.timezone)
    now = service.current_time() if service is not None else datetime.now(timezone)
    today = now.date()
    try:
        selected = _selected_date(date_value, today)
        period = make_period(view, selected)
    except (OverflowError, ValueError):
        raise HTTPException(400, "Choose a valid calendar date.") from None

    filters = [CalendarFilterLink("All calendars", calendar_url(view, selected), not calendar_filter)]
    events: tuple[CalendarEvent, ...] = ()
    connection_error = ""
    reconnect = False
    limited = False
    all_sources_present = False
    if dashboard.settings.offline:
        connection_error = "Calendar is unavailable in offline mode."
    elif service is None:
        connection_error = "Calendar is disabled or has not been set up."
    else:
        actor = dashboard.actor
        try:
            selected_calendars = {
                calendar_filter_key(item.id): item
                for item in service.selected_calendars(actor)
            }
            all_sources_present = has_calendar_sources(tuple(selected_calendars.values()), service.selected_calendar_ids)
            filters.extend(
                CalendarFilterLink(item.name, calendar_url(view, selected, key), calendar_filter == key)
                for key, item in selected_calendars.items()
            )
            if calendar_filter and calendar_filter not in selected_calendars:
                raise HTTPException(400, "Choose one of the available calendars.")
            calendar_ids = (selected_calendars[calendar_filter].id,) if calendar_filter else None
            start = local_day_bounds(period.days[0], timezone)[0]
            end = local_day_bounds(period.days[-1], timezone)[1]
            window = service.event_window(actor, start, end, calendar_ids=calendar_ids)
            events, limited = window.events, window.limited
        except CalendarAuthorizationRequiredError:
            connection_error = "Google Calendar needs to be reconnected."
            reconnect = True
        except CalendarConfigurationError:
            connection_error = "Calendar setup is incomplete. Check Calendar on the System page."
        except CalendarError:
            connection_error = "Calendar is temporarily unavailable. Try again shortly."

    editor_available = getattr(request.app.state, "calendar_writer", None) is not None
    focus_planner = view == "day" and selected >= today and not connection_error and not limited and all_sources_present
    focus_all_url = ""
    focus_hours = ""
    focus_windows = ()
    if focus_planner:
        if calendar_filter:
            duration_query = urlencode({"focus_minutes": focus_minutes})
            focus_all_url = f'{calendar_url("day", selected)}&{duration_query}#calendar-focus'
        else:
            intelligence = dashboard.commands.intelligence_service
            day_start = intelligence.config.planning_day_start if intelligence is not None else FOCUS_DAY_START
            day_end = intelligence.config.planning_day_end if intelligence is not None else FOCUS_DAY_END
            focus_hours = focus_hours_label(day_start, day_end)
            focus_windows = calendar_focus_windows(
                events, selected, now, timezone, focus_minutes,
                day_start=day_start, day_end=day_end, editor_available=editor_available,
            )

    return templates(request).TemplateResponse(
        request=request,
        name="calendar.html",
        context=page_context(
            request,
            page_title="Calendar",
            view=view,
            period_label=period.label,
            timezone_name=timezone.key,
            date_value=selected.isoformat(),
            previous_url=_period_url(view, period.previous, calendar_filter),
            next_url=_period_url(view, period.next, calendar_filter),
            today_url=calendar_url(view, today, calendar_filter),
            views=tuple(
                CalendarViewLink(key, label, calendar_url(key, selected, calendar_filter))
                for key, label in VIEWS.items()
            ),
            filters=tuple(filters),
            calendar_filter=calendar_filter,
            weekday_headers=WEEKDAY_HEADERS,
            calendar_days=make_days(period, events, selected, today, timezone, calendar_filter),
            calendar_error=connection_error,
            calendar_reconnect=reconnect,
            calendar_limited=limited,
            focus_planner=focus_planner,
            focus_all_url=focus_all_url,
            focus_durations=FOCUS_DURATIONS,
            focus_minutes=focus_minutes,
            focus_hours=focus_hours,
            focus_windows=focus_windows,
            **todo_link_context(request, "event"),
        ),
    )


def _selected_date(value: str | None, today: date) -> date:
    if value is None:
        return today
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Invalid date.")
    return date.fromisoformat(value)


def _period_url(view: str, date_value: date | None, calendar_filter: str) -> str:
    if date_value is None:
        return ""
    try:
        make_period(view, date_value)
    except (ValueError, OverflowError):
        return ""
    return calendar_url(view, date_value, calendar_filter)
