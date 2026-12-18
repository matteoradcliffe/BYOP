from __future__ import annotations

from dataclasses import replace
import json
import re
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.application.focus_history import BookmarkConflict, FocusSession
from app.web.dependencies import dashboard_now, runtime, templates
from app.web.focus_activity import WeeklyFocusGoal, build_weekly_goal
from app.web.security import require_csrf


router = APIRouter()
_SESSION_BODY_LIMIT = 1024
_SESSION_FIELDS = {"session_id", "finished_at", "minutes", "todo_id"}


@router.get("/focus-goal")
def read_focus_goal(request: Request) -> WeeklyFocusGoal | None:
    return build_weekly_goal(request.app.state.focus_history, dashboard_now(request))


@router.post("/focus-goal")
async def update_focus_goal(request: Request) -> RedirectResponse:
    form = await _focus_form(request)
    action = form.get("action")
    if action == "clear":
        minutes = None
        message = "Weekly focus goal cleared"
    elif action == "save":
        value = form.get("minutes", "").strip()
        if not re.fullmatch(r"[0-9]{1,5}", value):
            raise ValueError("Choose a weekly focus goal between 1 and 10,080 whole minutes.")
        minutes = int(value)
        message = "Weekly focus goal saved"
    else:
        raise ValueError("Choose whether to save or clear your weekly focus goal.")
    await run_in_threadpool(request.app.state.focus_history.set_weekly_goal, minutes)
    return RedirectResponse(f"/priorities?{urlencode({'message': message})}#focus-goal", status_code=303)


@router.post("/focus-sessions")
async def save_focus_session(request: Request) -> Response:
    require_csrf(request, request.headers.get("X-CSRF-Token"))
    session = await _session_from_request(request)
    stored = await run_in_threadpool(_save_session, request, session)
    headers = {"X-Focus-Bookmark": "kept-existing"} if stored.bookmark != session.bookmark else {}
    if session.todo_id and stored.todo_id == session.todo_id:
        # Return the absolute total so retrying an already saved session cannot add minutes twice.
        totals = await run_in_threadpool(request.app.state.focus_history.minutes_by_todo)
        headers["X-Focus-Task-Minutes"] = str(totals.get(session.todo_id, 0))
    return Response(status_code=204, headers=headers)


@router.get("/focus-resume/{todo_id}")
def focus_resume(request: Request, todo_id: str) -> dict[str, str]:
    """Only return the prompt for the selected, open task."""
    state = request.app.state
    task = next((item for item in state.personal_todos.list() if item.todo_id == todo_id and not item.completed), None)
    if task is None:
        return {"bookmark": "", "next_step": ""}
    latest = state.focus_history.latest_for_todo(task.todo_id)
    if latest and latest.bookmark:
        return {"bookmark": latest.bookmark, "next_step": ""}
    step = task.next_step
    return {"bookmark": "", "next_step": step.title if step else ""}


@router.post("/focus-sessions/{session_id}/bookmark")
async def change_focus_bookmark(request: Request, session_id: str):
    async with request.form(max_files=0, max_fields=4) as form:
        require_csrf(request, form.get("csrf_token"))
        if len(form.multi_items()) != len(form) or form.keys() - {"csrf_token", "revision", "bookmark", "action"}:
            raise ValueError("Check the bookmark fields and try again.")
        action = form.get("action")
        revision = str(form.get("revision", ""))
        if action not in {"save", "clear"} or not re.fullmatch(r"[0-9a-f]{64}", revision):
            raise ValueError("Reopen the focus session and choose Save or Clear.")
        if action == "save" and not str(form.get("bookmark", "")).strip():
            raise ValueError("Enter a bookmark or choose Clear to remove it.")
        text = "" if action == "clear" else str(form["bookmark"])
    try:
        updated = await run_in_threadpool(
            request.app.state.focus_history.set_bookmark, session_id, text, revision,
        )
    except BookmarkConflict:
        return templates(request).TemplateResponse(
            request=request, name="error.html", status_code=409,
            context={"status": 409, "message": "This bookmark changed in another tab. Reopen Focus history to review it."},
        )
    query = urlencode({
        "message": "Bookmark saved" if updated.bookmark else "Bookmark cleared",
        "focus_session": updated.id, "focus_view": "history",
    })
    return RedirectResponse(f"/priorities?{query}#focus-session-{updated.id}", status_code=303)


@router.post("/focus-sessions/{session_id}/delete")
async def delete_focus_session(request: Request, session_id: str) -> RedirectResponse:
    async with request.form(max_files=0, max_fields=1) as form:
        require_csrf(request, form.get("csrf_token"))
    await run_in_threadpool(request.app.state.focus_history.delete, session_id)
    return RedirectResponse("/priorities?message=Focus+session+removed#focus-history", status_code=303)


@router.post("/focus-sessions/{session_id}/course")
async def assign_focus_course(request: Request, session_id: str) -> RedirectResponse:
    form = await _focus_form(request)
    choice = form.get("course_id")
    if not isinstance(choice, str):
        raise ValueError("Choose a valid class.")
    history = request.app.state.focus_history
    if choice.startswith("local:"):
        await run_in_threadpool(history.assign_local_class, session_id, choice.removeprefix("local:"))
    else:
        await _assign_school_course(request, session_id, choice)
    return _class_redirect("Focus class updated", UUID(session_id))


async def _assign_school_course(request: Request, session_id: str, choice: str) -> None:
    if choice and not re.fullmatch(r"[1-9][0-9]{0,18}", choice):
        raise ValueError("Choose a valid class.")
    course_id = int(choice) if choice else None
    if course_id is not None:
        current = runtime(request)
        school = current.commands.school_service
        if school is None or course_id > 2**63 - 1:
            raise ValueError("Choose an available class.")
        await run_in_threadpool(school.get_course, current.actor, course_id)
    await run_in_threadpool(request.app.state.focus_history.assign_course, session_id, course_id)


async def _focus_form(request: Request) -> dict[str, str]:
    async with request.form(max_files=0, max_fields=3) as form:
        require_csrf(request, form.get("csrf_token"))
        return {key: str(value) for key, value in form.items()}


def _class_redirect(message: str, focus_session: UUID | None = None) -> RedirectResponse:
    fields = {"message": message}
    if focus_session is not None:
        fields["focus_session"] = str(focus_session)
    anchor = f"focus-session-{focus_session}" if focus_session is not None else "focus-classes"
    return RedirectResponse(f"/priorities?{urlencode(fields)}#{anchor}", status_code=303)


@router.post("/focus-classes")
async def create_focus_class(request: Request) -> RedirectResponse:
    form = await _focus_form(request)
    try:
        focus_session = UUID(form["focus_session"]) if form.get("focus_session") else None
    except ValueError:
        raise ValueError("Choose a valid focus session.") from None
    await run_in_threadpool(request.app.state.focus_history.create_class, form.get("title", ""))
    return _class_redirect("Focus class added", focus_session)


@router.post("/focus-classes/{class_id}/rename")
async def rename_focus_class(request: Request, class_id: str) -> RedirectResponse:
    form = await _focus_form(request)
    await run_in_threadpool(request.app.state.focus_history.rename_class, class_id, form.get("title", ""))
    return _class_redirect("Focus class renamed")


@router.post("/focus-classes/{class_id}/archive")
async def archive_focus_class(request: Request, class_id: str) -> RedirectResponse:
    form = await _focus_form(request)
    state = form.get("archived")
    if state not in {"0", "1"}:
        raise ValueError("Choose whether to archive or restore this focus class.")
    archived = state == "1"
    await run_in_threadpool(request.app.state.focus_history.set_class_archived, class_id, archived)
    return _class_redirect("Focus class archived" if archived else "Focus class restored")


def _session_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise HTTPException(400, "Send one value per focus session field.")
    return fields


async def _session_from_request(request: Request) -> FocusSession:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise HTTPException(415, "Send a JSON focus session.")

    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _SESSION_BODY_LIMIT:
            raise HTTPException(413, "The focus session is too large.")
        body.extend(chunk)

    try:
        fields = json.loads(body, object_pairs_hook=_session_fields)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(400, "Send a valid focus session.") from None
    if not isinstance(fields, dict) or fields.keys() - {"bookmark"} != _SESSION_FIELDS:
        raise HTTPException(400, "Send a valid focus session.")
    try:
        return FocusSession.from_client(**fields)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


def _save_session(request: Request, session: FocusSession) -> FocusSession:
    todos = request.app.state.personal_todos
    history = request.app.state.focus_history
    if session.todo_id and not any(item.todo_id == session.todo_id for item in todos.list()):
        session = replace(session, todo_id="")
    stored = history.save(session)
    # A to-do deleted while the session was saving should not leave a stale link.
    if session.todo_id and not any(item.todo_id == session.todo_id for item in todos.list()):
        history.detach_todo(session.todo_id)
    return stored
