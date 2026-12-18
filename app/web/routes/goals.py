from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.web.dependencies import page_context, runtime, templates
from app.web.security import require_csrf
from app.web.presentation import report_block
from .life_roadmap import roadmap_context
from .milestone_tasks import roadmap_task_progress

router = APIRouter()


@router.get("/goals")
async def goals_page(request: Request):
    plan = request.app.state.personal_plan
    content, revision = plan.read()
    editors = plan.sections(content)
    sections = tuple(report_block(f"**{editor.title}**\n{editor.body}") for editor in editors)
    section_entries = tuple(zip(sections, editors))
    today = datetime.now(ZoneInfo(runtime(request).settings.timezone)).date()
    roadmap = await run_in_threadpool(roadmap_context, request.app.state.life_roadmap_store, today)
    roadmap["milestone_progress"] = await run_in_threadpool(roadmap_task_progress, request.app.state)
    return templates(request).TemplateResponse(
        request=request, name="goals.html",
        context=page_context(request, page_title="Timeline & Wishlist", sections=sections,
                             section_entries=section_entries,
                             content=content, revision=revision, plan_path=str(plan.path), **roadmap),
    )


@router.post("/goals")
async def save_goals(request: Request):
    form = await request.form()
    require_csrf(request, form.get("csrf_token"))
    request.app.state.personal_plan.save(str(form.get("content", "")), str(form.get("revision", "")))
    return RedirectResponse("/goals?message=Plan+saved#plan-editor", status_code=303)


@router.post("/goals/section")
async def save_goal_section(request: Request):
    form = await request.form()
    require_csrf(request, form.get("csrf_token"))
    try:
        index = int(str(form.get("section_index", "")))
    except ValueError as exc:
        raise ValueError("That plan section is invalid. Reload and try again.") from exc
    request.app.state.personal_plan.update_section(
        index,
        str(form.get("title", "")),
        str(form.get("body", "")),
        str(form.get("revision", "")),
    )
    return RedirectResponse(f"/goals?message=Section+saved#plan-section-{index}", status_code=303)
