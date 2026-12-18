from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from .models import UnifiedActionItem, UnifiedPriority, UnifiedUrgency


_URGENCY_POINTS = {
    UnifiedUrgency.OVERDUE: 55,
    UnifiedUrgency.TODAY: 45,
    UnifiedUrgency.TOMORROW: 32,
    UnifiedUrgency.SOON: 18,
    UnifiedUrgency.LATER: 6,
    UnifiedUrgency.UNSCHEDULED: 0,
}
_PRIORITY_POINTS = {
    UnifiedPriority.CRITICAL: 45,
    UnifiedPriority.HIGH: 28,
    UnifiedPriority.NORMAL: 12,
    UnifiedPriority.LOW: 0,
}
_URGENCY_ORDER = {value: index for index, value in enumerate(UnifiedUrgency)}
_PRIORITY_ORDER = {value: index for index, value in enumerate(UnifiedPriority)}


class UnifiedPriorityEngine:
    """Deterministic cross-module ranking with explainable, bounded factors."""

    def __init__(self, timezone_name: str) -> None:
        self.timezone = ZoneInfo(timezone_name)

    def rank(
        self,
        actions: tuple[UnifiedActionItem, ...],
        *,
        now: datetime,
    ) -> tuple[UnifiedActionItem, ...]:
        local_now = now.astimezone(self.timezone)
        ranked = []
        for item in actions:
            if not item.actionable or item.status in {"completed", "cancelled", "done", "skipped"}:
                continue
            urgency, timing_reason = self._urgency(item, local_now)
            score = (
                _URGENCY_POINTS[urgency]
                + _PRIORITY_POINTS[item.priority]
                + item.importance * 3
                + (12 if item.category == "account_security" else 0)
                + (8 if item.category == "interview" else 0)
                - (38 if item.source_module == "fitness" else 0)
            )
            reason = item.reason.rstrip(" .")
            if timing_reason and timing_reason.casefold() not in reason.casefold():
                reason = f"{timing_reason}. {reason}"
            ranked.append(item.with_ranking(score, urgency, reason + "."))
        ranked.sort(
            key=lambda item: (
                -item.ranking_score,
                _URGENCY_ORDER[item.urgency],
                _PRIORITY_ORDER[item.priority],
                _deadline_key(item),
                item.source_module,
                item.title.casefold(),
                item.stable_key,
            )
        )
        return tuple(ranked)

    def _urgency(
        self, item: UnifiedActionItem, local_now: datetime
    ) -> tuple[UnifiedUrgency, str]:
        if item.due_date is not None:
            days = (item.due_date - local_now.date()).days
        elif item.due_at is not None:
            local_due = item.due_at.astimezone(self.timezone)
            if local_due < local_now:
                days = -1
            else:
                days = (local_due.date() - local_now.date()).days
        elif item.starts_at is not None:
            local_start = item.starts_at.astimezone(self.timezone)
            if local_start < local_now:
                days = -1
            else:
                days = (local_start.date() - local_now.date()).days
        else:
            return UnifiedUrgency.UNSCHEDULED, "No explicit deadline"
        if days < 0:
            return UnifiedUrgency.OVERDUE, "Overdue"
        if days == 0:
            return UnifiedUrgency.TODAY, "Due or scheduled today"
        if days == 1:
            return UnifiedUrgency.TOMORROW, "Due or scheduled tomorrow"
        if days <= 7:
            return UnifiedUrgency.SOON, f"Due in {days} days"
        return UnifiedUrgency.LATER, f"Due in {days} days"


def _deadline_key(item: UnifiedActionItem) -> tuple[int, object]:
    if item.due_at is not None:
        return (0, item.due_at.timestamp())
    if item.due_date is not None:
        return (1, item.due_date.toordinal())
    if item.starts_at is not None:
        return (2, item.starts_at.timestamp())
    return (3, float("inf"))


__all__ = ["UnifiedPriorityEngine"]
