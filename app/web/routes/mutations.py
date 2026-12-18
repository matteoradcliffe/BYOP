from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from starlette.datastructures import UploadFile

from app.web.dependencies import runtime
from app.web.security import require_csrf


router = APIRouter()


async def _form(request: Request):
    form = await request.form()
    require_csrf(request, form.get("csrf_token"))
    return form


def _redirect(path: str, message: str) -> RedirectResponse:
    separator = "&" if "?" in path else "?"
    return RedirectResponse(f"{path}{separator}{urlencode({'message': message})}", status_code=303)


def _required(form, name: str) -> str:
    value = " ".join(str(form.get(name, "")).split()).strip()
    if not value:
        raise ValueError(f"{name.replace('_', ' ').title()} is required")
    return value


def _positive_id(form, name: str) -> int:
    try:
        value = int(_required(form, name))
    except ValueError as exc:
        raise ValueError(f"{name.replace('_', ' ').title()} must be a positive integer") from exc
    if value < 1:
        raise ValueError(f"{name.replace('_', ' ').title()} must be a positive integer")
    return value


def _optional_float(form, name: str) -> float | None:
    raw = str(form.get(name, "")).strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{name.replace('_', ' ').title()} must be numeric") from exc


def _local_datetime(value: str, timezone_name: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Date/time must be a valid local ISO value") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(timezone_name))
    return parsed


def _optional_local_datetime(value: object, timezone_name: str) -> datetime | None:
    raw = str(value or "").strip()
    return None if not raw else _local_datetime(raw, timezone_name)


@router.post("/career/opportunities")
async def create_career_opportunity(request: Request):
    form = await _form(request)
    current = runtime(request)
    service = current.commands.career_service
    if service is None:
        raise ValueError("Career module is disabled")
    service.create_opportunity(
        current.actor,
        company=_required(form, "company"),
        role_title=_required(form, "role_title"),
        opportunity_type=str(form.get("opportunity_type", "other")),
        source=_required(form, "source"),
    )
    return _redirect("/career?view=opportunities", "Opportunity added")


@router.post("/career/followups")
async def create_career_followup(request: Request):
    form = await _form(request)
    current = runtime(request)
    service = current.commands.career_service
    if service is None:
        raise ValueError("Career module is disabled")
    service.create_followup(
        current.actor,
        title=_required(form, "title"),
        due_at=_local_datetime(_required(form, "due_at"), current.settings.timezone),
    )
    return _redirect("/career?view=followups", "Follow-up added")


@router.post("/career/applications")
async def start_career_application(request: Request):
    form = await _form(request)
    current = runtime(request)
    service = current.commands.career_service
    if service is None:
        raise ValueError("Career module is disabled")
    service.start_application(
        current.actor,
        _positive_id(form, "opportunity_id"),
        next_action=str(form.get("next_action", "")).strip() or None,
        next_action_due_at=_optional_local_datetime(
            form.get("next_action_due_at"), current.settings.timezone
        ),
        notes=str(form.get("notes", "")).strip(),
    )
    return _redirect("/career?view=applications", "Application started")


@router.post("/career/applications/{application_id}/status")
async def update_career_application_status(request: Request, application_id: int):
    form = await _form(request)
    current = runtime(request)
    service = current.commands.career_service
    if service is None:
        raise ValueError("Career module is disabled")
    service.update_application_status(
        current.actor,
        application_id,
        _required(form, "status"),
        note=str(form.get("note", "")).strip() or None,
    )
    return _redirect("/career?view=applications", "Application status updated")


@router.post("/career/applications/{application_id}/action")
async def update_career_application_action(request: Request, application_id: int):
    form = await _form(request)
    current = runtime(request)
    service = current.commands.career_service
    if service is None:
        raise ValueError("Career module is disabled")
    action = str(form.get("next_action", "")).strip() or None
    due = _optional_local_datetime(form.get("next_action_due_at"), current.settings.timezone)
    if due is not None and action is None:
        raise ValueError("Next action is required when a due date is set")
    service.set_application_next_action(
        current.actor,
        application_id,
        next_action=action,
        next_action_due_at=due,
    )
    return _redirect("/career?view=applications", "Next action updated")


@router.post("/career/followups/{followup_id}/complete")
async def complete_career_followup(request: Request, followup_id: int):
    await _form(request)
    current = runtime(request)
    if current.commands.career_service is None:
        raise ValueError("Career module is disabled")
    current.commands.career_service.complete_followup(current.actor, followup_id)
    return _redirect("/career?view=followups", "Follow-up completed")


@router.post("/school/courses")
async def create_school_course(request: Request):
    form = await _form(request)
    current = runtime(request)
    service = current.commands.school_service
    if service is None:
        raise ValueError("School module is disabled")
    service.create_course(
        current.actor,
        code=_required(form, "code"),
        name=_required(form, "name"),
        term=_required(form, "term"),
    )
    return _redirect("/school?view=courses", "Course added")


@router.post("/school/assignments")
async def create_school_assignment(request: Request):
    form = await _form(request)
    current = runtime(request)
    service = current.commands.school_service
    if service is None:
        raise ValueError("School module is disabled")
    raw_due = _required(form, "due_date")
    try:
        due_date = date.fromisoformat(raw_due)
    except ValueError as exc:
        raise ValueError("Due date must use YYYY-MM-DD") from exc
    raw_minutes = str(form.get("estimated_minutes", "")).strip()
    service.create_assignment(
        current.actor,
        course_id=_positive_id(form, "course_id"),
        title=_required(form, "title"),
        due_date=due_date,
        priority=str(form.get("priority", "normal")),
        estimated_minutes=None if not raw_minutes else int(raw_minutes),
    )
    return _redirect("/school?view=assignments", "Assignment added")


@router.post("/school/assignments/{assignment_id}/complete")
async def complete_school_assignment(request: Request, assignment_id: int):
    await _form(request)
    current = runtime(request)
    if current.commands.school_service is None:
        raise ValueError("School module is disabled")
    current.commands.school_service.mark_assignment_completed(current.actor, assignment_id)
    return _redirect("/school?view=assignments", "Assignment completed")


@router.post("/school/study")
async def log_school_study(request: Request):
    form = await _form(request)
    current = runtime(request)
    if current.commands.school_service is None:
        raise ValueError("School module is disabled")
    current.commands.school_service.log_study_session(
        current.actor,
        int(_required(form, "duration_minutes")),
        course_id=_positive_id(form, "course_id"),
        activity_type=str(form.get("activity_type", "study")),
    )
    return _redirect("/school?view=study", "Study session logged")


@router.post("/shpe/tasks")
async def create_shpe_task(request: Request):
    form = await _form(request)
    current = runtime(request)
    service = current.commands.shpe_service
    if service is None:
        raise ValueError("SHPE module is disabled")
    raw_due = str(form.get("due_at", "")).strip()
    service.create_task(
        current.actor,
        title=_required(form, "title"),
        due_at=None if not raw_due else _local_datetime(raw_due, current.settings.timezone),
        priority=str(form.get("priority", "normal")),
    )
    return _redirect("/shpe?view=tasks", "SHPE task added")


@router.post("/shpe/tasks/{task_id}/complete")
async def complete_shpe_task(request: Request, task_id: int):
    await _form(request)
    current = runtime(request)
    if current.commands.shpe_service is None:
        raise ValueError("SHPE module is disabled")
    current.commands.shpe_service.complete_task(current.actor, task_id)
    return _redirect("/shpe?view=tasks", "SHPE task completed")


@router.post("/fitness/workouts/complete")
async def complete_fitness_workout(request: Request):
    form = await _form(request)
    current = runtime(request)
    if current.commands.fitness_service is None:
        raise ValueError("Fitness module is disabled")
    current.commands.fitness_service.complete_workout(
        current.actor,
        workout_type=str(form.get("workout_type", "")).strip() or None,
        notes=str(form.get("notes", "")),
    )
    return _redirect("/fitness", "Workout completed")


@router.post("/fitness/meals")
async def create_fitness_meal(request: Request):
    form = await _form(request)
    current = runtime(request)
    service = current.commands.fitness_service
    if service is None:
        raise ValueError("Fitness module is disabled")
    values = {
        name: _optional_float(form, name)
        for name in ("protein_g", "carbs_g", "fat_g", "calories")
    }
    description = _required(form, "description")
    if any(value is not None for value in values.values()):
        service.log_manual_meal(current.actor, description=description, **values)
    else:
        service.log_meal(current.actor, description=description)
    return _redirect("/fitness?view=nutrition", "Meal logged")


@router.post("/fitness/meals/{meal_id}/delete")
async def delete_fitness_meal(request: Request, meal_id: int):
    form = await _form(request)
    if str(form.get("confirm", "")) != "delete":
        raise ValueError("Meal deletion requires explicit confirmation")
    current = runtime(request)
    if current.commands.fitness_service is None:
        raise ValueError("Fitness module is disabled")
    current.commands.fitness_service.delete_meal(current.actor, meal_id)
    return _redirect("/fitness?view=nutrition", "Meal deleted")


@router.post("/email/drafts")
async def create_email_draft(request: Request):
    form = await _form(request)
    current = runtime(request)
    if current.commands.email_service is None:
        raise ValueError("Email module is disabled")
    current.commands.email_service.create_draft_suggestion(
        current.actor, _positive_id(form, "source_message_id")
    )
    return _redirect("/email", "Local draft suggestion created")


@router.post("/email/drafts/{draft_id}/edit")
async def edit_email_draft(request: Request, draft_id: int):
    form = await _form(request)
    current = runtime(request)
    if current.commands.email_service is None:
        raise ValueError("Email module is disabled")
    current.commands.email_service.edit_draft_suggestion(
        current.actor,
        draft_id,
        subject=str(form.get("subject", "")),
        body_text=str(form.get("body_text", "")),
    )
    return _redirect("/email", "Local draft suggestion updated")


@router.post("/email/drafts/{draft_id}/discard")
async def discard_email_draft(request: Request, draft_id: int):
    form = await _form(request)
    if str(form.get("confirm", "")) != "discard":
        raise ValueError("Draft discard requires explicit confirmation")
    current = runtime(request)
    if current.commands.email_service is None:
        raise ValueError("Email module is disabled")
    current.commands.email_service.discard_draft_suggestion(current.actor, draft_id)
    return _redirect("/email", "Local draft suggestion discarded")


@router.post("/knowledge/upload")
async def upload_knowledge_document(request: Request):
    form = await _form(request)
    current = runtime(request)
    service = current.commands.knowledge_service
    if service is None:
        raise ValueError("Knowledge module is disabled")
    upload = form.get("file")
    if not isinstance(upload, UploadFile) or not upload.filename:
        raise ValueError("A supported local document is required")
    filename = Path(upload.filename).name
    suffix = Path(filename).suffix.casefold()
    if suffix not in {".txt", ".md"}:
        raise ValueError("Knowledge upload supports only .txt and .md files")
    content = await upload.read(service.config.max_file_size_bytes + 1)
    if len(content) > service.config.max_file_size_bytes:
        raise ValueError("Knowledge upload exceeds the configured size limit")
    with TemporaryDirectory(prefix="mops-upload-") as directory:
        path = Path(directory) / filename
        path.write_bytes(content)
        service.ingest_file(
            current.actor,
            path,
            document_type=str(form.get("document_type", "other")),
            title=str(form.get("title", "")).strip() or None,
        )
    return _redirect("/knowledge?view=documents", "Document ingested explicitly")


@router.post("/knowledge/reindex")
async def reindex_knowledge(request: Request):
    form = await _form(request)
    current = runtime(request)
    if current.commands.knowledge_service is None:
        raise ValueError("Knowledge module is disabled")
    raw_id = str(form.get("document_id", "")).strip()
    current.commands.knowledge_service.reindex(
        current.actor, None if not raw_id else int(raw_id)
    )
    return _redirect("/knowledge?view=documents", "Knowledge index refreshed")


@router.post("/knowledge/documents/{document_id}/deactivate")
async def deactivate_knowledge_document(request: Request, document_id: int):
    form = await _form(request)
    if str(form.get("confirm", "")) != "deactivate":
        raise ValueError("Document deactivation requires explicit confirmation")
    current = runtime(request)
    if current.commands.knowledge_service is None:
        raise ValueError("Knowledge module is disabled")
    current.commands.knowledge_service.deactivate_document(current.actor, document_id)
    return _redirect("/knowledge?view=documents", "Document deactivated")
