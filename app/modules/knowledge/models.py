from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum


class DocumentType(StrEnum):
    RESUME = "resume"
    INTERNSHIP = "internship"
    PROJECT = "project"
    LEADERSHIP = "leadership"
    CERTIFICATION = "certification"
    COURSEWORK = "coursework"
    ACCOMPLISHMENT = "accomplishment"
    INTERVIEW_STORY = "interview_story"
    PORTFOLIO = "portfolio"
    INTERVIEW_NOTES = "interview_notes"
    GENERAL_NOTES = "general_notes"
    OTHER = "other"


class SourceType(StrEnum):
    LOCAL_FILE = "local_file"
    MANUALLY_ENTERED = "manually_entered"
    FUTURE_EMAIL_ATTACHMENT = "future_email_attachment"
    FUTURE_CONNECTOR = "future_connector"
    GENERATED_FIXTURE = "generated_fixture"


class Sensitivity(StrEnum):
    NORMAL = "normal"
    PERSONAL = "personal"
    SENSITIVE = "sensitive"


class DocumentStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class StoryStatus(StrEnum):
    DRAFT = "draft"
    REVIEWED = "reviewed"
    INACTIVE = "inactive"


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class KnowledgeDocument:
    title: str
    document_type: DocumentType | str
    source_type: SourceType | str
    content_hash: str
    lineage_key: str
    version: int
    sensitivity: Sensitivity | str = Sensitivity.PERSONAL
    status: DocumentStatus | str = DocumentStatus.ACTIVE
    source_reference: str | None = None
    original_filename: str | None = None
    supersedes_document_id: int | None = None
    metadata_json: str = "{}"
    chunker_version: str = "section-paragraph-v1"
    chunker_config_json: str = "{}"
    ingested_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _optional_id(self.id, "document id"))
        object.__setattr__(self, "supersedes_document_id", _optional_id(self.supersedes_document_id, "supersedes document id"))
        object.__setattr__(self, "title", _required(self.title, "title", 300))
        object.__setattr__(self, "document_type", DocumentType(self.document_type))
        object.__setattr__(self, "source_type", SourceType(self.source_type))
        object.__setattr__(self, "sensitivity", Sensitivity(self.sensitivity))
        object.__setattr__(self, "status", DocumentStatus(self.status))
        object.__setattr__(self, "content_hash", _hash(self.content_hash))
        object.__setattr__(self, "lineage_key", _required(self.lineage_key, "lineage_key", 500))
        if isinstance(self.version, bool) or not isinstance(self.version, int) or self.version < 1:
            raise ValueError("version must be a positive integer")
        object.__setattr__(self, "source_reference", _optional(self.source_reference, 1000))
        object.__setattr__(self, "original_filename", _optional(self.original_filename, 255))
        object.__setattr__(self, "metadata_json", _required(self.metadata_json, "metadata_json", 100_000))
        object.__setattr__(self, "chunker_version", _required(self.chunker_version, "chunker_version", 100))
        object.__setattr__(self, "chunker_config_json", _required(self.chunker_config_json, "chunker_config_json", 10_000))
        object.__setattr__(self, "ingested_at", _aware(self.ingested_at, "ingested_at"))
        object.__setattr__(self, "updated_at", _aware(self.updated_at, "updated_at"))


@dataclass(frozen=True, slots=True)
class KnowledgeChunk:
    document_id: int
    chunk_index: int
    text: str
    content_hash: str
    character_count: int
    token_count: int
    section_heading: str | None = None
    source_locator: str | None = None
    created_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _optional_id(self.id, "chunk id"))
        if isinstance(self.document_id, bool) or self.document_id < 1:
            raise ValueError("document_id must be positive")
        if isinstance(self.chunk_index, bool) or self.chunk_index < 0:
            raise ValueError("chunk_index must be nonnegative")
        text = self.text.strip()
        if not text:
            raise ValueError("chunk text cannot be empty")
        object.__setattr__(self, "text", text)
        object.__setattr__(self, "content_hash", _hash(self.content_hash))
        if self.character_count != len(text) or self.token_count < 0:
            raise ValueError("chunk counts are inconsistent")
        object.__setattr__(self, "section_heading", _optional(self.section_heading, 300))
        object.__setattr__(self, "source_locator", _optional(self.source_locator, 300))
        object.__setattr__(self, "created_at", _aware(self.created_at, "created_at"))


@dataclass(frozen=True, slots=True)
class Citation:
    document_id: int
    chunk_id: int
    document_title: str
    document_type: DocumentType | str
    version: int
    source_reference: str | None
    source_locator: str | None
    section_heading: str | None

    @property
    def label(self) -> str:
        locator = self.section_heading or self.source_locator or f"chunk {self.chunk_id}"
        return f"{self.document_title} - {locator} (v{self.version})"


@dataclass(frozen=True, slots=True)
class RetrievalResult:
    document: KnowledgeDocument
    chunk: KnowledgeChunk
    citation: Citation
    lexical_rank: int | None = None
    lexical_score: float | None = None
    semantic_rank: int | None = None
    semantic_score: float | None = None
    fused_score: float = 0.0
    fused_rank: int = 0


@dataclass(frozen=True, slots=True)
class KnowledgeAnswer:
    query: str
    text: str
    citations: tuple[Citation, ...] = ()
    evidence: tuple[RetrievalResult, ...] = ()
    abstained: bool = False


@dataclass(frozen=True, slots=True)
class InterviewStory:
    title: str
    themes: tuple[str, ...]
    situation: str | None = None
    task: str | None = None
    action: str | None = None
    result: str | None = None
    status: StoryStatus | str = StoryStatus.DRAFT
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _optional_id(self.id, "story id"))
        object.__setattr__(self, "title", _required(self.title, "story title", 300))
        themes = tuple(dict.fromkeys(_required(value, "theme", 100).casefold() for value in self.themes))
        if not themes:
            raise ValueError("a story requires at least one theme")
        object.__setattr__(self, "themes", themes)
        for name in ("situation", "task", "action", "result"):
            object.__setattr__(self, name, _optional(getattr(self, name), 5000))
        object.__setattr__(self, "status", StoryStatus(self.status))
        object.__setattr__(self, "created_at", _aware(self.created_at, "created_at"))
        object.__setattr__(self, "updated_at", _aware(self.updated_at, "updated_at"))


def _required(value: object, name: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be text")
    cleaned = " ".join(value.split()).strip()
    if not cleaned:
        raise ValueError(f"{name} cannot be empty")
    if len(cleaned) > maximum:
        raise ValueError(f"{name} exceeds {maximum} characters")
    return cleaned


def _optional(value: object, maximum: int) -> str | None:
    if value is None:
        return None
    return _required(value, "value", maximum)


def _optional_id(value: int | None, name: str) -> int | None:
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 1):
        raise ValueError(f"{name} must be positive or null")
    return value


def _hash(value: str) -> str:
    normalized = value.strip().casefold()
    if len(normalized) != 64 or any(char not in "0123456789abcdef" for char in normalized):
        raise ValueError("content_hash must be a SHA-256 hex digest")
    return normalized


def _aware(value: datetime, name: str) -> datetime:
    if value.tzinfo is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(UTC)


__all__ = [
    "Citation", "DocumentStatus", "DocumentType", "InterviewStory", "KnowledgeAnswer",
    "KnowledgeChunk", "KnowledgeDocument", "RetrievalResult", "Sensitivity", "SourceType",
    "StoryStatus",
]
