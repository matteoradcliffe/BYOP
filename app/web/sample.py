from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from app.application.bootstrap import create_command_service
from app.application.life_roadmap import Milestone, Overview, Phase, RoadmapStore
from app.core.config import AppSettings
from app.integrations.calendar import CalendarEvent, CalendarInfo, CalendarProviderStatus
from app.integrations.gmail import SampleEmailAuthenticator, SampleEmailReader
from app.modules.fitness.config import FitnessConfig, ReferenceFood, WorkoutDefinition
from app.modules.news.config import NewsSettings, Topic, WatchItem
from app.modules.news.models import Article

from .runtime import DashboardRuntime
from app.core.config import PROJECT_ROOT
from app.operations.safety import require_isolated_database


def seed_sample_life_roadmap(store: RoadmapStore) -> None:
    year = datetime.now(UTC).year
    store.seed(
        Overview("Friends and family\nLearning", "Build skills and mentor others.", None),
        (
            Phase(1, "Explore new work", year, year + 2, 25, 27, "Make time for learning every week."),
            Phase(2, "Build something together", year + 3, None, 28, None, "Leave room to travel."),
        ),
        (
            Milestone(0, 1, "Finish a short course", "career", "confirmed", "", "", True),
            Milestone(0, 1, "Present a project", "career", "active", str(year + 1), "", False),
            Milestone(0, 2, "Plan a family trip", "travel", "aspiration", "", "", False),
        ),
    )


class SampleCalendarAuthenticator:
    provider = "sample"

    def status(self) -> CalendarProviderStatus:
        return CalendarProviderStatus("sample", True, True, "Offline sample calendar.")

    def authorize(self) -> CalendarProviderStatus:
        return self.status()


class SampleCalendarReader:
    def __init__(self, events: tuple[CalendarEvent, ...]) -> None:
        self.events = events

    def list_calendars(self) -> tuple[CalendarInfo, ...]:
        return (
            CalendarInfo(
                "sample-primary",
                "Synthetic Calendar",
                primary=True,
                selected=True,
                source="sample",
            ),
        )

    def get_events(self, start: datetime, end: datetime, calendar_ids=None):
        del calendar_ids
        return tuple(
            event
            for event in self.events
            if event.starts_at is not None
            and event.ends_at is not None
            and event.starts_at < end
            and start < event.ends_at
        )


def create_sample_dashboard_runtime(
    *, clock=None
) -> DashboardRuntime:
    now = (clock or (lambda: datetime.now(UTC)))().astimezone(UTC)
    temporary = TemporaryDirectory(prefix="personal-ops-dashboard-")
    root = Path(temporary.name)
    modules = {
        "news": True,
        "career": True,
        "school": True,
        "email": True,
        "knowledge": True,
        "intelligence": True,
        "shpe": True,
        "fitness": True,
        "calendar": True,
    }
    settings = AppSettings(
        timezone="America/New_York",
        database_path=root / "sample-dashboard.db",
        modules=modules,
        calendar_provider="sample",
        calendar_selected_calendars=("sample-primary",),
        email_provider="sample",
        google_calendar_credentials_path=root / "not-used-calendar-credentials.json",
        google_calendar_token_path=root / "not-used-calendar-token.json",
        gmail_credentials_path=root / "not-used-gmail-credentials.json",
        gmail_token_path=root / "not-used-gmail-token.json",
    )
    require_isolated_database(settings.database_path, PROJECT_ROOT / "data" / "personal_ops.db")
    local = now.astimezone(__import__("zoneinfo").ZoneInfo(settings.timezone))
    calendar_events = (
        CalendarEvent(
            "sample-class",
            "sample-primary",
            "Synthetic security class",
            calendar_name="Synthetic Calendar",
            starts_at=local.replace(hour=10, minute=0, second=0, microsecond=0),
            ends_at=local.replace(hour=11, minute=15, second=0, microsecond=0),
            location="Sample Lab",
            source="sample",
        ),
        CalendarEvent(
            "sample-planning",
            "sample-primary",
            "Synthetic SHPE planning session",
            calendar_name="Synthetic Calendar",
            starts_at=local.replace(hour=16, minute=0, second=0, microsecond=0),
            ends_at=local.replace(hour=17, minute=0, second=0, microsecond=0),
            location="Sample Room",
            source="sample",
        ),
    )
    fitness_config = _fitness_config(local.weekday())
    commands = create_command_service(
        NewsSettings(timezone=settings.timezone, database_path=settings.database_path),
        app_settings=settings,
        watchlist=[WatchItem("EXM", "Example Systems", "synthetic")],
        topics=[
            Topic("technology", ("technology", "cybersecurity"), "technology"),
            Topic("world-affairs", ("diplomacy", "world"), "world"),
        ],
        fitness_config=fitness_config,
        calendar_reader=SampleCalendarReader(calendar_events),
        calendar_authenticator=SampleCalendarAuthenticator(),
        email_reader=SampleEmailReader(clock=lambda: now),
        email_authenticator=SampleEmailAuthenticator(),
        clock=lambda: now,
    )
    runtime = DashboardRuntime(commands, settings, True, temporary)
    try:
        _seed(runtime, now)
    except Exception:
        runtime.close()
        raise
    return runtime


def _seed(runtime: DashboardRuntime, now: datetime) -> None:
    actor = runtime.actor
    commands = runtime.commands
    commands.news_service.database.insert_article(
        Article(
            headline="Synthetic cybersecurity resilience update",
            source="Example Offline News",
            url="https://example.test/news/resilience",
            published_at=now - timedelta(hours=2),
            description="A fictional organization published an offline resilience update.",
            summary="Synthetic systems improved recovery testing and audit visibility.",
            why_matters="High-relevance synthetic technology fixture.",
            related_tickers=["EXM"],
            related_topics=["technology"],
            category="technology",
            importance=5,
        ),
        "sample-dashboard-resilience",
    )
    career = commands.career_service
    opportunity = career.create_opportunity(
        actor,
        company="Example Security Labs",
        role_title="Synthetic Security Intern",
        opportunity_type="internship",
        source="Offline dashboard fixture",
    )
    application = career.start_application(
        actor,
        opportunity.id,
        next_action="Reply to Example Security Labs recruiter",
        next_action_due_at=now + timedelta(hours=4),
    )
    career.schedule_interview(
        actor,
        application.id,
        interview_type="technical",
        scheduled_at=now + timedelta(days=1),
        duration_minutes=45,
        preparation_notes="Prepare project examples from cited synthetic evidence.",
    )
    career.create_followup(
        actor,
        title="Reply to Example Security Labs recruiter",
        due_at=now + timedelta(hours=4),
        application_id=application.id,
    )
    school = commands.school_service
    course = school.create_course(
        actor, code="SYN-401", name="Synthetic Security Engineering", term="Sample Term"
    )
    school.create_assignment(
        actor,
        course_id=course.id,
        title="Submit synthetic security lab",
        due_at=now + timedelta(hours=9),
        priority="urgent",
        estimated_minutes=180,
    )
    school.create_exam(
        actor,
        course_id=course.id,
        title="Synthetic systems exam",
        exam_at=now + timedelta(days=5),
        importance=4,
    )
    shpe = commands.shpe_service
    event = shpe.create_event(
        actor,
        name="Synthetic SHPE workshop",
        starts_at=now + timedelta(days=2),
        ends_at=now + timedelta(days=2, hours=2),
        event_type="workshop",
        location="Sample Hall",
    )
    shpe.create_task(
        actor,
        title="Confirm synthetic workshop speaker",
        event_id=event.id,
        due_at=now + timedelta(days=1),
        priority="high",
    )
    commands.fitness_service.log_manual_meal(
        actor,
        description="Synthetic breakfast",
        protein_g=30,
        carbs_g=40,
        fat_g=12,
        calories=390,
    )
    commands.knowledge_service.ingest_fixture(
        actor,
        (
            "# Synthetic Security Project\n\n"
            "Designed a deterministic incident triage workflow and tested recovery "
            "with a fictional team. Documented architecture decisions and audit evidence."
        ),
        title="Synthetic Security Project",
        document_type="project",
        source_reference="fixture://dashboard/security-project",
    )
    commands.email_service.sync(actor)
    commands.email_service.sync_starred(actor)


def _fitness_config(weekday: int) -> FitnessConfig:
    food = ReferenceFood(
        key="sample_food",
        display_name="Sample food",
        aliases=("sample",),
        reference_amount=100,
        reference_unit="g",
        calories=100,
        protein_g=20,
        carbs_g=5,
        fat_g=2,
        unit_multipliers={"g": 0.01},
    )
    return FitnessConfig(
        protein_target_grams=150,
        nutrition_rules=("Keep nutrition language neutral and evidence-based.",),
        workout_definitions={
            "sample_strength": WorkoutDefinition("Synthetic Strength", "strength")
        },
        workout_schedule={weekday: "sample_strength"},
        reference_foods={"sample_food": food},
    )


__all__ = ["create_sample_dashboard_runtime"]
