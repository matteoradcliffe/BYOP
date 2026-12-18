from __future__ import annotations

from calendar import monthrange
from datetime import date
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData

from app.application.life_roadmap import Milestone, Overview, Phase, RoadmapStore
from app.web.security import require_csrf


router = APIRouter(prefix="/goals/roadmap")
_CATEGORY_LABELS = {
    "career": "Career",
    "family": "Family",
    "military": "Military",
    "finance": "Finance",
    "travel": "Travel",
    "entrepreneurship": "Entrepreneurship",
    "personal-development": "Personal Development",
}
_STATUS_LABELS = {
    "confirmed": "Confirmed",
    "active": "Active goal",
    "aspiration": "Future aspiration",
    "conditional": "Conditional opportunity",
}
_TRACKED_STATUSES = {"confirmed", "active"}


def _target_end(target: str) -> date:
    parts = tuple(map(int, target.split("-")))
    if len(parts) == 1:
        return date(parts[0], 12, 31)
    if len(parts) == 2:
        year, month = parts
        return date(year, month, monthrange(year, month)[1])
    return date(*parts)


def roadmap_context(store: RoadmapStore, today: date) -> dict[str, object]:
    overview, phases, milestones = store.read()
    groups: dict[int, list[Milestone]] = {phase.id: [] for phase in phases}
    for milestone in milestones:
        groups[milestone.phase_id].append(milestone)
    progress = {}
    for phase_id, items in groups.items():
        tracked = [item for item in items if item.status in _TRACKED_STATUSES]
        progress[phase_id] = (sum(item.completed for item in tracked), len(tracked))

    automatic_phase = next(
        (phase.id for phase in reversed(phases)
         if phase.start_year <= today.year and (phase.end_year is None or today.year <= phase.end_year)),
        None,
    )
    next_phase = next((phase.id for phase in phases if phase.start_year > today.year), None)
    upcoming = sorted(
        (item for item in milestones if item.target and not item.completed
         and item.status in _TRACKED_STATUSES and _target_end(item.target) >= today),
        key=lambda item: (item.target, item.id),
    )[:5]
    return {
        "roadmap_overview": overview,
        "roadmap_phases": phases,
        "roadmap_groups": groups,
        "roadmap_progress": progress,
        "roadmap_current_id": overview.current_phase_id or automatic_phase,
        "roadmap_next_id": next_phase,
        "roadmap_upcoming": upcoming,
        "roadmap_category_labels": _CATEGORY_LABELS,
        "roadmap_status_labels": _STATUS_LABELS,
    }


async def _form(request: Request) -> FormData:
    async with request.form(max_files=0, max_fields=12) as form:
        require_csrf(request, form.get("csrf_token"))
    return form


def _text(form: FormData, name: str) -> str:
    value = form.get(name)
    if not isinstance(value, str):
        raise ValueError("Some roadmap fields are missing. Reload the plan and try again.")
    return value.strip()


def _number(form: FormData, name: str) -> int:
    value = _text(form, name)
    if not value.isascii() or not value.isdecimal() or len(value) > 18:
        raise ValueError(f"Enter a valid {name.replace('_', ' ')}.")
    return int(value)


def _optional_number(form: FormData, name: str) -> int | None:
    return _number(form, name) if _text(form, name) else None


def _redirect(message: str, anchor: str = "life-roadmap") -> RedirectResponse:
    return RedirectResponse(f"/goals?{urlencode({'message': message})}#{anchor}", status_code=303)


@router.post("/overview")
async def update_overview(request: Request) -> RedirectResponse:
    form = await _form(request)
    overview = Overview(
        core_priorities=_text(form, "core_priorities"),
        career_preferences=_text(form, "career_preferences"),
        current_phase_id=_optional_number(form, "current_phase_id"),
        revision=_number(form, "revision"),
    )
    await run_in_threadpool(request.app.state.life_roadmap_store.update_overview, overview)
    return _redirect("Roadmap overview saved")


@router.post("/phases/{phase_id}")
async def update_phase(request: Request, phase_id: int) -> RedirectResponse:
    form = await _form(request)
    phase = Phase(
        id=phase_id,
        title=_text(form, "title"),
        start_year=_number(form, "start_year"),
        end_year=_optional_number(form, "end_year"),
        age_start=_number(form, "age_start"),
        age_end=_optional_number(form, "age_end"),
        notes=_text(form, "notes"),
        revision=_number(form, "revision"),
    )
    await run_in_threadpool(request.app.state.life_roadmap_store.update_phase, phase)
    return _redirect("Phase saved", f"life-phase-{phase_id}")


def _milestone(form: FormData, phase_id: int, milestone_id: int = 0) -> Milestone:
    return Milestone(
        id=milestone_id,
        phase_id=phase_id,
        title=_text(form, "title"),
        category=_text(form, "category"),
        status=_text(form, "status"),
        target=_text(form, "target"),
        notes=_text(form, "notes"),
        completed=False,
        revision=_number(form, "revision") if milestone_id else 0,
    )


@router.post("/phases/{phase_id}/milestones")
async def add_milestone(request: Request, phase_id: int) -> RedirectResponse:
    form = await _form(request)
    milestone = _milestone(form, phase_id)
    new_id = await run_in_threadpool(request.app.state.life_roadmap_store.add_milestone, milestone)
    return _redirect("Milestone added", f"life-milestone-{new_id}")


@router.post("/milestones/{milestone_id}")
async def edit_milestone(request: Request, milestone_id: int) -> RedirectResponse:
    form = await _form(request)
    milestone = _milestone(form, _number(form, "phase_id"), milestone_id)
    await run_in_threadpool(request.app.state.life_roadmap_store.update_milestone, milestone)
    return _redirect("Milestone saved", f"life-milestone-{milestone_id}")


@router.post("/milestones/{milestone_id}/complete")
async def complete_milestone(request: Request, milestone_id: int) -> RedirectResponse:
    form = await _form(request)
    value = _text(form, "completed")
    if value not in {"0", "1"}:
        raise ValueError("Choose whether the milestone is complete.")
    completed = value == "1"
    await run_in_threadpool(
        request.app.state.life_roadmap_store.set_completed, milestone_id, _number(form, "revision"), completed,
    )
    return _redirect("Milestone completed" if completed else "Milestone reopened", f"life-milestone-{milestone_id}")


@router.post("/milestones/{milestone_id}/delete")
async def delete_milestone(request: Request, milestone_id: int) -> RedirectResponse:
    form = await _form(request)
    phase_id = await run_in_threadpool(
        request.app.state.life_roadmap_store.delete_milestone, milestone_id, _number(form, "revision"),
    )
    return _redirect("Milestone removed", f"life-phase-{phase_id}")
