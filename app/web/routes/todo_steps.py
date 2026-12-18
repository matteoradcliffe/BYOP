import re
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.application.personal_todos import StepsConflict
from app.web.dependencies import templates
from app.web.security import csrf_token, require_csrf


router = APIRouter()
_FIELDS = {"csrf_token", "revision", "origin", "action", "step_id", "text"}


@router.post("/priorities/todos/{todo_id}/steps")
async def change_steps(request: Request, todo_id: str):
    inline = request.headers.get("X-Checklist-Update") == "1"
    async with request.form(max_files=0, max_fields=len(_FIELDS)) as form:
        require_csrf(request, form.get("csrf_token"))
        if len(form.multi_items()) != len(form) or form.keys() - _FIELDS:
            raise ValueError("Check the submitted step fields.")
        fields = {key: str(value) for key, value in form.items()}
    origin = fields.get("origin", "priorities")
    revision = fields.get("revision", "")
    action = fields.get("action", "")
    if origin not in {"home", "priorities"} or not re.fullmatch("[0-9a-f]{64}", revision):
        raise ValueError("Open the checklist again to edit it.")
    if origin == "home" and action != "done":
        raise ValueError("Open Priorities to edit the checklist.")
    try:
        todo = await run_in_threadpool(
            request.app.state.personal_todos.change_steps, todo_id, action=action, revision=revision,
            step_id=fields.get("step_id", ""), text=fields.get("text", ""),
        )
    except (StepsConflict, ValueError, LookupError) as exc:
        status = 409 if isinstance(exc, StepsConflict) else 404 if isinstance(exc, LookupError) else 400
        message = "Task or step not found." if status == 404 else str(exc)
        if inline:
            return JSONResponse({"message": message}, status_code=status)
        return templates(request).TemplateResponse(
            request=request, name="error.html", context={"status": status, "message": message}, status_code=status,
        )

    if inline:
        return templates(request).TemplateResponse(
            request=request, name="todo_steps.html",
            context={"todo": todo, "origin": origin, "csrf_token": csrf_token(request), "expanded": True},
        )
    if origin == "home":
        return RedirectResponse("/#today-priorities", status_code=303)
    query = urlencode({"checklist": todo.todo_id})
    return RedirectResponse(f"/priorities?{query}#todo-{quote(todo.todo_id, safe='')}", status_code=303)
