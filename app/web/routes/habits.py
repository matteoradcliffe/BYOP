from __future__ import annotations

from datetime import date
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.application.habits import MAX_HABIT_TITLE_LENGTH
from app.web.dependencies import dashboard_now, page_context, templates
from app.web.habit_activity import habit_week, monday
from app.web.security import require_csrf


router = APIRouter()


def _day(value: str) -> date:
    try:
        day = date.fromisoformat(value)
        if value != day.isoformat():
            raise ValueError
        return day
    except ValueError:
        raise ValueError("Choose a valid calendar date.") from None


@router.get("/habits")
def habits_page(request: Request, week: str | None = None):
    today = dashboard_now(request).date()
    start = _day(week) if week is not None else monday(today)
    habits = habit_week(request.app.state.habit_store.list(), today, start)
    return templates(request).TemplateResponse(
        request=request, name="habits.html", context=page_context(
            request, page_title="Habit Tracker", habits=habits, title_limit=MAX_HABIT_TITLE_LENGTH,
        ),
    )


async def _form(request: Request, *fields: str):
    async with request.form(max_files=0, max_fields=10) as form:
        require_csrf(request, form.get("csrf_token"))
        if set(form).difference({"csrf_token", *fields}) or any(
            len(form.getlist(key)) != 1 for key in form if key != "weekdays"
        ):
            raise ValueError("Check the habit details and try again.")
        return form


async def _settings(request: Request) -> tuple[str, tuple[int, ...]]:
    form = await _form(request, "title", "weekdays")
    days = form.getlist("weekdays")
    if len(days) > 7 or any(day not in {"0", "1", "2", "3", "4", "5", "6"} for day in days):
        raise ValueError("Choose valid weekdays.")
    return str(form.get("title", "")), tuple(int(day) for day in days)


def _redirect(message: str, anchor: str = "habit-week") -> RedirectResponse:
    return RedirectResponse(f"/habits?{urlencode({'message': message})}#{anchor}", status_code=303)


@router.post("/habits")
async def create_habit(request: Request):
    title, days = await _settings(request)
    store = request.app.state.habit_store
    habit = await run_in_threadpool(store.create, title, days, dashboard_now(request).date())
    return _redirect("Habit added", f"habit-{habit.id}")


@router.post("/habits/{habit_id}/edit")
async def edit_habit(request: Request, habit_id: str):
    title, days = await _settings(request)
    store = request.app.state.habit_store
    await run_in_threadpool(store.update, habit_id, title, days, dashboard_now(request).date())
    return _redirect("Habit updated", f"habit-{habit_id}")


@router.post("/habits/{habit_id}/archive")
async def archive_habit(request: Request, habit_id: str):
    form = await _form(request, "archived")
    if form.get("archived") not in {"0", "1"}:
        raise ValueError("Choose whether to archive or restore the habit.")
    archived = form["archived"] == "1"
    store = request.app.state.habit_store
    await run_in_threadpool(store.set_archived, habit_id, archived, dashboard_now(request).date())
    if archived:
        return _redirect("Habit archived. Past check-ins are saved.", "archived-habits")
    return _redirect("Habit restored", f"habit-{habit_id}")


@router.post("/habits/{habit_id}/check")
async def check_habit(request: Request, habit_id: str):
    form = await _form(request, "day", "done", "source")
    source = form.get("source", "habits")
    if source not in {"habits", "home"} or form.get("done") not in {"0", "1"}:
        raise ValueError("Choose a valid check-in.")
    today = dashboard_now(request).date()
    day = _day(str(form.get("day", "")))
    if source == "home" and today != day:
        raise ValueError("The day changed. Refresh Home to check off today's habits.")
    store = request.app.state.habit_store
    await run_in_threadpool(store.set_completion, habit_id, day, form["done"] == "1", today)
    if request.headers.get("accept") == "application/json":
        items = await run_in_threadpool(store.list)
        habits = habit_week(items, today, monday(day))
        row = next(row for row in (*habits.active, *habits.archived) if row.habit.id == habit_id)
        due_today = [item for item in items if not item.archived and item.scheduled(today)]
        return JSONResponse({
            "done": day in row.habit.completed, "scheduled": row.habit.scheduled(day) and not row.habit.archived,
            "streak": row.streak, "best": row.best, "week_done": row.week_done, "week_total": row.week_total,
            "today_done": sum(today in item.completed for item in due_today), "today_total": len(due_today),
            "total_done": habits.week_done, "total_planned": habits.week_total,
        })
    if source == "home":
        return RedirectResponse("/#today-habits", status_code=303)
    query = "" if monday(day) == monday(today) else f"?week={monday(day)}"
    return RedirectResponse(f"/habits{query}#habit-{habit_id}", status_code=303)
