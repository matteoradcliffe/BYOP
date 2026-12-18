"""Connect daily tasks to a roadmap milestone without changing its status or dates."""

from collections import defaultdict
from dataclasses import dataclass
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.application.personal_todos import PersonalTodo
from app.web.dependencies import page_context, templates
from app.web.routes.life_roadmap import _CATEGORY_LABELS, _STATUS_LABELS, _number, _text
from app.web.security import require_csrf
from app.web.todo_schedule import todo_schedule_from_fields


router = APIRouter(prefix="/goals/roadmap/milestones")


@dataclass(frozen=True, slots=True)
class TaskProgress:
    tasks: tuple[PersonalTodo, ...] = ()
    completed: int = 0
    minutes: int = 0


def _progress(links, todos, minutes) -> dict[int, TaskProgress]:
    groups = defaultdict(list)
    for todo in todos:
        if todo.todo_id in links:
            groups[links[todo.todo_id]].append(todo)
    return {
        key: TaskProgress(tuple(items), sum(item.completed for item in items),
                          sum(minutes.get(item.todo_id, 0) for item in items))
        for key, items in groups.items()
    }


def roadmap_task_progress(state) -> dict[int, TaskProgress]:
    links = state.life_roadmap_store.task_links()
    if not links:
        return {}
    return _progress(links, state.personal_todos.list(), state.focus_history.minutes_by_todo())


def _page(request: Request, milestone_id: int, *, draft=None, error=""):
    state = request.app.state
    _, phases, milestones = state.life_roadmap_store.read()
    milestone = next((item for item in milestones if item.id == milestone_id), None)
    if milestone is None:
        raise LookupError("This milestone no longer exists.")
    phase = next(item for item in phases if item.id == milestone.phase_id)
    links = state.life_roadmap_store.task_links()
    todos = state.personal_todos.list()
    minutes = state.focus_history.minutes_by_todo()
    progress = _progress(links, todos, minutes).get(milestone_id, TaskProgress())
    return templates(request).TemplateResponse(
        request=request, name="milestone_tasks.html", status_code=400 if error else 200,
        context=page_context(
            request, page_title="Milestone tasks", phase=phase, milestone=milestone, progress=progress,
            category=_CATEGORY_LABELS[milestone.category], status_label=_STATUS_LABELS[milestone.status],
            choices=tuple(todo for todo in todos if todo.todo_id not in links),
            logged=minutes, request_id=uuid4().hex, draft=draft or {}, error=error,
        ),
    )


@router.get("/{milestone_id}/tasks")
def milestone_tasks(request: Request, milestone_id: int):
    return _page(request, milestone_id)


@router.post("/{milestone_id}/tasks")
async def change_milestone_tasks(request: Request, milestone_id: int):
    async with request.form(max_files=0, max_fields=10) as form:
        require_csrf(request, form.get("csrf_token"))
        action = _text(form, "action")
        allowed = {
            "create": {"request_id", "title", "due_date", "estimate_minutes", "steps"},
            "link": {"todo_id"},
            "unlink": {"todo_id"},
        }
        if (action not in allowed or len(form.multi_items()) != len(form)
                or form.keys() - {"action", "csrf_token", "revision"} - allowed[action]):
            raise ValueError("Choose one milestone task action.")
        revision = _number(form, "revision")
    state = request.app.state
    store = state.life_roadmap_store
    if action == "create":
        try:
            schedule = todo_schedule_from_fields(form)
            await run_in_threadpool(
                store.create_task, state.personal_todos, milestone_id=milestone_id, revision=revision,
                request_id=_text(form, "request_id"), title=_text(form, "title"),
                due_at=schedule["due_at"], estimate_minutes=schedule.get("estimate_minutes"),
                steps=str(form.get("steps", "")),
            )
        except ValueError as exc:
            draft = {key: str(form.get(key, "")) for key in ("title", "due_date", "estimate_minutes", "steps")}
            return await run_in_threadpool(_page, request, milestone_id, draft=draft, error=str(exc))
        message = "Task added to Priorities and linked to this milestone."
    elif action == "link":
        await run_in_threadpool(
            store.link_task, state.personal_todos, milestone_id=milestone_id, revision=revision,
            todo_id=_text(form, "todo_id"),
        )
        message = "Task linked to this milestone."
    else:
        await run_in_threadpool(store.unlink_task, milestone_id=milestone_id, todo_id=_text(form, "todo_id"))
        message = "Task unlinked. It’s still in Priorities."
    return RedirectResponse(f"{request.url.path}?{urlencode({'message': message})}", status_code=303)
