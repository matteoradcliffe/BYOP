from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.application.personal_todos import PersonalTodo
from app.web.dependencies import dashboard_now
from app.web.security import require_csrf


router = APIRouter()
_PRIORITY_FIELDS = ("priority_1", "priority_2", "priority_3")
_FORM_FIELDS = frozenset(("csrf_token", "day", *_PRIORITY_FIELDS))


@dataclass(frozen=True, slots=True)
class TodayPriorities:
    day: date
    items: tuple[PersonalTodo, ...]
    suggested: tuple[PersonalTodo, ...]
    choices: tuple[PersonalTodo, ...]


def today_priorities_context(request: Request, todos: tuple[PersonalTodo, ...]) -> TodayPriorities:
    day = dashboard_now(request).date()
    profile = request.app.state.profile_store
    available = {todo.todo_id: todo for todo in todos}
    selected = profile.read_today_priorities(day)
    week_of = day - timedelta(days=day.weekday())
    items = tuple(available[key] for key in selected if key in available)
    suggested = tuple(
        available[key] for key in profile.read_weekly_priorities(week_of)
        if key in available and not available[key].completed
    )
    suggested_ids = {todo.todo_id for todo in suggested}
    choices = tuple(
        todo for todo in todos
        if todo.todo_id not in suggested_ids and (not todo.completed or todo.todo_id in selected)
    )
    return TodayPriorities(day, items, suggested, choices)


def _save_priorities(request: Request, day_value: str, selected: tuple[str, ...]) -> str:
    day = dashboard_now(request).date()
    if day_value != day.isoformat():
        return "The day changed. Choose priorities for today and save again."
    if len(set(selected)) != len(selected):
        return "Choose up to three different priorities."

    profile = request.app.state.profile_store
    prior = set(profile.read_today_priorities(day))
    available = {
        item.todo_id for item in request.app.state.personal_todos.list()
        if not item.completed or item.todo_id in prior
    }
    if not available.issuperset(selected):
        return "A selected task is no longer available. Check your list and try again."
    profile.save_today_priorities(day, selected)
    return ""


def _redirect(**notice: str) -> RedirectResponse:
    query = urlencode({f"today_priorities_{key}": value for key, value in notice.items()})
    return RedirectResponse(f"/?{query}#today-priorities", status_code=303)


@router.post("/today-priorities")
async def save_today_priorities(request: Request):
    async with request.form(max_files=0, max_fields=len(_FORM_FIELDS)) as form:
        require_csrf(request, form.get("csrf_token"))
        fields = tuple(form.multi_items())
        if len(fields) != len(form) or any(key not in _FORM_FIELDS or not isinstance(value, str) for key, value in fields):
            return _redirect(error="Choose up to three different priorities.")
        day = str(form.get("day", ""))
        selected = tuple(str(value) for field in _PRIORITY_FIELDS if (value := form.get(field)))
    error = await run_in_threadpool(_save_priorities, request, day, selected)
    if error:
        return _redirect(error=error)
    return _redirect(message="Today’s priorities saved.")
