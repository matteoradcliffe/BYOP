"""Read-only task choices for a single Lock In session."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
from urllib.parse import urlencode

from fastapi import APIRouter, Request

from app.application.focus_now import FocusChoice, recommend_tasks
from app.application.focus_window import TRANSITION, FocusWindow, available_now
from app.web.calendar_view import event_link_key
from app.web.dependencies import dashboard_now, page_context, templates
from app.web.planning_calendar import planning_calendar


router = APIRouter()


def _due_label(value: str, now: datetime) -> str:
    due = datetime.fromisoformat(value)
    label = f"{due:%b} {due.day}"
    if due.year != now.year:
        label += f", {due.year}"
    if "T" in value:
        label += " · " + due.strftime("%I:%M %p").lstrip("0")
    return label


def _choice_key(choice: FocusChoice) -> str:
    task = choice.todo
    visible = (
        task.todo_id, task.title, task.due_at, task.steps_revision, task.estimate_minutes,
        choice.reason, choice.minutes, choice.remaining_minutes,
    )
    return sha256(json.dumps(visible).encode()).hexdigest()


def _booked_id(request: Request, gap: FocusWindow) -> str:
    if not gap.active_blocks:
        return ""
    keys = {event_link_key(event) for event in gap.active_blocks}
    ids = {
        link.todo_id for link in request.app.state.todo_connections.list()
        if link.kind == "event" and link.key in keys
    }
    return ids.pop() if len(ids) == 1 else ""


@router.get("/focus-now")
@router.get("/focus-now/check")
def focus_now(request: Request, minutes: int = 25, mode: str = "calendar", finish: int = 0):
    if not 1 <= minutes <= 120 or mode not in ("calendar", "manual") or finish not in (0, 1):
        raise ValueError("Choose 1 to 120 whole minutes and a listed availability option.")
    if any(len(request.query_params.getlist(key)) > 1 for key in ("minutes", "mode", "finish")):
        raise ValueError("Choose one value for each focus option.")
    state = request.app.state
    now = dashboard_now(request)
    notice = ""
    gap = FocusWindow(minutes)
    if mode == "calendar":
        # Allow for time spent fetching the calendar, then measure from the fresh clock.
        end = now.astimezone(UTC) + timedelta(minutes=minutes + 1) + TRANSITION
        calendar = planning_calendar(request, now, end)
        now = dashboard_now(request)
        notice = calendar.notice
        if not notice and now.astimezone(UTC) + timedelta(minutes=minutes) + TRANSITION > end:
            notice = "The calendar check took too long. Try again."
        gap = FocusWindow(0) if notice else available_now(now, minutes, calendar.events)

    choices = ()
    has_tasks = False
    if gap.minutes:
        today = now.date()
        monday = today - timedelta(days=today.weekday())
        todos = tuple(todo for todo in state.personal_todos.list() if not todo.completed)
        has_tasks = bool(todos)
        choices = recommend_tasks(
            now=now, minutes=gap.minutes, todos=todos, logged=state.focus_history.minutes_by_todo(),
            today_ids=state.profile_store.read_today_priorities(today),
            week_ids=state.profile_store.read_weekly_priorities(monday),
            booked_id=_booked_id(request, gap), finish_only=bool(finish),
        )
    options = {"mode": mode, "minutes": minutes, "finish": finish}
    values = dict(
        **options, now=now, gap=gap, calendar_notice=notice, choices=choices, has_tasks=has_tasks,
        choice_key=_choice_key, due_label=_due_label, check_url="/focus-now/check?" + urlencode(options),
        manual_url="/focus-now?" + urlencode({**options, "mode": "manual"}),
        all_url="/focus-now?" + urlencode({**options, "finish": 0}),
    )
    if request.url.path == "/focus-now/check":
        return templates(request).TemplateResponse(request=request, name="focus_now_choices.html", context=values)
    return templates(request).TemplateResponse(
        request=request, name="focus_now.html", context=page_context(request, page_title="What fits now?", **values),
    )
