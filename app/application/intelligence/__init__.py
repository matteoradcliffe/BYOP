"""Unified, read-focused orchestration across module-owned services."""

from .adapters import (
    CalendarContextAdapter,
    CareerActionAdapter,
    EmailActionAdapter,
    FitnessActionAdapter,
    NewsBriefAdapter,
    SHPEActionAdapter,
    SchoolActionAdapter,
)
from .availability import AvailabilityMatcher, FreeWindow
from .config import IntelligenceConfig, load_intelligence_config
from .deduplication import ActionDeduplicator
from .models import (
    ActionSource,
    AvailabilityFit,
    AvailabilityMatch,
    DuplicateConfidence,
    KnowledgeReference,
    NewsBrief,
    TimelineItem,
    UnifiedActionItem,
    UnifiedPriority,
    UnifiedReport,
    UnifiedSnapshot,
    UnifiedUrgency,
)
from .priority import UnifiedPriorityEngine
from .service import UnifiedIntelligenceService

__all__ = [
    "ActionDeduplicator", "ActionSource", "AvailabilityFit", "AvailabilityMatch",
    "AvailabilityMatcher", "CalendarContextAdapter", "CareerActionAdapter",
    "DuplicateConfidence", "EmailActionAdapter", "FitnessActionAdapter", "FreeWindow",
    "IntelligenceConfig", "KnowledgeReference", "NewsBrief", "NewsBriefAdapter",
    "SHPEActionAdapter", "SchoolActionAdapter", "TimelineItem", "UnifiedActionItem",
    "UnifiedIntelligenceService", "UnifiedPriority", "UnifiedPriorityEngine",
    "UnifiedReport", "UnifiedSnapshot", "UnifiedUrgency", "load_intelligence_config",
]
