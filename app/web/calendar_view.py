from __future__ import annotations

from calendar import Calendar, day_abbr, monthrange
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
import json
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

from app.application.calendar import calendar_event_bounds
from app.application.school_calendar import study_windows_between
from app.core.time import local_day_bounds
from app.integrations.calendar import CalendarEvent, CalendarInfo


VIEWS = {"day": "Day", "week": "Week", "month": "Month", "agenda": "Agenda"}
WEEKDAY_HEADERS = tuple(day_abbr)
FOCUS_DURATIONS = (25, 50, 90)
FOCUS_DAY_START = time(8)
FOCUS_DAY_END = time(22)
_ONE_DAY = timedelta(days=1)
_AGENDA_DAYS = 30


@dataclass(frozen=True, slots=True)
class CalendarPeriod:
    view: str
    days: tuple[date, ...]
    label: str
    previous: date | None
    next: date | None


@dataclass(frozen=True, slots=True)
class CalendarEventView:
    title: str
    time: str
    schedule: str
    calendar_name: str
    location: str
    description: str
    url: str
    all_day: bool
    recurring: bool
    link_key: str
    google_event: bool = False


@dataclass(frozen=True, slots=True)
class CalendarDay:
    weekday: str
    number: int
    label: str
    iso: str
    url: str
    in_month: bool
    is_today: bool
    events: tuple[CalendarEventView, ...]


@dataclass(frozen=True, slots=True)
class CalendarFocusWindow:
    label: str
    draft_url: str


def focus_hours_label(start: time, end: time) -> str:
    return f"{_time_label(start)} – {_time_label(end)}"


def has_calendar_sources(calendars: tuple[CalendarInfo, ...], configured: tuple[str, ...]) -> bool:
    available = {item.id for item in calendars}
    if any(item.primary for item in calendars):
        available.add("primary")
    return set(configured or ("primary",)) <= available


def calendar_focus_windows(
    events: tuple[CalendarEvent, ...],
    day: date,
    now: datetime,
    timezone: ZoneInfo,
    minutes: int,
    *,
    day_start: time,
    day_end: time,
    editor_available: bool,
) -> tuple[CalendarFocusWindow, ...]:
    start = max(datetime.combine(day, day_start, timezone).astimezone(UTC), now.astimezone(UTC))
    end = datetime.combine(day, day_end, timezone)
    # Time inputs use whole minutes. Round up so the draft stays within its gap.
    windows = study_windows_between(
        (event for event in events if event.blocks_time),
        start, end, timezone, minutes,
    )
    duration = timedelta(minutes=minutes)
    suggestions = []
    for gap in windows:
        first = gap.starts_at.astimezone(UTC)
        rounded = first.replace(second=0, microsecond=0)
        if rounded < first:
            rounded += timedelta(minutes=1)
        block_end = rounded + duration
        if block_end > gap.ends_at.astimezone(UTC):
            continue
        starts_at, ends_at = rounded.astimezone(timezone), block_end.astimezone(timezone)
        query = urlencode({
            "date": day.isoformat(), "focus_start": starts_at.strftime("%H:%M"),
            "focus_minutes": minutes,
        })
        # The editor's local time fields cannot pick an occurrence of a repeated hour.
        draft_available = editor_available and all(
            point.date() == day and point.replace(fold=0).utcoffset() == point.replace(fold=1).utcoffset()
            for point in (starts_at, ends_at)
        )
        suggestions.append(CalendarFocusWindow(
            f"{_time_label(starts_at)} – {_time_label(ends_at)}",
            f"/calendar/new?{query}" if draft_available else "",
        ))
        if len(suggestions) == 3:
            break
    return tuple(suggestions)


def calendar_url(view: str, selected: date, calendar_filter: str = "") -> str:
    query = {"view": view, "date": selected.isoformat()}
    if calendar_filter:
        query["calendar"] = calendar_filter
    return f"/calendar?{urlencode(query)}"


def event_link_key(event: CalendarEvent) -> str:
    return calendar_event_key(event.calendar_id, event.id)


def calendar_event_key(calendar_id: str, event_id: str) -> str:
    identity = json.dumps((calendar_id, event_id)).encode("utf-8")
    return sha256(identity).hexdigest()[:32]


def calendar_filter_key(calendar_id: str) -> str:
    return sha256(calendar_id.encode("utf-8")).hexdigest()[:16]


def make_period(view: str, selected: date) -> CalendarPeriod:
    if view == "month":
        days = tuple(Calendar().itermonthdates(selected.year, selected.month))
        label = f"{selected:%B} {selected.year}"
        previous = _step_month(selected, -1)
        following = _step_month(selected, 1)
    else:
        first = selected
        count = 1
        if view == "week":
            first -= timedelta(days=selected.weekday())
            count = 7
        elif view == "agenda":
            count = _AGENDA_DAYS
        days = tuple(first + timedelta(days=offset) for offset in range(count))
        label = _date_label(selected) if view == "day" else _date_range(days[0], days[-1])
        previous = _step_day(selected, -count)
        following = _step_day(selected, count)

    # Local-midnight conversion needs room for the exclusive end and UTC offset.
    if days[0] <= date.min + _ONE_DAY or days[-1] >= date.max - _ONE_DAY:
        raise ValueError("Choose a date within the calendar range.")
    return CalendarPeriod(view, days, label, previous, following)


def make_days(
    period: CalendarPeriod,
    events: tuple[CalendarEvent, ...],
    selected: date,
    today: date,
    timezone: ZoneInfo,
    calendar_filter: str,
) -> tuple[CalendarDay, ...]:
    intervals = tuple((event, *calendar_event_bounds(event, timezone)) for event in events)
    days = []
    for day in period.days:
        day_start, day_end = local_day_bounds(day, timezone)
        visible = tuple(
            _make_event(event, start, end, day_start, day_end, timezone)
            for event, start, end in intervals
            if start < day_end and day_start < end
        )
        if not visible and period.view == "agenda":
            continue
        days.append(
            CalendarDay(
                day.strftime("%a"), day.day, _date_label(day), day.isoformat(),
                calendar_url("day", day, calendar_filter),
                period.view != "month" or day.month == selected.month,
                day == today, visible,
            )
        )
    return tuple(days)


def _step_day(selected: date, offset: int) -> date | None:
    try:
        return selected + timedelta(days=offset)
    except OverflowError:
        return None


def _step_month(selected: date, offset: int) -> date | None:
    index = (selected.year - 1) * 12 + selected.month - 1 + offset
    year_index, month_index = divmod(index, 12)
    year, month = year_index + 1, month_index + 1
    if not 1 <= year <= 9999:
        return None
    return date(year, month, min(selected.day, monthrange(year, month)[1]))


def _date_label(day: date) -> str:
    return f"{day:%A, %B} {day.day}, {day.year}"


def _date_range(start: date, end: date) -> str:
    if start == end:
        return _date_label(start)
    if start.year != end.year:
        return f"{start:%B} {start.day}, {start.year} – {end:%B} {end.day}, {end.year}"
    if start.month != end.month:
        return f"{start:%B} {start.day} – {end:%B} {end.day}, {end.year}"
    return f"{start:%B} {start.day}–{end.day}, {end.year}"


def _time_label(value: datetime | time) -> str:
    return value.strftime("%I:%M %p").lstrip("0")


def _make_event(
    event: CalendarEvent,
    start: datetime,
    end: datetime,
    day_start: datetime,
    day_end: datetime,
    timezone: ZoneInfo,
) -> CalendarEventView:
    local_start, local_end = start.astimezone(timezone), end.astimezone(timezone)
    if event.all_day:
        timing = "All day"
        schedule = _date_range(local_start.date(), local_end.date() - _ONE_DAY)
    else:
        starts, ends = _time_label(local_start), _time_label(local_end)
        if start < day_start:
            timing = f"Until {ends}" if end <= day_end else "Continues"
        else:
            timing = f"{starts} – {ends}" if end <= day_end else f"From {starts}"
        if local_start.date() == local_end.date():
            schedule = f"{_date_label(local_start.date())} · {starts} – {ends}"
        else:
            schedule = f"{_date_label(local_start.date())} at {starts} – {_date_label(local_end.date())} at {ends}"
    return CalendarEventView(
        event.title, timing, schedule, event.calendar_name, event.location,
        event.description, _google_calendar_link(event.html_link),
        event.all_day, event.recurring_event_id is not None, event_link_key(event), event.source == "google",
    )


def _google_calendar_link(value: str) -> str:
    if not value or any(char.isspace() or ord(char) < 32 or char == "\\" for char in value):
        return ""
    try:
        target = urlsplit(value)
    except ValueError:
        return ""
    if (
        target.scheme == "https"
        and target.netloc.casefold() in {"calendar.google.com", "www.google.com"}
        and target.path.startswith("/calendar/")
    ):
        return value
    return ""
