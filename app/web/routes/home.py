from __future__ import annotations

from datetime import datetime
from hashlib import sha256
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool
from urllib.parse import quote, urlencode

from app.web.dependencies import dashboard_now, page_context, runtime, templates
from app.web.focus_activity import build_focus_activity, build_weekly_goal
from app.web.habit_activity import habit_week
from app.web.presentation import command_blocks, daily_view
from app.web.routes.today_priorities import today_priorities_context
from app.web.security import require_csrf
from app.web.todo_schedule import TODO_REPEAT_OPTIONS, todo_schedule_from_fields


router = APIRouter()


def _unified(request: Request, method: str):
    current = runtime(request)
    service = current.commands.intelligence_service
    if service is None:
        return None
    return getattr(service, method)(current.actor)


@router.get("/")
async def home(request: Request):
    current = runtime(request)
    report = _unified(request, "morning")
    fallback = () if report is not None else command_blocks(current.commands.morning())
    starred_email = None
    if current.commands.email_service is not None:
        service = current.commands.email_service
        view = service.starred(current.actor)
        starred_email = {
            "messages": tuple({
                "subject": item.subject or "(No subject)",
                "summary": item.summary,
                "deadline": None if item.deadline_date is None else item.deadline_date.strftime("%b %d, %Y").replace(" 0", " "),
                "overdue": item.deadline_date is not None and item.deadline_date < view.generated_at.date(),
                "url": "https://mail.google.com/mail/u/0/#all/" + quote(item.thread_reference or item.provider_message_id, safe=""),
            } for item in view.items),
            "stale": view.stale,
            "last_updated": None if view.state is None or view.state.last_successful_sync_at is None else view.state.last_successful_sync_at.astimezone(service.timezone).strftime("%b %d at %I:%M %p").replace(" 0", " "),
        }
    todos = request.app.state.personal_todos.list()
    priorities_today = today_priorities_context(request, todos)
    return templates(request).TemplateResponse(
        request=request,
        name="home.html",
        context=page_context(
            request,
            page_title="Home",
            eyebrow="Personal command center",
            daily=None if report is None else daily_view(report),
            fallback=fallback,
            todos=todos,
            today_priorities=priorities_today,
            habits=habit_week(request.app.state.habit_store.list(), priorities_today.day),
            starred_email=starred_email,
            weather_available=request.app.state.weather_provider is not None,
        ),
    )


@router.get("/daily")
async def daily(request: Request):
    current = runtime(request)
    return templates(request).TemplateResponse(
        request=request,
        name="module.html",
        context=page_context(
            request,
            module="daily",
            page_title="Daily Briefing",
            eyebrow="Your day at a glance",
            subtitle="Schedule, class preparation, office hours, study reminders, and applications in one organized view.",
            blocks=command_blocks(current.commands.daily(current.actor)),
            records=(),
        ),
    )


@router.get("/clubs")
async def clubs(request: Request, days: int = 30):
    if not getattr(request.app.state, "shpe_calendar_enabled", False):
        raise HTTPException(status_code=404, detail="SHPE calendar view is disabled")
    if not 1 <= days <= 90:
        raise ValueError("Days must be from 1 to 90")
    current = runtime(request)
    club_calendars = getattr(request.app.state, "club_calendars", None)
    blocks = (
        ("Shared SHPE calendar refresh is unavailable in sample mode.",)
        if club_calendars is None
        else command_blocks(club_calendars.report(current.actor, only_shpe=True, days=days))
    )
    return templates(request).TemplateResponse(
        request=request,
        name="module.html",
        context=page_context(
            request,
            module="clubs",
            page_title="SHPE Calendar",
            subtitle="The same upcoming events and suggested preparation as Discord /shpe",
            blocks=blocks,
            records=(),
            days=days,
        ),
    )


@router.get("/today")
async def today(request: Request):
    return RedirectResponse("/", status_code=303)


@router.get("/priorities")
def priorities(
    request: Request,
    linked: Annotated[str, Query(max_length=64)] = "",
    focus_course: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    focus_class: UUID | None = None,
    focus_session: UUID | None = None,
):
    return _render_priorities(request, linked, focus_course, focus_class, focus_session)


def _render_priorities(
    request: Request, linked: str = "", focus_course: int | None = None, focus_class: UUID | None = None,
    focus_session: UUID | None = None, *, draft: dict[str, str] | None = None, error: str = "",
):
    state = request.app.state
    todos = state.personal_todos.list()
    current = runtime(request)
    timezone_name = current.settings.timezone
    timezone = ZoneInfo(timezone_name)
    task_titles = {todo.todo_id: todo.title for todo in todos}
    task_milestones = {}
    related = {}
    labels = {}
    classified_tasks = {}
    for connection in state.todo_connections.list():
        if connection.todo_id not in task_titles:
            continue
        related.setdefault(connection.todo_id, []).append(connection)
        key = sha256(f"{connection.kind}\0{connection.detail}".encode()).hexdigest()
        source = "Budget" if connection.kind == "bill" else "Calendar"
        labels[key] = f"{source} · {connection.detail}" if connection.detail else source
        classified_tasks.setdefault(key, set()).add(connection.todo_id)
    milestone_links = state.life_roadmap_store.task_links()
    if milestone_links:
        milestones = {item.id: item for item in state.life_roadmap_store.read()[2]}
        for todo_id, milestone_id in milestone_links.items():
            if todo_id in task_titles and milestone_id in milestones:
                milestone = milestones[milestone_id]
                task_milestones[todo_id] = milestone
                key = f"milestone-{milestone_id}"
                labels[key] = f"Long-Term Plan · {milestone.title}"
                classified_tasks.setdefault(key, set()).add(todo_id)
    if linked not in labels:
        linked = ""
    visible_todos = tuple(todo for todo in todos if not linked or todo.todo_id in classified_tasks[linked])

    school = current.commands.school_service
    courses = school.list_courses(current.actor, active_only=None) if school is not None else ()
    course_titles = {course.id: f"{course.code} · {course.name} ({course.term})" for course in courses}
    history = state.focus_history
    classes = history.classes()
    class_titles = {item.id: f"{item.title} (archived)" if item.archived else item.title for item in classes}
    course_totals = [
        ("focus_course", course_id, course_titles.get(course_id, f"Unavailable class #{course_id}"), minutes)
        for course_id, minutes in history.minutes_by_course().items()
    ]
    course_totals.extend(
        ("focus_class", class_id, class_titles.get(class_id, "Focus class"), minutes)
        for class_id, minutes in history.minutes_by_local_class().items()
    )
    local_class_id = focus_class.hex if focus_class is not None else None
    now = dashboard_now(request)
    focus_activity = build_focus_activity(
        history, now, course_id=focus_course, local_class_id=local_class_id,
    )
    week_minutes = None
    if focus_course is None and local_class_id is None:
        week_minutes = sum(day.minutes or 0 for day in focus_activity.weeks[-1])
    recent = history.recent(course_id=focus_course, local_class_id=local_class_id)
    focus_edit_session = str(focus_session) if focus_session is not None else ""
    if focus_session is not None and not any(session.id == focus_edit_session for session in recent):
        requested = history.find(focus_session)
        if (
            requested is not None
            and (focus_course is None or focus_course == requested.course_id)
            and (local_class_id is None or local_class_id == requested.local_class_id)
        ):
            recent = (requested, *recent)
    focus_sessions = []
    for session in recent:
        local = datetime.fromisoformat(session.finished_at).astimezone(timezone)
        clock = local.strftime("%I:%M %p").lstrip("0")
        class_title = ""
        if session.local_class_id is not None:
            class_title = class_titles.get(session.local_class_id, "Focus class")
        elif session.course_id is not None:
            class_title = course_titles.get(session.course_id, f"Unavailable class #{session.course_id}")
        focus_sessions.append({
            "id": session.id,
            "minutes": session.minutes,
            "finished_at": session.finished_at,
            "finished_label": f"{local:%b} {local.day}, {local.year} at {clock}",
            "todo_id": session.todo_id,
            "task_title": task_titles.get(session.todo_id, ""),
            "bookmark": session.bookmark,
            "bookmark_revision": session.bookmark_revision,
            "course_id": session.course_id,
            "local_class_id": session.local_class_id,
            "course_title": class_title,
        })
    return templates(request).TemplateResponse(
        request=request,
        name="priorities.html",
        status_code=400 if error else 200,
        context=page_context(
            request,
            page_title="Priorities",
            draft=draft or {},
            **({"error": error} if error else {}),
            todos=visible_todos,
            todo_repeat_options=TODO_REPEAT_OPTIONS,
            todo_ids=task_titles.keys(),
            todo_connections=related,
            task_milestones=task_milestones,
            todo_link_filters=tuple(sorted(labels.items(), key=lambda item: item[1].casefold())),
            todo_link_filter=linked,
            focus_activity=focus_activity,
            focus_goal=build_weekly_goal(history, now, week_minutes=week_minutes),
            focus_sessions=focus_sessions,
            focus_minutes_by_todo=history.minutes_by_todo(),
            focus_courses=course_titles,
            focus_course=focus_course,
            focus_class=local_class_id,
            focus_classes=classes,
            focus_class_options={item.id: item.title for item in classes if not item.archived},
            focus_edit_session=focus_edit_session if request.query_params.get("focus_view") != "history" else "",
            focus_course_totals=sorted(course_totals, key=lambda item: item[2].casefold()),
            todo_timezone=timezone_name,
        ),
    )


def _priority_redirect(message: str) -> RedirectResponse:
    return RedirectResponse(f"/priorities?{urlencode({'message': message})}", status_code=303)


async def _priority_form(request: Request):
    form = await request.form()
    require_csrf(request, form.get("csrf_token"))
    if len(form.multi_items()) != len(form):
        raise ValueError("Enter one value per task field.")
    return form


@router.post("/priorities/todos")
async def create_todo(request: Request):
    form = await _priority_form(request)
    try:
        todo = await run_in_threadpool(
            request.app.state.personal_todos.create, str(form.get("title", "")),
            **todo_schedule_from_fields(form), notes=str(form.get("notes", "")), steps=str(form.get("steps", "")),
        )
    except ValueError as exc:
        if not form.get("steps") and not form.get("estimate_minutes"):
            raise
        draft = {key: str(value) for key, value in form.items() if key != "csrf_token"}
        return await run_in_threadpool(_render_priorities, request, draft=draft, error=str(exc))
    if todo.steps:
        query = urlencode({"message": "Task added", "checklist": todo.todo_id})
        return RedirectResponse(f"/priorities?{query}#todo-{todo.todo_id}", status_code=303)
    return _priority_redirect("Task added")


@router.post("/priorities/todos/{todo_id}/update")
async def update_todo(request: Request, todo_id: str):
    form = await _priority_form(request)
    request.app.state.personal_todos.update(
        todo_id,
        title=str(form.get("title", "")),
        **todo_schedule_from_fields(form),
        notes=str(form.get("notes", "")),
    )
    return _priority_redirect("Task updated")


@router.post("/priorities/todos/{todo_id}/toggle")
async def toggle_todo(request: Request, todo_id: str):
    form = await _priority_form(request)
    target = form.get("completed")
    if target not in (None, "0", "1"):
        raise ValueError("Choose a valid task status.")
    completed = None if target is None else target == "1"
    request.app.state.personal_todos.toggle(todo_id, completed=completed)
    return _priority_redirect("Task status updated")


@router.post("/priorities/todos/{todo_id}/delete")
async def delete_todo(request: Request, todo_id: str):
    await _priority_form(request)
    request.app.state.personal_todos.delete(todo_id)
    request.app.state.todo_connections.remove_for_todo(todo_id)
    request.app.state.life_roadmap_store.remove_for_todo(todo_id)
    request.app.state.focus_history.detach_todo(todo_id)
    return _priority_redirect("Task deleted")
