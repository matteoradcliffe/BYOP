from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from itertools import groupby
import json
import re
from urllib.parse import urlencode
from uuid import NAMESPACE_URL, uuid5

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.application.personal_todos import PersonalTodo
from app.application.task_workload import TaskWorkload, booked_by_task
from app.application.week_planner import FOCUS_TITLE, PlannedBlock, is_focus_block, plan_week
from app.core.time import local_day_bounds
from app.integrations.calendar import CalendarAuthorizationRequiredError, CalendarError, CalendarInfo
from app.integrations.calendar.writer import CalendarEventDraft
from app.web.calendar_view import (
    FOCUS_DAY_END, FOCUS_DAY_START, FOCUS_DURATIONS, calendar_filter_key, calendar_url, event_link_key,
    focus_hours_label,
)
from app.web.dependencies import dashboard_now, page_context, runtime, templates
from app.web.planning_calendar import CalendarSnapshot, planning_calendar
from app.web.routes.calendar_editor import link_created_event, writable_choices
from app.web.security import require_csrf


router = APIRouter()


@dataclass(frozen=True, slots=True)
class PlanRow:
    block: PlannedBlock
    key: str = ""
    event_url: str = ""

    @property
    def time_label(self) -> str:
        start, end = self.block.starts_at, self.block.ends_at
        return focus_hours_label(start.time(), end.time())


@dataclass(frozen=True, slots=True)
class WeekPlan:
    now: datetime
    sunday: date
    hours: str
    logged_minutes: int
    goal_minutes: int | None
    booked_minutes: int
    suggestions: tuple[PlanRow, ...]
    bookings: tuple[PlanRow, ...]
    outstanding: tuple[PersonalTodo, ...]
    has_work_to_plan: bool
    workload: tuple[TaskWorkload, ...]

    @property
    def suggested_minutes(self) -> int:
        return sum(row.block.minutes for row in self.suggestions)

    @property
    def unplanned_minutes(self) -> int:
        return max(0, (self.goal_minutes or 0) - self.logged_minutes - self.booked_minutes - self.suggested_minutes)

    @property
    def days(self):
        rows = sorted((*self.bookings, *self.suggestions), key=lambda row: row.block.starts_at.astimezone(UTC))
        for day, items in groupby(rows, key=lambda row: row.block.starts_at.date()):
            yield day, tuple(items)


def _destinations(request: Request, selected: tuple[CalendarInfo, ...]) -> tuple[dict[str, CalendarInfo], str]:
    writer = request.app.state.calendar_writer
    if not selected or writer is None:
        return {}, "Preview only. Calendar editing is unavailable."
    try:
        if not writer.status().authorized:
            raise CalendarAuthorizationRequiredError()
        choices = writable_choices(writer, selected)
        return choices, "" if choices else "None of your selected calendars allow editing."
    except CalendarAuthorizationRequiredError:
        return {}, "Reconnect Calendar editing to add a block."
    except CalendarError:
        return {}, "Calendar editing is temporarily unavailable. You can still review suggestions."


def _suggestion(block: PlannedBlock, minutes: int) -> PlanRow:
    # Reproduce the exact preview on approval. Never take event details from the form.
    task = block.todo
    identity = (
        minutes, block.starts_at.isoformat(), block.ends_at.isoformat(),
        (task.todo_id, task.title, task.due_at, task.estimate_minutes) if task else None,
    )
    return PlanRow(block, key=sha256(json.dumps(identity).encode()).hexdigest())


def _booked_minutes(rows: tuple[PlanRow, ...]) -> int:
    # Multiple calendars may contain overlapping copies of a focus block.
    total = timedelta()
    cursor = None
    for row in sorted(rows, key=lambda item: item.block.starts_at.astimezone(UTC)):
        start, end = row.block.starts_at.astimezone(UTC), row.block.ends_at.astimezone(UTC)
        start = max(start, cursor) if cursor else start
        if end > start:
            total += end - start
            cursor = end
    return total // timedelta(minutes=1)


def _preview(request: Request, minutes: int) -> tuple[WeekPlan, CalendarSnapshot]:
    if minutes not in FOCUS_DURATIONS:
        raise ValueError("Choose a 25-, 50-, or 90-minute session.")
    state = request.app.state
    now = dashboard_now(request)
    today = now.date()
    monday = today - timedelta(days=today.weekday())
    sunday = monday + timedelta(days=6)
    start, _ = local_day_bounds(monday, now.tzinfo)
    _, end = local_day_bounds(sunday, now.tzinfo)
    calendar = planning_calendar(request, now, end)
    intelligence = runtime(request).commands.intelligence_service
    day_start = intelligence.config.planning_day_start if intelligence else FOCUS_DAY_START
    day_end = intelligence.config.planning_day_end if intelligence else FOCUS_DAY_END
    goal = state.focus_history.weekly_goal()
    logged = sum(state.focus_history.class_minutes_between(start, now).values())
    todos = tuple(item for item in state.personal_todos.list() if not item.completed)
    active = {item.todo_id: item for item in todos}
    links = {item.key: item.todo_id for item in state.todo_connections.list() if item.kind == "event"}
    booked = []
    for event in calendar.events:
        if not is_focus_block(event):
            continue
        key = event_link_key(event)
        task = active.get(links.get(key))
        # Hold the full block while it runs. Once it ends, only saved timer sessions earn credit.
        begins = max(start, event.starts_at.astimezone(UTC)).astimezone(now.tzinfo)
        ends = min(end, event.ends_at.astimezone(UTC)).astimezone(now.tzinfo)
        block = PlannedBlock(begins, ends, task, "On calendar")
        day = max(begins.date(), today)
        href = f"{calendar_url('day', day, calendar_filter_key(event.calendar_id))}#calendar-event-{day}-{key}"
        booked.append(PlanRow(block, event_url=href))
    bookings = tuple(booked)
    reserved = _booked_minutes(bookings)
    remaining = None if goal is None else max(0, goal - logged - reserved)
    placed = {row.block.todo.todo_id for row in bookings if row.block.todo}
    estimated = [todo for todo in todos if todo.estimate_minutes is not None]
    task_totals = state.focus_history.minutes_by_todo() if estimated else {}
    linked_minutes = booked_by_task(now, tuple(row.block for row in bookings), calendar.events) if estimated else {}
    workload = tuple(
        TaskWorkload(todo, task_totals.get(todo.todo_id, 0), linked_minutes.get(todo.todo_id, 0))
        for todo in estimated
    )
    needed = {item.todo.todo_id: item.unplanned_minutes for item in workload}
    priorities = state.profile_store.read_today_priorities(today)
    weekly = state.profile_store.read_weekly_priorities(monday)
    blocks = () if calendar.notice else plan_week(
        now=now, timezone=now.tzinfo, events=calendar.events, todos=todos, today_ids=priorities, week_ids=weekly,
        reserved_ids=tuple(placed.difference(needed)), remaining_minutes=remaining, block_minutes=minutes,
        task_minutes=needed,
        day_start=day_start, day_end=day_end,
    )
    placed.update(block.todo.todo_id for block in blocks if block.todo)
    proposed = Counter()
    for block in blocks:
        if block.todo:
            proposed[block.todo.todo_id] += block.minutes
    workload = tuple(replace(item, suggested_minutes=proposed[item.todo.todo_id]) for item in workload)
    outstanding = tuple(
        todo for todo in todos if todo.todo_id not in placed and todo.estimate_minutes is None
        and (todo.todo_id in priorities or todo.todo_id in weekly or (todo.due_at and todo.due_date_input <= sunday.isoformat()))
    )
    return WeekPlan(
        now, sunday, focus_hours_label(day_start, day_end), logged, goal, reserved,
        tuple(_suggestion(block, minutes) for block in blocks), bookings, outstanding,
        any(needed.get(todo.todo_id, 1) for todo in todos), workload,
    ), calendar


def _render(request, plan, snapshot, minutes, calendars, write_notice, destination, *, error="", status=200):
    selected = destination if destination in calendars else next(iter(calendars), "")
    return templates(request).TemplateResponse(
        request=request, name="week_planner.html", status_code=status,
        context=page_context(
            request, page_title="Smart Week Planner", plan=plan, calendars=calendars, selected_calendar=selected,
            calendar_notice=snapshot.notice, write_notice=write_notice, error=error,
            durations=FOCUS_DURATIONS, minutes=minutes, calendar_url=calendar_url,
        ),
    )


@router.get("/week-planner")
def week_planner(request: Request, minutes: int = 50, calendar: str = ""):
    plan, snapshot = _preview(request, minutes)
    calendars, notice = _destinations(request, snapshot.selected)
    return _render(request, plan, snapshot, minutes, calendars, notice, calendar)


def _approve(request: Request, minutes: int, destination: str, key: str):
    plan, snapshot = _preview(request, minutes)
    calendars, notice = _destinations(request, snapshot.selected)

    def problem(message: str, status: int):
        return _render(request, plan, snapshot, minutes, calendars, notice, destination, error=message, status=status)

    if snapshot.notice or notice:
        return problem("No block was added. Calendar access needs attention.", 503)
    if destination not in calendars:
        return problem("Choose an available calendar and try again.", 400)
    row = next((item for item in plan.suggestions if item.key == key), None)
    if row is None or row.block.starts_at.astimezone(UTC) <= dashboard_now(request).astimezone(UTC):
        return problem("That suggestion changed. Review the updated plan before adding a block.", 409)
    calendar, block = calendars[destination], row.block
    draft = CalendarEventDraft(FOCUS_TITLE, block.starts_at, block.ends_at)
    # A second click or a retry after a provider timeout uses the same event ID.
    request_id = uuid5(NAMESPACE_URL, f"personal-ops:week-planner:{calendar.id}:{draft.start.isoformat()}:{block.minutes}")
    try:
        created = request.app.state.calendar_writer.create(calendar.id, draft, str(request_id), send_invitations=False)
    except CalendarAuthorizationRequiredError:
        return problem("Reconnect Calendar editing and try again.", 503)
    except CalendarError as exc:
        if exc.code == "request_conflict":
            return problem("That time was already used. Check Calendar and recalculate.", 409)
        return problem("Calendar could not confirm the save. Check Calendar before trying again.", 503)
    message = "Focus block added to Calendar."
    if block.todo:
        try:
            link_created_event(request, block.todo.todo_id, created, calendar, block.starts_at.date())
        except OSError:
            message = "Focus block added. The local task link could not be saved."
    query = urlencode({"minutes": minutes, "calendar": destination, "message": message})
    return RedirectResponse(f"/week-planner?{query}", status_code=303)


@router.post("/week-planner")
async def approve_block(request: Request):
    async with request.form(max_files=0, max_fields=4) as form:
        require_csrf(request, form.get("csrf_token"))
        if set(form) != {"csrf_token", "minutes", "calendar", "block"} or len(form.multi_items()) != 4:
            raise ValueError("Select one suggested block.")
        minutes, destination, key = str(form["minutes"]), str(form["calendar"]), str(form["block"])
        if minutes not in {str(value) for value in FOCUS_DURATIONS} or not re.fullmatch(r"[0-9a-f]{64}", key):
            raise ValueError("Choose a time from the weekly plan.")
    return await run_in_threadpool(_approve, request, int(minutes), destination, key)
