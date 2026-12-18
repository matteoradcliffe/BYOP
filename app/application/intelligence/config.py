from __future__ import annotations

from dataclasses import dataclass
from datetime import time
from pathlib import Path

from app.core.config import PROJECT_ROOT, load_yaml


@dataclass(frozen=True, slots=True)
class IntelligenceConfig:
    max_priority_items: int = 5
    morning_max_timeline_items: int = 6
    morning_max_priorities: int = 5
    morning_max_attention_items: int = 4
    morning_max_news_items: int = 2
    today_max_timeline_items: int = 8
    today_max_priorities: int = 5
    today_max_news_items: int = 1
    deduplication_enabled: bool = True
    fuzzy_similarity_threshold: float = 0.72
    due_date_tolerance_days: int = 1
    planning_day_start: time = time(8, 0)
    planning_day_end: time = time(22, 0)
    minimum_useful_window_minutes: int = 30
    maximum_knowledge_references: int = 2

    def __post_init__(self) -> None:
        for name in (
            "max_priority_items", "morning_max_timeline_items",
            "morning_max_priorities", "morning_max_attention_items",
            "morning_max_news_items", "today_max_timeline_items",
            "today_max_priorities", "today_max_news_items",
            "minimum_useful_window_minutes", "maximum_knowledge_references",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"intelligence {name} must be a positive integer")
        if not 0.5 <= self.fuzzy_similarity_threshold <= 1.0:
            raise ValueError("intelligence fuzzy similarity threshold must be from 0.5 to 1")
        if not 0 <= self.due_date_tolerance_days <= 7:
            raise ValueError("intelligence due-date tolerance must be from 0 to 7 days")
        if self.planning_day_end <= self.planning_day_start:
            raise ValueError("intelligence planning day must end after it starts")


def load_intelligence_config(path: Path | None = None) -> IntelligenceConfig:
    raw = load_yaml(path or PROJECT_ROOT / "config" / "intelligence.yaml")
    root = _mapping(raw, "intelligence")
    priorities = _mapping(root, "priorities")
    morning = _mapping(root, "morning")
    today = _mapping(root, "today")
    deduplication = _mapping(root, "deduplication")
    availability = _mapping(root, "availability")
    knowledge = _mapping(root, "knowledge")
    return IntelligenceConfig(
        max_priority_items=priorities.get("max_items", 5),
        morning_max_timeline_items=morning.get("max_timeline_items", 6),
        morning_max_priorities=morning.get("max_priorities", 5),
        morning_max_attention_items=morning.get("max_attention_items", 4),
        morning_max_news_items=morning.get("max_news_items", 2),
        today_max_timeline_items=today.get("max_timeline_items", 8),
        today_max_priorities=today.get("max_priorities", 5),
        today_max_news_items=today.get("max_news_items", 1),
        deduplication_enabled=deduplication.get("enabled", True),
        fuzzy_similarity_threshold=float(deduplication.get("strong_similarity", 0.72)),
        due_date_tolerance_days=deduplication.get("due_date_tolerance_days", 1),
        planning_day_start=_time(availability.get("day_start", "08:00"), "day_start"),
        planning_day_end=_time(availability.get("day_end", "22:00"), "day_end"),
        minimum_useful_window_minutes=availability.get("minimum_useful_window_minutes", 30),
        maximum_knowledge_references=knowledge.get("max_references", 2),
    )


def _mapping(root: dict[str, object], key: str) -> dict[str, object]:
    value = root.get(key, {})
    if not isinstance(value, dict):
        raise ValueError(f"intelligence.{key} must be a mapping")
    return value


def _time(value: object, field_name: str) -> time:
    if not isinstance(value, str):
        raise ValueError(f"intelligence {field_name} must be HH:MM")
    try:
        parsed = time.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"intelligence {field_name} must be HH:MM") from exc
    if parsed.second or parsed.microsecond or parsed.tzinfo is not None:
        raise ValueError(f"intelligence {field_name} must be local HH:MM")
    return parsed


__all__ = ["IntelligenceConfig", "load_intelligence_config"]
