from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

from app.application.calendar import CalendarApplicationService
from app.application.email import EmailApplicationService
from app.core.actors import ActorContext
from app.modules.career.prioritization import CareerPriorityKind
from app.modules.career.service import CareerApplicationService
from app.modules.fitness.service import FitnessApplicationService
from app.modules.news.queries import NewsQueryService
from app.modules.school.prioritization import PriorityKind
from app.modules.school.service import SchoolApplicationService
from app.modules.shpe.service import SHPEApplicationService

from .models import (
    NewsBrief,
    TimelineItem,
    UnifiedActionItem,
    UnifiedPriority,
)


@dataclass(frozen=True, slots=True)
class AdapterResult:
    actions: tuple[UnifiedActionItem, ...] = ()
    timeline: tuple[TimelineItem, ...] = ()
    news: tuple[NewsBrief, ...] = ()


class UnifiedAdapter(Protocol):
    name: str

    def collect(self, actor: ActorContext, now: datetime) -> AdapterResult: ...


class EmailActionAdapter:
    name = "email"

    def __init__(self, service: EmailApplicationService) -> None:
        self.service = service

    def collect(self, actor: ActorContext, now: datetime) -> AdapterResult:
        del now
        actions = []
        for view in self.service.action_views(actor, limit=100):
            item = view.action
            category = _value(item.category)
            priority = (
                UnifiedPriority.CRITICAL
                if category == "account_security" and item.importance >= 4
                else UnifiedPriority.HIGH
                if item.importance >= 4
                else UnifiedPriority.NORMAL
            )
            related = tuple(
                f"{_value(association.module)}:{association.entity_type}:{association.entity_id}"
                for association in view.associations
                if association.confidence >= 0.84
            )
            reason = "Requested in an email."
            if item.deadline_text:
                reason += f" Deadline evidence: {item.deadline_text}."
            if category == "account_security":
                reason += " Review the known account directly; do not open message links."
            actions.append(
                UnifiedActionItem(
                    stable_key=f"email:action:{item.id}",
                    source_module=self.name,
                    source_entity_type="action",
                    source_entity_id=str(item.id),
                    title=item.title,
                    description=item.evidence,
                    due_at=item.deadline_at,
                    due_date=item.deadline_date,
                    priority=priority,
                    importance=item.importance,
                    category=category,
                    reason=reason,
                    source_reference=f"{view.message.provider}:message:{view.message.provider_message_id}",
                    related_entity_keys=related,
                    sensitivity="sensitive",
                )
            )
        return AdapterResult(actions=tuple(actions))


class CareerActionAdapter:
    name = "career"

    def __init__(self, service: CareerApplicationService) -> None:
        self.service = service

    def collect(self, actor: ActorContext, now: datetime) -> AdapterResult:
        del now
        actions = []
        for item in self.service.career_priorities(actor, limit=50):
            entity_type, entity_id = _career_entity(item)
            related = tuple(
                f"career:{kind}:{value}"
                for kind, value in (
                    ("opportunity", item.opportunity_id),
                    ("application", item.application_id),
                    ("contact", item.contact_id),
                    ("interview", item.interview_id),
                    ("followup", item.followup_id),
                )
                if value is not None
            )
            high_kinds = {
                CareerPriorityKind.INTERVIEW,
                CareerPriorityKind.FOLLOWUP,
                CareerPriorityKind.APPLICATION_ACTION,
                CareerPriorityKind.OPPORTUNITY_DEADLINE,
            }
            actions.append(
                UnifiedActionItem(
                    stable_key=f"career:{entity_type}:{entity_id}:{item.kind.value}",
                    source_module=self.name,
                    source_entity_type=entity_type,
                    source_entity_id=str(entity_id),
                    title=item.title,
                    due_at=item.due_at,
                    due_date=item.due_date,
                    starts_at=item.due_at if item.kind is CareerPriorityKind.INTERVIEW else None,
                    priority=(
                        UnifiedPriority.CRITICAL
                        if item.kind is CareerPriorityKind.INTERVIEW and item.due_at is not None
                        else UnifiedPriority.HIGH
                        if item.kind in high_kinds
                        else UnifiedPriority.NORMAL
                    ),
                    importance=5 if item.kind is CareerPriorityKind.INTERVIEW else 4 if item.kind in high_kinds else 3,
                    category=item.kind.value,
                    reason="; ".join(item.reasons),
                    source_reference=f"career:{entity_type}:{entity_id}",
                    related_entity_keys=related,
                    sensitivity="sensitive",
                )
            )
        return AdapterResult(actions=tuple(actions))


class SchoolActionAdapter:
    name = "school"

    def __init__(self, service: SchoolApplicationService) -> None:
        self.service = service

    def collect(self, actor: ActorContext, now: datetime) -> AdapterResult:
        del now
        actions = []
        for item in self.service.study_priorities(actor, limit=50):
            due_at = None
            due_date = None
            importance = 3
            priority = UnifiedPriority.NORMAL
            related: tuple[str, ...] = ()
            title = item.title
            if item.kind is PriorityKind.ASSIGNMENT:
                source = self.service.get_assignment(actor, item.reference_id)
                due_at, due_date = source.due_at, source.due_date
                priority_value = _value(source.priority)
                priority = UnifiedPriority.HIGH if priority_value in {"high", "urgent"} else UnifiedPriority.NORMAL
                importance = 5 if priority_value == "urgent" else 4 if priority_value == "high" else 3
                related = (f"school:course:{source.course_id}",)
            elif item.kind is PriorityKind.EXAM:
                source = self.service.get_exam(actor, item.reference_id)
                due_at = source.exam_at
                importance = source.importance
                priority = UnifiedPriority.HIGH if source.importance >= 4 else UnifiedPriority.NORMAL
                title = f"Prepare for {item.title}"
                related = (f"school:course:{source.course_id}",)
            else:
                source = self.service.get_objective(actor, item.reference_id)
                track = self.service.get_certification(actor, source.certification_track_id)
                due_date = track.target_date
                importance = track.importance
                priority = UnifiedPriority.HIGH if track.importance >= 4 and due_date is not None else UnifiedPriority.NORMAL
                related = (f"school:certification:{track.id}",)
            actions.append(
                UnifiedActionItem(
                    stable_key=f"school:{item.kind.value}:{item.reference_id}",
                    source_module=self.name,
                    source_entity_type=item.kind.value,
                    source_entity_id=str(item.reference_id),
                    title=title,
                    due_at=due_at,
                    due_date=due_date,
                    estimated_minutes=item.estimated_minutes,
                    priority=priority,
                    importance=importance,
                    category=item.kind.value,
                    reason="; ".join(item.reasons),
                    source_reference=f"school:{item.kind.value}:{item.reference_id}",
                    related_entity_keys=related,
                    sensitivity="sensitive",
                )
            )
        return AdapterResult(actions=tuple(actions))


class SHPEActionAdapter:
    name = "shpe"

    def __init__(self, service: SHPEApplicationService, timezone_name: str) -> None:
        self.service = service
        self.timezone = ZoneInfo(timezone_name)

    def collect(self, actor: ActorContext, now: datetime) -> AdapterResult:
        local_now = now.astimezone(self.timezone)
        today = local_now.date()
        actions = []
        for item in self.service.list_tasks(actor):
            local_due = None if item.due_at is None else item.due_at.astimezone(self.timezone).date()
            priority_value = _value(item.priority)
            is_attention = (
                local_due is not None and local_due <= today + timedelta(days=7)
            ) or priority_value in {"high", "urgent"}
            if not is_attention:
                continue
            reason = _due_reason(item.due_at, today, self.timezone, prefix="SHPE task")
            if priority_value in {"high", "urgent"}:
                reason += f"; {priority_value.title()} priority"
            related = () if item.event_id is None else (f"shpe:event:{item.event_id}",)
            actions.append(
                UnifiedActionItem(
                    stable_key=f"shpe:task:{item.id}",
                    source_module=self.name,
                    source_entity_type="task",
                    source_entity_id=str(item.id),
                    title=item.title,
                    description=item.description,
                    due_at=item.due_at,
                    priority=UnifiedPriority.HIGH if priority_value in {"high", "urgent"} else UnifiedPriority.NORMAL,
                    importance=5 if priority_value == "urgent" else 4 if priority_value == "high" else 3,
                    category="task",
                    reason=reason,
                    source_reference=f"shpe:task:{item.id}",
                    related_entity_keys=related,
                    sensitivity="sensitive",
                )
            )

        timeline = []
        for event in self.service.list_events(actor):
            starts = event.starts_at.astimezone(self.timezone)
            ends = event.ends_at.astimezone(self.timezone)
            if starts.date() <= today <= ends.date() and _value(event.status) not in {"cancelled", "completed"}:
                timeline.append(
                    TimelineItem(
                        stable_key=f"shpe:event:{event.id}",
                        title=event.name,
                        source_module=self.name,
                        source_reference=f"shpe:event:{event.id}",
                        starts_at=starts,
                        ends_at=ends,
                        category="shpe_event",
                        location=event.location,
                    )
                )
        return AdapterResult(actions=tuple(actions), timeline=tuple(timeline))


class FitnessActionAdapter:
    name = "fitness"

    def __init__(self, service: FitnessApplicationService) -> None:
        self.service = service

    def collect(self, actor: ActorContext, now: datetime) -> AdapterResult:
        del now
        actions = []
        workouts = [self.service.get_today_workout(actor)]
        get_tomorrow = getattr(self.service, "get_tomorrow_workout", None)
        if get_tomorrow is not None:
            workouts.append(get_tomorrow(actor))
        for workout in workouts:
            if workout.definition is None or workout.workout_type is None:
                continue
            status = None if workout.log is None else _value(workout.log.status)
            if status in {"completed", "skipped"}:
                continue
            today = getattr(self.service, "_today", lambda: workout.scheduled_date)()
            day_label = "today" if workout.scheduled_date == today else "tomorrow"
            actions.append(
                UnifiedActionItem(
                    stable_key=f"fitness:workout:{workout.scheduled_date.isoformat()}",
                    source_module=self.name,
                    source_entity_type="workout",
                    source_entity_id=workout.scheduled_date.isoformat(),
                    title=f"Complete {day_label}'s {workout.definition.display_name} workout",
                    priority=UnifiedPriority.LOW,
                    importance=1,
                    category="workout",
                    reason="Scheduled training day; keep the plan flexible around true deadlines.",
                    source_reference=f"fitness:schedule:{workout.scheduled_date.isoformat()}",
                    sensitivity="sensitive",
                )
            )
        return AdapterResult(actions=tuple(actions))


class CalendarContextAdapter:
    name = "calendar"

    def __init__(self, service: CalendarApplicationService, timezone_name: str) -> None:
        self.service = service
        self.timezone = ZoneInfo(timezone_name)

    def collect(self, actor: ActorContext, now: datetime) -> AdapterResult:
        today = now.astimezone(self.timezone).date()
        timeline = []
        for event_date in (today, today + timedelta(days=1)):
          for event in self.service.events_for_date(actor, event_date):
            if event.all_day:
                timeline.append(
                    TimelineItem(
                        stable_key=f"calendar:event:{event.id}",
                        title=event.title,
                        source_module=self.name,
                        source_reference=f"{event.source}:{event.calendar_id}:{event.id}",
                        all_day=True,
                        start_date=event.start_date,
                        end_date_exclusive=event.end_date_exclusive,
                        category="calendar_event",
                        location=event.location,
                    )
                )
            else:
                timeline.append(
                    TimelineItem(
                        stable_key=f"calendar:event:{event.id}",
                        title=event.title,
                        source_module=self.name,
                        source_reference=f"{event.source}:{event.calendar_id}:{event.id}",
                        starts_at=event.starts_at.astimezone(self.timezone),
                        ends_at=event.ends_at.astimezone(self.timezone),
                        category="calendar_event",
                        location=event.location,
                    )
                )
        return AdapterResult(timeline=tuple(timeline))


class NewsBriefAdapter:
    name = "news"

    def __init__(self, service: NewsQueryService, *, briefing_path=None, timezone_name=None) -> None:
        self.service = service
        self.briefing_path = briefing_path
        self.briefing_timezone = ZoneInfo(timezone_name) if timezone_name else None

    def collect(self, actor: ActorContext, now: datetime) -> AdapterResult:
        del actor
        if self.briefing_path is not None:
            from app.modules.news.briefing import read_briefing

            local_now = now.astimezone(self.briefing_timezone) if self.briefing_timezone else now
            briefing = read_briefing(self.briefing_path, local_now)
            return AdapterResult(news=(NewsBrief(
                title="Portfolio",
                detail=briefing or "Today's written news briefing is not ready yet. Check back after the scheduled update.",
                editorial=True,
                daily_detail=read_briefing(self.briefing_path, local_now, compact=True) or "",
            ),))
        stories = self.service.recent(hours=48, limit=5).stories
        briefs = []
        for story in stories:
            article = story.primary
            if article.importance < 4:
                continue
            related = ", ".join(article.related_tickers + article.related_topics) or "General news"
            briefs.append(
                NewsBrief(
                    title=article.headline,
                    detail=f"Publisher excerpt — {related}: {article.description or article.summary}",
                    url=article.url,
                    importance=article.importance,
                )
            )
        return AdapterResult(news=tuple(briefs))


def _career_entity(item) -> tuple[str, int]:
    if item.interview_id is not None:
        return "interview", item.interview_id
    if item.followup_id is not None:
        return "followup", item.followup_id
    if item.application_id is not None:
        return "application", item.application_id
    if item.opportunity_id is not None:
        return "opportunity", item.opportunity_id
    return item.kind.value, item.reference_id


def _due_reason(value: datetime | None, today: date, timezone: ZoneInfo, *, prefix: str) -> str:
    if value is None:
        return f"{prefix} is explicitly marked for attention"
    days = (value.astimezone(timezone).date() - today).days
    if days < 0:
        return f"{prefix} overdue by {abs(days)} day{'s' if abs(days) != 1 else ''}"
    if days == 0:
        return f"{prefix} due today"
    if days == 1:
        return f"{prefix} due tomorrow"
    return f"{prefix} due in {days} days"


def _value(value: object) -> str:
    return str(getattr(value, "value", value)).strip().casefold().replace("-", "_")


__all__ = [
    "AdapterResult", "CalendarContextAdapter", "CareerActionAdapter",
    "EmailActionAdapter", "FitnessActionAdapter", "NewsBriefAdapter",
    "SHPEActionAdapter", "SchoolActionAdapter", "UnifiedAdapter",
]
