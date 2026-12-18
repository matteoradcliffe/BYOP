from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
import hashlib
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .config import EmailConfig
from .content import sanitize_retained_text
from .models import (
    EmailActionCategory,
    EmailActionItem,
    EmailSourceField,
    MAX_ACTION_TITLE_CHARS,
    MAX_EVIDENCE_CHARS,
    StoredEmailMessage,
)


_SEGMENT_BREAK = re.compile(r"(?:\r?\n)+|(?<=[.!?])\s+")
_MONTH_DATE = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|"
    r"jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|"
    r"nov(?:ember)?|dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?,\s*\d{4}"
)
_DATE_VALUE = rf"(?:\d{{4}}-\d{{2}}-\d{{2}}|{_MONTH_DATE}|today|tomorrow)"
_TIME_VALUE = r"(?:at\s+)?\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)"
_STRUCTURED_DEADLINE = re.compile(
    rf"\b(?:due(?:\s+on)?|deadline(?:\s+is)?|by|before)\s*[:\-]?\s*"
    rf"(?P<date>{_DATE_VALUE})(?:\s+(?P<time>{_TIME_VALUE}))?",
    re.IGNORECASE,
)
_WEEKDAY_DEADLINE = re.compile(
    r"\b(?:due(?:\s+on)?|deadline(?:\s+is)?|by|before)\s*[:\-]?\s*"
    r"(?:this\s+|next\s+)?(?:monday|tuesday|wednesday|thursday|friday|"
    r"saturday|sunday)\b",
    re.IGNORECASE,
)
_NEGATED_ACTION = re.compile(
    r"\b(?:no\s+(?:action|reply|response)\s+(?:is\s+)?"
    r"(?:needed|required|necessary)|(?:do\s+not|don't)\s+"
    r"(?:reply|respond|submit|review|confirm|complete|schedule))\b",
    re.IGNORECASE,
)
_CATEGORY_RULES = (
    (EmailActionCategory.REPLY, ("reply", "respond")),
    (EmailActionCategory.SUBMIT, ("submit", "send", "upload")),
    (EmailActionCategory.REVIEW, ("review", "read", "check")),
    (EmailActionCategory.SCHEDULE, ("schedule", "book")),
    (EmailActionCategory.FOLLOW_UP, ("follow up", "follow-up", "contact")),
    (EmailActionCategory.COMPLETE, ("complete", "finish")),
)


class TraceableEmailActionExtractor:
    """Deterministic request extraction with evidence-backed deadline parsing."""

    def __init__(
        self,
        config: EmailConfig,
        *,
        timezone_name: str,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if not isinstance(config, EmailConfig):
            raise ValueError("config must be an EmailConfig")
        try:
            timezone = ZoneInfo(timezone_name)
        except (TypeError, ZoneInfoNotFoundError):
            raise ValueError(f"Unknown timezone: {timezone_name!r}") from None
        self.config = config
        self.timezone = timezone
        self._clock = clock or (lambda: datetime.now(UTC))

    def extract(
        self,
        message: StoredEmailMessage,
        *,
        body_text: str | None = None,
        extracted_at: datetime | None = None,
    ) -> tuple[EmailActionItem, ...]:
        """Extract requests from metadata and an optional non-persisted body."""

        if not isinstance(message, StoredEmailMessage):
            raise ValueError("message must be a StoredEmailMessage")
        if message.id is None:
            raise ValueError("message must be persisted before action extraction")
        if body_text is not None and not isinstance(body_text, str):
            raise ValueError("body_text must be text or None")
        when = _as_utc(extracted_at or self._clock(), "extracted_at")
        sources = (
            (EmailSourceField.SUBJECT, message.subject),
            (EmailSourceField.SNIPPET, message.snippet),
            (EmailSourceField.BODY, body_text or ""),
        )
        actions: list[EmailActionItem] = []
        seen: set[str] = set()
        seen_semantics: set[str] = set()
        for source_field, text in sources:
            for segment in _segments(text):
                if _NEGATED_ACTION.search(segment) is not None:
                    continue
                marker = _first_marker(
                    segment,
                    self.config.action_markers,
                    self.config.imperative_action_markers,
                )
                if marker is None:
                    continue
                marker_text, marker_start, marker_end, is_imperative = marker
                title_source = segment if is_imperative else segment[marker_end:]
                raw_title = re.sub(
                    r"^[^\w]+|[^\w]+$",
                    "",
                    title_source.strip(),
                )
                title = sanitize_retained_text(
                    raw_title,
                    limit=MAX_ACTION_TITLE_CHARS,
                )
                if not title or is_email_boilerplate_action(title):
                    continue
                raw_evidence = segment[:MAX_EVIDENCE_CHARS].strip()
                semantic_key = _semantic_key(title)
                if not semantic_key or semantic_key in seen_semantics:
                    continue
                seen_semantics.add(semantic_key)
                extraction_key = _extraction_key(
                    message,
                    source_field,
                    marker_text,
                    raw_evidence,
                    marker_start,
                )
                if extraction_key in seen:
                    continue
                seen.add(extraction_key)
                deadline_at, deadline_date, deadline_text = _deadline(
                    raw_evidence,
                    received_at=message.received_at,
                    timezone=self.timezone,
                )
                category = _category(title, marker_text)
                evidence = _evidence_summary(
                    source_field,
                    marker_text,
                    category,
                    deadline_text=deadline_text,
                )
                actions.append(
                    EmailActionItem(
                        message_id=message.id,
                        extraction_key=extraction_key,
                        title=title,
                        evidence=evidence,
                        source_field=source_field,
                        extraction_rule=(
                            f"imperative_{_rule_key(marker_text)}"
                            if is_imperative
                            else f"marker_{_rule_key(marker_text)}"
                        ),
                        category=category,
                        confidence=_confidence(marker_text, is_imperative),
                        importance=_importance(
                            raw_evidence,
                            default=self.config.default_action_importance,
                            urgent_keywords=self.config.urgent_action_keywords,
                        ),
                        deadline_at=deadline_at,
                        deadline_date=deadline_date,
                        deadline_text=deadline_text,
                        created_at=when,
                        updated_at=when,
                    )
                )
        return tuple(actions)


def is_email_boilerplate_action(title: str) -> bool:
    """Recognize footer requests, empty navigation, and incomplete fragments.

    Also accepts retained titles so old false positives can be dismissed without
    fetching bodies or replacing genuine or user-resolved actions.
    """
    text = " ".join(title.casefold().replace("’", "'").split()).strip(" .!?;:")
    text = re.sub(r"^(?:please\s+)", "", text)
    # HTML-to-text link references and sanitized URLs carry no task intent.
    # Title trimming can remove the closing bracket of a final link reference.
    text = re.sub(r"\[(?:\d+|link removed)(?:\]|$)", " ", text)
    text = " ".join(text.split()).strip(" .!?;:")
    if not text:
        return True
    # A missing object or a dangling determiner is not a reviewable task.
    if re.fullmatch(r"(?:review|visit|click|follow|read|check|submit|complete|confirm|schedule)", text):
        return True
    if re.search(r"\b(?:our|your|their|the|a|an|this|these|those|my|its)$", text):
        return True
    patterns = (
        r"add\b.{0,160}\bto (?:your|the) (?:address book|safe senders?(?: list)?|contacts(?: list)?)\b.*",
        r"allow\b.{0,80}\bdays? for your (?:email|e-mail) address to be removed\b.*",
        r"(?:click|tap)(?: on)? (?:the )?(?:unsubscribe|opt.out) link\b.*",
        r"(?:click|tap)(?: on)? (?:here|this link|the link)(?: (?:below|above))?(?: to (?:unsubscribe|opt out|view (?:this |the )?(?:email|message) in (?:your |a )?browser))?",
        r"(?:unsubscribe|opt out)(?: (?:here|from (?:this|our|the) (?:mailing list|emails|newsletter)))?",
        r"(?:manage|update|change) your (?:email|e-mail|subscription|communication) preferences\b.*",
        r"view (?:this |the )?(?:email|message) in (?:your |a )?browser\b.*",
        r"(?:do not|don't) (?:forward|share|distribute|reply to) (?:this|the) (?:email|e-mail|message)(?: (?:to|with) (?:anyone|others))?",
        r"(?:follow|click|tap|use|visit|select|go to|open)\b.{0,100}\bto (?:unsubscribe|opt out|manage (?:your )?(?:email |subscription )?preferences)(?:\b.*)?",
        r"(?:follow|use|open|select) (?:the |this )?link(?: (?:below|above|here))?",
        r"visit (?:the |our )?(?:service cent(?:er|re)|help cent(?:er|re)|website|web site)(?: (?:for (?:more information|details)|here|below))?",
    )
    return any(re.fullmatch(pattern, text) for pattern in patterns)


def _segments(value: str) -> tuple[str, ...]:
    if not value.strip():
        return ()
    return tuple(
        segment.strip()
        for segment in _SEGMENT_BREAK.split(value)
        if segment.strip()
    )


def _first_marker(
    segment: str,
    markers: tuple[str, ...],
    imperative_markers: tuple[str, ...],
) -> tuple[str, int, int, bool] | None:
    matches: list[tuple[str, int, int, bool]] = []
    for marker in markers:
        escaped = re.escape(marker).replace(r"\ ", r"\s+")
        match = re.search(rf"(?<!\w){escaped}(?!\w)", segment, re.IGNORECASE)
        if match is not None:
            matches.append((marker, match.start(), match.end(), False))
    for marker in imperative_markers:
        escaped = re.escape(marker).replace(r"\ ", r"\s+")
        match = re.search(rf"^\s*{escaped}(?!\w)", segment, re.IGNORECASE)
        if match is not None:
            matches.append((marker, match.start(), match.end(), True))
    if not matches:
        return None
    return min(
        matches,
        key=lambda value: (value[1], value[3], -len(value[0]), value[0]),
    )


def _deadline(
    evidence: str,
    *,
    received_at: datetime,
    timezone: ZoneInfo,
) -> tuple[datetime | None, date | None, str | None]:
    match = _STRUCTURED_DEADLINE.search(evidence)
    if match is None:
        weekday = _WEEKDAY_DEADLINE.search(evidence)
        if weekday is None:
            return None, None, None
        # The weekday is traceable, but choosing a calendar occurrence is ambiguous.
        return None, None, weekday.group(0).strip()

    deadline_text = match.group(0).strip().rstrip(".,;!?")
    date_value = match.group("date")
    parsed_date = _parse_explicit_date(
        date_value,
        received_at=received_at,
        timezone=timezone,
    )
    if parsed_date is None:
        return None, None, deadline_text
    time_value = match.group("time")
    if time_value is None:
        return None, parsed_date, deadline_text
    parsed_time = _parse_time(time_value)
    if parsed_time is None:
        return None, None, deadline_text
    local_deadline = datetime.combine(parsed_date, parsed_time, tzinfo=timezone)
    return local_deadline.astimezone(UTC), None, deadline_text


def _parse_explicit_date(
    value: str,
    *,
    received_at: datetime,
    timezone: ZoneInfo,
) -> date | None:
    normalized = value.strip().casefold()
    local_received = received_at.astimezone(timezone)
    if normalized == "today":
        return local_received.date()
    if normalized == "tomorrow":
        return local_received.date() + timedelta(days=1)
    clean = re.sub(r"(\d)(?:st|nd|rd|th)", r"\1", normalized)
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", normalized):
            return date.fromisoformat(normalized)
        return datetime.strptime(clean, "%B %d, %Y").date()
    except ValueError:
        try:
            return datetime.strptime(clean, "%b %d, %Y").date()
        except ValueError:
            return None


def _parse_time(value: str) -> time | None:
    normalized = value.casefold().replace(".", "").strip()
    normalized = re.sub(r"^at\s+", "", normalized)
    normalized = re.sub(r"\s+", " ", normalized)
    for pattern in ("%I:%M %p", "%I %p"):
        try:
            return datetime.strptime(normalized.upper(), pattern).time()
        except ValueError:
            continue
    return None


def _category(title: str, marker: str) -> EmailActionCategory:
    normalized = " ".join(f"{marker} {title}".casefold().split())
    for category, keywords in _CATEGORY_RULES:
        if any(_contains(normalized, keyword) for keyword in keywords):
            return category
    return EmailActionCategory.OTHER


def _evidence_summary(
    source_field: EmailSourceField,
    marker: str,
    category: EmailActionCategory,
    *,
    deadline_text: str | None,
) -> str:
    safe_marker = sanitize_retained_text(marker, limit=60) or "configured"
    action_label = category.value.replace("_", " ")
    summary = (
        f"{source_field.value.title()} contained the explicit configured marker "
        f'"{safe_marker}" and produced a {action_label} action.'
    )
    if deadline_text:
        summary += " An explicit deadline phrase was retained separately."
    return summary[:MAX_EVIDENCE_CHARS]


def _importance(
    evidence: str,
    *,
    default: int,
    urgent_keywords: tuple[str, ...],
) -> int:
    normalized = " ".join(evidence.casefold().split())
    if any(_contains(normalized, keyword) for keyword in urgent_keywords):
        return 5
    return default


def _confidence(marker: str, is_imperative: bool) -> float:
    if is_imperative:
        return 0.95
    if marker.casefold().rstrip(":") == "action required":
        return 1.0
    if marker.casefold() in {"please", "can you", "remember to"}:
        return 0.9
    return 0.85


def _contains(text: str, term: str) -> bool:
    escaped = re.escape(" ".join(term.casefold().split())).replace(r"\ ", r"\s+")
    return re.search(rf"(?<!\w){escaped}(?!\w)", text) is not None


def _rule_key(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_")
    return normalized or "configured"


def _semantic_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def _extraction_key(
    message: StoredEmailMessage,
    source_field: EmailSourceField,
    marker: str,
    evidence: str,
    marker_start: int,
) -> str:
    value = "\x1f".join(
        (
            message.provider,
            message.provider_message_id,
            source_field.value,
            marker.casefold(),
            str(marker_start),
            evidence.casefold(),
        )
    )
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


def _as_utc(value: datetime, field_name: str) -> datetime:
    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise ValueError(f"{field_name} must be a timezone-aware datetime")
    return value.astimezone(UTC)


__all__ = ["TraceableEmailActionExtractor", "is_email_boilerplate_action"]
