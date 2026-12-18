from __future__ import annotations

import re
from dataclasses import replace
from datetime import date

from .models import DuplicateConfidence, UnifiedActionItem, UnifiedPriority


_TOKENS = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset({
    "a", "an", "and", "for", "from", "in", "of", "on", "the", "to", "with",
    "complete", "finish", "send", "submit", "task", "today", "tomorrow",
})
_PRIORITY_ORDER = {
    UnifiedPriority.CRITICAL: 0,
    UnifiedPriority.HIGH: 1,
    UnifiedPriority.NORMAL: 2,
    UnifiedPriority.LOW: 3,
}


class ActionDeduplicator:
    """Group only exact or strong same-obligation signals; never mutate sources."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        fuzzy_similarity_threshold: float = 0.72,
        due_date_tolerance_days: int = 1,
    ) -> None:
        self.enabled = enabled
        self.fuzzy_similarity_threshold = fuzzy_similarity_threshold
        self.due_date_tolerance_days = due_date_tolerance_days

    def group(self, actions: tuple[UnifiedActionItem, ...]) -> tuple[UnifiedActionItem, ...]:
        ordered = sorted(actions, key=lambda item: item.stable_key)
        if not self.enabled:
            return tuple(ordered)
        groups: list[UnifiedActionItem] = []
        for action in ordered:
            match_index = None
            confidence = None
            for index, existing in enumerate(groups):
                confidence = self._confidence(existing, action)
                if confidence is not None:
                    match_index = index
                    break
            if match_index is None:
                groups.append(action)
            else:
                groups[match_index] = _merge(groups[match_index], action, confidence)
        return tuple(groups)

    def _confidence(
        self, left: UnifiedActionItem, right: UnifiedActionItem
    ) -> DuplicateConfidence | None:
        if left.stable_key == right.stable_key:
            return DuplicateConfidence.EXACT
        if left.source_module == right.source_module:
            return None
        if left.primary_entity_key in right.related_entity_keys or right.primary_entity_key in left.related_entity_keys:
            return DuplicateConfidence.EXACT
        left_tokens = _title_tokens(left.title)
        right_tokens = _title_tokens(right.title)
        if not _due_compatible(left, right, self.due_date_tolerance_days):
            return None
        if left_tokens == right_tokens and len(left_tokens) >= 3:
            return DuplicateConfidence.STRONG
        explicit_context = bool(left.all_entity_keys & right.all_entity_keys)
        if not explicit_context:
            return None
        similarity = _similarity(left_tokens, right_tokens)
        if similarity >= self.fuzzy_similarity_threshold:
            return DuplicateConfidence.STRONG
        if left_tokens & right_tokens and min(len(left_tokens), len(right_tokens)) <= 3:
            return DuplicateConfidence.STRONG
        return None


def _merge(
    left: UnifiedActionItem,
    right: UnifiedActionItem,
    confidence: DuplicateConfidence,
) -> UnifiedActionItem:
    canonical, secondary = _canonical(left, right)
    modules = sorted({source.module.title() for source in (*canonical.sources, *secondary.sources)})
    reason = canonical.reason.rstrip(" .")
    reference_note = f"Also referenced by: {', '.join(module for module in modules if module.casefold() != canonical.source_module)}"
    if reference_note != "Also referenced by: ":
        reason = f"{reason}. {reference_note}."
    priority = min((left.priority, right.priority), key=_PRIORITY_ORDER.get)
    return replace(
        canonical,
        due_at=_earliest(left.due_at, right.due_at),
        due_date=_earliest(left.due_date, right.due_date),
        starts_at=_earliest(left.starts_at, right.starts_at),
        estimated_minutes=canonical.estimated_minutes or secondary.estimated_minutes,
        priority=priority,
        importance=max(left.importance, right.importance),
        reason=reason,
        related_entity_keys=tuple(dict.fromkeys((*left.related_entity_keys, *right.related_entity_keys))),
        sources=tuple(dict.fromkeys((*left.sources, *right.sources))),
        duplicate_confidence=confidence,
        knowledge_references=tuple(dict.fromkeys((*left.knowledge_references, *right.knowledge_references))),
    )


def _canonical(
    left: UnifiedActionItem, right: UnifiedActionItem
) -> tuple[UnifiedActionItem, UnifiedActionItem]:
    def key(item: UnifiedActionItem) -> tuple[int, int, str]:
        return (
            1 if item.source_module == "email" else 0,
            _PRIORITY_ORDER[item.priority],
            item.stable_key,
        )
    return (left, right) if key(left) <= key(right) else (right, left)


def _title_tokens(value: str) -> frozenset[str]:
    return frozenset(
        token for token in _TOKENS.findall(value.casefold()) if token not in _STOPWORDS
    )


def _similarity(left: frozenset[str], right: frozenset[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _due_compatible(
    left: UnifiedActionItem, right: UnifiedActionItem, tolerance: int
) -> bool:
    left_date = _due_date(left)
    right_date = _due_date(right)
    if left_date is None or right_date is None:
        return left_date is None and right_date is None
    return abs((left_date - right_date).days) <= tolerance


def _due_date(item: UnifiedActionItem) -> date | None:
    if item.due_date is not None:
        return item.due_date
    return None if item.due_at is None else item.due_at.date()


def _earliest(left, right):
    if left is None:
        return right
    if right is None:
        return left
    return min(left, right)


__all__ = ["ActionDeduplicator"]
