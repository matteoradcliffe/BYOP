from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from enum import StrEnum
import math
import re
from typing import TypeVar


MAX_PROVIDER_CHARS = 64
MAX_PROVIDER_REFERENCE_CHARS = 512
MAX_ADDRESS_CHARS = 320
MAX_SUBJECT_CHARS = 500
MAX_SNIPPET_CHARS = 1000
MAX_REASON_CHARS = 1000
MAX_ACTION_TITLE_CHARS = 500
MAX_EVIDENCE_CHARS = 1000
MAX_DRAFT_CHARS = 5000


class EmailLabel(StrEnum):
    CAREER = "career"
    SCHOOL = "school"
    SHPE = "shpe"
    FINANCIAL_ADMIN = "financial_admin"
    ACCOUNT_SECURITY = "account_security"
    INFORMATIONAL = "informational"
    PROMOTIONAL = "promotional"
    NEWSLETTER = "newsletter"
    PERSONAL = "personal"
    RECEIPT = "receipt"
    OTHER = "other"


class ActionItemStatus(StrEnum):
    PENDING = "pending"
    COMPLETED = "completed"
    DISMISSED = "dismissed"


class EmailSourceField(StrEnum):
    SUBJECT = "subject"
    SNIPPET = "snippet"
    BODY = "body"


class EmailActionCategory(StrEnum):
    REPLY = "reply"
    SUBMIT = "submit"
    REVIEW = "review"
    SCHEDULE = "schedule"
    FOLLOW_UP = "follow_up"
    COMPLETE = "complete"
    OTHER = "other"


class AssociationModule(StrEnum):
    CAREER = "career"
    SCHOOL = "school"
    SHPE = "shpe"


class DraftStatus(StrEnum):
    SUGGESTED = "suggested"
    EDITED = "edited"
    READY_FOR_REVIEW = "ready_for_review"
    DISCARDED = "discarded"


EnumType = TypeVar("EnumType", bound=StrEnum)


def utc_now() -> datetime:
    return datetime.now(UTC)


def _required_text(
    value: object,
    field_name: str,
    *,
    maximum: int,
    collapse: bool = True,
) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text")
    normalized = " ".join(value.split()).strip() if collapse else value.strip()
    if not normalized:
        raise ValueError(f"{field_name} cannot be empty")
    if len(normalized) > maximum:
        raise ValueError(f"{field_name} cannot exceed {maximum} characters")
    return normalized


def _bounded_text(
    value: object,
    field_name: str,
    *,
    maximum: int,
    collapse: bool = False,
) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text")
    normalized = " ".join(value.split()).strip() if collapse else value.strip()
    if len(normalized) > maximum:
        raise ValueError(f"{field_name} cannot exceed {maximum} characters")
    return normalized


def _optional_text(
    value: object | None,
    field_name: str,
    *,
    maximum: int,
) -> str | None:
    if value is None:
        return None
    normalized = _bounded_text(value, field_name, maximum=maximum, collapse=True)
    return normalized or None


def _positive_id(value: int | None, field_name: str = "id") -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _required_id(value: int | None, field_name: str) -> int:
    normalized = _positive_id(value, field_name)
    if normalized is None:
        raise ValueError(f"{field_name} is required")
    return normalized


def _bounded_int(value: object, field_name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer")
    if not minimum <= value <= maximum:
        raise ValueError(f"{field_name} must be from {minimum} to {maximum}")
    return value


def _confidence(value: object, field_name: str = "confidence") -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a number from 0 to 1")
    normalized = float(value)
    if not math.isfinite(normalized) or not 0 <= normalized <= 1:
        raise ValueError(f"{field_name} must be a finite number from 0 to 1")
    return normalized


def _as_utc(value: datetime, field_name: str) -> datetime:
    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise ValueError(f"{field_name} must be a timezone-aware datetime")
    return value.astimezone(UTC)


def _optional_utc(value: datetime | None, field_name: str) -> datetime | None:
    return None if value is None else _as_utc(value, field_name)


def _optional_date(value: date | None, field_name: str) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError(f"{field_name} must be a date")
    return value


def _coerce_enum(enum_type: type[EnumType], value: EnumType | str) -> EnumType:
    if isinstance(value, enum_type):
        return value
    normalized = str(value).strip().casefold().replace("-", "_").replace(" ", "_")
    try:
        return enum_type(normalized)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in enum_type)
        raise ValueError(
            f"Invalid {enum_type.__name__} {value!r}; expected one of: {allowed}"
        ) from exc


def _timestamps(
    created_at: datetime,
    updated_at: datetime,
) -> tuple[datetime, datetime]:
    created = _as_utc(created_at, "created_at")
    updated = _as_utc(updated_at, "updated_at")
    if updated < created:
        raise ValueError("updated_at cannot be before created_at")
    return created, updated


def _key(value: object, field_name: str, maximum: int = 100) -> str:
    raw = _required_text(value, field_name, maximum=maximum)
    normalized = re.sub(r"[^a-z0-9._-]+", "_", raw.casefold()).strip("_")
    if not normalized:
        raise ValueError(f"{field_name} must contain a letter or number")
    return normalized


@dataclass(frozen=True, slots=True)
class StoredEmailMessage:
    """Bounded provider-neutral metadata; never a full message body."""

    provider: str
    provider_message_id: str
    received_at: datetime
    thread_reference: str | None = None
    sender_name: str | None = None
    sender_address: str | None = None
    subject: str = ""
    snippet: str = ""
    is_unread: bool = True
    has_attachments: bool = False
    attachment_count: int = 0
    processed_at: datetime | None = None
    expires_at: datetime | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(
            self,
            "provider",
            _key(self.provider, "provider", MAX_PROVIDER_CHARS),
        )
        object.__setattr__(
            self,
            "provider_message_id",
            _required_text(
                self.provider_message_id,
                "provider_message_id",
                maximum=MAX_PROVIDER_REFERENCE_CHARS,
            ),
        )
        object.__setattr__(
            self,
            "thread_reference",
            _optional_text(
                self.thread_reference,
                "thread_reference",
                maximum=MAX_PROVIDER_REFERENCE_CHARS,
            ),
        )
        object.__setattr__(
            self,
            "sender_name",
            _optional_text(self.sender_name, "sender_name", maximum=MAX_ADDRESS_CHARS),
        )
        object.__setattr__(
            self,
            "sender_address",
            _optional_text(
                self.sender_address,
                "sender_address",
                maximum=MAX_ADDRESS_CHARS,
            ),
        )
        object.__setattr__(
            self,
            "subject",
            _bounded_text(
                self.subject,
                "subject",
                maximum=MAX_SUBJECT_CHARS,
                collapse=True,
            ),
        )
        object.__setattr__(
            self,
            "snippet",
            _bounded_text(self.snippet, "snippet", maximum=MAX_SNIPPET_CHARS),
        )
        for field_name in ("is_unread", "has_attachments"):
            if not isinstance(getattr(self, field_name), bool):
                raise ValueError(f"{field_name} must be true or false")
        object.__setattr__(
            self,
            "attachment_count",
            _bounded_int(self.attachment_count, "attachment_count", 0, 1000),
        )
        if self.has_attachments != (self.attachment_count > 0):
            raise ValueError(
                "has_attachments must match whether attachment_count is positive"
            )
        object.__setattr__(
            self,
            "received_at",
            _as_utc(self.received_at, "received_at"),
        )
        processed_at = _optional_utc(self.processed_at, "processed_at")
        expires_at = _optional_utc(self.expires_at, "expires_at")
        if expires_at is not None and processed_at is None:
            raise ValueError("expires_at requires processed_at")
        if (
            expires_at is not None
            and processed_at is not None
            and expires_at <= processed_at
        ):
            raise ValueError("expires_at must be after processed_at")
        object.__setattr__(self, "processed_at", processed_at)
        object.__setattr__(self, "expires_at", expires_at)
        created, updated = _timestamps(self.created_at, self.updated_at)
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "updated_at", updated)


@dataclass(frozen=True, slots=True)
class EmailClassification:
    message_id: int
    label: EmailLabel | str
    importance: int
    reason: str
    classifier_key: str
    classified_at: datetime
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(
            self,
            "message_id",
            _required_id(self.message_id, "message_id"),
        )
        object.__setattr__(self, "label", _coerce_enum(EmailLabel, self.label))
        object.__setattr__(
            self,
            "importance",
            _bounded_int(self.importance, "importance", 1, 5),
        )
        object.__setattr__(
            self,
            "reason",
            _required_text(self.reason, "reason", maximum=MAX_REASON_CHARS),
        )
        object.__setattr__(
            self,
            "classifier_key",
            _key(self.classifier_key, "classifier_key", 100),
        )
        object.__setattr__(
            self, "classified_at", _as_utc(self.classified_at, "classified_at")
        )
        created, updated = _timestamps(self.created_at, self.updated_at)
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "updated_at", updated)


@dataclass(frozen=True, slots=True)
class EmailActionItem:
    message_id: int
    extraction_key: str
    title: str
    evidence: str
    source_field: EmailSourceField | str
    extraction_rule: str
    category: EmailActionCategory | str = EmailActionCategory.OTHER
    confidence: float = 1.0
    importance: int = 3
    deadline_at: datetime | None = None
    deadline_date: date | None = None
    deadline_text: str | None = None
    status: ActionItemStatus | str = ActionItemStatus.PENDING
    completed_at: datetime | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(
            self,
            "message_id",
            _required_id(self.message_id, "message_id"),
        )
        object.__setattr__(
            self,
            "extraction_key",
            _key(self.extraction_key, "extraction_key", 100),
        )
        object.__setattr__(
            self,
            "title",
            _required_text(
                self.title,
                "title",
                maximum=MAX_ACTION_TITLE_CHARS,
            ),
        )
        object.__setattr__(
            self,
            "evidence",
            _required_text(
                self.evidence,
                "evidence",
                maximum=MAX_EVIDENCE_CHARS,
                collapse=False,
            ),
        )
        object.__setattr__(
            self, "source_field", _coerce_enum(EmailSourceField, self.source_field)
        )
        object.__setattr__(
            self,
            "extraction_rule",
            _key(self.extraction_rule, "extraction_rule", 100),
        )
        object.__setattr__(
            self,
            "category",
            _coerce_enum(EmailActionCategory, self.category),
        )
        object.__setattr__(self, "confidence", _confidence(self.confidence))
        object.__setattr__(
            self,
            "importance",
            _bounded_int(self.importance, "importance", 1, 5),
        )
        deadline_at = _optional_utc(self.deadline_at, "deadline_at")
        deadline_date = _optional_date(self.deadline_date, "deadline_date")
        if deadline_at is not None and deadline_date is not None:
            raise ValueError("deadline_at and deadline_date are mutually exclusive")
        deadline_text = _optional_text(
            self.deadline_text,
            "deadline_text",
            maximum=200,
        )
        if (
            deadline_at is not None or deadline_date is not None
        ) and deadline_text is None:
            raise ValueError("structured deadlines require traceable deadline_text")
        object.__setattr__(self, "deadline_at", deadline_at)
        object.__setattr__(self, "deadline_date", deadline_date)
        object.__setattr__(self, "deadline_text", deadline_text)
        status = _coerce_enum(ActionItemStatus, self.status)
        completed_at = _optional_utc(self.completed_at, "completed_at")
        if (status is ActionItemStatus.COMPLETED) != (completed_at is not None):
            raise ValueError("completed action items require completed_at exclusively")
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "completed_at", completed_at)
        created, updated = _timestamps(self.created_at, self.updated_at)
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "updated_at", updated)


@dataclass(frozen=True, slots=True)
class EmailEntityAssociation:
    message_id: int
    module: AssociationModule | str
    entity_type: str
    entity_id: int
    reason: str = ""
    confidence: float = 1.0
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(
            self,
            "message_id",
            _required_id(self.message_id, "message_id"),
        )
        object.__setattr__(self, "module", _coerce_enum(AssociationModule, self.module))
        object.__setattr__(
            self,
            "entity_type",
            _key(self.entity_type, "entity_type", 100),
        )
        object.__setattr__(self, "entity_id", _required_id(self.entity_id, "entity_id"))
        object.__setattr__(
            self,
            "reason",
            _bounded_text(self.reason, "reason", maximum=500, collapse=True),
        )
        object.__setattr__(self, "confidence", _confidence(self.confidence))
        created, updated = _timestamps(self.created_at, self.updated_at)
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "updated_at", updated)


@dataclass(frozen=True, slots=True)
class LocalDraftSuggestion:
    source_message_id: int
    suggestion_key: str
    intended_recipient: str
    subject: str
    body_text: str
    thread_reference: str | None = None
    rationale: str = ""
    status: DraftStatus | str = DraftStatus.SUGGESTED
    finalized_at: datetime | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(
            self,
            "source_message_id",
            _required_id(self.source_message_id, "source_message_id"),
        )
        object.__setattr__(
            self,
            "suggestion_key",
            _key(self.suggestion_key, "suggestion_key", 100),
        )
        object.__setattr__(
            self,
            "intended_recipient",
            _required_text(
                self.intended_recipient,
                "intended_recipient",
                maximum=MAX_ADDRESS_CHARS,
            ),
        )
        object.__setattr__(
            self,
            "subject",
            _required_text(self.subject, "subject", maximum=MAX_SUBJECT_CHARS),
        )
        object.__setattr__(
            self,
            "body_text",
            _required_text(
                self.body_text,
                "body_text",
                maximum=MAX_DRAFT_CHARS,
                collapse=False,
            ),
        )
        object.__setattr__(
            self,
            "thread_reference",
            _optional_text(
                self.thread_reference,
                "thread_reference",
                maximum=MAX_PROVIDER_REFERENCE_CHARS,
            ),
        )
        object.__setattr__(
            self,
            "rationale",
            _bounded_text(self.rationale, "rationale", maximum=MAX_REASON_CHARS),
        )
        status = _coerce_enum(DraftStatus, self.status)
        finalized_at = _optional_utc(self.finalized_at, "finalized_at")
        is_final = status in {DraftStatus.READY_FOR_REVIEW, DraftStatus.DISCARDED}
        if is_final != (finalized_at is not None):
            raise ValueError(
                "ready-for-review and discarded drafts require finalized_at exclusively"
            )
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "finalized_at", finalized_at)
        created, updated = _timestamps(self.created_at, self.updated_at)
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "updated_at", updated)


@dataclass(frozen=True, slots=True)
class EmailSyncState:
    """One safe checkpoint per provider, not a historical sync log."""

    provider: str
    last_successful_sync_at: datetime
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "provider",
            _key(self.provider, "provider", MAX_PROVIDER_CHARS),
        )
        object.__setattr__(
            self,
            "last_successful_sync_at",
            _as_utc(self.last_successful_sync_at, "last_successful_sync_at"),
        )
        created, updated = _timestamps(self.created_at, self.updated_at)
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "updated_at", updated)


@dataclass(frozen=True, slots=True)
class StarredEmailSummary:
    """Privacy-bounded local view of one currently starred provider message."""

    provider: str
    provider_message_id: str
    received_at: datetime
    content_hash: str
    summary: str
    thread_reference: str | None = None
    sender_name: str | None = None
    sender_address: str | None = None
    subject: str = ""
    action: str | None = None
    deadline_date: date | None = None
    deadline_text: str | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _positive_id(self.id))
        object.__setattr__(self, "provider", _key(self.provider, "provider", MAX_PROVIDER_CHARS))
        object.__setattr__(self, "provider_message_id", _required_text(
            self.provider_message_id, "provider_message_id", maximum=MAX_PROVIDER_REFERENCE_CHARS
        ))
        object.__setattr__(self, "thread_reference", _optional_text(
            self.thread_reference, "thread_reference", maximum=MAX_PROVIDER_REFERENCE_CHARS
        ))
        object.__setattr__(self, "sender_name", _optional_text(
            self.sender_name, "sender_name", maximum=MAX_ADDRESS_CHARS
        ))
        object.__setattr__(self, "sender_address", _optional_text(
            self.sender_address, "sender_address", maximum=MAX_ADDRESS_CHARS
        ))
        object.__setattr__(self, "subject", _bounded_text(
            self.subject, "subject", maximum=MAX_SUBJECT_CHARS, collapse=True
        ))
        object.__setattr__(self, "content_hash", _required_text(
            self.content_hash, "content_hash", maximum=128
        ))
        object.__setattr__(self, "summary", _required_text(
            self.summary, "summary", maximum=600
        ))
        object.__setattr__(self, "action", _optional_text(
            self.action, "action", maximum=500
        ))
        object.__setattr__(self, "deadline_date", _optional_date(
            self.deadline_date, "deadline_date"
        ))
        object.__setattr__(self, "deadline_text", _optional_text(
            self.deadline_text, "deadline_text", maximum=200
        ))
        if self.deadline_date is not None and self.deadline_text is None:
            raise ValueError("deadline_date requires explicit deadline_text")
        object.__setattr__(self, "received_at", _as_utc(self.received_at, "received_at"))
        created, updated = _timestamps(self.created_at, self.updated_at)
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "updated_at", updated)


@dataclass(frozen=True, slots=True)
class StarredEmailSyncState:
    provider: str
    last_attempted_at: datetime
    last_successful_sync_at: datetime | None = None
    last_error_code: str | None = None
    result_count: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "provider", _key(self.provider, "provider", MAX_PROVIDER_CHARS))
        object.__setattr__(self, "last_attempted_at", _as_utc(self.last_attempted_at, "last_attempted_at"))
        object.__setattr__(self, "last_successful_sync_at", _optional_utc(
            self.last_successful_sync_at, "last_successful_sync_at"
        ))
        object.__setattr__(self, "last_error_code", _optional_text(
            self.last_error_code, "last_error_code", maximum=100
        ))
        object.__setattr__(self, "result_count", _bounded_int(
            self.result_count, "result_count", 0, 100
        ))


__all__ = [
    "ActionItemStatus",
    "AssociationModule",
    "DraftStatus",
    "EmailActionCategory",
    "EmailActionItem",
    "EmailClassification",
    "EmailEntityAssociation",
    "EmailLabel",
    "EmailSourceField",
    "EmailSyncState",
    "StarredEmailSummary",
    "StarredEmailSyncState",
    "LocalDraftSuggestion",
    "MAX_ACTION_TITLE_CHARS",
    "MAX_DRAFT_CHARS",
    "MAX_EVIDENCE_CHARS",
    "MAX_REASON_CHARS",
    "MAX_SNIPPET_CHARS",
    "MAX_SUBJECT_CHARS",
    "StoredEmailMessage",
    "utc_now",
]
