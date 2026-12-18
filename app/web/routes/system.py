from __future__ import annotations

from fastapi import APIRouter, Request

from app.application.migrations import APPLICATION_MIGRATIONS
from app.web.dependencies import page_context, runtime, templates
from app.version import application_version
from app.operations.preflight import PreflightService
from fastapi.responses import JSONResponse


router = APIRouter()


@router.get("/system/calendar-connection")
def calendar_connection_status(request: Request) -> dict[str, tuple[str, ...]]:
    monitor = request.app.state.calendar_reconnect
    return {
        "verified": monitor.verified if monitor else (),
        "reconnect": monitor.reconnect if monitor else (),
    }


@router.get("/system/health")
async def system_health(request: Request):
    report = PreflightService(runtime(request).settings).run()
    return JSONResponse({"version": report.version, "overall": report.overall.value, "checks": [{"component": item.component, "check": item.check, "status": item.status.value} for item in report.checks]})


@router.get("/system")
async def system_page(request: Request):
    current = runtime(request)
    commands = current.commands
    report = PreflightService(current.settings).run()
    module_names = (
        "news",
        "calendar",
        "email",
        "career",
        "intelligence",
    )
    modules = tuple(
        {
            "name": name,
            "label": _module_label(name),
            "enabled": name in current.enabled_modules,
            "detail": _module_detail(name, commands),
        }
        for name in module_names
    )
    readiness = tuple(
        {
            "component": item.component,
            "name": _module_label(item.check) if item.component == "Modules" else item.check,
            "status": item.status.value,
            "message": item.message,
        }
        for item in report.checks
        if not (item.component == "Modules" and item.check in {"fitness", "school", "shpe", "knowledge"})
    )
    readiness_groups = tuple(
        {
            "name": component,
            "checks": tuple(item for item in readiness if item["component"] == component),
        }
        for component in ("Core", "Integrations", "Modules")
        if any(item["component"] == component for item in readiness)
    )
    return templates(request).TemplateResponse(
        request=request,
        name="system.html",
        context=page_context(
            request,
            page_title="System",
            application_version=application_version(),
            modules=modules,
            timezone=current.settings.timezone,
            database_label=current.database_label,
            migration_version=max(item.version for item in APPLICATION_MIGRATIONS),
            sample_mode=current.sample_mode,
            safe_settings=_safe_settings(current),
            readiness_groups=readiness_groups,
        ),
    )


def _module_detail(name: str, commands) -> str:
    if name == "calendar" and commands.calendar_provider_status is not None:
        status = commands.calendar_provider_status
        return (
            "Background service for Home, Daily, and reminders"
            if status.credentials_configured
            else "Background calendar service is not configured"
        )
    if name == "email" and commands.email_provider_status is not None:
        status = commands.email_provider_status
        return "Configured" if status.credentials_configured else "Not configured"
    return "Ready" if name in commands.enabled_modules else "Disabled"


def _module_label(name: str) -> str:
    labels = {
        "calendar": "Calendar data",
        "career": "Applications",
        "shpe": "SHPE",
    }
    return labels.get(name, name.title())


def _safe_settings(current) -> tuple[tuple[str, str], ...]:
    commands = current.commands
    values = [
        ("Timezone", current.settings.timezone),
        ("Sample mode", "Yes" if current.sample_mode else "No"),
    ]
    if commands.news_service is not None:
        values.append(("Watchlist items", str(len(commands.news_service.watchlist))))
        values.append(("News topics", str(len(commands.news_service.topics))))
    return tuple(values)
