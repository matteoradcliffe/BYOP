from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from app.application.personal_todos import PersonalTodoStore
from app.web.security import require_csrf


router = APIRouter()
_RESULT_LIMIT = 8


def _matching_tasks(store: PersonalTodoStore, query: str) -> list[dict[str, str]]:
    query = query.casefold()
    terms = query.split()
    matches = []
    for task in store.list():
        if task.completed:
            continue
        title = task.title.casefold()
        if all(term in title for term in terms):
            matches.append((title != query, not title.startswith(query), task))
    matches.sort(key=lambda match: match[:2])
    return [
        {"label": task.title, "href": f"/priorities#todo-{quote(task.todo_id, safe='')}"}
        for _, _, task in matches[:_RESULT_LIMIT]
    ]


@router.post("/jump-to/tasks")
async def search_jump_tasks(request: Request):
    async with request.form(max_fields=2, max_files=0) as form:
        require_csrf(request, form.get("csrf_token"))
        raw_query = str(form.get("q", ""))
    if len(raw_query) > 120:
        raise HTTPException(422, "Search terms must be 120 characters or fewer.")

    query = " ".join(raw_query.split())
    if len(query) < 2:
        return {"tasks": []}

    tasks = await run_in_threadpool(_matching_tasks, request.app.state.personal_todos, query)
    return {"tasks": tasks}
