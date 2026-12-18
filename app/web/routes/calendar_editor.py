from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
import re
from typing import Annotated
from urllib.parse import parse_qsl, urlencode
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.application.calendar import CalendarApplicationService
from app.application.todo_connections import TodoConnection
from app.integrations.calendar import CalendarAuthorizationRequiredError, CalendarError, CalendarInfo
from app.integrations.calendar.writer import CalendarEventDraft, CalendarWriter, EditableCalendarEvent
from app.web.calendar_view import (
    FOCUS_DURATIONS,
    _google_calendar_link,
    calendar_event_key,
    calendar_filter_key,
    calendar_url,
    event_link_key,
    make_period,
)
from app.web.dependencies import page_context, runtime, templates
from app.web.security import require_csrf


router = APIRouter()
_EDITOR_BODY_LIMIT = 64 * 1024
_REPEAT_RULES = {key: (f"RRULE:FREQ={key.upper()}",) for key in ("daily", "weekly", "monthly", "yearly")}
_ERROR_CODES = {"event_changed": 409, "request_conflict": 409, "event_not_found": 404, "write_denied": 403}


@dataclass(frozen=True, slots=True)
class EditorContext:
    writer: CalendarWriter
    reader: CalendarApplicationService
    calendars: dict[str, CalendarInfo]


def _context(request: Request) -> EditorContext:
    dashboard = runtime(request)
    reader = dashboard.commands.calendar_service
    writer = getattr(request.app.state, "calendar_writer", None)
    if reader is None or writer is None or dashboard.settings.offline:
        raise HTTPException(503, "Calendar editing requires a configured Google calendar.")
    status = writer.status()
    if not status.authorized:
        raise CalendarAuthorizationRequiredError()
    try:
        selected = reader.selected_calendars(dashboard.actor)
    except CalendarAuthorizationRequiredError:
        raise CalendarAuthorizationRequiredError(code="read_grant_required") from None
    return EditorContext(writer, reader, writable_choices(writer, selected))


def writable_choices(writer: CalendarWriter, selected: tuple[CalendarInfo, ...]) -> dict[str, CalendarInfo]:
    writable = {calendar.id for calendar in writer.writable_calendars()}
    return {calendar_filter_key(item.id): item for item in selected if item.id in writable}


def _day(value: str) -> date:
    try:
        result = date.fromisoformat(value)
        if result.isoformat() != value:
            raise ValueError
        make_period("day", result)
    except (OverflowError, ValueError):
        raise ValueError("Choose a valid calendar date.") from None
    return result


def _wall_time(day: date, field: str, zone: ZoneInfo, original: date | datetime | None) -> datetime:
    if not re.fullmatch(r"[0-9]{2}:[0-9]{2}(?::[0-9]{2})?", field):
        raise ValueError("Enter both times for a timed event.")
    local = datetime.combine(day, time.fromisoformat(field))
    if isinstance(original, datetime) and original.astimezone(zone).replace(tzinfo=None, microsecond=0) == local:
        return original
    candidates = set()
    for fold in (0, 1):
        utc = local.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        if utc.astimezone(zone).replace(tzinfo=None) == local:
            candidates.add(utc)
    if len(candidates) != 1:
        raise ValueError("Choose a time outside the daylight-saving time change.")
    return candidates.pop().astimezone(zone)


def _focus_end_time(day: date, start: str, minutes: str, zone: ZoneInfo) -> str:
    if not re.fullmatch(r"[0-9]{2}:[0-9]{2}", start):
        raise ValueError("Choose a valid focus start time.")
    if minutes not in tuple(str(duration) for duration in FOCUS_DURATIONS):
        raise ValueError("Choose an available focus duration.")
    start_at = _wall_time(day, start, zone, None).astimezone(UTC)
    end_at = (start_at + timedelta(minutes=int(minutes))).astimezone(zone)
    if end_at.date() != day:
        raise ValueError("Choose a focus block that ends on the same date.")
    end = end_at.strftime("%H:%M")
    if _wall_time(day, end, zone, None).astimezone(UTC) != end_at.astimezone(UTC):
        raise ValueError("Choose a focus block outside the time change.")
    return end


def _draft(fields: dict[str, str], zone: ZoneInfo, original: CalendarEventDraft | None = None) -> CalendarEventDraft:
    start_day = _day(fields.get("start_date", ""))
    end_day = _day(fields.get("end_date", ""))
    if fields.get("timing") == "all-day":
        start, end = start_day, end_day + timedelta(days=1)
    elif fields.get("timing") == "timed":
        start = _wall_time(start_day, fields.get("start_time", ""), zone, original.start if original else None)
        end = _wall_time(end_day, fields.get("end_time", ""), zone, original.end if original else None)
    else:
        raise ValueError("Choose a timed or all-day event.")

    recurrence_field = fields.get("repeat", "keep" if original else "none")
    if recurrence_field == "keep" and original is not None:
        recurrence = original.recurrence
    elif recurrence_field == "none":
        recurrence = ()
    elif recurrence_field in _REPEAT_RULES:
        recurrence = _REPEAT_RULES[recurrence_field]
    else:
        raise ValueError("Choose how often this event repeats.")

    reminder = fields.get("reminder", "").strip()
    if reminder == "none":
        reminder_minutes = -1
    elif not reminder:
        reminder_minutes = None
    elif re.fullmatch(r"[0-9]{1,5}", reminder):
        reminder_minutes = int(reminder)
    else:
        raise ValueError("Choose a valid reminder in minutes.")
    attendees = tuple(item for item in re.split(r"[\s,;]+", fields.get("guests", "").strip()) if item)
    return CalendarEventDraft(
        fields.get("title", ""), start, end,
        description=fields.get("description", ""), location=fields.get("location", ""),
        attendees=attendees, reminder_minutes=reminder_minutes, recurrence=recurrence,
    )


def _fields_for(draft: CalendarEventDraft, zone: ZoneInfo) -> dict[str, object]:
    if isinstance(draft.start, datetime):
        start, end = draft.start.astimezone(zone), draft.end.astimezone(zone)
        timing = {
            "timing": "timed", "start_date": start.date(), "end_date": end.date(),
            "start_time": start.time().isoformat(timespec="seconds"), "end_time": end.time().isoformat(timespec="seconds"),
        }
    else:
        timing = {
            "timing": "all-day", "start_date": draft.start, "end_date": draft.end - timedelta(days=1),
            "start_time": "09:00", "end_time": "10:00",
        }
    return {
        **timing, "title": draft.title, "description": draft.description,
        "location": draft.location, "guests": ", ".join(draft.attendees),
        "reminder": "none" if draft.reminder_minutes == -1 else (draft.reminder_minutes if draft.reminder_minutes is not None else ""),
        "repeat": "keep" if draft.recurrence else "none",
    }


def _page(request: Request, **values: object):
    defaults = {"page_title": "Calendar event", "cancel_url": "/calendar"}
    return templates(request).TemplateResponse(
        request=request, name="calendar_editor.html", context=page_context(request, **{**defaults, **values}),
    )


def _editor_error(request: Request, error: CalendarError):
    if isinstance(error, CalendarAuthorizationRequiredError):
        return _page(request, authorization_needed=True, read_grant_required=error.code == "read_grant_required")
    raise HTTPException(_ERROR_CODES.get(error.code, 503), str(error)) from None


def _todo(request: Request, todo_id: str):
    if not todo_id:
        return None
    if not re.fullmatch(r"[0-9a-f]{32}", todo_id):
        raise ValueError("Choose a valid to-do.")
    return next((item for item in request.app.state.personal_todos.list() if item.todo_id == todo_id), None)


@router.get("/calendar/new")
def new_calendar_event(
    request: Request, date_value: Annotated[str, Query(alias="date")] = "", calendar: str = "", todo_id: str = "",
    focus_start: str | None = None, focus_minutes: str | None = None,
):
    try:
        context = _context(request)
    except CalendarError as error:
        return _editor_error(request, error)
    if not context.calendars:
        return _page(request, no_writable_calendars=True)
    todo = _todo(request, todo_id)
    today = context.reader.current_time().date()
    suggested_day = _day(todo.due_date_input) if todo and todo.due_date_input else today
    selected_day = _day(date_value) if date_value else max(today, suggested_day)
    title = todo.title if todo else ""
    start_time, end_time = "09:00", "10:00"
    cancel_url = calendar_url("day", selected_day)
    if focus_start is not None or focus_minutes is not None:
        if not (date_value and focus_start and focus_minutes):
            raise ValueError("Choose a date, start time, and duration for the focus block.")
        start_time = focus_start
        end_time = _focus_end_time(selected_day, focus_start, focus_minutes, context.reader.timezone)
        title = title or "Focus block"
        cancel_url += f"&{urlencode({'focus_minutes': focus_minutes})}"
    draft = {
        "title": title, "timing": "timed", "start_date": selected_day,
        "end_date": selected_day, "start_time": start_time, "end_time": end_time, "repeat": "none",
    }
    return _page(
        request, page_title="Add event", draft=draft, calendars=context.calendars,
        selected_calendar=calendar if calendar in context.calendars else next(iter(context.calendars)),
        request_id=str(uuid4()), todo=todo, cancel_url=cancel_url,
        timezone_name=context.reader.timezone.key,
    )


def _find_editable(request: Request, context: EditorContext, key: str, day: date, series: bool):
    if not re.fullmatch(r"[0-9a-f]{32}", key):
        raise ValueError("Choose a valid calendar event.")
    events = context.reader.events_for_date(runtime(request).actor, day)
    event = next((item for item in events if item.source == "google" and event_link_key(item) == key), None)
    if event is None:
        raise LookupError("Calendar event not found on this date.")
    selected = context.calendars.get(calendar_filter_key(event.calendar_id))
    if selected is None:
        return event, None, None
    if series and not event.recurring_event_id:
        raise ValueError("Choose a recurring event to edit its series.")
    target = event.recurring_event_id if series else event.id
    return event, selected, context.writer.get(event.calendar_id, target)


@router.get("/calendar/edit/{key}")
def edit_calendar_event(request: Request, key: str, date_value: Annotated[str, Query(alias="date")], series: bool = False):
    day = _day(date_value)
    try:
        context = _context(request)
        source, calendar, event = _find_editable(request, context, key, day, series)
    except CalendarError as error:
        return _editor_error(request, error)
    cancel_url = calendar_url("day", day)
    if event is None or not event.editable:
        return _page(request, read_only=True, google_url=_google_calendar_link(source.html_link), cancel_url=cancel_url)
    return _page(
        request, page_title="Edit series" if series else "Edit event", draft=_fields_for(event.draft, context.reader.timezone),
        calendar_name=calendar.name, event=event, event_key=key, source_day=day,
        series=series, cancel_url=cancel_url, timezone_name=context.reader.timezone.key,
        google_url=_google_calendar_link(event.html_link or source.html_link),
    )


async def _form(request: Request) -> dict[str, str]:
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/x-www-form-urlencoded":
        raise HTTPException(415, "Use the Calendar event form.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _EDITOR_BODY_LIMIT:
            raise HTTPException(413, "The Calendar event form is too large.")
        body.extend(chunk)
    try:
        pairs = parse_qsl(body.decode("ascii"), keep_blank_values=True, errors="strict", max_num_fields=24)
    except ValueError as error:
        raise ValueError("Use the Calendar event form.") from error
    fields = dict(pairs)
    if len(pairs) != len(fields):
        raise ValueError("Use the Calendar event form.")
    require_csrf(request, fields.get("csrf_token"))
    return fields


def _event_day(event: EditableCalendarEvent, zone: ZoneInfo) -> date:
    return event.draft.start.astimezone(zone).date() if isinstance(event.draft.start, datetime) else event.draft.start


def _return(day: date, message: str, key: str = "") -> RedirectResponse:
    fragment = f"#calendar-event-{day.isoformat()}-{key}" if key else ""
    return RedirectResponse(f"{calendar_url('day', day)}&{urlencode({'message': message})}{fragment}", status_code=303)


def link_created_event(
    request: Request, todo_id: str, event: EditableCalendarEvent, calendar: CalendarInfo, day: date,
) -> None:
    if _todo(request, todo_id):
        key = calendar_event_key(event.calendar_id, event.event_id)
        links = request.app.state.todo_connections
        links.set_if_unlinked(TodoConnection("event", key, todo_id, event.draft.title, day.isoformat(), calendar.name))
        if _todo(request, todo_id) is None:
            links.remove_for_todo(todo_id)


def _create(request: Request, fields: dict[str, str]):
    context = _context(request)
    calendar = context.calendars.get(fields.get("calendar", ""))
    if calendar is None:
        raise ValueError("Choose a writable calendar from your selection.")
    try:
        request_id = str(UUID(fields.get("request_id", "")))
    except ValueError:
        raise ValueError("Reload the event form and try again.") from None
    todo = _todo(request, fields.get("todo_id", ""))
    draft = _draft(fields, context.reader.timezone)
    if draft.recurrence and fields.get("confirmed") != "1":
        raise ValueError("Confirm that this event should repeat.")
    event = context.writer.create(calendar.id, draft, request_id, send_invitations=fields.get("send_updates") == "1")
    day = _event_day(event, context.reader.timezone)
    key = calendar_event_key(event.calendar_id, event.event_id)
    try:
        if todo:
            link_created_event(request, todo.todo_id, event, calendar, day)
    except OSError:
        return _return(day, "Event added. The to-do link could not be saved.", key)
    return _return(day, "Event added", key)


@router.post("/calendar/new", name="create_calendar_event")
async def submit_calendar_event(request: Request):
    fields = await _form(request)
    try:
        return await run_in_threadpool(_create, request, fields)
    except CalendarError as error:
        return _editor_error(request, error)


def _change(request: Request, key: str, fields: dict[str, str]):
    context = _context(request)
    day = _day(fields.get("date", ""))
    series = fields.get("series") == "1"
    _, calendar, event = _find_editable(request, context, key, day, series)
    if event is None or not event.editable:
        raise HTTPException(403, "Choose an event on a writable calendar.")
    etag = fields.get("etag", "")
    if not etag or etag != event.etag:
        raise HTTPException(409, "This event changed. Reopen it before saving.")
    options = {"etag": etag, "confirmed": fields.get("confirmed") == "1", "send_invitations": fields.get("send_updates") == "1"}
    links = request.app.state.todo_connections
    if fields.get("action") == "delete":
        if not options["confirmed"]:
            raise ValueError("Confirm that you want to delete this event.")
        context.writer.delete(event.calendar_id, event.event_id, **options)
        try:
            links.remove("event", key)
        except OSError:
            return _return(day, "Event deleted. The old to-do link could not be removed.")
        return _return(day, "Event deleted")
    if fields.get("action") != "save":
        raise ValueError("Choose Save or Delete.")
    draft = _draft(fields, context.reader.timezone, event.draft)
    if event.recurring_event_id and draft.recurrence:
        raise ValueError("Edit the series to change how this event repeats.")
    if not options["confirmed"] and (
        draft.attendees or event.draft.attendees or event.recurring_event_id or draft.recurrence or event.draft.recurrence
    ):
        raise ValueError("Confirm changes affecting guests or repeating events.")
    updated = context.writer.update(event.calendar_id, event.event_id, draft, **options)
    moved_to = day if series else _event_day(updated, context.reader.timezone)
    try:
        links.refresh_event(key, updated.draft.title, moved_to, calendar.name)
    except OSError:
        return _return(moved_to, "Event saved. The to-do link still shows the previous details.", key)
    return _return(moved_to, "Series saved" if series else "Event saved", "" if series else key)


@router.post("/calendar/edit/{key}")
async def change_calendar_event(request: Request, key: str):
    fields = await _form(request)
    try:
        return await run_in_threadpool(_change, request, key, fields)
    except CalendarError as error:
        return _editor_error(request, error)
