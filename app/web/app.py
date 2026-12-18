from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .auth import DashboardAuthConfig, DashboardLoginCooldown
from .calendar_reconnect import calendar_reconnect_monitor
from .routes import auth_router, home_router, modules_router, mutations_router, system_router
from .runtime import DashboardRuntime
from .security import (
    DashboardAuthenticationMiddleware,
    DashboardPhoneAccessMiddleware,
    DashboardSecurityHeadersMiddleware,
)
from app.application.personal_plan import PersonalPlan, personal_plan_path
from app.application.personal_library import PersonalLibrary
from app.application.personal_todos import PersonalTodoStore
from app.application.budget import BudgetStore, private_budget_path
from app.application.background_reminders import BackgroundReminderStore
from app.application.todo_connections import TodoConnections, private_connections_path
from app.application.focus_history import FocusHistory, private_focus_path
from app.application.habits import HabitStore
from app.application.life_roadmap import RoadmapStore, private_life_roadmap_path
from app.application.profile import ProfileStore, private_profile_path
from app.application.diary_transcription import LocalDiaryTranscriber, diary_model_path
from app.application.voice_diary import VoiceDiary, private_diary_path
from app.application.club_calendars import ClubCalendars, club_calendar_enabled
from app.application.career_sheet_worker import run_sheet_worker
from app.integrations.weather import OpenMeteoWeather
from app.operations.backup_status import BackupStatusStore, backup_status_path
from .routes.backup_status import router as backup_status_router
from .routes.analytics import router as analytics_router
from .routes.customize import router as customize_router
from .routes.diary import router as diary_router
from .routes.goals import router as goals_router
from .routes.personal import router as personal_router
from .routes.profile import router as profile_router
from .routes.weather import router as weather_router
from .routes.budget import router as budget_router
from .routes.calendar import router as calendar_router
from .routes.calendar_editor import router as calendar_editor_router
from .routes.connections import router as connections_router
from .routes.focus import router as focus_router
from .routes.focus_now import router as focus_now_router
from .routes.habits import router as habits_router
from .routes.quick_add import router as quick_add_router
from .routes.reminders import router as reminders_router
from .routes.today_priorities import router as today_priorities_router
from .routes.todo_steps import router as todo_steps_router
from .routes.jump_to import router as jump_to_router
from .routes.weekly_review import router as weekly_review_router
from .routes.week_planner import router as week_planner_router
from .routes.life_roadmap import router as life_roadmap_router
from .routes.milestone_tasks import router as milestone_tasks_router


LOGGER = logging.getLogger(__name__)
WEB_ROOT = Path(__file__).resolve().parent


def create_dashboard_app(
    runtime: DashboardRuntime,
    auth: DashboardAuthConfig,
    *,
    allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost", "testserver"),
    phone_access: tuple[str, str] | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        tasks: list[asyncio.Task] = []
        app.state.shpe_calendar_enabled = (
            not runtime.sample_mode and club_calendar_enabled()
        )
        if app.state.shpe_calendar_enabled:
            clubs = ClubCalendars(
                os.getenv("PERSONAL_OPS_OWNER_DISCORD_ID", ""),
                getattr(runtime.commands, "calendar_service", None),
                runtime.settings,
            )
            app.state.club_calendars = clubs
            tasks.append(asyncio.create_task(clubs.worker()))
        if not runtime.sample_mode:
            tasks.append(
                asyncio.create_task(
                    run_sheet_worker(getattr(runtime.commands, "career_service", None))
                )
            )
        if app.state.calendar_reconnect is not None:
            tasks.append(asyncio.create_task(app.state.calendar_reconnect.worker()))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    app = FastAPI(
        title="Personal Ops",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.dashboard_runtime = runtime
    app.state.dashboard_auth = auth
    app.state.dashboard_login_cooldown = DashboardLoginCooldown()
    app.state.backup_status = BackupStatusStore(
        Path(runtime.settings.database_path).parent / "backup-status.sqlite3"
        if runtime.sample_mode else backup_status_path()
    )
    plan_path = (Path(runtime.settings.database_path).parent / "sample-personal-plan.md"
                 if runtime.sample_mode else personal_plan_path())
    app.state.personal_plan = PersonalPlan(plan_path)
    app.state.personal_library = PersonalLibrary(
        Path(runtime.settings.database_path).parent / (
            "sample-personal-library.json" if runtime.sample_mode else "personal-library.json"
        )
    )
    app.state.personal_todos = PersonalTodoStore(
        Path(runtime.settings.database_path).parent / (
            "sample-personal-todos.json" if runtime.sample_mode else "personal-todos.json"
        ), runtime.settings.timezone
    )
    diary_path = (
        Path(runtime.settings.database_path).parent / "sample-voice-diary.sqlite3"
        if runtime.sample_mode
        else private_diary_path()
    )
    app.state.voice_diary = VoiceDiary(diary_path, runtime.settings.timezone)
    app.state.diary_transcriber = (
        None if runtime.sample_mode else LocalDiaryTranscriber(diary_model_path())
    )
    profile_path = (
        Path(runtime.settings.database_path).parent / "sample-profile.sqlite3"
        if runtime.sample_mode
        else private_profile_path()
    )
    app.state.profile_store = ProfileStore(profile_path, runtime.settings.timezone)
    app.state.habit_store = HabitStore(profile_path)
    app.state.background_reminders = BackgroundReminderStore(profile_path)
    app.state.weather_provider = None if runtime.sample_mode or runtime.settings.offline else OpenMeteoWeather()
    budget_path = (
        Path(runtime.settings.database_path).parent / "sample-budget.sqlite3"
        if runtime.sample_mode
        else private_budget_path()
    )
    app.state.budget_store = BudgetStore(budget_path)
    connections_path = (
        Path(runtime.settings.database_path).parent / "sample-connections.sqlite3"
        if runtime.sample_mode
        else private_connections_path()
    )
    app.state.todo_connections = TodoConnections(connections_path)
    focus_path = (
        Path(runtime.settings.database_path).parent / "sample-focus-history.sqlite3"
        if runtime.sample_mode
        else private_focus_path()
    )
    app.state.focus_history = FocusHistory(focus_path)
    app.state.calendar_writer = None
    settings = runtime.settings
    if (
        not runtime.sample_mode and not settings.offline
        and settings.module_enabled("calendar") and settings.calendar_provider == "google"
    ):
        from app.integrations.calendar.google_write import GoogleCalendarWriter

        app.state.calendar_writer = GoogleCalendarWriter(
            settings.google_calendar_credentials_path, settings.google_calendar_token_path, settings.timezone,
        )
    app.state.calendar_reconnect = calendar_reconnect_monitor(runtime, app.state.calendar_writer)
    roadmap_path = (
        Path(runtime.settings.database_path).parent / "sample-life-roadmap.sqlite3"
        if runtime.sample_mode
        else private_life_roadmap_path()
    )
    app.state.life_roadmap_store = RoadmapStore(roadmap_path)
    if runtime.sample_mode:
        from .sample import seed_sample_life_roadmap

        seed_sample_life_roadmap(app.state.life_roadmap_store)
    app.state.templates = Jinja2Templates(directory=WEB_ROOT / "templates")
    app.mount("/static", StaticFiles(directory=WEB_ROOT / "static"), name="static")
    app.add_middleware(DashboardAuthenticationMiddleware, auth=auth)
    if phone_access is not None:
        hostname, login = phone_access
        app.add_middleware(DashboardPhoneAccessMiddleware, hostname=hostname, login=login)
    app.add_middleware(DashboardSecurityHeadersMiddleware)
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=list(allowed_hosts),
    )
    app.include_router(auth_router)
    app.include_router(home_router)
    app.include_router(modules_router)
    app.include_router(mutations_router)
    app.include_router(system_router)
    app.include_router(goals_router)
    app.include_router(life_roadmap_router)
    app.include_router(milestone_tasks_router)
    app.include_router(personal_router)
    app.include_router(diary_router)
    app.include_router(profile_router)
    app.include_router(customize_router)
    app.include_router(weather_router)
    app.include_router(budget_router)
    app.include_router(calendar_router)
    app.include_router(calendar_editor_router)
    app.include_router(connections_router)
    app.include_router(focus_router)
    app.include_router(focus_now_router)
    app.include_router(habits_router)
    app.include_router(backup_status_router)
    app.include_router(analytics_router)
    app.include_router(quick_add_router)
    app.include_router(reminders_router)
    app.include_router(today_priorities_router)
    app.include_router(todo_steps_router)
    app.include_router(jump_to_router)
    app.include_router(weekly_review_router)
    app.include_router(week_planner_router)

    @app.get("/health", include_in_schema=False)
    async def health() -> JSONResponse:
        return JSONResponse({"status": "ok"})

    @app.exception_handler(ValueError)
    async def validation_error(request: Request, exc: ValueError):
        LOGGER.info("Dashboard validation rejected: %s", type(exc).__name__)
        return app.state.templates.TemplateResponse(
            request=request,
            name="error.html",
            context={"request": request, "status": 400, "message": str(exc)},
            status_code=400,
        )

    @app.exception_handler(LookupError)
    async def not_found(request: Request, exc: LookupError):
        LOGGER.info("Dashboard record not found: %s", type(exc).__name__)
        return app.state.templates.TemplateResponse(
            request=request,
            name="error.html",
            context={"request": request, "status": 404, "message": "Record not found."},
            status_code=404,
        )

    @app.exception_handler(Exception)
    async def internal_error(request: Request, exc: Exception):
        LOGGER.exception("Dashboard request failed: %s", type(exc).__name__)
        return app.state.templates.TemplateResponse(
            request=request,
            name="error.html",
            context={
                "request": request,
                "status": 500,
                "message": "This view is temporarily unavailable.",
            },
            status_code=500,
        )

    return app


__all__ = ["create_dashboard_app"]
