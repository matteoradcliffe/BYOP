from __future__ import annotations

import logging
from dataclasses import replace
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.application.knowledge_career import CareerKnowledgeEnricher
from app.core.actors import ActorContext, OwnerAuthorizationPolicy

from .adapters import UnifiedAdapter
from .availability import AvailabilityMatcher
from .config import IntelligenceConfig
from .deduplication import ActionDeduplicator
from .models import (
    KnowledgeReference,
    TimelineItem,
    UnifiedActionItem,
    UnifiedReport,
    UnifiedSnapshot,
    UnifiedUrgency,
)
from .priority import UnifiedPriorityEngine


LOGGER = logging.getLogger(__name__)


class UnifiedIntelligenceService:
    """Read-focused orchestration over module-owned application services."""

    def __init__(
        self,
        adapters: tuple[UnifiedAdapter, ...],
        authorization: OwnerAuthorizationPolicy,
        timezone_name: str,
        config: IntelligenceConfig,
        *,
        career_knowledge_enricher: CareerKnowledgeEnricher | None = None,
        clock=None,
    ) -> None:
        self.adapters = adapters
        self.authorization = authorization
        self.timezone_name = timezone_name
        self.timezone = ZoneInfo(timezone_name)
        self.config = config
        self.career_knowledge_enricher = career_knowledge_enricher
        self.clock = clock or (lambda: datetime.now(UTC))
        self.deduplicator = ActionDeduplicator(
            enabled=config.deduplication_enabled,
            fuzzy_similarity_threshold=config.fuzzy_similarity_threshold,
            due_date_tolerance_days=config.due_date_tolerance_days,
        )
        self.priority_engine = UnifiedPriorityEngine(timezone_name)
        self.availability_matcher = AvailabilityMatcher(timezone_name, config)

    def snapshot(self, actor: ActorContext) -> UnifiedSnapshot:
        self.authorization.require_read(actor)
        now = self._now()
        actions = []
        timeline = []
        news = []
        unavailable = []
        available_names = set()
        for adapter in self.adapters:
            try:
                result = adapter.collect(actor, now)
            except Exception as exc:
                LOGGER.warning(
                    "Unified adapter unavailable: %s (%s)",
                    adapter.name,
                    type(exc).__name__,
                )
                unavailable.append(adapter.name)
                continue
            available_names.add(adapter.name)
            actions.extend(result.actions)
            timeline.extend(result.timeline)
            news.extend(result.news)

        grouped = self.deduplicator.group(tuple(actions))
        ranked = self.priority_engine.rank(grouped, now=now)
        ranked, knowledge_failed = self._enrich_knowledge(actor, ranked)
        if knowledge_failed:
            unavailable.append("knowledge")

        ordered_timeline = _deduplicate_timeline(tuple(timeline))
        windows = (
            self.availability_matcher.free_windows(
                now.astimezone(self.timezone).date(), ordered_timeline, now=now
            )
            if "calendar" in available_names
            else None
        )
        ranked = tuple(
            replace(
                item,
                availability=self.availability_matcher.match(item, windows, now=now),
            )
            if item.estimated_minutes is not None
            else item
            for item in ranked
        )
        return UnifiedSnapshot(
            generated_at=now.astimezone(self.timezone),
            actions=ranked,
            timeline=ordered_timeline,
            news=tuple(sorted(news, key=lambda item: (-item.importance, item.title.casefold()))),
            unavailable_modules=tuple(dict.fromkeys(unavailable)),
        )

    def priorities(self, actor: ActorContext) -> UnifiedReport:
        snapshot = self.snapshot(actor)
        return UnifiedReport(
            generated_at=snapshot.generated_at,
            title="Priorities",
            priorities=snapshot.actions[: self.config.max_priority_items],
            unavailable_modules=snapshot.unavailable_modules,
        )

    def today(self, actor: ActorContext) -> UnifiedReport:
        snapshot = self.snapshot(actor)
        return self._daily_report(snapshot, title="Today", morning=False, day_offset=0)

    def tomorrow(self, actor: ActorContext) -> UnifiedReport:
        snapshot = self.snapshot(actor)
        return self._daily_report(snapshot, title="Tomorrow", morning=False, day_offset=1)

    def morning(self, actor: ActorContext) -> UnifiedReport:
        snapshot = self.snapshot(actor)
        return self._daily_report(snapshot, title="Good morning", morning=True)

    def next_action(self, actor: ActorContext) -> UnifiedReport:
        snapshot = self.snapshot(actor)
        preferred = next(
            (item for item in snapshot.actions if item.source_module != "fitness"),
            snapshot.actions[0] if snapshot.actions else None,
        )
        return UnifiedReport(
            generated_at=snapshot.generated_at,
            title="Do Next",
            priorities=() if preferred is None else (preferred,),
            unavailable_modules=snapshot.unavailable_modules,
        )

    def _daily_report(
        self, snapshot: UnifiedSnapshot, *, title: str, morning: bool, day_offset: int = 0
    ) -> UnifiedReport:
        timeline_limit = (
            self.config.morning_max_timeline_items
            if morning
            else self.config.today_max_timeline_items
        )
        priority_limit = (
            self.config.morning_max_priorities
            if morning
            else self.config.today_max_priorities
        )
        news_limit = (
            self.config.morning_max_news_items
            if morning
            else self.config.today_max_news_items
        )
        local_today = snapshot.generated_at.astimezone(self.timezone).date()
        target_date = local_today.fromordinal(local_today.toordinal() + day_offset)

        def action_date(item):
            if item.due_date is not None:
                return item.due_date
            if item.due_at is not None:
                return item.due_at.astimezone(self.timezone).date()
            if item.source_module == "fitness":
                try:
                    return datetime.fromisoformat(item.source_entity_id).date()
                except ValueError:
                    return None
            return None

        nonfitness = tuple(
            item for item in snapshot.actions
            if item.source_module != "fitness"
            and (day_offset == 0 or action_date(item) == target_date)
        )
        fitness = next(
            (item for item in snapshot.actions
             if item.source_module == "fitness"
             and (action_date(item) == target_date or (day_offset == 0 and action_date(item) is None))),
            None,
        )
        priorities = nonfitness[:priority_limit]
        priority_keys = {item.stable_key for item in priorities}
        attention = tuple(
            item for item in nonfitness
            if item.stable_key not in priority_keys
            and (item.urgency is UnifiedUrgency.OVERDUE or item.category == "account_security")
        )[: self.config.morning_max_attention_items]
        return UnifiedReport(
            generated_at=snapshot.generated_at,
            title=title,
            timeline=tuple(
                item for item in snapshot.timeline
                if _timeline_date(item, self.timezone) == target_date
            )[:timeline_limit],
            priorities=priorities,
            attention_items=attention,
            fitness_action=fitness,
            news=snapshot.news[:news_limit],
            unavailable_modules=snapshot.unavailable_modules,
        )

    def _enrich_knowledge(
        self,
        actor: ActorContext,
        actions: tuple[UnifiedActionItem, ...],
    ) -> tuple[tuple[UnifiedActionItem, ...], bool]:
        enricher = self.career_knowledge_enricher
        if enricher is None:
            return actions, False
        output = []
        failed = False
        for action in actions:
            if action.category != "interview":
                output.append(action)
                continue
            application_id = _related_id(action, "career", "application")
            if application_id is None:
                output.append(action)
                continue
            try:
                answer = enricher.prepare(
                    actor,
                    "interview preparation project teamwork technical background",
                    application_id=application_id,
                )
            except Exception as exc:
                LOGGER.warning(
                    "Knowledge enrichment omitted from Unified Intelligence: %s",
                    type(exc).__name__,
                )
                failed = True
                output.append(action)
                continue
            references = tuple(
                KnowledgeReference(
                    citation.label,
                    citation.document_id,
                    citation.chunk_id,
                    citation.source_reference or "",
                )
                for citation in answer.citations[: self.config.maximum_knowledge_references]
            )
            output.append(replace(action, knowledge_references=references))
        return tuple(output), failed

    def _now(self) -> datetime:
        value = self.clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Unified Intelligence clock must be timezone-aware")
        return value.astimezone(UTC)


def _related_id(
    action: UnifiedActionItem, module: str, entity_type: str
) -> int | None:
    prefix = f"{module}:{entity_type}:"
    for key in action.all_entity_keys:
        if key.startswith(prefix):
            raw = key.removeprefix(prefix)
            if raw.isdecimal() and int(raw) > 0:
                return int(raw)
    return None


def _deduplicate_timeline(items: tuple[TimelineItem, ...]) -> tuple[TimelineItem, ...]:
    selected = {}
    signatures = set()
    for item in sorted(items, key=_timeline_key):
        signature = (
            " ".join(item.title.casefold().split()),
            item.all_day,
            item.starts_at,
            item.ends_at,
            item.start_date,
            item.end_date_exclusive,
        )
        if signature in signatures or item.stable_key in selected:
            continue
        signatures.add(signature)
        selected[item.stable_key] = item
    return tuple(selected.values())


def _timeline_key(item: TimelineItem) -> tuple[object, ...]:
    return (
        0 if item.all_day else 1,
        item.start_date if item.all_day else item.starts_at,
        item.title.casefold(),
        item.stable_key,
    )


def _timeline_date(item: TimelineItem, timezone: ZoneInfo):
    return item.start_date if item.all_day else item.starts_at.astimezone(timezone).date()


__all__ = ["UnifiedIntelligenceService"]
