from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.web.dependencies import page_context, runtime, templates
from app.web.security import require_csrf


router = APIRouter()


@router.get("/reminders")
def reminders_page(request: Request):
    settings = runtime(request).settings
    store = request.app.state.background_reminders
    timezone = ZoneInfo(settings.timezone)
    last_deliveries = {}
    for kind in ("due_bills", "calendar_reconnect"):
        sent_at = store.last_sent_at(kind)
        if sent_at is not None:
            last_deliveries[kind] = sent_at.astimezone(timezone)
    return templates(request).TemplateResponse(
        request=request,
        name="reminders.html",
        context=page_context(
            request,
            page_title="Reminders",
            reminder_settings=store.get_settings(),
            last_reminder_deliveries=last_deliveries,
            reminder_timezone=settings.timezone,
            reminders_offline=settings.offline,
        ),
    )


@router.post("/reminders")
async def update_reminders(request: Request):
    async with request.form(max_fields=3, max_files=0) as form:
        require_csrf(request, form.get("csrf_token"))
        due_bills = form.get("due_bills")
        calendar_reconnect = form.get("calendar_reconnect")
        if any(value not in (None, "1") for value in (due_bills, calendar_reconnect)):
            raise HTTPException(400, "Choose which reminders to enable.")
    await run_in_threadpool(
        request.app.state.background_reminders.save_settings,
        due_bills == "1",
        calendar_reconnect == "1",
    )
    return RedirectResponse("/reminders?message=Reminder+preferences+saved.", status_code=303)
