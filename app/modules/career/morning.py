from __future__ import annotations

from datetime import date, datetime

from app.core.actors import ActorContext, ActorSource
from app.core.modules import MorningItem, MorningSection

from .prioritization import CareerPriority, CareerPriorityKind


_MORNING_ACTOR = ActorContext(
    actor_id="career-morning",
    display_name="Career morning contributor",
    source=ActorSource.SYSTEM,
)


class CareerMorningContributor:
    """Return only the small set of Career items useful at daybreak."""

    name = "career"
    title = "Career"
    priority = 12

    def __init__(self, service: object, *, max_items: int | None = None) -> None:
        configured_limit = getattr(getattr(service, "config", None), "morning_max_items", 5)
        resolved_limit = configured_limit if max_items is None else max_items
        if (
            isinstance(resolved_limit, bool)
            or not isinstance(resolved_limit, int)
            or not 1 <= resolved_limit <= 10
        ):
            raise ValueError("max_items must be an integer from 1 to 10")
        self.service = service
        self.max_items = resolved_limit

    def build_morning_section(self) -> MorningSection | None:
        now = self.service.current_time()
        if (
            not isinstance(now, datetime)
            or now.tzinfo is None
            or now.utcoffset() is None
        ):
            raise ValueError("Career service time must be timezone-aware")
        fetch_limit = max(20, self.max_items * 4)
        priorities = tuple(
            self.service.career_priorities(_MORNING_ACTOR, limit=fetch_limit)
        )
        today = now.date()

        ordered: list[CareerPriority] = []
        ordered.extend(
            item
            for item in priorities
            if item.kind is CareerPriorityKind.INTERVIEW
            and _within_today_or_tomorrow(item, today, now)
        )
        ordered.extend(
            item
            for item in priorities
            if item.kind is CareerPriorityKind.FOLLOWUP
        )
        ordered.extend(
            item
            for item in priorities
            if item.kind is CareerPriorityKind.APPLICATION_ACTION
            and _priority_date(item, now) == today
        )
        ordered.extend(
            item
            for item in priorities
            if item.kind is CareerPriorityKind.OPPORTUNITY_DEADLINE
        )
        ordered.extend(
            item
            for item in priorities
            if item.kind is CareerPriorityKind.STALE_APPLICATION
        )

        seen: set[tuple[CareerPriorityKind, int]] = set()
        items: list[MorningItem] = []
        for priority in ordered:
            key = (priority.kind, priority.reference_id)
            if key in seen:
                continue
            seen.add(key)
            items.append(
                MorningItem(
                    title=priority.title,
                    detail=" - ".join(priority.reasons[:2]),
                )
            )
            if len(items) >= self.max_items:
                break

        if not items:
            return None
        return MorningSection(
            module=self.name,
            title=self.title,
            items=tuple(items),
            priority=self.priority,
        )


def _within_today_or_tomorrow(
    priority: CareerPriority,
    today: date,
    now: datetime,
) -> bool:
    value = _priority_date(priority, now)
    return value is not None and 0 <= (value - today).days <= 1


def _priority_date(priority: CareerPriority, now: datetime) -> date | None:
    if priority.due_date is not None:
        return priority.due_date
    if priority.due_at is not None:
        return priority.due_at.astimezone(now.tzinfo).date()
    return None


__all__ = ["CareerMorningContributor"]
