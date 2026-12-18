from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.application.profile import (
    ACCENT_OPTIONS,
    AVATAR_FORMATS,
    AVATAR_MEDIA_TYPE,
    MAX_AVATAR_BYTES,
    PROFILE_MOOD_OPTIONS,
    THEME_OPTIONS,
    AvatarTooLarge,
)
from app.web.dependencies import page_context, templates
from app.web.security import require_csrf


router = APIRouter()


@router.get("/profile")
def profile_page(request: Request):
    return templates(request).TemplateResponse(
        request=request,
        name="profile.html",
        context=page_context(
            request,
            page_title="Profile",
            theme_options=THEME_OPTIONS,
            accent_options=ACCENT_OPTIONS,
            profile_mood_options=PROFILE_MOOD_OPTIONS,
        ),
    )


@router.post("/profile")
async def update_profile(request: Request):
    async with request.form(max_files=0, max_fields=4) as form:
        require_csrf(request, form.get("csrf_token"))
        if len(form.multi_items()) != 4 or set(form) != {"csrf_token", "display_name", "theme", "accent"}:
            raise ValueError("Check your profile settings and try again.")
        display_name = str(form.get("display_name", ""))
        theme = str(form.get("theme", ""))
        accent = str(form.get("accent", ""))
    await run_in_threadpool(request.app.state.profile_store.update_preferences, display_name, theme, accent)
    return RedirectResponse("/profile", status_code=303)


@router.post("/profile/mood")
async def set_profile_mood(request: Request):
    async with request.form(max_files=0, max_fields=2) as form:
        require_csrf(request, form.get("csrf_token"))
        if len(form.multi_items()) != 2 or set(form) != {"csrf_token", "mood"}:
            raise ValueError("Choose one mood or No mood.")
        mood = str(form.get("mood", ""))
    await run_in_threadpool(request.app.state.profile_store.set_mood, mood)
    return RedirectResponse("/profile", status_code=303)


@router.get("/profile/avatar")
def profile_avatar(request: Request):
    avatar = request.app.state.profile_store.read_avatar()
    if avatar is None:
        raise HTTPException(404, "No profile photo is saved.")
    return Response(avatar, media_type=AVATAR_MEDIA_TYPE)


@router.post("/profile/avatar", status_code=204)
async def upload_avatar(request: Request):
    require_csrf(request, request.headers.get("X-CSRF-Token"))
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type not in AVATAR_FORMATS:
        raise HTTPException(415, "Choose a JPEG, PNG, or WebP photo.")

    length = request.headers.get("content-length")
    if length is not None:
        if not length.isascii() or not length.isdecimal() or len(length) > 20:
            raise HTTPException(400, "Invalid photo size.")
        if int(length) > MAX_AVATAR_BYTES:
            raise HTTPException(413, "The photo exceeds the 10 MB limit.")

    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_AVATAR_BYTES:
            raise HTTPException(413, "The photo exceeds the 10 MB limit.")
        content.extend(chunk)
    try:
        await run_in_threadpool(request.app.state.profile_store.set_avatar, media_type, bytes(content))
    except AvatarTooLarge as exc:
        raise HTTPException(413, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return Response(status_code=204)


@router.post("/profile/avatar/remove")
async def remove_avatar(request: Request):
    async with request.form() as form:
        require_csrf(request, form.get("csrf_token"))
    await run_in_threadpool(request.app.state.profile_store.remove_avatar)
    return RedirectResponse("/profile", status_code=303)
