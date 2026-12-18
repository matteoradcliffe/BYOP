from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
import os

from app.core.actors import OwnerAuthorizationPolicy
from app.core.config import AppSettings
from app.core.morning import MorningAggregator
from app.integrations.calendar import (
    CalendarAuthenticator,
    CalendarProviderStatus,
    CalendarReader,
    GoogleCalendarAuthenticator,
    GoogleCalendarReader,
)
from app.integrations.email import (
    EmailAuthenticator,
    EmailProviderStatus,
    EmailReader,
)
from app.integrations.gmail import GoogleGmailAuthenticator, GoogleGmailReader
from app.modules.career.config import CareerConfig, load_career_config
from app.modules.career.morning import CareerMorningContributor
from app.modules.career.repository import CareerRepository
from app.modules.career.service import CareerApplicationService
from app.modules.fitness.config import FitnessConfig, load_fitness_config
from app.modules.fitness.estimator import NutritionEstimator, SimpleNutritionEstimator
from app.modules.fitness.morning import FitnessMorningContributor
from app.modules.fitness.repository import FitnessRepository
from app.modules.fitness.service import FitnessApplicationService
from app.modules.knowledge.chunking import DeterministicChunker
from app.modules.knowledge.config import KnowledgeConfig, load_knowledge_config
from app.modules.knowledge.embeddings import (
    DeterministicLocalEmbeddingProvider,
    EmbeddingProvider,
)
from app.modules.knowledge.ingestion import KnowledgeIngestor
from app.modules.knowledge.repository import KnowledgeRepository
from app.modules.knowledge.retrieval import KnowledgeRetriever
from app.modules.knowledge.service import KnowledgeApplicationService
from app.modules.email.config import EmailConfig, load_email_config
from app.modules.email.repository import EmailRepository
from app.modules.email.starred import OpenAIStarredSummarizer
from app.modules.news.config import (
    NewsSettings,
    Topic,
    WatchItem,
    load_topics,
    load_watchlist,
)
from app.modules.news.database import NewsDatabase
from app.modules.news.morning import NewsMorningContributor
from app.modules.news.queries import NewsQueryService
from app.modules.school.config import SchoolConfig, load_school_config
from app.modules.school.morning import SchoolMorningContributor
from app.modules.school.repository import SchoolRepository
from app.modules.school.service import SchoolApplicationService
from app.modules.shpe.config import SHPEConfig, load_shpe_config
from app.modules.shpe.morning import SHPEMorningContributor
from app.modules.shpe.repository import ShpeRepository
from app.modules.shpe.service import SHPEApplicationService
from app.operations.offline import OfflineCalendarProvider, OfflineEmailProvider

from .calendar import (
    CalendarApplicationService,
    CalendarMorningContributor,
    SHPECalendarConflictEnricher,
)
from .career_calendar import CareerCalendarConflictEnricher
from .knowledge_career import CareerKnowledgeEnricher
from .intelligence import (
    CalendarContextAdapter,
    CareerActionAdapter,
    EmailActionAdapter,
    FitnessActionAdapter,
    IntelligenceConfig,
    NewsBriefAdapter,
    SHPEActionAdapter,
    SchoolActionAdapter,
    UnifiedIntelligenceService,
    load_intelligence_config,
)
from .commands import PersonalOpsCommandService
from .email import EmailApplicationService, EmailMorningContributor
from .email_associations import PersonalOpsEmailAssociationResolver
from .migrations import migrate_application_database
from .school_calendar import SchoolCalendarPlanner


def create_command_service(
    settings: NewsSettings | None = None,
    *,
    app_settings: AppSettings | None = None,
    watchlist: list[WatchItem] | None = None,
    topics: list[Topic] | None = None,
    shpe_config: SHPEConfig | None = None,
    fitness_config: FitnessConfig | None = None,
    school_config: SchoolConfig | None = None,
    career_config: CareerConfig | None = None,
    email_config: EmailConfig | None = None,
    knowledge_config: KnowledgeConfig | None = None,
    intelligence_config: IntelligenceConfig | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    nutrition_estimator: NutritionEstimator | None = None,
    calendar_reader: CalendarReader | None = None,
    calendar_authenticator: CalendarAuthenticator | None = None,
    email_reader: EmailReader | None = None,
    email_authenticator: EmailAuthenticator | None = None,
    clock: Callable[[], datetime] | None = None,
) -> PersonalOpsCommandService:
    """Compose services without performing provider I/O or interactive OAuth."""
    if app_settings is not None:
        resolved_app = app_settings
    elif settings is not None:
        resolved_app = AppSettings(
            timezone=settings.timezone,
            database_path=settings.database_path,
            log_level=settings.log_level,
        )
    else:
        resolved_app = AppSettings.from_sources()

    migrate_application_database(resolved_app.database_path)
    contributors = []
    news_service: NewsQueryService | None = None
    shpe_service: SHPEApplicationService | None = None
    fitness_service: FitnessApplicationService | None = None
    school_service: SchoolApplicationService | None = None
    career_service: CareerApplicationService | None = None
    calendar_service: CalendarApplicationService | None = None
    email_service: EmailApplicationService | None = None
    knowledge_service: KnowledgeApplicationService | None = None
    calendar_conflict_enricher: SHPECalendarConflictEnricher | None = None
    school_calendar_planner: SchoolCalendarPlanner | None = None
    career_calendar_conflict_enricher: CareerCalendarConflictEnricher | None = None
    career_knowledge_enricher: CareerKnowledgeEnricher | None = None
    intelligence_service: UnifiedIntelligenceService | None = None

    calendar_provider_status = CalendarProviderStatus(
        provider=resolved_app.calendar_provider,
        credentials_configured=resolved_app.google_calendar_credentials_path.is_file(),
        authorized=resolved_app.google_calendar_token_path.is_file(),
        detail="Calendar module is disabled.",
    )
    email_provider_status = EmailProviderStatus(
        provider=resolved_app.email_provider,
        credentials_configured=resolved_app.gmail_credentials_path.is_file(),
        authorized=resolved_app.gmail_token_path.is_file(),
        detail="Email module is disabled.",
    )

    if resolved_app.module_enabled("news"):
        resolved_settings = settings or NewsSettings.from_env()
        resolved_settings.database_path = resolved_app.database_path
        resolved_settings.timezone = resolved_app.timezone
        resolved_watchlist = watchlist if watchlist is not None else load_watchlist()
        resolved_topics = topics if topics is not None else load_topics()
        database = NewsDatabase(resolved_app.database_path, clock=clock)
        database.initialize()
        news_service = NewsQueryService(database, resolved_watchlist, resolved_topics)
        contributors.append(NewsMorningContributor(news_service))

    if resolved_app.module_enabled("shpe"):
        resolved_shpe_config = shpe_config or load_shpe_config()
        authorization = OwnerAuthorizationPolicy(
            owner_discord_id=resolved_app.owner_discord_id,
            discord_reads_public=resolved_app.shpe_discord_reads_public,
        )
        shpe_service = SHPEApplicationService(
            ShpeRepository(resolved_app.database_path),
            authorization,
            resolved_app.timezone,
            config=resolved_shpe_config,
            clock=clock,
        )
        contributors.append(SHPEMorningContributor(shpe_service))

    if resolved_app.module_enabled("fitness"):
        resolved_fitness_config = fitness_config or load_fitness_config()
        fitness_authorization = OwnerAuthorizationPolicy(
            owner_discord_id=resolved_app.owner_discord_id,
            discord_reads_public=False,
        )
        fitness_service = FitnessApplicationService(
            FitnessRepository(resolved_app.database_path),
            resolved_fitness_config,
            nutrition_estimator
            or SimpleNutritionEstimator(resolved_fitness_config.reference_foods),
            fitness_authorization,
            resolved_app.timezone,
            clock=clock,
        )
        contributors.append(FitnessMorningContributor(fitness_service))

    if resolved_app.module_enabled("school"):
        resolved_school_config = school_config or load_school_config()
        school_authorization = OwnerAuthorizationPolicy(
            owner_discord_id=resolved_app.owner_discord_id,
            discord_reads_public=False,
        )
        school_service = SchoolApplicationService(
            SchoolRepository(resolved_app.database_path),
            school_authorization,
            resolved_app.timezone,
            config=resolved_school_config,
            clock=clock,
        )
        contributors.append(
            SchoolMorningContributor(
                school_service,
                max_items=resolved_school_config.morning_max_items,
            )
        )

    if resolved_app.module_enabled("career"):
        resolved_career_config = career_config or load_career_config()
        career_authorization = OwnerAuthorizationPolicy(
            owner_discord_id=resolved_app.owner_discord_id,
            discord_reads_public=False,
        )
        career_service = CareerApplicationService(
            CareerRepository(resolved_app.database_path),
            career_authorization,
            resolved_app.timezone,
            config=resolved_career_config,
            clock=clock,
        )
        contributors.append(
            CareerMorningContributor(
                career_service,
                max_items=resolved_career_config.morning_max_items,
            )
        )

    if resolved_app.module_enabled("knowledge"):
        resolved_knowledge_config = knowledge_config or load_knowledge_config()
        knowledge_repository = KnowledgeRepository(resolved_app.database_path)
        knowledge_embeddings = embedding_provider or DeterministicLocalEmbeddingProvider(
            resolved_knowledge_config.embedding_dimensions
        )
        knowledge_chunker = DeterministicChunker(
            target_chars=resolved_knowledge_config.target_chars,
            overlap_chars=resolved_knowledge_config.overlap_chars,
        )
        knowledge_authorization = OwnerAuthorizationPolicy(
            owner_discord_id=resolved_app.owner_discord_id,
            discord_reads_public=False,
        )
        knowledge_ingestor = KnowledgeIngestor(
            knowledge_repository,
            knowledge_chunker,
            knowledge_embeddings,
            max_file_size_bytes=resolved_knowledge_config.max_file_size_bytes,
            clock=clock,
        )
        knowledge_service = KnowledgeApplicationService(
            knowledge_repository,
            knowledge_ingestor,
            KnowledgeRetriever(
                knowledge_repository,
                knowledge_embeddings,
                resolved_knowledge_config,
            ),
            knowledge_embeddings,
            knowledge_authorization,
            resolved_knowledge_config,
            clock=clock,
        )
        career_knowledge_enricher = CareerKnowledgeEnricher(
            knowledge_service,
            career_service,
        )

    if resolved_app.module_enabled("calendar"):
        if resolved_app.offline:
            offline_calendar = OfflineCalendarProvider()
            calendar_authenticator = offline_calendar
            calendar_reader = offline_calendar
        resolved_authenticator = calendar_authenticator
        resolved_reader = calendar_reader
        if resolved_app.calendar_provider != "google" and (
            resolved_authenticator is None or resolved_reader is None
        ):
            raise ValueError(
                f"Unsupported Calendar provider: {resolved_app.calendar_provider}"
            )
        if resolved_authenticator is None:
            resolved_authenticator = GoogleCalendarAuthenticator(
                resolved_app.google_calendar_credentials_path,
                resolved_app.google_calendar_token_path,
            )
        if resolved_reader is None:
            if not isinstance(
                resolved_authenticator, GoogleCalendarAuthenticator
            ):
                raise ValueError(
                    "A calendar_reader is required with a custom Calendar "
                    "authenticator"
                )
            resolved_reader = GoogleCalendarReader(
                resolved_authenticator,
                resolved_app.timezone,
            )
        calendar_authorization = OwnerAuthorizationPolicy(
            owner_discord_id=resolved_app.owner_discord_id,
            discord_reads_public=False,
        )
        calendar_service = CalendarApplicationService(
            resolved_reader,
            resolved_authenticator,
            calendar_authorization,
            resolved_app.timezone,
            selected_calendar_ids=resolved_app.calendar_selected_calendars,
            clock=clock,
        )
        contributors.append(CalendarMorningContributor(calendar_service))
        calendar_conflict_enricher = SHPECalendarConflictEnricher(calendar_service)
        if school_service is not None:
            school_calendar_planner = SchoolCalendarPlanner(
                calendar_service,
                school_service.config.planning_day,
            )
        if career_service is not None:
            career_calendar_conflict_enricher = CareerCalendarConflictEnricher(
                calendar_service
            )

    if resolved_app.module_enabled("email"):
        if resolved_app.offline:
            offline_email = OfflineEmailProvider()
            email_authenticator = offline_email
            email_reader = offline_email
        resolved_email_config = email_config or load_email_config()
        resolved_email_authenticator = email_authenticator
        resolved_email_reader = email_reader
        if resolved_app.email_provider != "gmail" and (
            resolved_email_authenticator is None or resolved_email_reader is None
        ):
            raise ValueError(f"Unsupported Email provider: {resolved_app.email_provider}")
        if resolved_email_authenticator is None:
            resolved_email_authenticator = GoogleGmailAuthenticator(
                resolved_app.gmail_credentials_path,
                resolved_app.gmail_token_path,
            )
        if resolved_email_reader is None:
            if not isinstance(
                resolved_email_authenticator, GoogleGmailAuthenticator
            ):
                raise ValueError(
                    "An email_reader is required with a custom Email authenticator"
                )
            resolved_email_reader = GoogleGmailReader(resolved_email_authenticator)
        email_authorization = OwnerAuthorizationPolicy(
            owner_discord_id=resolved_app.owner_discord_id,
            discord_reads_public=False,
        )
        association_resolver = PersonalOpsEmailAssociationResolver(
            career_service=career_service,
            school_service=school_service,
            shpe_service=shpe_service,
        )
        email_service = EmailApplicationService(
            resolved_email_reader,
            resolved_email_authenticator,
            EmailRepository(resolved_app.database_path),
            resolved_email_config,
            email_authorization,
            resolved_app.timezone,
            association_resolver=association_resolver,
            starred_summarizer=(
                OpenAIStarredSummarizer(
                    os.environ["OPENAI_API_KEY"],
                    os.getenv("OPENAI_MODEL", "gpt-5-mini"),
                )
                if os.getenv("OPENAI_API_KEY")
                else None
            ),
            clock=clock,
        )
        contributors.append(
            EmailMorningContributor(
                email_service,
                max_items=resolved_email_config.morning_max_items,
            )
        )

    if resolved_app.module_enabled("intelligence"):
        resolved_intelligence_config = intelligence_config or load_intelligence_config()
        intelligence_adapters = []
        if calendar_service is not None:
            intelligence_adapters.append(
                CalendarContextAdapter(calendar_service, resolved_app.timezone)
            )
        if email_service is not None:
            intelligence_adapters.append(EmailActionAdapter(email_service))
        if career_service is not None:
            intelligence_adapters.append(CareerActionAdapter(career_service))
        if school_service is not None:
            intelligence_adapters.append(SchoolActionAdapter(school_service))
        if shpe_service is not None:
            intelligence_adapters.append(
                SHPEActionAdapter(shpe_service, resolved_app.timezone)
            )
        if fitness_service is not None:
            intelligence_adapters.append(FitnessActionAdapter(fitness_service))
        if news_service is not None:
            intelligence_adapters.append(NewsBriefAdapter(
                news_service, briefing_path=resolved_app.database_path.with_name("portfolio-news.json"),
                timezone_name=resolved_app.timezone,
            ))
        intelligence_service = UnifiedIntelligenceService(
            tuple(intelligence_adapters),
            OwnerAuthorizationPolicy(
                owner_discord_id=resolved_app.owner_discord_id,
                discord_reads_public=False,
            ),
            resolved_app.timezone,
            resolved_intelligence_config,
            career_knowledge_enricher=career_knowledge_enricher,
            clock=clock,
        )

    morning = MorningAggregator(
        contributors, resolved_app.timezone, clock=clock
    )
    enabled_modules = frozenset(
        name for name, enabled in resolved_app.modules.items() if enabled
    )
    return PersonalOpsCommandService(
        news_service,
        morning,
        shpe_service=shpe_service,
        fitness_service=fitness_service,
        school_service=school_service,
        career_service=career_service,
        calendar_service=calendar_service,
        calendar_conflict_enricher=calendar_conflict_enricher,
        calendar_provider_status=calendar_provider_status,
        calendar_selected_calendar_ids=resolved_app.calendar_selected_calendars,
        school_calendar_planner=school_calendar_planner,
        career_calendar_conflict_enricher=career_calendar_conflict_enricher,
        email_service=email_service,
        email_provider_status=email_provider_status,
        knowledge_service=knowledge_service,
        career_knowledge_enricher=career_knowledge_enricher,
        intelligence_service=intelligence_service,
        enabled_modules=enabled_modules,
        briefing_directory=resolved_app.database_path.parent,
        briefing_timezone=resolved_app.timezone,
    )
