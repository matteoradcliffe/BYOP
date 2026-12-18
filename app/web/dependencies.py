from __future__ import annotations

from datetime import datetime
import os
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.templating import Jinja2Templates

from .dashboard_layout import home_card_order, navigation_items
from .runtime import DashboardRuntime
from .security import csrf_token


def runtime(request: Request) -> DashboardRuntime:
    return request.app.state.dashboard_runtime


def dashboard_now(request: Request) -> datetime:
    current = runtime(request)
    zone = ZoneInfo(current.settings.timezone)
    calendar = current.commands.calendar_service
    return calendar.current_time().astimezone(zone) if calendar is not None else datetime.now(zone)


def templates(request: Request) -> Jinja2Templates:
    return request.app.state.templates


def layout_visibility(request: Request) -> tuple[frozenset[str], bool]:
    return runtime(request).enabled_modules, bool(getattr(request.app.state, "shpe_calendar_enabled", False))


def todo_link_context(request: Request, kind: str) -> dict[str, object]:
    todos = request.app.state.personal_todos.list()
    existing = {todo.todo_id for todo in todos}
    linked = {
        item.key: item.todo_id for item in request.app.state.todo_connections.list()
        if item.kind == kind and item.todo_id in existing
    }
    return {"link_todos": todos, "linked_todos": linked}


def page_context(request: Request, **values: object) -> dict[str, object]:
    current_runtime = runtime(request)
    enabled_modules, shpe_calendar_enabled = layout_visibility(request)
    profile_store = request.app.state.profile_store
    layout = profile_store.read_layout()
    calendar_monitor = getattr(request.app.state, "calendar_reconnect", None)
    context: dict[str, object] = {
        "request": request,
        "csrf_token": csrf_token(request),
        "enabled_modules": enabled_modules,
        "shpe_calendar_enabled": shpe_calendar_enabled,
        "sample_mode": current_runtime.sample_mode,
        "profile": profile_store.get(),
        "nav_items": navigation_items(layout.nav_order, enabled_modules, shpe_calendar_enabled),
        "home_card_order": home_card_order(layout.home_order),
        "current_path": request.url.path,
        "calendar_editor_available": getattr(request.app.state, "calendar_writer", None) is not None,
        "calendar_monitor_enabled": calendar_monitor is not None,
        "calendar_grants_to_reconnect": calendar_monitor.reconnect if calendar_monitor else (),
        "calendar_uses_windows_config": calendar_monitor.standard_windows_config if calendar_monitor else False,
        "calendar_reconnect_python": r".\.venv\Scripts\python.exe" if os.name == "nt" else "python",
        "message": request.query_params.get("message", ""),
        "error": request.query_params.get("error", ""),
    }
    context.update(values)
    return context


__all__ = ["dashboard_now", "layout_visibility", "page_context", "runtime", "templates", "todo_link_context"]
