from __future__ import annotations

import hmac
from urllib.parse import unquote

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse

from app.web.auth import DashboardAuthConfig
from app.web.security import require_csrf


router = APIRouter()


def _auth(request: Request) -> DashboardAuthConfig:
    return request.app.state.dashboard_auth


def _login_form(request: Request, next_path: str, error: str, retry_after: int | None = None):
    auth = _auth(request)
    existing_token = request.cookies.get(auth.login_csrf_cookie)
    token = (
        existing_token
        if auth.login_token_is_valid(existing_token)
        else auth.issue_login_token()
    )
    response = request.app.state.templates.TemplateResponse(
        request=request,
        name="login.html",
        context={
            "request": request,
            "login_csrf": token,
            "error": error,
            "next_path": next_path,
            "sample_mode": request.app.state.dashboard_runtime.sample_mode,
        },
        status_code=429 if retry_after is not None else 200,
        headers={"Retry-After": str(retry_after)} if retry_after is not None else None,
    )
    response.set_cookie(
        auth.login_csrf_cookie,
        token,
        httponly=True,
        samesite="strict",
        secure=auth.secure_cookie or request.url.scheme == "https",
        max_age=600,
        path="/login",
    )
    return response


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    auth = _auth(request)
    if auth.read_session(request.cookies.get(auth.session_cookie)) is not None:
        return RedirectResponse("/", status_code=303)
    return _login_form(request, request.query_params.get("next", "/"), request.query_params.get("error", ""))


@router.post("/login")
async def login(request: Request):
    auth = _auth(request)
    form = await request.form()
    submitted_csrf = str(form.get("csrf_token", ""))
    cookie_csrf = request.cookies.get(auth.login_csrf_cookie, "")
    if (
        not cookie_csrf
        or not submitted_csrf.isascii()
        or not cookie_csrf.isascii()
        or not hmac.compare_digest(submitted_csrf, cookie_csrf)
        or not auth.login_token_is_valid(submitted_csrf)
    ):
        return RedirectResponse("/login?error=Invalid+login+request", status_code=303)
    target = str(form.get("next", "/"))
    decoded = unquote(target.split("?", 1)[0])
    if (not decoded.startswith("/") or decoded.startswith("//")
            or "\\" in decoded or any(ord(char) < 32 for char in decoded)):
        target = "/"
    cooldown = request.app.state.dashboard_login_cooldown
    authenticated, retry_after = await run_in_threadpool(
        cooldown.attempt, str(form.get("password", "")), auth.password_matches,
    )
    if retry_after is not None:
        seconds = "second" if retry_after == 1 else "seconds"
        return _login_form(request, target, f"Too many failed sign-in attempts. Try again in {retry_after} {seconds}.", retry_after)
    if not authenticated:
        return RedirectResponse("/login?error=Invalid+credentials", status_code=303)
    response = RedirectResponse(target, status_code=303)
    response.set_cookie(
        auth.session_cookie,
        auth.issue_session(),
        httponly=True,
        samesite="strict",
        secure=auth.secure_cookie or request.url.scheme == "https",
        max_age=auth.session_ttl_seconds,
        path="/",
    )
    response.delete_cookie(auth.login_csrf_cookie, path="/login")
    return response


@router.post("/logout")
async def logout(request: Request):
    auth = _auth(request)
    form = await request.form()
    require_csrf(request, form.get("csrf_token"))
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(auth.session_cookie, path="/")
    return response
