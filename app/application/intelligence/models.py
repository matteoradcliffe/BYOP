from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime
from enum import StrEnum


class UnifiedPriority(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    NORMAL = "normal"
    LOW = "low"


class UnifiedUrgency(StrEnum):
    OVERDUE = "overdue"
    TODAY = "today"
    TOMORROW = "tomorrow"
    SOON = "soon"
    LATER = "later"
    UNSCHEDULED = "unscheduled"


class DuplicateConfidence(StrEnum):
    EXACT = "exact"
    STRONG = "strong"


class AvailabilityFit(StrEnum):
    FITS_NOW = "fits_now"
    FITS_LATER = "fits_later"
    NO_SINGLE_WINDOW = "no_single_window"
    EFFORT_UNKNOWN = "effort_unknown"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class ActionSource:
    module: str
    entity_type: str
    entity_id: str
    reference: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "module", _key(self.module, "source module"))
        object.__setattr__(self, "entity_type", _key(self.entity_type, "entity type"))
        object.__setattr__(self, "entity_id", _text(self.entity_id, "entity id", 200))
        object.__setattr__(self, "reference", _optional(self.reference, 500))

    @property
    def entity_key(self) -> str:
        return f"{self.module}:{self.entity_type}:{self.entity_id}"


@dataclass(frozen=True, slots=True)
class KnowledgeReference:
    label: str
    document_id: int
    chunk_id: int
    source_reference: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "label", _text(self.label, "citation label", 400))
        if self.document_id < 1 or self.chunk_id < 1:
            raise ValueError("Knowledge citation IDs must be positive")
        object.__setattr__(self, "source_reference", _optional(self.source_reference, 1000))


@dataclass(frozen=True, slots=True)
class AvailabilityMatch:
    fit: AvailabilityFit | str
    reason: str
    window_start: datetime | None = None
    window_end: datetime | None = None
    largest_window_minutes: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "fit", AvailabilityFit(self.fit))
        object.__setattr__(self, "reason", _text(self.reason, "availability reason", 500))
        if (self.window_start is None) != (self.window_end is None):
            raise ValueError("Availability window boundaries must be paired")
        if self.window_start is not None:
            _aware(self.window_start, "window_start")
            _aware(self.window_end, "window_end")
            if self.window_end <= self.window_start:
                raise ValueError("Availability window must end after it starts")
        if self.largest_window_minutes is not None and self.largest_window_minutes < 0:
            raise ValueError("largest_window_minutes cannot be negative")


@dataclass(frozen=True, slots=True)
class UnifiedActionItem:
    stable_key: str
    source_module: str
    source_entity_type: str
    source_entity_id: str
    title: str
    reason: str
    due_at: datetime | None = None
    due_date: date | None = None
    starts_at: datetime | None = None
    estimated_minutes: int | None = None
    priority: UnifiedPriority | str = UnifiedPriority.NORMAL
    urgency: UnifiedUrgency | str = UnifiedUrgency.UNSCHEDULED
    importance: int = 3
    status: str = "pending"
    category: str = "general"
    actionable: bool = True
    description: str = ""
    source_reference: str = ""
    related_entity_keys: tuple[str, ...] = ()
    sensitivity: str = "personal"
    sources: tuple[ActionSource, ...] = ()
    duplicate_confidence: DuplicateConfidence | str | None = None
    knowledge_references: tuple[KnowledgeReference, ...] = ()
    availability: AvailabilityMatch | None = None
    ranking_score: int = field(default=0, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "stable_key", _key(self.stable_key, "stable key", allow_colon=True))
        module = _key(self.source_module, "source module")
        entity_type = _key(self.source_entity_type, "source entity type")
        entity_id = _text(self.source_entity_id, "source entity id", 200)
        object.__setattr__(self, "source_module", module)
        object.__setattr__(self, "source_entity_type", entity_type)
        object.__setattr__(self, "source_entity_id", entity_id)
        object.__setattr__(self, "title", _text(self.title, "action title", 300))
        object.__setattr__(self, "reason", _text(self.reason, "action reason", 700))
        object.__setattr__(self, "description", _optional(self.description, 1000))
        object.__setattr__(self, "source_reference", _optional(self.source_reference, 1000))
        if self.due_at is not None:
            _aware(self.due_at, "due_at")
        if isinstance(self.due_date, datetime):
            raise ValueError("due_date must not include a time")
        if self.starts_at is not None:
            _aware(self.starts_at, "starts_at")
        if self.estimated_minutes is not None and self.estimated_minutes < 1:
            raise ValueError("estimated_minutes must be positive")
        object.__setattr__(self, "priority", UnifiedPriority(self.priority))
        object.__setattr__(self, "urgency", UnifiedUrgency(self.urgency))
        if not 1 <= self.importance <= 5:
            raise ValueError("importance must be from 1 to 5")
        object.__setattr__(self, "status", _key(self.status, "status"))
        object.__setattr__(self, "category", _key(self.category, "category"))
        if not isinstance(self.actionable, bool):
            raise ValueError("actionable must be true or false")
        if self.sensitivity not in {"normal", "personal", "sensitive"}:
            raise ValueError("unsupported action sensitivity")
        related = tuple(dict.fromkeys(_entity_key(value) for value in self.related_entity_keys))
        object.__setattr__(self, "related_entity_keys", related)
        primary = ActionSource(module, entity_type, entity_id, self.source_reference)
        sources = tuple(dict.fromkeys((primary, *self.sources)))
        object.__setattr__(self, "sources", sources)
        if self.duplicate_confidence is not None:
            object.__setattr__(self, "duplicate_confidence", DuplicateConfidence(self.duplicate_confidence))
        object.__setattr__(self, "knowledge_references", tuple(dict.fromkeys(self.knowledge_references)))

    @property
    def primary_entity_key(self) -> str:
        return f"{self.source_module}:{self.source_entity_type}:{self.source_entity_id}"

    @property
    def all_entity_keys(self) -> frozenset[str]:
        return frozenset(
            (*self.related_entity_keys, *(source.entity_key for source in self.sources))
        )

    def with_ranking(self, score: int, urgency: UnifiedUrgency, reason: str) -> "UnifiedActionItem":
        return replace(self, ranking_score=score, urgency=urgency, reason=reason)


@dataclass(frozen=True, slots=True)
class TimelineItem:
    stable_key: str
    title: str
    source_module: str
    source_reference: str = ""
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    all_day: bool = False
    start_date: date | None = None
    end_date_exclusive: date | None = None
    category: str = "commitment"
    location: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "stable_key", _key(self.stable_key, "timeline key", allow_colon=True))
        object.__setattr__(self, "title", _text(self.title, "timeline title", 300))
        object.__setattr__(self, "source_module", _key(self.source_module, "timeline source"))
        object.__setattr__(self, "source_reference", _optional(self.source_reference, 1000))
        object.__setattr__(self, "category", _key(self.category, "timeline category"))
        object.__setattr__(self, "location", _optional(self.location, 300))
        if self.all_day:
            if self.start_date is None or self.end_date_exclusive is None:
                raise ValueError("all-day timeline items require date boundaries")
            if self.end_date_exclusive <= self.start_date:
                raise ValueError("all-day end date must follow start date")
            if self.starts_at is not None or self.ends_at is not None:
                raise ValueError("all-day timeline items cannot have timed boundaries")
        else:
            if self.starts_at is None or self.ends_at is None:
                raise ValueError("timed timeline items require both boundaries")
            _aware(self.starts_at, "starts_at")
            _aware(self.ends_at, "ends_at")
            if self.ends_at <= self.starts_at:
                raise ValueError("timeline item must end after it starts")


@dataclass(frozen=True, slots=True)
class NewsBrief:
    title: str
    detail: str
    url: str = ""
    importance: int = 1
    editorial: bool = False
    daily_detail: str = ""


@dataclass(frozen=True, slots=True)
class UnifiedSnapshot:
    generated_at: datetime
    actions: tuple[UnifiedActionItem, ...]
    timeline: tuple[TimelineItem, ...]
    news: tuple[NewsBrief, ...] = ()
    unavailable_modules: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class UnifiedReport:
    generated_at: datetime
    title: str
    priorities: tuple[UnifiedActionItem, ...]
    timeline: tuple[TimelineItem, ...] = ()
    attention_items: tuple[UnifiedActionItem, ...] = ()
    fitness_action: UnifiedActionItem | None = None
    news: tuple[NewsBrief, ...] = ()
    unavailable_modules: tuple[str, ...] = ()


def _text(value: object, field_name: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text")
    cleaned = " ".join(value.replace("\x00", "").split()).strip()
    if not cleaned:
        raise ValueError(f"{field_name} cannot be empty")
    return cleaned[:maximum]


def _optional(value: object, maximum: int) -> str:
    return " ".join(str(value or "").replace("\x00", "").split()).strip()[:maximum]


def _key(value: object, field_name: str, maximum: int = 200, *, allow_colon: bool = False) -> str:
    text = _text(value, field_name, maximum).casefold().replace("-", " ")
    allowed = "_:" if allow_colon else "_"
    normalized = "_".join(text.split())
    if not all(character.isalnum() or character in allowed for character in normalized):
        raise ValueError(f"{field_name} contains unsupported characters")
    return normalized


def _entity_key(value: object) -> str:
    text = _text(value, "related entity key", 500).casefold()
    parts = text.split(":")
    if len(parts) != 3 or not all(parts):
        raise ValueError("related entity keys must be module:type:id")
    return ":".join(parts)


def _aware(value: datetime, field_name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")


__all__ = [
    "ActionSource", "AvailabilityFit", "AvailabilityMatch", "DuplicateConfidence",
    "KnowledgeReference", "NewsBrief", "TimelineItem", "UnifiedActionItem",
    "UnifiedPriority", "UnifiedReport", "UnifiedSnapshot", "UnifiedUrgency",
]
