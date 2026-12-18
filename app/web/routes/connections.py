from __future__ import annotations

from datetime import date
import re
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.application.todo_connections import TodoConnection
from app.integrations.calendar import CalendarAuthorizationRequiredError, CalendarError
from app.web.calendar_view import calendar_url, event_link_key, make_period
from app.web.dependencies import runtime
from app.web.security import require_csrf


router = APIRouter()


async def _connection_form(request: Request) -> dict[str, str]:
    async with request.form(max_files=0, max_fields=5) as form:
        require_csrf(request, form.get("csrf_token"))
        return {name: str(value) for name, value in form.items()}


def _selected_todo(request: Request, fields: dict[str, str]) -> str:
    if "todo_id" not in fields:
        raise ValueError("Choose a to-do or select No linked to-do.")
    todo_id = fields["todo_id"]
    if todo_id and all(todo.todo_id != todo_id for todo in request.app.state.personal_todos.list()):
        raise LookupError("To-do not found.")
    return todo_id


def _save_selection(
    request: Request, *, todo_id: str, kind: str, key: str, title: str, day: str, detail: str,
) -> None:
    store = request.app.state.todo_connections
    if todo_id:
        store.set(TodoConnection(kind, key, todo_id, title, day, detail))
    else:
        store.remove(kind, key)


def _redirect(location: str, todo_id: str = "", *, error: str = "") -> RedirectResponse:
    target, separator, fragment = location.partition("#")
    notice = {"error": error} if error else {"message": "To-do linked" if todo_id else "Link removed"}
    delimiter = "&" if "?" in target else "?"
    return RedirectResponse(f"{target}{delimiter}{urlencode(notice)}{separator}{fragment}", status_code=303)


def _create_linked_todo(
    request: Request, location: str, *, kind: str, key: str, title: str, day: str, detail: str,
) -> RedirectResponse:
    state = request.app.state
    try:
        todo = state.todo_connections.ensure_linked_todo(
            state.personal_todos, kind=kind, key=key, title=title, source_date=day, detail=detail,
        )
    except OSError:
        return _redirect(location, error="Could not save the linked to-do. Try again shortly.")
    message = urlencode({"message": "Linked to-do ready"})
    return RedirectResponse(f"/priorities?{message}#todo-{quote(todo.todo_id, safe='')}", status_code=303)


def _budget_link(request: Request, fields: dict[str, str], *, create_todo: bool = False) -> RedirectResponse:
    month, raw_id = fields.get("month", ""), fields.get("bill_id", "")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month) or not re.fullmatch(r"[0-9]{1,19}", raw_id):
        raise ValueError("Choose a valid bill and month.")
    bill_id = int(raw_id)
    if not 0 < bill_id <= 2**63 - 1:
        raise ValueError("Choose a valid bill.")
    todo_id = "" if create_todo else _selected_todo(request, fields)
    bills = request.app.state.budget_store.month_view(month).bills
    bill = next((item for item in bills if item.id == bill_id), None)
    if bill is None:
        raise LookupError("Bill not found for this month.")
    location = f"/budget?{urlencode({'month': month})}#budget-bill-{bill_id}"
    source = dict(kind="bill", key=f"{bill_id}:{month}", title=bill.title, day=bill.due_date, detail=bill.category_name)
    if create_todo:
        if bill.paid_on:
            raise ValueError("This bill is already paid.")
        return _create_linked_todo(request, location, **source)
    _save_selection(request, todo_id=todo_id, **source)
    return _redirect(location, todo_id)


@router.post("/connections/bill")
async def link_bill(request: Request):
    fields = await _connection_form(request)
    return await run_in_threadpool(_budget_link, request, fields)


@router.post("/connections/bill/create")
async def create_bill_todo(request: Request):
    fields = await _connection_form(request)
    return await run_in_threadpool(_budget_link, request, fields, create_todo=True)


def _event_link(request: Request, fields: dict[str, str], *, create_todo: bool = False) -> RedirectResponse:
    day_value, key = fields.get("day", ""), fields.get("event_key", "")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day_value) or not re.fullmatch(r"[0-9a-f]{32}", key):
        raise ValueError("Choose a valid calendar event and date.")
    try:
        selected_day = date.fromisoformat(day_value)
        make_period("day", selected_day)
    except (ValueError, OverflowError):
        raise ValueError("Choose a valid date for the calendar link.") from None
    todo_id = "" if create_todo else _selected_todo(request, fields)
    dashboard = runtime(request)
    service = dashboard.commands.calendar_service
    if service is None or dashboard.settings.offline:
        raise ValueError("Calendar is unavailable. Try again when the connection is available.")
    try:
        events = service.events_for_date(dashboard.actor, selected_day)
    except CalendarAuthorizationRequiredError:
        raise ValueError("Reconnect Google Calendar before linking this event.") from None
    except CalendarError:
        raise ValueError("Calendar is temporarily unavailable. Try again shortly.") from None
    event = next((item for item in events if event_link_key(item) == key), None)
    if event is None:
        raise LookupError("Calendar event not found on this date.")
    location = f"{calendar_url('day', selected_day)}#calendar-event-{day_value}-{key}"
    source = dict(kind="event", key=key, title=event.title, day=day_value, detail=event.calendar_name)
    if create_todo:
        return _create_linked_todo(request, location, **source)
    _save_selection(request, todo_id=todo_id, **source)
    return _redirect(location, todo_id)


@router.post("/connections/event")
async def link_event(request: Request):
    fields = await _connection_form(request)
    return await run_in_threadpool(_event_link, request, fields)


@router.post("/connections/event/create")
async def create_event_todo(request: Request):
    fields = await _connection_form(request)
    return await run_in_threadpool(_event_link, request, fields, create_todo=True)


@router.post("/connections/unlink")
async def unlink_todo(request: Request):
    fields = await _connection_form(request)
    await run_in_threadpool(
        request.app.state.todo_connections.remove, fields.get("kind", ""), fields.get("key", ""),
    )
    return _redirect("/priorities")
