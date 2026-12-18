from __future__ import annotations

import hmac
from urllib.parse import quote

from fastapi import HTTPException, Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import RedirectResponse, Response

from .auth import DashboardAuthConfig


PUBLIC_PATHS = frozenset({"/health", "/login"})


class DashboardSecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        authenticated_page = (
            request.method == "GET"
            and response.status_code == 200
            and getattr(request.state, "dashboard_session", None) is not None
        )
        diary_page = authenticated_page and request.url.path == "/diary"
        home_page = authenticated_page and request.url.path == "/"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; base-uri 'self'; connect-src 'self'; "
            "font-src 'self'; form-action 'self'; frame-ancestors 'none'; "
            "img-src 'self' data:; object-src 'none'; script-src 'self'; "
            "style-src 'self'"
        )
        if diary_page:
            response.headers["Content-Security-Policy"] += "; media-src 'self' blob:"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cache-Control"] = "no-store, max-age=0"
        response.headers["Pragma"] = "no-cache"
        microphone = "self" if diary_page else ""
        geolocation = "self" if home_page else ""
        response.headers["Permissions-Policy"] = f"camera=(), geolocation=({geolocation}), microphone=({microphone})"
        return response


class DashboardAuthenticationMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, auth: DashboardAuthConfig) -> None:
        super().__init__(app)
        self.auth = auth

    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path
        if path in PUBLIC_PATHS or path.startswith("/static/"):
            return await call_next(request)
        session = self.auth.read_session(request.cookies.get(self.auth.session_cookie))
        if session is None:
            if request.method == "GET":
                raw_path = request.scope.get("raw_path", path.encode()).decode("ascii", errors="replace")
                target_path = raw_path if raw_path.startswith("/") else "/"
                query = request.url.query
                target = quote(f"{target_path}?{query}" if query else target_path, safe="/")
                return RedirectResponse(f"/login?next={target}", status_code=303)
            return Response("Authentication required", status_code=401)
        request.state.dashboard_session = session
        return await call_next(request)


class DashboardPhoneAccessMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, hostname: str, login: str) -> None:
        super().__init__(app)
        self.hostname = hostname
        self.login = login.casefold()

    async def dispatch(self, request: Request, call_next) -> Response:
        if request.url.hostname == self.hostname:
            account = request.headers.get("tailscale-user-login", "").casefold()
            if request.url.scheme != "https" or account != self.login:
                return Response("Access requires your Tailscale account over HTTPS.", status_code=403)
        return await call_next(request)


def csrf_token(request: Request) -> str:
    session = getattr(request.state, "dashboard_session", None)
    if session is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return session.csrf_token


def require_csrf(request: Request, submitted: object) -> None:
    expected = csrf_token(request)
    actual = str(submitted or "")
    if not actual.isascii() or not hmac.compare_digest(actual, expected):
        raise HTTPException(status_code=403, detail="CSRF validation failed")


__all__ = [
    "DashboardAuthenticationMiddleware",
    "DashboardSecurityHeadersMiddleware",
    "csrf_token",
    "require_csrf",
]
