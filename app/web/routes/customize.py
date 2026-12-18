from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.web.dashboard_layout import HOME_CARDS, reorder_dashboard
from app.web.dependencies import layout_visibility, page_context, templates
from app.web.security import require_csrf


router = APIRouter()


@router.get("/customize")
def customize_page(request: Request):
    return _render_customize(request)


def _render_customize(request: Request, *, error: str = "", status_code: int = 200):
    context = page_context(request, page_title="Customize", error=error)
    context["home_cards"] = tuple(HOME_CARDS[key] for key in context["home_card_order"])
    return templates(request).TemplateResponse(
        request=request, name="customize.html", context=context, status_code=status_code
    )


@router.post("/customize")
async def save_layout(request: Request):
    async with request.form() as form:
        require_csrf(request, form.get("csrf_token"))
        nav_order = tuple(str(value) for value in form.getlist("nav_order"))
        home_order = tuple(str(value) for value in form.getlist("home_order"))
    store = request.app.state.profile_store
    saved = await run_in_threadpool(store.read_layout)
    try:
        layout = reorder_dashboard(saved, nav_order, home_order, *layout_visibility(request))
    except ValueError as exc:
        return await run_in_threadpool(_render_customize, request, error=str(exc), status_code=400)
    await run_in_threadpool(store.save_layout, layout)
    return RedirectResponse("/customize?message=Layout+saved", status_code=303)


@router.post("/customize/reset")
async def reset_layout(request: Request):
    async with request.form() as form:
        require_csrf(request, form.get("csrf_token"))
    await run_in_threadpool(request.app.state.profile_store.reset_layout)
    return RedirectResponse("/customize?message=Layout+reset+to+defaults", status_code=303)
