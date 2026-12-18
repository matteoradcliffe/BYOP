"""Provider-neutral Calendar contracts and the optional Google REST adapter."""

from .google import (
    GOOGLE_CALENDAR_READONLY_SCOPES,
    GoogleCalendarAuthenticator,
    GoogleCalendarReader,
)
from .models import (
    CalendarAuthorizationError,
    CalendarAuthorizationRequiredError,
    CalendarConfigurationError,
    CalendarError,
    CalendarEvent,
    CalendarEventStatus,
    CalendarInfo,
    CalendarInvitationResponse,
    CalendarProviderError,
    CalendarProviderStatus,
    CalendarRateLimitError,
)
from .reader import CalendarAuthenticator, CalendarReader, CalendarStatusProvider

__all__ = [
    "GOOGLE_CALENDAR_READONLY_SCOPES",
    "CalendarAuthenticator",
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
    "CalendarReader",
    "CalendarStatusProvider",
    "GoogleCalendarAuthenticator",
    "GoogleCalendarReader",
]
