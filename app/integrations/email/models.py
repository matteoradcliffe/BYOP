from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime


class EmailError(RuntimeError):
    """Base provider error whose detail is safe for local presentation."""

    default_message = "The email provider is temporarily unavailable."

    def __init__(self, message: str | None = None, *, code: str = "email_error"):
        super().__init__(_safe_text(message or self.default_message, 300))
        self.code = _key(code, "error code")


class EmailConfigurationError(EmailError):
    default_message = "Email is not configured."


class EmailAuthorizationRequiredError(EmailError):
    default_message = "Email authorization is required."


class EmailProviderError(EmailError):
    default_message = "Email is temporarily unavailable."


class EmailRateLimitError(EmailProviderError):
    default_message = "Email is temporarily rate limited."


@dataclass(frozen=True, slots=True)
class EmailProviderStatus:
    provider: str
    credentials_configured: bool
    authorized: bool
    detail: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "provider", _key(self.provider, "provider"))
        if not isinstance(self.credentials_configured, bool):
            raise ValueError("credentials_configured must be true or false")
        if not isinstance(self.authorized, bool):
            raise ValueError("authorized must be true or false")
        object.__setattr__(self, "detail", _safe_text(self.detail, 300))


@dataclass(frozen=True, slots=True)
class EmailParticipant:
    address: str
    name: str = ""

    def __post_init__(self) -> None:
        address = _required_text(self.address, "email address", 320)
        if "@" not in address or address.startswith("@") or address.endswith("@"):
            raise ValueError("email address must contain a valid @ separator")
        object.__setattr__(self, "address", address.casefold())
        object.__setattr__(self, "name", _safe_text(self.name, 200))


@dataclass(frozen=True, slots=True)
class EmailAttachmentMetadata:
    """Attachment description only; no bytes or decoded content are retained."""

    filename: str = ""
    mime_type: str = "application/octet-stream"
    size_bytes: int | None = None
    provider_attachment_id: str | None = field(default=None, repr=False)
    inline: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "filename", _safe_text(self.filename, 500))
        object.__setattr__(
            self,
            "mime_type",
            _required_text(self.mime_type, "attachment MIME type", 200).casefold(),
        )
        if self.size_bytes is not None and (
            isinstance(self.size_bytes, bool)
            or not isinstance(self.size_bytes, int)
            or self.size_bytes < 0
        ):
            raise ValueError("attachment size_bytes must be a non-negative integer")
        object.__setattr__(
            self,
            "provider_attachment_id",
            _optional_text(self.provider_attachment_id, 500),
        )
        if not isinstance(self.inline, bool):
            raise ValueError("attachment inline must be true or false")


@dataclass(frozen=True, slots=True)
class EmailMessage:
    provider_message_id: str
    subject: str
    received_at: datetime
    sender: EmailParticipant | None = None
    recipients: tuple[EmailParticipant, ...] = ()
    cc: tuple[EmailParticipant, ...] = ()
    provider_thread_id: str | None = None
    snippet: str = field(default="", repr=False)
    plain_text: str = field(default="", repr=False)
    labels: tuple[str, ...] = ()
    attachments: tuple[EmailAttachmentMetadata, ...] = ()
    source: str = "email"

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "provider_message_id",
            _required_text(self.provider_message_id, "provider message id", 500),
        )
        object.__setattr__(
            self,
            "provider_thread_id",
            _optional_text(self.provider_thread_id, 500),
        )
        object.__setattr__(self, "subject", _safe_text(self.subject, 1000))
        if (
            not isinstance(self.received_at, datetime)
            or self.received_at.tzinfo is None
            or self.received_at.utcoffset() is None
        ):
            raise ValueError("received_at must be timezone-aware")
        object.__setattr__(self, "received_at", self.received_at.astimezone(UTC))
        if self.sender is not None and not isinstance(self.sender, EmailParticipant):
            raise ValueError("sender must be EmailParticipant or null")
        recipients = tuple(self.recipients)
        cc = tuple(self.cc)
        attachments = tuple(self.attachments)
        if not all(isinstance(item, EmailParticipant) for item in recipients + cc):
            raise ValueError("recipients and cc must contain EmailParticipant values")
        if not all(isinstance(item, EmailAttachmentMetadata) for item in attachments):
            raise ValueError("attachments must contain EmailAttachmentMetadata values")
        object.__setattr__(self, "recipients", recipients)
        object.__setattr__(self, "cc", cc)
        object.__setattr__(self, "attachments", attachments)
        object.__setattr__(self, "snippet", _safe_text(self.snippet, 2000))
        object.__setattr__(self, "plain_text", _safe_body(self.plain_text, 50_000))
        object.__setattr__(self, "labels", _keys(self.labels, "message labels"))
        object.__setattr__(self, "source", _key(self.source, "source"))

    @property
    def id(self) -> str:
        return self.provider_message_id

    @property
    def thread_id(self) -> str | None:
        return self.provider_thread_id


@dataclass(frozen=True, slots=True)
class EmailThread:
    """Normalized thread with messages ordered from oldest to newest."""

    provider_thread_id: str
    messages: tuple[EmailMessage, ...]
    source: str = "email"

    def __post_init__(self) -> None:
        thread_id = _required_text(
            self.provider_thread_id, "provider thread id", 500
        )
        messages = tuple(self.messages)
        if not messages:
            raise ValueError("email thread must contain at least one message")
        if not all(isinstance(message, EmailMessage) for message in messages):
            raise ValueError("email thread messages must contain EmailMessage values")
        if any(
            message.provider_thread_id not in {None, thread_id}
            for message in messages
        ):
            raise ValueError("email thread messages must belong to the same thread")
        ordered = tuple(
            sorted(
                messages,
                key=lambda message: (
                    message.received_at,
                    message.provider_message_id,
                ),
            )
        )
        object.__setattr__(self, "provider_thread_id", thread_id)
        object.__setattr__(self, "messages", ordered)
        object.__setattr__(self, "source", _key(self.source, "source"))

    @property
    def id(self) -> str:
        return self.provider_thread_id

    @property
    def newest_message(self) -> EmailMessage:
        return self.messages[-1]

    @property
    def message_count(self) -> int:
        return len(self.messages)


def _required_text(value: object, field_name: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text")
    normalized = _safe_text(value, limit)
    if not normalized:
        raise ValueError(f"{field_name} cannot be empty")
    return normalized


def _optional_text(value: object, limit: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("optional text values must be text or null")
    return _safe_text(value, limit) or None


def _safe_text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError("text values must contain text")
    cleaned = "".join(character if character >= " " else " " for character in value)
    return " ".join(cleaned.split())[:limit]


def _safe_body(value: object, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError("message body must contain text")
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = "".join(
        character
        if character in {"\n", "\t"} or character >= " "
        else " "
        for character in normalized
    )
    lines = [" ".join(line.split()) for line in cleaned.split("\n")]
    return "\n".join(lines).strip()[:limit]


def _key(value: object, field_name: str) -> str:
    return "_".join(
        _required_text(value, field_name, 200).casefold().replace("-", " ").split()
    )


def _keys(values: object, field_name: str) -> tuple[str, ...]:
    if isinstance(values, str):
        raise ValueError(f"{field_name} must be a sequence")
    try:
        raw = tuple(values)  # type: ignore[arg-type]
    except TypeError:
        raise ValueError(f"{field_name} must be a sequence") from None
    normalized = {_key(item, field_name) for item in raw}
    return tuple(sorted(normalized))


__all__ = [
    "EmailAttachmentMetadata",
    "EmailAuthorizationRequiredError",
    "EmailConfigurationError",
    "EmailError",
    "EmailMessage",
    "EmailParticipant",
    "EmailProviderError",
    "EmailProviderStatus",
    "EmailRateLimitError",
    "EmailThread",
]
