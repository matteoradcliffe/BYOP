from __future__ import annotations

import json
import os
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from app.application.career_sheet_worker import sheet_status_text
from app.web.dependencies import page_context, runtime, templates
from app.web.presentation import command_blocks, record_views, safe_external_url


router = APIRouter()


def _render(
    request: Request,
    *,
    module: str,
    title: str,
    subtitle: str,
    blocks=(),
    records=(),
    extra: dict[str, object] | None = None,
):
    values = dict(extra or {})
    values.update(
        module=module,
        page_title=title,
        subtitle=subtitle,
        blocks=tuple(blocks),
        records=record_views(
            records,
            timezone_name=runtime(request).settings.timezone,
        ),
    )
    return templates(request).TemplateResponse(
        request=request,
        name="module.html",
        context=page_context(request, **values),
    )


@router.get("/email")
async def email_page(request: Request, view: str = "digest"):
    return RedirectResponse("/", status_code=303)


@router.get("/applications")
async def applications_page(request: Request, view: str = "applications"):
    if view not in ("applications", "resumes"):
        raise ValueError("Choose Applications or Resumes.")
    current = runtime(request)
    service = current.commands.career_service
    views = () if service is None else service.application_views(current.actor, limit=500)
    applications = tuple(_application_row(view, current.settings.timezone) for view in views)
    excluded_labels = {
        label.strip().casefold()
        for label in os.getenv("PERSONAL_OPS_RESUME_EXCLUDE_LABELS", "").split("|")
        if label.strip()
    }
    resumes = tuple(
        _resume_row(artifact)
        for artifact in (() if service is None else
                         service.list_artifacts(current.actor, artifact_type="resume", limit=100))
        if artifact.label.strip().casefold() not in excluded_labels
    )
    return templates(request).TemplateResponse(
        request=request,
        name="applications.html",
        context=page_context(
            request,
            page_title="Applications",
            active_view=view,
            applications=applications,
            current_resumes=tuple(item for item in resumes if not item["archived"]),
            archived_resumes=tuple(item for item in resumes if item["archived"]),
            resume_count=len(resumes),
            sync_status=sheet_status_text(),
            sheet_url=_career_sheet_url(),
            active_count=sum(1 for item in applications if not item["terminal"]),
            outcome_count=sum(1 for item in applications if item["terminal"]),
        ),
    )


def _resume_row(artifact) -> dict[str, object]:
    label = artifact.label
    archived = bool(re.search(r"\b(sophmore|sophomore|freshman)\b", label, re.IGNORECASE))
    focus = ("Cybersecurity" if re.search(r"\bcyber\b", label, re.IGNORECASE) else
             "Software engineering" if re.search(r"\bswe\b", label, re.IGNORECASE) else "Resume")
    variant = ("Without URLs" if "(no url)" in label.lower() else
               "With URLs" if "(url)" in label.lower() else "")
    return {"title": label, "format": artifact.version, "focus": focus, "variant": variant,
            "url": safe_external_url(artifact.file_reference), "archived": archived}


@router.get("/career")
async def career_page(request: Request, view: str = "overview"):
    return RedirectResponse("/applications", status_code=303)


def _career_sheet_url() -> str:
    configured = os.getenv("CAREER_SHEETS_CONFIG", "").strip()
    if not configured:
        return ""
    try:
        payload = json.loads(Path(configured).read_text(encoding="utf-8"))
        spreadsheet_id = str(payload.get("spreadsheet_id", "")).strip()
        if not payload.get("enabled") or not re.fullmatch(r"[A-Za-z0-9_-]+", spreadsheet_id):
            return ""
        return f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    except (OSError, ValueError, TypeError):
        return ""


def _application_row(view, timezone_name: str) -> dict[str, object]:
    status = view.application.status.value
    terminal = status in {"accepted", "rejected", "withdrawn", "ghosted", "closed"}
    applied = view.application.applied_at
    updated = view.application.updated_at
    return {
        "company": view.opportunity.company,
        "position": view.opportunity.role_title,
        "status": status.replace("_", " ").title(),
        "status_key": status,
        "terminal": terminal,
        "applied": "Not recorded" if applied is None else applied.astimezone(ZoneInfo(timezone_name)).strftime("%b %d, %Y"),
        "updated": updated.astimezone(ZoneInfo(timezone_name)).strftime("%b %d, %Y"),
        "details": view.opportunity.description_notes,
        "portal_url": safe_external_url(view.opportunity.source_url),
    }


@router.get("/school")
async def school_page(request: Request, view: str = "overview"):
    return RedirectResponse("/", status_code=303)


@router.get("/shpe")
async def shpe_page(request: Request, view: str = "overview"):
    current = runtime(request)
    service = current.commands.shpe_service
    handlers = {
        "overview": current.commands.shpe,
        "week": current.commands.shpe_week,
        "events": current.commands.shpe_events,
        "tasks": current.commands.shpe_tasks,
    }
    if view not in (*handlers, "contacts"):
        raise ValueError("Unsupported SHPE view")
    if service is None:
        blocks, records = ("The SHPE module is disabled.",), ()
    elif view == "contacts":
        blocks, records = (), service.list_contacts(current.actor, limit=100)
    elif view == "tasks":
        blocks = command_blocks(handlers[view](current.actor))
        records = service.list_tasks(current.actor)
    else:
        blocks, records = command_blocks(handlers[view](current.actor)), ()
    return _render(
        request,
        module="shpe",
        title="SHPE",
        subtitle="Leadership events, tasks, weekly planning, and contacts",
        blocks=blocks,
        records=records,
        extra={"active_view": view},
    )


@router.get("/fitness")
async def fitness_page(request: Request, view: str = "today"):
    return RedirectResponse("/", status_code=303)


@router.get("/news")
async def news_page(request: Request, view: str = "portfolio", query: str = ""):
    current = runtime(request)
    service = current.commands.news_service
    if view == "recent":
        return RedirectResponse("/news?view=portfolio", status_code=303)
    if service is None:
        records, title = (), "Stored News"
    elif view == "portfolio":
        result = service.portfolio(query or None, limit=20)
        records, title = result.stories, result.title
    elif view == "world":
        result = service.world(query or None, limit=20)
        records, title = result.stories, result.title
    elif view == "technology":
        result = service.technology(query or None, limit=20)
        records, title = result.stories, result.title
    elif view == "cybersecurity":
        result = service.cybersecurity(query or None, limit=20)
        records, title = result.stories, result.title
    else:
        raise ValueError("Unsupported News view")
    latest = service.database.latest_collected_at() if service is not None else None
    last_updated = "Last updated: waiting for the first news refresh"
    if latest is not None:
        latest = latest.astimezone(ZoneInfo(current.settings.timezone))
        last_updated = latest.strftime(
            "Last updated %b %d, %Y at %I:%M %p"
        ).replace(" 0", " ")
    return _render(
        request,
        module="news",
        title="Market & World",
        subtitle="Stored analyzed stories only; viewing never triggers collection",
        records=records,
        extra={
            "active_view": view,
            "query": query,
            "result_title": title,
            "last_updated": last_updated,
        },
    )


@router.get("/knowledge")
async def knowledge_page(
    request: Request,
    view: str = "documents",
    query: str = "",
):
    return RedirectResponse("/", status_code=303)
