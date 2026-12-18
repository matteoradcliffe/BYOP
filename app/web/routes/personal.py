from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from app.application.personal_library import PLATFORMS, STATUSES, video_url
from app.web.dependencies import page_context, templates
from app.web.presentation import safe_external_url
from app.web.security import require_csrf


router = APIRouter()
VIEWS = ("workouts", "skincare", "content")


@router.get("/personal")
async def personal_page(request: Request, view: str = "workouts", q: str = ""):
    if view not in VIEWS:
        raise ValueError("Choose Workouts, Skincare, or Content.")
    data, revision = request.app.state.personal_library.read()
    data["sources"] = {key: {**source, "url": safe_external_url(source.get("url", ""))}
                       for key, source in data["sources"].items()}
    profiles = data.get("professional_profiles", {})
    if not isinstance(profiles, dict):
        profiles = {}
    professional_links = tuple(
        {"label": label, "url": url}
        for key, label in (("linkedin", "LinkedIn profile"), ("github", "GitHub projects"))
        if (url := safe_external_url(profiles.get(key, "")))
    )
    videos = []
    for item in data["videos"]:
        try:
            safe_url = video_url(item["url"])
        except ValueError:
            safe_url = ""
        if q.casefold().strip() in item["title"].casefold():
            videos.append({**item, "url": safe_url})
    return templates(request).TemplateResponse(
        request=request, name="personal.html",
        context=page_context(request, page_title="Personal", active_view=view,
                             library=data, revision=revision, videos=videos, query=q,
                             professional_links=professional_links,
                             platforms=PLATFORMS, statuses=STATUSES),
    )


@router.post("/personal/save")
async def save_personal(request: Request):
    form = await request.form()
    require_csrf(request, form.get("csrf_token"))
    action = str(form.get("action", ""))
    values = {key: str(form.get(key, "")) for key in
              ("id", "collection", "title", "lines", "url", "status", "notes")}
    values["platforms"] = [str(value) for value in form.getlist("platforms")]
    request.app.state.personal_library.update(action, values, str(form.get("revision", "")))
    view = values["collection"] if action == "routine" else "content"
    return RedirectResponse(f"/personal?view={view}&message=Saved", status_code=303)
