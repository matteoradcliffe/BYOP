from __future__ import annotations

import logging
from datetime import date, timedelta

from app.core.actors import ActorContext, AuthorizationError
from app.core.commands import CommandResponse
from app.core.morning import MorningAggregator
from app.application.daily_career import career_summary
from app.modules.career.presentation import (
    render_applications,
    render_career_overview,
    render_career_priorities,
    render_followups,
    render_interviews,
)
from app.modules.career.service import CareerApplicationService
from app.modules.fitness.presentation import (
    render_fitness_overview,
    render_fitness_week,
    render_meal_logged,
    render_protein,
    render_workout,
    render_workout_log_result,
)
from app.modules.fitness.service import FitnessApplicationService
from app.modules.news.queries import NewsQueryService
from app.modules.knowledge.presentation import render_answer
from app.modules.knowledge.service import KnowledgeApplicationService
from app.modules.school.models import CertificationStatus
from app.modules.school.presentation import (
    render_assignments,
    render_certifications,
    render_exams,
    render_quiz_question,
    render_quiz_result,
    render_school_overview,
    render_study_priorities,
)
from app.modules.school.service import SchoolApplicationService
from app.modules.shpe.presentation import (
    render_shpe_events,
    render_shpe_overview,
    render_shpe_tasks,
    render_shpe_week,
    render_task_result,
)
from app.modules.shpe.service import SHPEApplicationService
from app.integrations.calendar import (
    CalendarAuthorizationRequiredError,
    CalendarConfigurationError,
    CalendarError,
    CalendarProviderStatus,
)
from app.integrations.email import (
    EmailAuthorizationRequiredError,
    EmailConfigurationError,
    EmailError,
    EmailProviderStatus,
)

from .calendar import CalendarApplicationService, SHPECalendarConflictEnricher
from .career_calendar import CareerCalendarConflictEnricher
from .knowledge_career import CareerKnowledgeEnricher
from .intelligence import UnifiedIntelligenceService
from .intelligence.presentation import (
    render_morning_2,
    render_next,
    render_priorities,
    render_today,
    render_daily,
)
from .career_presentation import append_career_interview_conflicts
from .email import EmailApplicationService
from .email_presentation import (
    render_email_actions,
    render_email_authorization,
    render_email_cleanup,
    render_email_digest,
    render_email_draft,
    render_email_status,
    render_email_sync,
)
from .calendar_presentation import (
    append_shpe_calendar_conflicts,
    render_calendar_authorization,
    render_calendar_calendars,
    render_calendar_events,
    render_calendar_status,
)
from .presentation import render_morning_report, render_news_result
from .school_calendar import SchoolCalendarPlanner
from .school_presentation import append_study_windows


LOGGER = logging.getLogger(__name__)


class PersonalOpsCommandService:
    """Shared use cases used identically by CLI and Discord adapters."""

    def __init__(
        self,
        news_service: NewsQueryService | None,
        morning_aggregator: MorningAggregator,
        *,
        shpe_service: SHPEApplicationService | None = None,
        fitness_service: FitnessApplicationService | None = None,
        school_service: SchoolApplicationService | None = None,
        career_service: CareerApplicationService | None = None,
        calendar_service: CalendarApplicationService | None = None,
        calendar_conflict_enricher: SHPECalendarConflictEnricher | None = None,
        calendar_provider_status: CalendarProviderStatus | None = None,
        calendar_selected_calendar_ids: tuple[str, ...] = (),
        school_calendar_planner: SchoolCalendarPlanner | None = None,
        career_calendar_conflict_enricher: CareerCalendarConflictEnricher | None = None,
        email_service: EmailApplicationService | None = None,
        email_provider_status: EmailProviderStatus | None = None,
        knowledge_service: KnowledgeApplicationService | None = None,
        career_knowledge_enricher: CareerKnowledgeEnricher | None = None,
        intelligence_service: UnifiedIntelligenceService | None = None,
        enabled_modules: frozenset[str] | None = None,
        briefing_directory=None,
        briefing_timezone: str = "America/New_York",
    ) -> None:
        self.news_service = news_service
        self.briefing_directory = briefing_directory
        self.briefing_timezone = briefing_timezone
        self.morning_aggregator = morning_aggregator
        self.shpe_service = shpe_service
        self.fitness_service = fitness_service
        self.school_service = school_service
        self.career_service = career_service
        self.calendar_service = calendar_service
        self.calendar_conflict_enricher = calendar_conflict_enricher
        self.calendar_provider_status = calendar_provider_status or CalendarProviderStatus(
            provider="google",
            credentials_configured=False,
            authorized=False,
            detail="Calendar is not configured.",
        )
        self.calendar_selected_calendar_ids = calendar_selected_calendar_ids
        self.school_calendar_planner = school_calendar_planner
        self.career_calendar_conflict_enricher = career_calendar_conflict_enricher
        self.email_service = email_service
        self.email_provider_status = email_provider_status or EmailProviderStatus(
            provider="gmail",
            credentials_configured=False,
            authorized=False,
            detail="Email is not configured.",
        )
        self.knowledge_service = knowledge_service
        self.career_knowledge_enricher = career_knowledge_enricher
        self.intelligence_service = intelligence_service
        self.enabled_modules = (
            enabled_modules
            if enabled_modules is not None
            else frozenset({"news"} if news_service is not None else set())
        )

    def news(self, query: str | None = None) -> CommandResponse:
        if self.news_service is None:
            return CommandResponse(("The news module is disabled.",))
        return render_news_result(self.news_service.recent(query, limit=5))

    def world(self) -> CommandResponse:
        if self.news_service is None:
            return CommandResponse(("The news module is disabled.",))
        return self._written_news("world")

    def portfolio(self, query: str | None = None) -> CommandResponse:
        if self.news_service is None:
            return CommandResponse(("The news module is disabled.",))
        return self._written_news("portfolio", query)

    def _written_news(self, edition: str, query: str | None = None) -> CommandResponse:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from app.modules.news.briefing import read_edition
        title = "World briefing" if edition == "world" else "Portfolio briefing"
        if self.briefing_directory is None:
            return CommandResponse((f"**{title}**", "Written briefings are not configured."))
        return read_edition(
            self.briefing_directory / f"{edition}-news.json",
            datetime.now(ZoneInfo(self.briefing_timezone)), title=title,
            query=query, watchlist=self.news_service.watchlist,
        )

    def email(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._email_or_disabled()
        if service is None:
            return self._email_disabled()
        email_actor = actor or ActorContext.local_cli()
        return render_email_digest(service.digest(email_actor))

    def email_actions(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._email_or_disabled()
        if service is None:
            return self._email_disabled()
        email_actor = actor or ActorContext.local_cli()
        return render_email_actions(
            service.action_views(email_actor),
            timezone_name=service.timezone_name,
            today=service.current_time().date(),
        )

    def email_status(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self.email_service
        if service is None:
            return render_email_status(self.email_provider_status, enabled=False)
        try:
            status = service.status(actor or ActorContext.local_cli())
        except EmailError as exc:
            return self._email_error(exc)
        return render_email_status(status, enabled=True)

    def email_auth(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._email_or_disabled()
        if service is None:
            return self._email_disabled()
        try:
            status = service.authorize(actor or ActorContext.local_cli())
        except EmailError as exc:
            return self._email_error(exc)
        return render_email_authorization(status)

    def email_sync(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._email_or_disabled()
        if service is None:
            return self._email_disabled()
        try:
            result = service.sync(actor or ActorContext.local_cli())
        except EmailError as exc:
            return self._email_error(exc)
        return render_email_sync(result)

    def email_cleanup(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._email_or_disabled()
        if service is None:
            return self._email_disabled()
        result = service.cleanup(actor or ActorContext.local_cli())
        return render_email_cleanup(result)

    def email_draft(
        self, actor: ActorContext, source_message_id: int
    ) -> CommandResponse:
        service = self._email_or_disabled()
        if service is None:
            return self._email_disabled()
        return render_email_draft(
            service.create_draft_suggestion(actor, source_message_id),
            action="suggestion",
        )

    def email_draft_show(
        self, actor: ActorContext, draft_id: int
    ) -> CommandResponse:
        service = self._email_or_disabled()
        if service is None:
            return self._email_disabled()
        return render_email_draft(
            service.get_draft_suggestion(actor, draft_id), action="preview"
        )

    def email_draft_edit(
        self,
        actor: ActorContext,
        draft_id: int,
        *,
        subject: str | None = None,
        body_text: str | None = None,
    ) -> CommandResponse:
        service = self._email_or_disabled()
        if service is None:
            return self._email_disabled()
        return render_email_draft(
            service.edit_draft_suggestion(
                actor,
                draft_id,
                subject=subject,
                body_text=body_text,
            ),
            action="edited",
        )

    def email_draft_discard(
        self, actor: ActorContext, draft_id: int
    ) -> CommandResponse:
        service = self._email_or_disabled()
        if service is None:
            return self._email_disabled()
        return render_email_draft(
            service.discard_draft_suggestion(actor, draft_id),
            action="discarded",
        )

    def morning(self, actor: ActorContext | None = None) -> CommandResponse:
        if self.intelligence_service is not None:
            return render_morning_2(
                self.intelligence_service.morning(actor or ActorContext.local_cli())
            )
        # The shared report may contain private module data. Discord always supplies
        # an actor when a private module is composed, so authorize before any
        # contributor can touch its repository. Local CLI calls intentionally omit it.
        if actor is not None and self.shpe_service is not None:
            self.shpe_service.authorization.require_read(actor)
        if actor is not None and self.fitness_service is not None:
            self.fitness_service.authorization.require_read(actor)
        if actor is not None and self.school_service is not None:
            self.school_service.authorization.require_read(actor)
        if actor is not None and self.career_service is not None:
            self.career_service.authorization.require_read(actor)
        if actor is not None and self.calendar_service is not None:
            self.calendar_service.authorization.require_read(actor)
        if actor is not None and self.email_service is not None:
            self.email_service.authorization.require_read(actor)
        if actor is not None and self.knowledge_service is not None:
            self.knowledge_service.authorization.require_read(actor)
        return render_morning_report(self.morning_aggregator.build_report())

    def today(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._require_intelligence()
        return render_today(service.today(actor or ActorContext.local_cli()))

    def tomorrow(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._require_intelligence()
        return render_today(service.tomorrow(actor or ActorContext.local_cli()))

    def daily(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._require_intelligence()
        context = actor or ActorContext.local_cli()
        career = career_summary(self.career_service, context) if self.career_service else ()
        from app.application.academic_context import academic_blocks
        from app.application.office_hours import office_hours_blocks
        from app.application.study_planning import study_blocks
        today, tomorrow = service.today(context), service.tomorrow(context)
        day = today.generated_at.date()
        prep = study_blocks(self.calendar_service, context, day, self.briefing_directory)
        return render_daily(today, tomorrow, career_blocks=(*prep, *career),
            class_today=academic_blocks(self.briefing_directory, day, schedule_titles=[item.title for item in today.timeline]) + (office_hours_blocks(day) if self.briefing_directory else ()),
            class_tomorrow=academic_blocks(self.briefing_directory, day + timedelta(days=1), schedule_titles=[item.title for item in tomorrow.timeline]) + (office_hours_blocks(day + timedelta(days=1)) if self.briefing_directory else ()))

    def priorities(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._require_intelligence()
        return render_priorities(service.priorities(actor or ActorContext.local_cli()))

    def next_action(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._require_intelligence()
        return render_next(service.next_action(actor or ActorContext.local_cli()))

    def knowledge(self, actor: ActorContext, query: str) -> CommandResponse:
        service = self._require_knowledge()
        return render_answer(service.ask(actor, query))

    def story(self, actor: ActorContext, theme: str) -> CommandResponse:
        service = self._require_knowledge()
        return render_answer(service.story(actor, theme), title="Interview Story")

    def project(self, actor: ActorContext, name: str) -> CommandResponse:
        service = self._require_knowledge()
        return render_answer(service.project(actor, name), title="Project Evidence")

    def interview(self, actor: ActorContext, topic: str) -> CommandResponse:
        service = self._require_knowledge()
        enricher = self.career_knowledge_enricher
        answer = service.interview(actor, topic) if enricher is None else enricher.prepare(actor, topic)
        return render_answer(answer, title="Interview Preparation")

    def calendar(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._calendar_or_disabled()
        if service is None:
            return self._calendar_disabled()
        calendar_actor = actor or ActorContext.local_cli()
        try:
            events = service.today(calendar_actor)
            return render_calendar_events(
                events,
                title="Calendar - Today",
                timezone_name=service.timezone_name,
            )
        except CalendarError as exc:
            return self._calendar_error(exc)

    def calendar_tomorrow(
        self, actor: ActorContext | None = None
    ) -> CommandResponse:
        service = self._calendar_or_disabled()
        if service is None:
            return self._calendar_disabled()
        calendar_actor = actor or ActorContext.local_cli()
        try:
            events = service.tomorrow(calendar_actor)
            return render_calendar_events(
                events,
                title="Calendar - Tomorrow",
                timezone_name=service.timezone_name,
            )
        except CalendarError as exc:
            return self._calendar_error(exc)

    def calendar_week(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._calendar_or_disabled()
        if service is None:
            return self._calendar_disabled()
        calendar_actor = actor or ActorContext.local_cli()
        try:
            events = service.week(calendar_actor)
            return render_calendar_events(
                events,
                title="Calendar - Next 7 Days",
                timezone_name=service.timezone_name,
            )
        except CalendarError as exc:
            return self._calendar_error(exc)

    def calendar_next(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._calendar_or_disabled()
        if service is None:
            return self._calendar_disabled()
        calendar_actor = actor or ActorContext.local_cli()
        try:
            event = service.next_event(calendar_actor)
            return render_calendar_events(
                () if event is None else (event,),
                title="Calendar - Next Event",
                timezone_name=service.timezone_name,
            )
        except CalendarError as exc:
            return self._calendar_error(exc)

    def calendar_calendars(
        self, actor: ActorContext | None = None
    ) -> CommandResponse:
        service = self._calendar_or_disabled()
        if service is None:
            return self._calendar_disabled()
        calendar_actor = actor or ActorContext.local_cli()
        try:
            calendars = service.list_calendars(calendar_actor)
            return render_calendar_calendars(
                calendars,
                selected_calendar_ids=self.calendar_selected_calendar_ids,
            )
        except CalendarError as exc:
            return self._calendar_error(exc)

    def calendar_status(
        self, actor: ActorContext | None = None
    ) -> CommandResponse:
        service = self.calendar_service
        if service is None:
            return render_calendar_status(
                self.calendar_provider_status,
                enabled=False,
                selected_calendar_count=self._calendar_selected_count,
            )
        calendar_actor = actor or ActorContext.local_cli()
        try:
            status = service.provider_status(calendar_actor)
        except CalendarError as exc:
            return self._calendar_error(exc)
        return render_calendar_status(
            status,
            enabled=True,
            selected_calendar_count=service.selected_calendar_count,
        )

    def calendar_auth(
        self, actor: ActorContext | None = None
    ) -> CommandResponse:
        service = self._calendar_or_disabled()
        if service is None:
            return self._calendar_disabled()
        calendar_actor = actor or ActorContext.local_cli()
        try:
            status = service.authorize(calendar_actor)
            return render_calendar_authorization(status)
        except CalendarError as exc:
            return self._calendar_error(exc)

    def fitness(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._require_fitness()
        return render_fitness_overview(
            service.overview(actor or ActorContext.local_cli())
        )

    def workout(
        self,
        actor: ActorContext | None = None,
        when: str | None = None,
    ) -> CommandResponse:
        service = self._require_fitness()
        target, heading = self._fitness_date(service, when)
        workout = service.get_workout(actor or ActorContext.local_cli(), target)
        return render_workout(workout, heading=heading)

    def fitness_week(
        self, actor: ActorContext | None = None
    ) -> CommandResponse:
        service = self._require_fitness()
        return render_fitness_week(service.week(actor or ActorContext.local_cli()))

    def food(self, actor: ActorContext, description: str) -> CommandResponse:
        service = self._require_fitness()
        meal = service.log_meal(actor, description=description)
        nutrition = service.daily_nutrition(actor)
        return render_meal_logged(meal, nutrition)

    def protein(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._require_fitness()
        return render_protein(
            service.daily_nutrition(actor or ActorContext.local_cli())
        )

    def workout_complete(self, actor: ActorContext) -> CommandResponse:
        service = self._require_fitness()
        workout = service.complete_workout(actor)
        return render_workout_log_result(workout, action="completed")

    def career(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._require_career()
        return render_career_overview(
            service.overview(actor or ActorContext.local_cli())
        )

    def applications(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._require_career()
        career_actor = actor or ActorContext.local_cli()
        response = render_applications(
            service.active_application_views(
                career_actor,
                limit=1000,
            ),
            timezone_name=service.timezone_name,
        )
        from app.application.career_sheet_worker import sheet_status_text
        status = sheet_status_text()
        blocks = list(response.blocks)
        interview_views = service.upcoming_interview_views(
            career_actor,
            limit=service.config.max_displayed_applications,
        )
        blocks.extend(render_interviews(interview_views, timezone_name=service.timezone_name).blocks)
        blocks.extend(
            render_followups(
                service.list_actionable_followups(
                    career_actor,
                    limit=service.config.max_displayed_applications,
                ),
                timezone_name=service.timezone_name,
            ).blocks
        )
        if status:
            blocks.append(status)
        return CommandResponse(tuple(blocks))

    def interviews(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._require_career()
        career_actor = actor or ActorContext.local_cli()
        views = service.upcoming_interview_views(
            career_actor,
            limit=service.config.max_displayed_applications,
        )
        response = render_interviews(views, timezone_name=service.timezone_name)
        if self.career_calendar_conflict_enricher is None or not views:
            return response
        try:
            conflicts = self.career_calendar_conflict_enricher.conflicts_for_interviews(
                career_actor,
                views,
            )
        except AuthorizationError:
            return response
        except CalendarError as exc:
            LOGGER.warning(
                "Calendar enrichment omitted from Career interviews: %s",
                type(exc).__name__,
            )
            return response
        return append_career_interview_conflicts(
            response,
            conflicts,
            timezone_name=service.timezone_name,
        )

    def followups(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._require_career()
        career_actor = actor or ActorContext.local_cli()
        return render_followups(
            service.list_actionable_followups(
                career_actor,
                limit=service.config.max_displayed_applications,
            ),
            timezone_name=service.timezone_name,
        )

    def career_priorities(
        self, actor: ActorContext | None = None
    ) -> CommandResponse:
        service = self._require_career()
        return render_career_priorities(
            service.career_priorities(actor or ActorContext.local_cli())
        )

    def school(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._require_school()
        school_actor = actor or ActorContext.local_cli()
        return render_school_overview(service.overview(school_actor))

    def assignments(
        self, actor: ActorContext | None = None
    ) -> CommandResponse:
        service = self._require_school()
        school_actor = actor or ActorContext.local_cli()
        return render_assignments(
            service.list_outstanding_assignments(school_actor, limit=20),
            title="School - Outstanding Assignments",
            timezone_name=service.timezone_name,
        )

    def exams(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._require_school()
        school_actor = actor or ActorContext.local_cli()
        return render_exams(
            service.list_upcoming_exams(school_actor, limit=20),
            title="School - Upcoming Exams",
            timezone_name=service.timezone_name,
        )

    def study(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._require_school()
        school_actor = actor or ActorContext.local_cli()
        response = render_study_priorities(
            service.study_priorities(school_actor),
            title="School - What to Work on Next",
            timezone_name=service.timezone_name,
        )
        if self.school_calendar_planner is None:
            return response
        context = self.school_calendar_planner.context_for_date(
            school_actor,
            service.current_time().date(),
        )
        return append_study_windows(response, context)

    def certifications(
        self, actor: ActorContext | None = None
    ) -> CommandResponse:
        service = self._require_school()
        school_actor = actor or ActorContext.local_cli()
        active_statuses = {
            CertificationStatus.PLANNED,
            CertificationStatus.STUDYING,
            CertificationStatus.SCHEDULED,
            CertificationStatus.PAUSED,
        }
        tracks = tuple(
            track
            for track in service.list_certifications(school_actor)
            if track.status in active_statuses
        )
        progress = tuple(
            service.certification_progress(school_actor, track.id)
            for track in tracks
            if track.id is not None
        )
        return render_certifications(progress)

    def quiz(
        self,
        actor: ActorContext,
        certification: str | None = None,
    ) -> CommandResponse:
        service = self._require_school()
        track_id = self._resolve_certification_query(service, actor, certification)
        return render_quiz_question(service.next_quiz_question(actor, track_id))

    def quiz_answer(
        self,
        actor: ActorContext,
        response: str,
    ) -> CommandResponse:
        service = self._require_school()
        parts = response.split()
        if len(parts) != 3:
            raise ValueError(
                "Quiz response must be: TRACK_ID QUESTION_KEY CHOICE"
            )
        try:
            track_id = int(parts[0])
        except ValueError:
            raise ValueError("Quiz track ID must be a positive integer") from None
        if track_id < 1:
            raise ValueError("Quiz track ID must be a positive integer")
        return render_quiz_result(
            service.answer_quiz_question(actor, track_id, parts[1], parts[2])
        )

    def shpe(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._require_shpe()
        return render_shpe_overview(service.overview(actor or ActorContext.local_cli()))

    def shpe_week(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._require_shpe()
        shpe_actor = actor or ActorContext.local_cli()
        view = service.week(shpe_actor)
        response = render_shpe_week(view)
        if self.calendar_conflict_enricher is None or not view.events:
            return response
        try:
            conflicts = self.calendar_conflict_enricher.conflicts_for_events(
                shpe_actor, view.events
            )
        except AuthorizationError:
            # Public SHPE reads must never expose the owner's private Calendar.
            return response
        except CalendarError as exc:
            LOGGER.warning(
                "Calendar enrichment omitted from SHPE week: %s",
                type(exc).__name__,
            )
            return response
        return append_shpe_calendar_conflicts(
            response,
            conflicts,
            timezone_name=view.timezone_name,
        )

    def shpe_events(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._require_shpe()
        overview = service.overview(
            actor or ActorContext.local_cli(), event_limit=20, task_limit=1
        )
        return render_shpe_events(
            overview.upcoming_events,
            timezone_name=overview.timezone_name,
            now=overview.generated_at,
        )

    def shpe_tasks(self, actor: ActorContext | None = None) -> CommandResponse:
        service = self._require_shpe()
        overview = service.overview(
            actor or ActorContext.local_cli(), event_limit=1, task_limit=20
        )
        return render_shpe_tasks(
            overview.outstanding_tasks,
            timezone_name=overview.timezone_name,
            now=overview.generated_at,
        )

    def shpe_task_complete(
        self, actor: ActorContext, task_id: int
    ) -> CommandResponse:
        service = self._require_shpe()
        task = service.complete_task(actor, task_id)
        return render_task_result(
            task,
            action="completed",
            timezone_name=service.timezone_name,
            now=task.updated_at,
        )

    def _require_shpe(self) -> SHPEApplicationService:
        if self.shpe_service is None:
            raise ValueError("The SHPE module is disabled")
        return self.shpe_service

    def _require_fitness(self) -> FitnessApplicationService:
        if self.fitness_service is None:
            raise ValueError("The Fitness module is disabled")
        return self.fitness_service

    def _require_school(self) -> SchoolApplicationService:
        if self.school_service is None:
            raise ValueError("The School module is disabled")
        return self.school_service

    def _require_career(self) -> CareerApplicationService:
        if self.career_service is None:
            raise ValueError("The Career module is disabled")
        return self.career_service

    def _require_knowledge(self) -> KnowledgeApplicationService:
        if self.knowledge_service is None:
            raise ValueError("The Knowledge module is disabled")
        return self.knowledge_service

    def _require_intelligence(self) -> UnifiedIntelligenceService:
        if self.intelligence_service is None:
            raise ValueError("Unified Intelligence is disabled")
        return self.intelligence_service

    def _email_or_disabled(self) -> EmailApplicationService | None:
        return self.email_service

    def _email_disabled(self) -> CommandResponse:
        return CommandResponse(
            (
                "**Email disabled**",
                "Enable the Email module in config/settings.yaml to use it.",
            )
        )

    @staticmethod
    def _email_error(error: EmailError) -> CommandResponse:
        if isinstance(error, EmailConfigurationError):
            detail = "Gmail desktop OAuth credentials are not configured."
        elif isinstance(error, EmailAuthorizationRequiredError):
            detail = "Gmail read-only access is not authorized."
        else:
            return CommandResponse(
                (
                    "**Email temporarily unavailable**",
                    "Gmail could not be read safely. Please try again later.",
                )
            )
        return CommandResponse(
            (
                "**Gmail setup required**",
                f"{detail}\n\nRun explicitly:\n`python main.py email auth`",
            )
        )

    @staticmethod
    def _resolve_certification_query(
        service: SchoolApplicationService,
        actor: ActorContext,
        query: str | None,
    ) -> int | None:
        candidate = (query or "").strip()
        if not candidate:
            return None
        if candidate.isdecimal() and int(candidate) > 0:
            return int(candidate)
        normalized = candidate.casefold()
        matches = tuple(
            track
            for track in service.list_certifications(actor)
            if track.name.casefold() == normalized
            or (track.exam_code or "").casefold() == normalized
        )
        if len(matches) != 1 or matches[0].id is None:
            raise ValueError(
                "Certification must match one active track name, exam code, or ID"
            )
        return matches[0].id

    def _calendar_or_disabled(self) -> CalendarApplicationService | None:
        return self.calendar_service

    def _calendar_disabled(self) -> CommandResponse:
        return CommandResponse(
            (
                "**Calendar disabled**",
                "Enable the Calendar module in config/settings.yaml to use it.",
            )
        )

    @property
    def _calendar_selected_count(self) -> int:
        return len(self.calendar_selected_calendar_ids) or 1

    @staticmethod
    def _calendar_error(error: CalendarError) -> CommandResponse:
        if isinstance(error, CalendarConfigurationError):
            detail = "Google Calendar desktop OAuth credentials are not configured."
        elif isinstance(error, CalendarAuthorizationRequiredError):
            detail = "Google Calendar is not authorized."
        else:
            return CommandResponse(
                (
                    "**Calendar temporarily unavailable**",
                    "Google Calendar could not be read safely. Please try again later.",
                )
            )
        return CommandResponse(
            (
                "**Google Calendar setup required**",
                f"{detail}\n\nRun:\n`python main.py calendar auth`",
            )
        )

    @staticmethod
    def _fitness_date(
        service: FitnessApplicationService,
        when: str | None,
    ) -> tuple[date, str | None]:
        today = service.current_time().date()
        normalized = (when or "today").strip().casefold()
        if normalized == "today":
            return today, "Today's Workout"
        if normalized == "tomorrow":
            return today + timedelta(days=1), "Tomorrow's Workout"
        try:
            return date.fromisoformat(normalized), None
        except ValueError as exc:
            raise ValueError(
                "Workout date must be today, tomorrow, or YYYY-MM-DD"
            ) from exc
