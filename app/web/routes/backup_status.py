from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.web.dependencies import page_context, runtime, templates
from app.web.security import require_csrf


router = APIRouter()


def _date_label(value: datetime, zone: ZoneInfo) -> str:
    return value.astimezone(zone).strftime("%b %d, %Y at %I:%M %p %Z")


@router.get("/backup-status")
def backup_status_page(request: Request):
    status = request.app.state.backup_status.latest()
    zone = ZoneInfo(runtime(request).settings.timezone)
    return templates(request).TemplateResponse(
        request=request,
        name="backup_status.html",
        context=page_context(
            request,
            page_title="Backup status",
            backup=status,
            verified_label=_date_label(status.verified_at, zone) if status else None,
            copied_label=_date_label(status.copied_at, zone) if status and status.copied_at else None,
        ),
    )


@router.post("/backup-status/copy")
async def update_copy_confirmation(request: Request):
    async with request.form() as form:
        require_csrf(request, form.get("csrf_token"))
        action = form.get("action")
        verification_id = str(form.get("verification_id", ""))
    if action not in ("confirm", "clear"):
        raise HTTPException(400, "Invalid copy confirmation action.")
    updated = await run_in_threadpool(
        request.app.state.backup_status.set_copy_confirmation, verification_id, action == "confirm",
    )
    if not updated:
        return RedirectResponse("/backup-status?error=Backup+status+changed.+Review+the+latest+verification.", 303)
    return RedirectResponse("/backup-status", 303)
