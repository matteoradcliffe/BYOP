from datetime import date
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.application.personal_library import PLATFORMS
from app.web.dependencies import page_context, templates
from app.web.payday import payday_estimate
from app.web.routes.budget import _money, _month, _today, _transaction
from app.web.security import require_csrf
from app.web.todo_schedule import TODO_REPEAT_OPTIONS, todo_schedule_from_fields


router = APIRouter()
CAPTURE_TYPES = {
    "task": ("Task", "Priorities", "/priorities"),
    "expense": ("Expense", "Budget", "/budget"),
    "idea": ("Content idea", "Content", "/personal?view=content"),
}


def _require_kind(kind: str) -> None:
    if kind not in CAPTURE_TYPES:
        raise HTTPException(400, "Choose Task, Expense, or Content idea.")


def _render_quick_add(
    request: Request,
    kind: str,
    *,
    draft: dict[str, str] | None = None,
    selected_platforms: list[str] | None = None,
    saved: bool = False,
    month: str = "",
    error: str = "",
    status_code: int = 200,
):
    label, area, destination = CAPTURE_TYPES[kind]
    values: dict[str, object] = {}
    if kind == "task":
        values["todo_timezone"] = request.app.state.personal_todos.timezone.key
        values["todo_repeat_options"] = TODO_REPEAT_OPTIONS
    elif kind == "expense":
        today = _today(request)
        categories = request.app.state.budget_store.month_view(today[:7]).categories
        values.update(
            categories=categories, entry_date=today, money=_money,
            payday=payday_estimate(request.app.state.budget_store, date.fromisoformat(today)),
        )
        if saved and month:
            try:
                destination = f"/budget?month={_month(month)}"
            except ValueError:
                pass
    elif kind == "idea":
        _, revision = request.app.state.personal_library.read()
        if draft is not None and draft["revision"] != revision:
            error = "Personal changed while this form was open. Your idea is still here. Review it and save again."
            status_code = 409
        values.update(platforms=PLATFORMS, selected_platforms=selected_platforms or (), revision=revision)
    return templates(request).TemplateResponse(
        request=request,
        name="quick_add.html",
        context=page_context(
            request, page_title="Quick Add", capture_types=CAPTURE_TYPES, kind=kind, label=label,
            draft=draft or {}, area=area, destination=destination, saved=saved, message="", error=error,
            **values,
        ),
        status_code=status_code,
    )


def _capture(request: Request, kind: str, fields: dict[str, str], selected_platforms: list[str]) -> str:
    if kind == "task":
        request.app.state.personal_todos.create(
            fields["title"], **todo_schedule_from_fields(fields), notes=fields["notes"], steps=fields["steps"],
        )
    elif kind == "expense":
        transaction = _transaction({**fields, "kind": "expense"})
        request.app.state.budget_store.record_transaction(*transaction)
        return transaction[3][:7]
    else:
        request.app.state.personal_library.update(
            "idea", {"title": fields["title"], "notes": fields["notes"], "platforms": selected_platforms},
            fields["revision"],
        )
    return ""


@router.get("/quick-add")
def quick_add_page(request: Request, kind: str = "task", saved: str = "", month: str = ""):
    _require_kind(kind)
    return _render_quick_add(request, kind, saved=saved == "1", month=month)


@router.post("/quick-add")
async def save_quick_add(request: Request):
    async with request.form(max_files=0, max_fields=14) as form:
        require_csrf(request, form.get("csrf_token"))
        kind = str(form.get("kind", ""))
        _require_kind(kind)
        if any(len(form.getlist(key)) > 1 for key in form if not (kind == "idea" and key == "platforms")):
            raise ValueError("Enter one value per field.")
        fields = {
            key: str(form.get(key, ""))
            for key in (
                "title", "notes", "steps", "due_date", "due_time", "reminder_date", "reminder_time",
                "date", "amount", "category_id", "revision",
            )
        }
        for key in ("reminder_choice", "repeat", "estimate_minutes"):
            if key in form:
                fields[key] = str(form[key])
        selected_platforms = [str(value) for value in form.getlist("platforms")]
    try:
        month = await run_in_threadpool(_capture, request, kind, fields, selected_platforms)
    except (ValueError, LookupError) as exc:
        return await run_in_threadpool(
            _render_quick_add, request, kind, draft=fields, selected_platforms=selected_platforms,
            error=str(exc), status_code=404 if isinstance(exc, LookupError) else 400,
        )
    query = {"kind": kind, "saved": "1"}
    if month:
        query["month"] = month
    return RedirectResponse(f"/quick-add?{urlencode(query)}", status_code=303)
