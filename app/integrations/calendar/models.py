from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum


class CalendarEventStatus(StrEnum):
    CONFIRMED = "confirmed"
    TENTATIVE = "tentative"
    CANCELLED = "cancelled"


class CalendarInvitationResponse(StrEnum):
    ACCEPTED = "accepted"
    TENTATIVE = "tentative"
    DECLINED = "declined"
    NEEDS_ACTION = "needs_action"


class CalendarError(RuntimeError):
    """Base error whose string is always safe to show to an end user."""

    default_message = "The calendar provider is temporarily unavailable."

    def __init__(self, message: str | None = None, *, code: str = "calendar_error"):
        safe_message = _safe_detail(message or self.default_message)
        super().__init__(safe_message)
        self.code = _key(code, "error code")


class CalendarConfigurationError(CalendarError):
    default_message = "Google Calendar is not configured."


class CalendarAuthorizationRequiredError(CalendarError):
    default_message = "Google Calendar authorization is required."


class CalendarProviderError(CalendarError):
    default_message = "Google Calendar is temporarily unavailable."


class CalendarRateLimitError(CalendarProviderError):
    default_message = "Google Calendar is temporarily rate limited."


@dataclass(frozen=True, slots=True)
class CalendarProviderStatus:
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
        object.__setattr__(self, "detail", _safe_detail(self.detail))


@dataclass(frozen=True, slots=True)
class CalendarInfo:
    id: str
    name: str
    description: str = ""
    timezone_name: str = ""
    primary: bool = False
    selected: bool = False
    source: str = "google"

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _required_text(self.id, "calendar id"))
        object.__setattr__(self, "name", _required_text(self.name, "calendar name"))
        object.__setattr__(self, "description", self.description.strip())
        object.__setattr__(self, "timezone_name", self.timezone_name.strip())
        if not isinstance(self.primary, bool):
            raise ValueError("primary must be true or false")
        if not isinstance(self.selected, bool):
            raise ValueError("selected must be true or false")
        object.__setattr__(self, "source", _key(self.source, "source"))


@dataclass(frozen=True, slots=True)
class CalendarEvent:
    id: str
    calendar_id: str
    title: str
    calendar_name: str = ""
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    start_date: date | None = None
    end_date_exclusive: date | None = None
    description: str = ""
    location: str = ""
    status: CalendarEventStatus | str = CalendarEventStatus.CONFIRMED
    source: str = "google"
    recurring_event_id: str | None = None
    original_start_at: datetime | None = None
    original_start_date: date | None = None
    html_link: str = ""
    organizer_name: str = ""
    organizer_email: str = ""
    updated_at: datetime | None = None
    invitation_response: CalendarInvitationResponse | str | None = None
    blocks_time: bool = True
    all_day: bool = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _required_text(self.id, "event id"))
        object.__setattr__(
            self, "calendar_id", _required_text(self.calendar_id, "calendar id")
        )
        object.__setattr__(self, "title", _required_text(self.title, "event title"))
        object.__setattr__(self, "calendar_name", _clean_text(self.calendar_name))
        object.__setattr__(self, "description", self.description.strip())
        object.__setattr__(self, "location", " ".join(self.location.split()).strip())
        object.__setattr__(self, "source", _key(self.source, "source"))

        try:
            status = (
                self.status
                if isinstance(self.status, CalendarEventStatus)
                else CalendarEventStatus(_key(self.status, "event status"))
            )
        except ValueError as exc:
            raise ValueError(f"Unsupported calendar event status: {self.status!r}") from exc
        object.__setattr__(self, "status", status)

        timed = self.starts_at is not None or self.ends_at is not None
        dated = self.start_date is not None or self.end_date_exclusive is not None
        if timed == dated:
            raise ValueError(
                "CalendarEvent requires either timed fields or all-day date fields"
            )
        if timed:
            if self.starts_at is None or self.ends_at is None:
                raise ValueError("Timed events require both starts_at and ends_at")
            starts_at = _aware_datetime(self.starts_at, "starts_at")
            ends_at = _aware_datetime(self.ends_at, "ends_at")
            if ends_at <= starts_at:
                raise ValueError("ends_at must be after starts_at")
            object.__setattr__(self, "starts_at", starts_at)
            object.__setattr__(self, "ends_at", ends_at)
            object.__setattr__(self, "all_day", False)
        else:
            start_date = _date_only(self.start_date, "start_date")
            end_date = _date_only(self.end_date_exclusive, "end_date_exclusive")
            if end_date <= start_date:
                raise ValueError("end_date_exclusive must be after start_date")
            object.__setattr__(self, "start_date", start_date)
            object.__setattr__(self, "end_date_exclusive", end_date)
            object.__setattr__(self, "all_day", True)

        recurring_event_id = _optional_text(self.recurring_event_id)
        object.__setattr__(self, "recurring_event_id", recurring_event_id)
        original_timed = self.original_start_at is not None
        original_dated = self.original_start_date is not None
        if original_timed and original_dated:
            raise ValueError(
                "original_start_at and original_start_date are mutually exclusive"
            )
        if (original_timed or original_dated) and recurring_event_id is None:
            raise ValueError("Original start metadata requires recurring_event_id")
        if original_timed:
            object.__setattr__(
                self,
                "original_start_at",
                _aware_datetime(self.original_start_at, "original_start_at"),
            )
        if original_dated:
            object.__setattr__(
                self,
                "original_start_date",
                _date_only(self.original_start_date, "original_start_date"),
            )
        object.__setattr__(self, "html_link", self.html_link.strip())
        object.__setattr__(self, "organizer_name", _clean_text(self.organizer_name))
        object.__setattr__(self, "organizer_email", self.organizer_email.strip())
        if self.updated_at is not None:
            object.__setattr__(
                self, "updated_at", _aware_datetime(self.updated_at, "updated_at")
            )
        object.__setattr__(
            self,
            "invitation_response",
            _invitation_response(self.invitation_response),
        )

    @property
    def name(self) -> str:
        """Compatibility-friendly alias for the normalized event title."""

        return self.title

    @property
    def provider_event_id(self) -> str:
        return self.id

    @property
    def organizer(self) -> str:
        if self.organizer_name and self.organizer_email:
            return f"{self.organizer_name} <{self.organizer_email}>"
        return self.organizer_name or self.organizer_email


def _required_text(value: object, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text")
    normalized = " ".join(value.split()).strip()
    if not normalized:
        raise ValueError(f"{field_name} cannot be empty")
    return normalized


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("optional text values must be text or null")
    return " ".join(value.split()).strip() or None


def _clean_text(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("text values must contain text")
    return " ".join(value.split()).strip()


def _key(value: object, field_name: str) -> str:
    return "_".join(
        _required_text(value, field_name).casefold().replace("-", " ").split()
    )


def _safe_detail(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("status detail must be text")
    normalized = " ".join(value.split()).strip()
    return normalized[:300]


def _invitation_response(
    value: CalendarInvitationResponse | str | None,
) -> CalendarInvitationResponse | None:
    if value is None or isinstance(value, CalendarInvitationResponse):
        return value
    normalized = _key(value, "calendar invitation response")
    if normalized == "needsaction":
        normalized = CalendarInvitationResponse.NEEDS_ACTION.value
    try:
        return CalendarInvitationResponse(normalized)
    except ValueError as exc:
        raise ValueError(
            f"Unsupported calendar invitation response: {value!r}"
        ) from exc


def _aware_datetime(value: object, field_name: str) -> datetime:
    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise ValueError(f"{field_name} must be a timezone-aware datetime")
    return value


def _date_only(value: object, field_name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError(f"{field_name} must be a date")
    return value


CalendarAuthorizationError = CalendarAuthorizationRequiredError


__all__ = [
    "CalendarAuthorizationError",
    "CalendarAuthorizationRequiredError",
    "CalendarConfigurationError",
    "CalendarError",
    "CalendarEvent",
    "CalendarEventStatus",
    "CalendarInfo",
    "CalendarInvitationResponse",
    "CalendarProviderError",
    "CalendarProviderStatus",
    "CalendarRateLimitError",
]
